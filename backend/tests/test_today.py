"""Today Dashboard: saved data only, account timezone, all task statuses, recovery-aware."""
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app import models as m
from app.db import Base
from app.services.today import local_today

PASSWORD = "correct horse 42"


@pytest.fixture()
def ctx(client):
    r = client.post("/api/auth/register", json={"email": "t@example.com", "password": PASSWORD, "timezone": "Asia/Almaty"})
    d = r.json()
    uid, h = d["account"]["user_id"], {"Authorization": f"Bearer {d['tokens']['access_token']}"}
    client.put(f"/api/users/{uid}/current-self", headers=h,
               json={"weekly_hours_available": 10, "study_days": [0, 1, 2, 3, 4, 5], "max_session_minutes": 90})
    g = client.post(f"/api/users/{uid}/goals", headers=h, json={
        "title": "SAT", "domain": "exam", "metric_type": "numeric", "unit": "pts", "min_value": 400, "max_value": 1600,
        "current": {"value": 1100, "source": "mock_test"}, "target": {"value": 1400, "priority": 5},
    }).json()["id"]
    sc = client.post(f"/api/users/{uid}/scenarios", headers=h,
                     json={"name": "A", "allocations": [{"goal_id": g, "hours_per_week": 6}]}).json()["id"]
    return {"client": client, "uid": uid, "h": h, "scenario": sc}


def decide_and_plan(c):
    c["client"].post(f"/api/users/{c['uid']}/decisions", headers=c["h"], json={"scenario_id": c["scenario"]})
    plan = c["client"].post(f"/api/users/{c['uid']}/plans", headers=c["h"], json={}).json()
    by_day = {t["day_of_week"]: t["id"] for t in plan["tasks"]}
    return plan, by_day, date.fromisoformat(plan["week_start"])


def today(c, on=None):
    q = f"?date={on.isoformat()}" if on else ""
    r = c["client"].get(f"/api/users/{c['uid']}/today{q}", headers=c["h"])
    assert r.status_code == 200, r.text
    return r.json()


def tick(c, tid, **body):
    assert c["client"].patch(f"/api/users/{c['uid']}/tasks/{tid}", headers=c["h"], json=body).status_code == 200


def codes(view):
    return {w["code"]: w["params"] for w in view["warnings"]}


def test_no_plan_then_no_decision(ctx):
    v = today(ctx)
    assert v["status"] == "no_plan" and v["plan"] is None
    assert v["next_action"] == {"kind": "choose_scenario", "reason": "no_decision"}
    ctx["client"].post(f"/api/users/{ctx['uid']}/decisions", headers=ctx["h"], json={"scenario_id": ctx["scenario"]})
    assert today(ctx)["next_action"] == {"kind": "generate_plan", "reason": "no_plan"}


def test_active_day_with_pending_task(ctx):
    plan, by_day, start = decide_and_plan(ctx)
    v = today(ctx, start)
    assert v["status"] == "active" and v["weekday"] == start.weekday() and v["timezone"] == "Asia/Almaty"
    assert v["plan"]["id"] == plan["id"] and v["plan"]["revision"] == 1
    assert [t["id"] for t in v["today"]["tasks"]] == [by_day[0]]
    assert v["today"] == {**v["today"], "planned_minutes": 90, "completed_minutes": 0, "remaining_minutes": 90}
    assert v["week"] == {"planned_minutes": 360, "completed_minutes": 0, "remaining_minutes": 360,
                         "deferred_minutes": 0, "remaining_tasks": 4}
    assert v["next_action"] == {"kind": "start_task", "reason": "pending_task_today", "task_id": by_day[0], "minutes": 90}


def test_partial_done_skipped_and_earlier_open(ctx):
    _, by_day, start = decide_and_plan(ctx)
    tick(ctx, by_day[1], status="partial", actual_minutes=40)
    v = today(ctx, start + timedelta(days=1))
    assert v["next_action"] == {"kind": "continue_task", "reason": "partial_task_today", "task_id": by_day[1], "minutes": 50}
    assert codes(v)["earlier_tasks_open"] == {"tasks": 1, "minutes": 90}
    assert v["today"]["completed_minutes"] == 40
    tick(ctx, by_day[1], status="done")
    v = today(ctx, start + timedelta(days=1))
    assert v["next_action"] == {"kind": "start_task", "reason": "earlier_task_open", "task_id": by_day[0], "minutes": 90}
    tick(ctx, by_day[0], status="skipped")  # the user's decision: not open any more, no debt
    v = today(ctx, start + timedelta(days=1))
    assert v["next_action"] == {"kind": "rest", "reason": "today_done", "task_id": by_day[2], "minutes": 90}
    assert "earlier_tasks_open" not in codes(v)
    assert v["week"]["completed_minutes"] == 90 and v["week"]["remaining_tasks"] == 2
    for d in (2, 3):
        tick(ctx, by_day[d], status="done")
    assert today(ctx, start + timedelta(days=3))["next_action"] == {"kind": "reality_check", "reason": "all_tasks_closed"}


def test_before_and_after_the_week(ctx):
    _, by_day, start = decide_and_plan(ctx)
    v = today(ctx, start - timedelta(days=1))
    assert v["status"] == "week_not_started" and v["next_action"]["task_id"] == by_day[0]
    v = today(ctx, start + timedelta(days=7))
    assert v["status"] == "week_over" and v["next_action"] == {"kind": "reality_check", "reason": "week_over"}
    assert "week_over_reality_check_due" in codes(v)


def test_reviewed_plan(ctx):
    plan, _, start = decide_and_plan(ctx)
    ctx["client"].post(f"/api/users/{ctx['uid']}/plans/{plan['id']}/reality-check", headers=ctx["h"], json={})
    v = today(ctx, start)
    assert v["status"] == "reviewed" and v["next_action"] == {"kind": "generate_plan", "reason": "plan_reviewed"}


def test_recovery_revision_pause_and_deferred_backlog(ctx):
    plan, by_day, start = decide_and_plan(ctx)
    tick(ctx, by_day[0], status="done")
    base = f"/api/users/{ctx['uid']}/plans/{plan['id']}"
    body = {"available_minutes_rest_of_week": 0, "pause": True}
    fp = ctx["client"].post(base + "/recovery/preview", headers=ctx["h"], json=body).json()["fingerprint"]
    assert ctx["client"].post(base + "/recovery/apply", headers=ctx["h"],
                              json={"fingerprint": fp, "request": body}).status_code == 200
    v = today(ctx, start + timedelta(days=1))
    assert v["status"] == "paused" and v["next_action"] == {"kind": "resume", "reason": "paused"}
    assert v["plan"]["revision"] == 2 and v["today"]["tasks"] == []  # deferred task hidden from today
    assert codes(v)["deferred_backlog"] == {"minutes": 270}
    assert v["week"]["planned_minutes"] == 90 and v["week"]["completed_minutes"] == 90


def test_today_overload_warning(ctx):
    c = ctx["client"]
    c.put(f"/api/users/{ctx['uid']}/current-self", headers=ctx["h"],
          json={"weekly_hours_available": 10, "study_days": [0], "max_session_minutes": 240})
    _, _, start = decide_and_plan(ctx)
    assert codes(today(ctx, start))["today_over_session_limit"] == {"minutes": 360, "limit": 240}


def test_default_date_uses_account_timezone():
    user = m.User(name="x", timezone="Asia/Almaty")
    late_utc = datetime(2026, 12, 1, 20, 0, tzinfo=timezone.utc)  # 01:00 on Dec 2 in Almaty
    assert local_today(user, late_utc) == date(2026, 12, 2)
    assert local_today(m.User(name="y"), late_utc) == date(2026, 12, 1)  # legacy: UTC


def test_me_today_and_auth(ctx):
    decide_and_plan(ctx)
    c = ctx["client"]
    assert c.get("/api/me/today").status_code == 401
    mine = c.get("/api/me/today", headers=ctx["h"]).json()
    assert mine == today(ctx)
    assert c.get(f"/api/users/{ctx['uid']}/today").status_code == 401


def test_legacy_user_warning(client):
    uid = client.post("/api/users", json={"name": "Anon"}).json()["id"]
    v = client.get(f"/api/users/{uid}/today").json()
    assert v["timezone"] == "UTC" and "legacy_timezone_utc" in codes(v)


def test_today_is_read_only(ctx, engine):
    _, _, start = decide_and_plan(ctx)

    def counts():
        with engine.connect() as conn:
            return {t.name: conn.execute(select(func.count()).select_from(t)).scalar() for t in Base.metadata.sorted_tables}

    before = counts()
    today(ctx, start)
    today(ctx)
    assert counts() == before
