"""Persistent Recovery: preview -> apply with fingerprints, deferral without hidden debt, revisions, rollback."""
import pytest
from sqlalchemy import func, select

from app import models as m
from app.db import Base

PASSWORD = "correct horse 42"


def account(client, email="student@example.com"):
    r = client.post("/api/auth/register", json={"email": email, "password": PASSWORD, "timezone": "Asia/Almaty"})
    assert r.status_code == 201, r.text
    d = r.json()
    return d["account"]["user_id"], {"Authorization": f"Bearer {d['tokens']['access_token']}"}


@pytest.fixture()
def ctx(client):
    """Account with one goal, 6 h/week scenario -> plan of 4 x 90-minute tasks."""
    uid, h = account(client)
    client.put(f"/api/users/{uid}/current-self", headers=h,
               json={"weekly_hours_available": 10, "study_days": [0, 1, 2, 3, 4, 5], "max_session_minutes": 90})
    g = client.post(f"/api/users/{uid}/goals", headers=h, json={
        "title": "SAT", "domain": "exam", "metric_type": "numeric", "unit": "pts", "min_value": 400,
        "max_value": 1600, "current": {"value": 1100, "source": "mock_test"}, "target": {"value": 1400, "priority": 5},
    }).json()["id"]
    sc = client.post(f"/api/users/{uid}/scenarios", headers=h,
                     json={"name": "A", "allocations": [{"goal_id": g, "hours_per_week": 6}]}).json()["id"]
    client.post(f"/api/users/{uid}/decisions", headers=h, json={"scenario_id": sc})
    plan = client.post(f"/api/users/{uid}/plans", headers=h, json={}).json()
    tasks = sorted(plan["tasks"], key=lambda t: (t["day_of_week"], t["id"]))
    assert [t["planned_minutes"] for t in tasks] == [90, 90, 90, 90]
    return {"client": client, "uid": uid, "h": h, "plan": plan["id"], "t": [t["id"] for t in tasks]}


def base(c):
    return f"/api/users/{c['uid']}/plans/{c['plan']}"


def tick(c, task_id, **body):
    r = c["client"].patch(f"/api/users/{c['uid']}/tasks/{task_id}", headers=c["h"], json=body)
    assert r.status_code == 200, r.text
    return r.json()


def preview(c, **body):
    body.setdefault("available_minutes_rest_of_week", 120)
    body.setdefault("available_today_minutes", 30)
    return c["client"].post(base(c) + "/recovery/preview", headers=c["h"], json=body)


def apply(c, fp, **body):
    body.setdefault("available_minutes_rest_of_week", 120)
    body.setdefault("available_today_minutes", 30)
    return c["client"].post(base(c) + "/recovery/apply", headers=c["h"], json={"fingerprint": fp, "request": body})


def get_plan(c):
    return c["client"].get(base(c), headers=c["h"]).json()


def counts(engine):
    with engine.connect() as conn:
        return {t.name: conn.execute(select(func.count()).select_from(t)).scalar() for t in Base.metadata.sorted_tables}


def task_rows(engine, plan_id):
    with engine.connect() as conn:
        return {r.id: r for r in conn.execute(select(m.PlanTask).where(m.PlanTask.plan_id == plan_id))}


# ---------------------------------------------------------------------------


def test_preview_uses_saved_remaining_work_and_writes_nothing(ctx, engine):
    t = ctx["t"]
    tick(ctx, t[0], status="done")
    tick(ctx, t[1], status="partial", actual_minutes=30)
    before = counts(engine)
    r = preview(ctx)
    assert r.status_code == 200, r.text
    p = r.json()
    assert counts(engine) == before  # preview is not persisted
    assert p["persisted"] is False and p["base_revision"] == 1 and len(p["fingerprint"]) == 64
    s = p["preview"]["summary"]
    assert (s["original_workload_minutes"], s["new_budget_minutes"], s["reserve_minutes"]) == (240, 120, 10)
    ch = {x["task_id"]: x for x in p["changes"]}
    assert set(ch) == {t[1], t[2], t[3]}  # done task is not recalculated
    assert (ch[t[1]]["action"], ch[t[1]]["planned_minutes_after"]) == ("keep", 90)  # 30 done + 60 remaining
    assert (ch[t[2]]["action"], ch[t[2]]["planned_minutes_after"], ch[t[2]]["deferred_minutes_added"]) == ("shorten", 50, 40)
    assert (ch[t[3]]["action"], ch[t[3]]["planned_minutes_after"], ch[t[3]]["deferred_minutes_added"]) == ("defer", 0, 90)
    assert p["preserved"] == [{"task_id": t[0], "status": "done", "actual_minutes": 90}]
    # deterministic
    assert preview(ctx).json() == p


def test_apply_changes_tasks_records_revision_and_memory(ctx, engine):
    t = ctx["t"]
    tick(ctx, t[0], status="done")
    tick(ctx, t[1], status="partial", actual_minutes=30)
    fp = preview(ctx).json()["fingerprint"]
    r = apply(ctx, fp)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["revision"]["number"] == 2 and body["revision"]["reason"] == "recovery"
    plan = body["plan"]
    assert plan["revision"] == 2
    visible = {x["id"]: x for x in plan["tasks"]}
    assert t[3] not in visible  # fully deferred task leaves the week ...
    assert [d["id"] for d in plan["deferred_tasks"]] == [t[2], t[3]]  # ... and stays visible here
    assert plan["deferred_minutes_total"] == 130
    assert (visible[t[0]]["status"], visible[t[0]]["actual_minutes"]) == ("done", 90)  # completed work preserved
    assert (visible[t[1]]["status"], visible[t[1]]["actual_minutes"], visible[t[1]]["planned_minutes"]) == ("partial", 30, 90)
    assert (visible[t[2]]["planned_minutes"], visible[t[2]]["deferred_minutes"]) == (50, 40)
    assert plan["planned_minutes_total"] == 90 + 90 + 50
    rows = task_rows(engine, ctx["plan"])
    assert (rows[t[3]].planned_minutes, rows[t[3]].deferred_minutes, rows[t[3]].status) == (0, 90, "pending")

    revs = ctx["client"].get(base(ctx) + "/revisions", headers=ctx["h"]).json()
    assert [(r_["number"], r_["reason"]) for r_ in revs] == [(1, "initial"), (2, "recovery")]
    assert {x["task_id"]: x["planned_minutes"] for x in revs[0]["tasks"]} == {i: 90 for i in t}  # original kept
    events = ctx["client"].get(f"/api/users/{ctx['uid']}/memory", headers=ctx["h"]).json()["events"]
    ev = next(e for e in events if e["event_type"] == "recovery_applied")
    assert ev["payload"]["revision"] == 2 and ev["payload"]["deferred_minutes"] == 130


def test_duplicate_and_stale_apply_rejected(ctx):
    fp = preview(ctx).json()["fingerprint"]
    assert apply(ctx, fp).status_code == 200
    r = apply(ctx, fp)
    assert r.status_code == 409 and r.json()["code"] == "already_applied"
    fp2 = preview(ctx).json()["fingerprint"]
    tick(ctx, ctx["t"][0], status="done")  # state changes after the preview
    r = apply(ctx, fp2)
    assert r.status_code == 409 and r.json()["code"] == "stale_preview"
    r = apply(ctx, "0" * 64)
    assert r.status_code == 409 and r.json()["code"] == "stale_preview"


def test_same_fingerprint_requires_same_request(ctx):
    fp = preview(ctx, available_minutes_rest_of_week=120).json()["fingerprint"]
    r = apply(ctx, fp, available_minutes_rest_of_week=200)  # tampered request
    assert r.status_code == 409 and r.json()["code"] == "stale_preview"


def test_no_hidden_debt_in_reality_check_and_next_week(ctx):
    t = ctx["t"]
    tick(ctx, t[0], status="done")
    fp = preview(ctx, available_minutes_rest_of_week=100).json()["fingerprint"]
    plan = apply(ctx, fp, available_minutes_rest_of_week=100).json()["plan"]
    deferred_ids = {d["id"] for d in plan["deferred_tasks"] if d["planned_minutes"] == 0}
    assert deferred_ids
    for x in plan["tasks"]:
        if x["status"] == "pending":
            tick(ctx, x["id"], status="done")
    rc = ctx["client"].post(base(ctx) + "/reality-check", headers=ctx["h"], json={}).json()
    # deferred work is neither planned nor "missed": everything still planned was done
    assert rc["completion_rate"] == 1.0
    assert rc["planned_hours"] == round(sum(x["planned_minutes"] for x in plan["tasks"]) / 60, 2)
    assert sum(g["tasks_total"] for g in rc["per_goal"]) == len(plan["tasks"])
    nxt = ctx["client"].post(f"/api/users/{ctx['uid']}/plans", headers=ctx["h"], json={}).json()
    deferred_titles = {d["title"] for d in plan["deferred_tasks"] if d["id"] in deferred_ids}
    assert not [x for x in nxt["tasks"] if x["is_carry_over"] and x["title"].lstrip("↺ ") in deferred_titles]


def test_deferred_task_cannot_be_ticked(ctx):
    fp = preview(ctx, available_minutes_rest_of_week=0).json()["fingerprint"]
    plan = apply(ctx, fp, available_minutes_rest_of_week=0).json()["plan"]
    tid = plan["deferred_tasks"][0]["id"]
    r = ctx["client"].patch(f"/api/users/{ctx['uid']}/tasks/{tid}", headers=ctx["h"], json={"status": "done"})
    assert r.status_code == 409 and r.json()["code"] == "task_deferred"


def test_pause_defers_all_remaining_work(ctx):
    tick(ctx, ctx["t"][0], status="done")
    p = preview(ctx, pause=True).json()
    assert p["preview"]["status"] == "paused"
    assert all(x["action"] == "defer" for x in p["changes"])
    plan = apply(ctx, p["fingerprint"], pause=True).json()["plan"]
    assert [x["id"] for x in plan["tasks"]] == [ctx["t"][0]]
    assert plan["deferred_minutes_total"] == 270 and plan["planned_minutes_total"] == 90


def test_rollback_restores_plan_but_keeps_later_completions(ctx):
    t = ctx["t"]
    fp = preview(ctx).json()["fingerprint"]
    apply(ctx, fp)
    tick(ctx, t[0], status="done", actual_minutes=95)  # recorded after the revision
    c = ctx["client"]
    r = c.post(base(ctx) + "/revisions/1/rollback", headers=ctx["h"], json={"expected_revision": 1})
    assert r.status_code == 409 and r.json()["code"] == "stale_revision"
    r = c.post(base(ctx) + "/revisions/2/rollback", headers=ctx["h"], json={"expected_revision": 2})
    assert r.status_code == 409 and r.json()["code"] == "already_current"
    r = c.post(base(ctx) + "/revisions/1/rollback", headers=ctx["h"], json={"expected_revision": 2})
    assert r.status_code == 200, r.text
    plan = r.json()["plan"]
    assert r.json()["revision"] == {**r.json()["revision"], "number": 3, "reason": "rollback", "from_revision": 1}
    assert plan["deferred_tasks"] == [] and plan["deferred_minutes_total"] == 0
    tasks = {x["id"]: x for x in plan["tasks"]}
    assert all(tasks[i]["planned_minutes"] == 90 for i in t)
    assert (tasks[t[0]]["status"], tasks[t[0]]["actual_minutes"]) == ("done", 95)  # not lost
    events = c.get(f"/api/users/{ctx['uid']}/memory", headers=ctx["h"]).json()["events"]
    assert any(e["event_type"] == "recovery_rolled_back" for e in events)
    assert c.post(base(ctx) + "/revisions/9/rollback", headers=ctx["h"],
                  json={"expected_revision": 3}).status_code == 404


def test_reviewed_and_empty_plans(ctx):
    for tid in ctx["t"]:
        tick(ctx, tid, status="done")
    r = preview(ctx)
    assert r.status_code == 409 and r.json()["code"] == "nothing_to_recover"
    ctx["client"].post(base(ctx) + "/reality-check", headers=ctx["h"], json={})
    r = preview(ctx)
    assert r.status_code == 409 and r.json()["code"] == "plan_reviewed"


def test_priority_overrides(ctx):
    t = ctx["t"]
    # goal priority is 5 for all tasks; overrides lower three of them, so the last task goes first
    p = preview(ctx, available_minutes_rest_of_week=100,
                priorities={str(t[0]): 1, str(t[1]): 2, str(t[2]): 2}).json()
    ch = {x["task_id"]: x for x in p["changes"]}
    assert ch[t[3]]["action"] == "keep" and ch[t[0]]["action"] == "defer"
    r = preview(ctx, priorities={"999999": 5})
    assert r.status_code == 422 and r.json()["code"] == "unknown_task_priority"


@pytest.mark.parametrize("body", [
    {"available_minutes_rest_of_week": -1},
    {"available_minutes_rest_of_week": 60.5},
    {"available_minutes_rest_of_week": 60, "priorities": {"abc": 3}},
    {"available_minutes_rest_of_week": 60, "priorities": {"1": 9}},
    {"available_minutes_rest_of_week": 60, "user_id": 5},
])
def test_invalid_requests(ctx, body):
    assert ctx["client"].post(base(ctx) + "/recovery/preview", headers=ctx["h"], json=body).status_code == 422


def test_other_accounts_cannot_preview_or_apply(ctx):
    _, other_h = account(ctx["client"], "other@example.com")
    fp = preview(ctx).json()["fingerprint"]
    r = ctx["client"].post(base(ctx) + "/recovery/apply", headers=other_h,
                           json={"fingerprint": fp, "request": {"available_minutes_rest_of_week": 120}})
    assert r.status_code == 404
    assert ctx["client"].post(base(ctx) + "/recovery/preview", json={"available_minutes_rest_of_week": 1}).status_code == 401


def test_delete_account_removes_revisions(ctx, engine):
    apply(ctx, preview(ctx).json()["fingerprint"])
    assert counts(engine)["plan_revisions"] == 2
    r = ctx["client"].request("DELETE", "/api/auth/me", headers=ctx["h"], json={"password": PASSWORD})
    assert r.status_code == 204
    assert counts(engine)["plan_revisions"] == 0
