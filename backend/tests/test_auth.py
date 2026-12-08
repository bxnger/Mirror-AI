"""Accounts, sessions, ownership isolation, production mode, rate limits, account deletion."""
import re
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select, update

from app import models as m
from app.config import Settings
from app.db import Base
from app.main import app

PASSWORD = "correct horse 42"


def register(client, email="a@example.com", password=PASSWORD, **extra):
    return client.post("/api/auth/register", json={"email": email, "password": password, **extra})


def account(client, email):
    r = register(client, email=email, timezone="Asia/Almaty", display_name="Test")
    assert r.status_code == 201, r.text
    data = r.json()
    return data["account"]["user_id"], data["tokens"], {"Authorization": f"Bearer {data['tokens']['access_token']}"}


def setup_study_data(client, uid, h):
    """Creates profile, goal, two scenarios, decision, plan for the account; returns ids."""
    assert client.put(f"/api/users/{uid}/current-self", json={"weekly_hours_available": 10}, headers=h).status_code == 200
    g = client.post(f"/api/users/{uid}/goals", headers=h, json={
        "title": "SAT", "domain": "exam", "metric_type": "numeric", "unit": "pts", "min_value": 400, "max_value": 1600,
        "current": {"value": 1100, "source": "mock_test"}, "target": {"value": 1400, "priority": 5},
    }).json()["id"]
    a = client.post(f"/api/users/{uid}/scenarios", headers=h,
                    json={"name": "A", "allocations": [{"goal_id": g, "hours_per_week": 6}]}).json()["id"]
    b = client.post(f"/api/users/{uid}/scenarios", headers=h,
                    json={"name": "B", "allocations": [{"goal_id": g, "hours_per_week": 8}]}).json()["id"]
    comp = client.post(f"/api/users/{uid}/whatif/compare", headers=h, json={"scenario_ids": [a, b]}).json()["id"]
    client.post(f"/api/users/{uid}/decisions", headers=h, json={"scenario_id": a, "comparison_id": comp})
    plan = client.post(f"/api/users/{uid}/plans", headers=h, json={}).json()
    return {"goal": g, "scenario": a, "comparison": comp, "plan": plan["id"], "task": plan["tasks"][0]["id"]}


# --------------------------------------------------------------------------- registration & login


def test_register_login_me_and_hashing(client, engine):
    r = register(client, email="Aigerim@Example.COM", display_name="Aigerim", timezone="Asia/Almaty")
    assert r.status_code == 201
    body = r.json()
    assert body["account"]["email"] == "aigerim@example.com"
    assert body["account"]["timezone"] == "Asia/Almaty"
    tokens = body["tokens"]
    assert tokens["token_type"] == "bearer" and tokens["access_expires_in"] == 900
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {tokens['access_token']}"})
    assert me.status_code == 200 and me.json()["user_id"] == body["account"]["user_id"]
    with engine.connect() as c:
        h = c.execute(select(m.Credential.password_hash)).scalar()
        sess = c.execute(select(m.AuthSession)).first()
    assert h.startswith("$argon2id$") and PASSWORD not in h
    assert tokens["access_token"] not in (sess.access_hash, sess.refresh_hash)  # only hashes are stored
    assert re.fullmatch(r"[0-9a-f]{64}", sess.access_hash)

    login = client.post("/api/auth/login", json={"email": "AIGERIM@example.com", "password": PASSWORD})
    assert login.status_code == 200 and login.json()["tokens"]["access_token"] != tokens["access_token"]


@pytest.mark.parametrize("payload", [
    {"email": "x@example.com", "password": "short"},
    {"email": "x@example.com", "password": "aaaaaaaaaaaa"},
    {"email": "not-an-email", "password": PASSWORD},
    {"email": "x@example.com", "password": PASSWORD, "timezone": "Mars/Olympus"},
    {"email": "x@example.com", "password": PASSWORD, "is_admin": True},
    {"email": "x@example.com", "password": "x@example.com"},
])
def test_register_validation(client, payload):
    assert client.post("/api/auth/register", json=payload).status_code == 422


def test_duplicate_email(client):
    assert register(client).status_code == 201
    r = register(client, email="A@example.com")
    assert r.status_code == 409 and r.json()["code"] == "email_taken"


def test_login_failures_do_not_reveal_email(client):
    register(client)
    wrong_pw = client.post("/api/auth/login", json={"email": "a@example.com", "password": "nope nope nope"})
    unknown = client.post("/api/auth/login", json={"email": "ghost@example.com", "password": PASSWORD})
    assert wrong_pw.status_code == unknown.status_code == 401
    assert wrong_pw.json() == unknown.json()
    assert wrong_pw.json()["code"] == "invalid_credentials"
    assert wrong_pw.headers["www-authenticate"] == "Bearer"


# --------------------------------------------------------------------------- tokens


def test_refresh_rotation_and_reuse_detection(client):
    _, t1, _ = account(client, "r@example.com")
    r = client.post("/api/auth/refresh", json={"refresh_token": t1["refresh_token"]})
    assert r.status_code == 200
    t2 = r.json()["tokens"]
    assert t2["refresh_token"] != t1["refresh_token"]
    # old access token of the rotated session no longer works
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {t1['access_token']}"}).status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {t2['access_token']}"}).status_code == 200
    # replaying the old refresh token = theft: the whole family is revoked
    reuse = client.post("/api/auth/refresh", json={"refresh_token": t1["refresh_token"]})
    assert reuse.status_code == 401 and reuse.json()["code"] == "refresh_reused"
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {t2['access_token']}"}).status_code == 401
    assert client.post("/api/auth/refresh", json={"refresh_token": t2["refresh_token"]}).status_code == 401


def test_expired_tokens(client, engine):
    _, t, h = account(client, "e@example.com")
    past = datetime.now(timezone.utc) - timedelta(seconds=1)
    with engine.begin() as c:
        c.execute(update(m.AuthSession).values(access_expires_at=past))
    r = client.get("/api/auth/me", headers=h)
    assert r.status_code == 401 and r.json()["code"] == "token_expired"
    ok = client.post("/api/auth/refresh", json={"refresh_token": t["refresh_token"]})
    assert ok.status_code == 200
    with engine.begin() as c:
        c.execute(update(m.AuthSession).values(refresh_expires_at=past))
    r = client.post("/api/auth/refresh", json={"refresh_token": ok.json()["tokens"]["refresh_token"]})
    assert r.status_code == 401 and r.json()["code"] == "token_expired"


@pytest.mark.parametrize("header", ["Bearer nonsense-token-value", "Basic abc", "Bearer", "Token xyz"])
def test_invalid_tokens(client, header):
    r = client.get("/api/auth/me", headers={"Authorization": header})
    assert r.status_code == 401 and r.json()["code"] == "token_invalid"


def test_logout_and_logout_all(client):
    _, t, h = account(client, "l@example.com")
    other = client.post("/api/auth/login", json={"email": "l@example.com", "password": PASSWORD}).json()["tokens"]
    assert client.post("/api/auth/logout", headers=h).status_code == 204
    assert client.get("/api/auth/me", headers=h).status_code == 401
    assert client.post("/api/auth/refresh", json={"refresh_token": t["refresh_token"]}).status_code == 401
    h2 = {"Authorization": f"Bearer {other['access_token']}"}
    assert client.get("/api/auth/me", headers=h2).status_code == 200
    third = client.post("/api/auth/login", json={"email": "l@example.com", "password": PASSWORD}).json()["tokens"]
    assert client.post("/api/auth/logout-all", headers=h2).status_code == 204
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {third['access_token']}"}).status_code == 401
    assert client.post("/api/auth/logout").status_code == 401


def test_patch_me(client):
    _, _, h = account(client, "p@example.com")
    r = client.patch("/api/auth/me", headers=h, json={"display_name": "Erasyl", "timezone": "Europe/Berlin"})
    assert r.status_code == 200 and (r.json()["display_name"], r.json()["timezone"]) == ("Erasyl", "Europe/Berlin")
    assert client.patch("/api/auth/me", headers=h, json={"timezone": "Nowhere/City"}).status_code == 422


# --------------------------------------------------------------------------- ownership isolation


def _private_routes():
    """Every documented endpoint with {user_id} (OpenAPI lists all mounted routes)."""
    for path, ops in app.openapi()["paths"].items():
        if "{user_id}" in path:
            for method in ops:
                yield method.upper(), path


def _fill(path, uid):
    return re.sub(r"\{(\w+)\}", lambda mt: str(uid) if mt.group(1) == "user_id" else "1", path)


def test_every_private_route_is_protected(client):
    a_id, _, a_h = account(client, "owner@example.com")
    _, _, b_h = account(client, "intruder@example.com")
    setup_study_data(client, a_id, a_h)
    routes = list(_private_routes())
    assert len(routes) >= 29
    for method, path in routes:
        url = _fill(path, a_id)
        anon = client.request(method, url, json={})
        assert anon.status_code == 401 and anon.json()["code"] == "auth_required", (method, url, anon.text)
        foreign = client.request(method, url, json={}, headers=b_h)
        assert foreign.status_code == 404 and foreign.json()["code"] == "not_found", (method, url, foreign.text)


def test_owner_full_access_and_nested_resource_isolation(client):
    a_id, _, a_h = account(client, "a1@example.com")
    b_id, _, b_h = account(client, "b1@example.com")
    a = setup_study_data(client, a_id, a_h)
    b = setup_study_data(client, b_id, b_h)
    assert client.get(f"/api/users/{a_id}/twin", headers=a_h).status_code == 200
    assert client.get(f"/api/users/{a_id}/plans/{a['plan']}", headers=a_h).status_code == 200
    # A uses own user_id but B's nested ids
    assert client.get(f"/api/users/{a_id}/plans/{b['plan']}", headers=a_h).status_code == 404
    assert client.patch(f"/api/users/{a_id}/tasks/{b['task']}", headers=a_h, json={"status": "done"}).status_code == 404
    assert client.get(f"/api/users/{a_id}/comparisons/{b['comparison']}", headers=a_h).status_code == 404
    assert client.post(f"/api/users/{a_id}/decisions", headers=a_h, json={"scenario_id": b["scenario"]}).status_code == 404
    assert client.put(f"/api/users/{a_id}/goals/{b['goal']}/current", headers=a_h, json={"value": 1200}).status_code == 404
    # B's data unchanged
    tasks = client.get(f"/api/users/{b_id}/plans/{b['plan']}", headers=b_h).json()["tasks"]
    assert all(t["status"] == "pending" for t in tasks)


def test_account_cannot_access_legacy_users(client):
    legacy = client.post("/api/users", json={"name": "Anon"}).json()["id"]
    assert client.get(f"/api/users/{legacy}/twin").status_code == 200  # development: legacy flow still works
    _, _, h = account(client, "c@example.com")
    assert client.get(f"/api/users/{legacy}/twin", headers=h).status_code == 404


# --------------------------------------------------------------------------- production mode & demo


def test_production_blocks_legacy_users(client, monkeypatch):
    legacy = client.post("/api/users", json={"name": "Anon"}).json()["id"]
    monkeypatch.setenv("MIRROR_ENV", "production")
    r = client.get(f"/api/users/{legacy}/twin")
    assert r.status_code == 401 and r.json()["code"] == "auth_required"
    r = client.post("/api/users", json={"name": "Anon2"})
    assert r.status_code == 403 and r.json()["code"] == "legacy_users_disabled"
    # registered accounts keep working
    uid, _, h = account(client, "prod@example.com")
    assert client.get(f"/api/users/{uid}/twin", headers=h).status_code == 200


def test_demo_users_are_separate_and_public(client, monkeypatch, engine):
    seed = client.post("/api/demo/seed").json()
    monkeypatch.setenv("MIRROR_ENV", "production")
    monkeypatch.setenv("MIRROR_DEMO_ENABLED", "1")  # demo is off by default in production
    assert client.get(f"/api/users/{seed['user_id']}/twin").status_code == 200
    with engine.connect() as c:
        assert c.execute(select(func.count()).select_from(m.Credential)).scalar() == 0  # demo can't log in
    monkeypatch.setenv("MIRROR_DEMO_ENABLED", "0")
    assert client.post("/api/demo/seed").status_code == 404
    assert client.post("/api/demo/run-all").status_code == 404
    assert client.get(f"/api/users/{seed['user_id']}/twin").status_code == 404  # demo users go with it


def test_production_refuses_disabled_auth():
    with pytest.raises(RuntimeError):
        Settings(env="production", auth_required_flag="0", database_url="sqlite://").validate()
    Settings(env="production", auth_required_flag=None, database_url="sqlite://").validate()


def test_public_endpoints_need_no_token(client):
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/recovery/demo").status_code == 200
    r = client.post("/api/recovery/preview", json={"category": "sat", "subject": "Math", "original_weekly_minutes": 60,
                                                  "new_weekly_minutes": 60, "available_today_minutes": 10})
    assert r.status_code == 200


# --------------------------------------------------------------------------- rate limits


def test_login_rate_limit(client):
    register(client)
    codes = [client.post("/api/auth/login", json={"email": "a@example.com", "password": "wrong password!"}).status_code
             for _ in range(11)]
    assert codes[:10] == [401] * 10 and codes[10] == 429
    r = client.post("/api/auth/login", json={"email": "a@example.com", "password": PASSWORD})
    assert r.status_code == 429 and r.json()["code"] == "rate_limited" and int(r.headers["retry-after"]) > 0


def test_register_rate_limit(client):
    codes = [register(client, email=f"u{i}@example.com").status_code for i in range(6)]
    assert codes == [201] * 5 + [429]


def test_rate_limiter_window():
    from app.services.auth import RateLimited, RateLimiter

    now = [0.0]
    rl = RateLimiter(clock=lambda: now[0])
    for _ in range(3):
        rl.hit("k", 3, 60)
    with pytest.raises(RateLimited) as exc:
        rl.hit("k", 3, 60)
    assert exc.value.retry_after == 61
    now[0] = 61.0
    rl.hit("k", 3, 60)  # window slid


# --------------------------------------------------------------------------- account deletion


def _rows_for(engine, user_id):
    with engine.connect() as c:
        counts = {}
        for t in Base.metadata.sorted_tables:
            if "user_id" in t.c:
                counts[t.name] = c.execute(select(func.count()).select_from(t).where(t.c.user_id == user_id)).scalar()
        counts["users"] = c.execute(select(func.count()).select_from(m.User).where(m.User.id == user_id)).scalar()
        counts["plan_tasks"] = c.execute(select(func.count()).select_from(m.PlanTask).join(m.Plan)
                                         .where(m.Plan.user_id == user_id)).scalar()
        counts["goals_children"] = c.execute(select(func.count()).select_from(m.FutureTarget).join(m.Goal)
                                             .where(m.Goal.user_id == user_id)).scalar()
    return counts


def test_delete_account_removes_everything_and_only_that(client, engine):
    a_id, _, a_h = account(client, "del@example.com")
    b_id, _, b_h = account(client, "keep@example.com")
    a = setup_study_data(client, a_id, a_h)
    setup_study_data(client, b_id, b_h)
    client.patch(f"/api/users/{a_id}/tasks/{a['task']}", headers=a_h, json={"status": "done"})
    client.post(f"/api/users/{a_id}/plans/{a['plan']}/reality-check", headers=a_h, json={"feedback": "ok"})
    before_b = _rows_for(engine, b_id)
    assert sum(_rows_for(engine, a_id).values()) > 10

    r = client.request("DELETE", "/api/auth/me", headers=a_h, json={"password": "wrong password"})
    assert r.status_code == 403 and r.json()["code"] == "password_mismatch"
    assert client.request("DELETE", "/api/auth/me", headers=a_h, json={"password": PASSWORD}).status_code == 204

    assert all(v == 0 for v in _rows_for(engine, a_id).values()), _rows_for(engine, a_id)
    assert _rows_for(engine, b_id) == before_b
    assert client.get("/api/auth/me", headers=a_h).status_code == 401
    assert client.post("/api/auth/login", json={"email": "del@example.com", "password": PASSWORD}).status_code == 401
    assert register(client, email="del@example.com").status_code == 201  # email is free again
