"""Today Dashboard: what to do today, from saved data only (no estimates, no performance claims)."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from . import memory
from .plan_recovery import remaining_minutes

DAILY_LOAD_LIMIT = 240  # minutes; above this a single day is flagged as overloaded


def local_today(user: m.User, now: datetime | None = None) -> date:
    tz = ZoneInfo(user.timezone or "UTC")
    return (now.astimezone(tz) if now else datetime.now(tz)).date()


def _task(t: m.PlanTask) -> dict:
    return {
        "id": t.id, "title": t.title, "goal_title": t.goal.title if t.goal else None, "day_of_week": t.day_of_week,
        "status": t.status, "planned_minutes": t.planned_minutes, "actual_minutes": t.actual_minutes,
        "remaining_minutes": remaining_minutes(t), "is_carry_over": t.is_carry_over,
    }


def _first_open(tasks: list[m.PlanTask]) -> m.PlanTask | None:
    open_ = [t for t in tasks if remaining_minutes(t) > 0]
    partial = [t for t in open_ if t.status == "partial"]
    return (partial or open_ or [None])[0]


def _last_revision_status(db: Session, plan: m.Plan) -> str | None:
    rev = db.scalar(select(m.PlanRevision).where(m.PlanRevision.plan_id == plan.id)
                    .order_by(m.PlanRevision.number.desc()))
    return (rev.summary or {}).get("status") if rev and rev.reason == "recovery" else None


def today_view(db: Session, user: m.User, on: date | None = None) -> dict:
    day = on or local_today(user)
    warnings: list[dict] = []
    if not user.timezone:
        warnings.append({"code": "legacy_timezone_utc", "params": {}})
    result = {
        "date": day.isoformat(), "timezone": user.timezone or "UTC", "weekday": day.weekday(),
        "status": "no_plan", "plan": None,
        "today": {"planned_minutes": 0, "completed_minutes": 0, "remaining_minutes": 0, "tasks": []},
        "week": {"planned_minutes": 0, "completed_minutes": 0, "remaining_minutes": 0, "deferred_minutes": 0,
                 "remaining_tasks": 0},
        "next_action": None, "warnings": warnings,
    }

    plan = db.scalar(select(m.Plan).where(m.Plan.user_id == user.id).order_by(m.Plan.id.desc()))
    if plan is None:
        has_decision = memory.latest_decision(db, user.id) is not None
        result["next_action"] = ({"kind": "generate_plan", "reason": "no_plan"} if has_decision
                                 else {"kind": "choose_scenario", "reason": "no_decision"})
        return result

    week_end = plan.week_start + timedelta(days=6)
    visible = sorted((t for t in plan.tasks if not t.fully_deferred), key=lambda t: (t.day_of_week, t.id))
    open_tasks = [t for t in visible if remaining_minutes(t) > 0]
    deferred = sum(t.deferred for t in plan.tasks)
    result["plan"] = {"id": plan.id, "week_index": plan.week_index, "week_start": plan.week_start.isoformat(),
                      "week_end": week_end.isoformat(), "status": plan.status, "revision": plan.current_revision}
    result["week"] = {
        "planned_minutes": sum(t.planned_minutes for t in visible),
        "completed_minutes": sum(t.actual_minutes for t in plan.tasks),
        "remaining_minutes": sum(remaining_minutes(t) for t in open_tasks),
        "deferred_minutes": deferred, "remaining_tasks": len(open_tasks),
    }
    if deferred:
        warnings.append({"code": "deferred_backlog", "params": {"minutes": deferred}})

    if plan.status == "reviewed":
        result["status"] = "reviewed"
        result["next_action"] = {"kind": "generate_plan", "reason": "plan_reviewed"}
        return result
    if day < plan.week_start:
        result["status"] = "week_not_started"
        first = _first_open(open_tasks)
        result["next_action"] = ({"kind": "rest", "reason": "week_not_started", "task_id": first.id,
                                  "minutes": remaining_minutes(first)} if first else
                                 {"kind": "rest", "reason": "week_not_started"})
        return result
    if day > week_end:
        result["status"] = "week_over"
        warnings.append({"code": "week_over_reality_check_due", "params": {}})
        result["next_action"] = {"kind": "reality_check", "reason": "week_over"}
        return result

    index = (day - plan.week_start).days
    todays = [t for t in visible if t.day_of_week == index]
    result["today"] = {
        "planned_minutes": sum(t.planned_minutes for t in todays),
        "completed_minutes": sum(t.actual_minutes for t in todays),
        "remaining_minutes": sum(remaining_minutes(t) for t in todays),
        "tasks": [_task(t) for t in todays],
    }
    if result["today"]["planned_minutes"] > DAILY_LOAD_LIMIT:
        warnings.append({"code": "today_over_session_limit",
                         "params": {"minutes": result["today"]["planned_minutes"], "limit": DAILY_LOAD_LIMIT}})
    earlier = [t for t in open_tasks if t.day_of_week < index]
    if earlier:
        warnings.append({"code": "earlier_tasks_open",
                         "params": {"tasks": len(earlier), "minutes": sum(remaining_minutes(t) for t in earlier)}})

    if not open_tasks and deferred and _last_revision_status(db, plan) == "paused":
        result["status"] = "paused"
        result["next_action"] = {"kind": "resume", "reason": "paused"}
        return result

    result["status"] = "active"
    now_task = _first_open(todays)
    if now_task:
        kind, reason = ("continue_task", "partial_task_today") if now_task.status == "partial" \
            else ("start_task", "pending_task_today")
        action = {"kind": kind, "reason": reason, "task_id": now_task.id, "minutes": remaining_minutes(now_task)}
    elif earlier:
        t = _first_open(earlier)
        action = {"kind": "start_task", "reason": "earlier_task_open", "task_id": t.id, "minutes": remaining_minutes(t)}
    elif open_tasks:
        t = _first_open([x for x in open_tasks if x.day_of_week > index])
        action = {"kind": "rest", "reason": "today_done", "task_id": t.id, "minutes": remaining_minutes(t)}
    else:
        action = {"kind": "reality_check", "reason": "all_tasks_closed"}
    result["next_action"] = action
    return result
