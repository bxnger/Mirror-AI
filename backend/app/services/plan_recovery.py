"""Persistent Recovery: preview -> explicit confirmation -> transactional apply, with revisions and rollback.

The recalculation itself is the P0 algorithm (`recovery.build_preview`); this module only
1. builds its input from the saved, authoritative tasks (remaining work only),
2. fingerprints the exact state the preview was computed from,
3. applies the confirmed result to the tasks and records a revision.
"""
from __future__ import annotations

import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from ..recovery_schemas import MAX_TASKS, MAX_WEEK_MINUTES, RecoveryPreviewIn
from . import memory, recovery
from .errors import LoopError

RECOVERY_APPLIED = "recovery_applied"
RECOVERY_ROLLED_BACK = "recovery_rolled_back"
OPEN_STATUSES = {"pending", "partial"}


def _err(message: str, code: str, status: int = 409) -> LoopError:
    return LoopError(message, stage="recovery", status_code=status, code=code)


def remaining_minutes(task: m.PlanTask) -> int:
    if task.status not in OPEN_STATUSES:
        return 0
    return max(0, task.planned_minutes - task.actual_minutes)


def _task_state(plan: m.Plan) -> list[list]:
    return [[t.id, t.status, t.planned_minutes, t.actual_minutes, t.deferred] for t in sorted(plan.tasks, key=lambda t: t.id)]


def _snapshot(plan: m.Plan) -> list[dict]:
    return [{"task_id": t.id, "planned_minutes": t.planned_minutes, "deferred_minutes": t.deferred}
            for t in sorted(plan.tasks, key=lambda t: t.id)]


def _normalized_request(body) -> dict:
    data = body.model_dump()
    data["priorities"] = dict(sorted((data.get("priorities") or {}).items()))
    return data


def fingerprint(plan: m.Plan, body) -> str:
    payload = {
        "plan_id": plan.id, "revision": plan.current_revision, "state": _task_state(plan),
        "request": _normalized_request(body), "algorithm": recovery.ALGORITHM_VERSION,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _check_editable(plan: m.Plan) -> None:
    if plan.status == "reviewed":
        raise _err("План уже прошёл Reality Check — изменения закрыты.", "plan_reviewed")


def _open_tasks(plan: m.Plan) -> list[m.PlanTask]:
    return [t for t in sorted(plan.tasks, key=lambda t: (t.day_of_week, t.id)) if remaining_minutes(t) > 0]


def _priority(task: m.PlanTask, overrides: dict[str, int]) -> int:
    if str(task.id) in overrides:
        return overrides[str(task.id)]
    ft = task.goal.future_target if task.goal else None
    return ft.priority if ft and ft.priority else 3


def build_recovery_request(plan: m.Plan, body) -> RecoveryPreviewIn:
    tasks = _open_tasks(plan)
    if not tasks:
        raise _err("В плане не осталось незавершённой работы.", "nothing_to_recover")
    if len(tasks) > MAX_TASKS:
        raise _err(f"Слишком много открытых задач для пересчёта (максимум {MAX_TASKS}).", "too_many_tasks", 422)
    unknown = set(body.priorities or {}) - {str(t.id) for t in tasks}
    if unknown:
        raise _err(f"Приоритеты заданы для задач вне открытой работы плана: {', '.join(sorted(unknown))}.",
                   "unknown_task_priority", 422)
    workload = sum(remaining_minutes(t) for t in tasks)
    return RecoveryPreviewIn.model_validate({
        "category": "other",
        "subject": f"plan-{plan.id}-week-{plan.week_index}",
        "original_weekly_minutes": min(workload, MAX_WEEK_MINUTES),
        "new_weekly_minutes": 0 if body.pause else body.available_minutes_rest_of_week,
        "available_today_minutes": 0 if body.pause else body.available_today_minutes,
        "tasks": [{"id": str(t.id), "title": t.title[:160], "planned_minutes": min(remaining_minutes(t), MAX_WEEK_MINUTES),
                   "priority": _priority(t, body.priorities or {})} for t in tasks],
    })


def _changes(plan: m.Plan, preview: dict) -> list[dict]:
    by_id = {t.id: t for t in plan.tasks}
    out = []
    for row in preview["tasks"]:
        t = by_id[int(row["id"])]
        after = t.actual_minutes + row["proposed_minutes"]
        out.append({
            "task_id": t.id, "title": t.title, "day_of_week": t.day_of_week, "status": t.status,
            "actual_minutes": t.actual_minutes, "planned_minutes_before": t.planned_minutes,
            "planned_minutes_after": after, "deferred_minutes_added": t.planned_minutes - after,
            "action": row["action"], "reason": row["reason"],
        })
    return out


def preview(plan: m.Plan, body) -> dict:
    _check_editable(plan)
    result = recovery.build_preview(build_recovery_request(plan, body)).model_dump()
    open_ids = {int(r["id"]) for r in result["tasks"]}
    return {
        "plan_id": plan.id,
        "base_revision": plan.current_revision,
        "fingerprint": fingerprint(plan, body),
        "persisted": False,
        "preview": result,
        "changes": _changes(plan, result),
        "preserved": [{"task_id": t.id, "status": t.status, "actual_minutes": t.actual_minutes}
                      for t in sorted(plan.tasks, key=lambda t: t.id) if t.id not in open_ids and not t.fully_deferred],
    }


def _revisions(db: Session, plan: m.Plan) -> list[m.PlanRevision]:
    return list(db.scalars(select(m.PlanRevision).where(m.PlanRevision.plan_id == plan.id)
                           .order_by(m.PlanRevision.number)))


def _ensure_initial(db: Session, plan: m.Plan) -> None:
    if not _revisions(db, plan):
        db.add(m.PlanRevision(plan_id=plan.id, number=1, reason="initial", snapshot=_snapshot(plan),
                              summary=_totals(plan)))
        plan.revision = 1


def _totals(plan: m.Plan) -> dict:
    return {"planned_minutes": sum(t.planned_minutes for t in plan.tasks),
            "deferred_minutes": sum(t.deferred for t in plan.tasks)}


def _lock(db: Session, plan: m.Plan) -> m.Plan:
    """Row lock on PostgreSQL (two devices applying at once); SQLite serialises writes anyway."""
    locked = db.scalar(select(m.Plan).where(m.Plan.id == plan.id).with_for_update())
    db.refresh(locked)
    return locked


def apply(db: Session, user: m.User, plan: m.Plan, body, given_fingerprint: str) -> m.PlanRevision:
    plan = _lock(db, plan)
    _check_editable(plan)
    if fingerprint(plan, body) != given_fingerprint:
        already = db.scalar(select(m.PlanRevision.id).where(m.PlanRevision.plan_id == plan.id,
                                                            m.PlanRevision.fingerprint == given_fingerprint))
        if already is not None:
            raise _err("Эта ревизия уже применена.", "already_applied")
        raise _err("План изменился после предпросмотра — запросите предпросмотр заново.", "stale_preview")

    result = recovery.build_preview(build_recovery_request(plan, body)).model_dump()
    _ensure_initial(db, plan)
    by_id = {t.id: t for t in plan.tasks}
    for row in result["tasks"]:
        t = by_id[int(row["id"])]
        new_planned = t.actual_minutes + row["proposed_minutes"]
        moved = t.planned_minutes - new_planned
        if moved < 0:  # the algorithm never proposes more than the remaining work
            raise RuntimeError("recovery would increase planned minutes")
        t.planned_minutes = new_planned
        t.deferred_minutes = t.deferred + moved
    plan.planned_minutes_total = sum(t.planned_minutes for t in plan.tasks)
    number = plan.current_revision + 1
    s = result["summary"]
    rev = m.PlanRevision(
        plan_id=plan.id, number=number, reason="recovery", from_revision=plan.current_revision,
        fingerprint=given_fingerprint, request=_normalized_request(body), snapshot=_snapshot(plan),
        summary={**_totals(plan), "kept": s["kept_count"], "shortened": s["shortened_count"],
                 "deferred": s["deferred_count"], "status": result["status"],
                 "reserve_minutes": s["reserve_minutes"], "new_budget_minutes": s["new_budget_minutes"]},
    )
    plan.revision = number
    db.add(rev)
    db.flush()
    memory.record(db, user, RECOVERY_APPLIED, {
        "plan_id": plan.id, "revision": number, "status": result["status"],
        "deferred_minutes": s["deferred_minutes"], "proposed_minutes": s["proposed_minutes"],
        "new_budget_minutes": s["new_budget_minutes"], "pause": bool(body.pause),
    }, ref=rev)
    return rev


def rollback(db: Session, user: m.User, plan: m.Plan, target: int, expected_revision: int) -> m.PlanRevision:
    plan = _lock(db, plan)
    _check_editable(plan)
    if expected_revision != plan.current_revision:
        raise _err("Ревизия плана изменилась — обновите данные.", "stale_revision")
    revs = {r.number: r for r in _revisions(db, plan)}
    if target not in revs:
        raise _err("Ревизия не найдена.", "not_found", 404)
    if target == plan.current_revision:
        raise _err("Эта ревизия уже текущая.", "already_current")
    snap = {row["task_id"]: row for row in revs[target].snapshot}
    for t in plan.tasks:
        row = snap.get(t.id)
        if row is None:
            continue
        t.planned_minutes = row["planned_minutes"]
        t.deferred_minutes = row["deferred_minutes"] or None
        # status and actual_minutes recorded after that revision are kept on purpose
    plan.planned_minutes_total = sum(t.planned_minutes for t in plan.tasks)
    number = plan.current_revision + 1
    rev = m.PlanRevision(plan_id=plan.id, number=number, reason="rollback", from_revision=target,
                         snapshot=_snapshot(plan), summary=_totals(plan))
    plan.revision = number
    db.add(rev)
    db.flush()
    memory.record(db, user, RECOVERY_ROLLED_BACK, {"plan_id": plan.id, "revision": number, "restored": target}, ref=rev)
    return rev


def revisions(db: Session, plan: m.Plan) -> list[m.PlanRevision]:
    return _revisions(db, plan)


def revision_out(r: m.PlanRevision) -> dict:
    return {
        "number": r.number, "reason": r.reason, "from_revision": r.from_revision, "fingerprint": r.fingerprint,
        "created_at": r.created_at.isoformat() if r.created_at else None, "summary": r.summary,
        "tasks": r.snapshot,
    }
