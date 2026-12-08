"""Security hardening: body size limit, input bounds, rate limits, headers, production defaults."""
import asyncio
import json

import pytest

from app.config import Settings
from app.security import BodySizeLimitMiddleware
from app.services import auth as auth_service

PASSWORD = "correct horse 42"
PREVIEW = {"category": "ent", "subject": "Math", "original_weekly_minutes": 360,
           "new_weekly_minutes": 180, "available_today_minutes": 30, "tasks": []}


def account(client, email):
    r = client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
    assert r.status_code == 201, r.text
    data = r.json()
    return data["account"]["user_id"], {"Authorization": f"Bearer {data['tokens']['access_token']}"}


# --------------------------------------------------------------------------- request body size


def test_body_over_global_limit_is_refused_before_parsing(client):
    big = json.dumps({"email": "x@example.com", "password": "p" * (70 * 1024)})
    r = client.post("/api/auth/register", content=big, headers={"content-type": "application/json"})
    assert r.status_code == 413
    assert r.json()["code"] == "body_too_large"


def test_body_limit_is_configurable(client, monkeypatch):
    monkeypatch.setenv("MIRROR_MAX_BODY_BYTES", "2048")
    r = client.post("/api/users", content=json.dumps({"name": "x" * 3000}),
                    headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_recovery_keeps_its_tighter_limit(client):
    r = client.post("/api/recovery/preview", content=b"{" + b" " * (40 * 1024) + b"}",
                    headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_chunked_body_without_content_length_is_limited(client):
    def chunks():
        for _ in range(80):
            yield b" " * 1024

    r = client.post("/api/users", content=chunks(), headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_small_chunked_body_still_reaches_the_app(client):
    def chunks():
        yield b'{"name": '
        yield b'"Chunked"}'

    r = client.post("/api/users", content=chunks(), headers={"content-type": "application/json"})
    assert r.status_code == 201 and r.json()["name"] == "Chunked"


def _run_middleware(headers, messages):
    """Drives BodySizeLimitMiddleware directly; returns (status sent, body the app saw or None)."""
    seen = {}

    async def app(scope, receive, send):
        body = b""
        while True:
            msg = await receive()
            body += msg.get("body", b"")
            if not msg.get("more_body"):
                break
        seen["body"] = body
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    queue = list(messages)
    sent = []

    async def receive():
        return queue.pop(0)

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "path": "/api/users", "headers": headers}
    asyncio.run(BodySizeLimitMiddleware(app)(scope, receive, send))
    return sent[0]["status"], seen.get("body")


def test_middleware_rejects_invalid_content_length():
    status, body = _run_middleware([(b"content-length", b"abc")], [])
    assert status == 413 and body is None


def test_middleware_replays_multi_chunk_body_intact():
    parts = [{"type": "http.request", "body": b"ab", "more_body": True},
             {"type": "http.request", "body": b"cd", "more_body": False}]
    status, body = _run_middleware([], parts)
    assert status == 200 and body == b"abcd"


def test_middleware_stops_streamed_body_at_limit():
    parts = [{"type": "http.request", "body": b"x" * 40_000, "more_body": True},
             {"type": "http.request", "body": b"x" * 40_000, "more_body": True}]
    status, body = _run_middleware([], parts)
    assert status == 413 and body is None


def test_max_body_setting_must_be_sane():
    with pytest.raises(RuntimeError):
        Settings(max_body_bytes=10).validate()
    with pytest.raises(RuntimeError):
        Settings(max_body_bytes=50 * 1024 * 1024).validate()
    Settings(max_body_bytes=64 * 1024).validate()


# --------------------------------------------------------------------------- input bounds


@pytest.mark.parametrize("path,payload", [
    ("current-self", {"study_days": [0, 1, 7]}),
    ("current-self", {"study_days": [0, 1, 2, 3, 4, 5, 6, 0]}),
    ("current-self", {"constraints": ["c"] * 21}),
    ("current-self", {"constraints": ["x" * 201]}),
    ("future-self", {"vision": "v" * 2001}),
    ("future-self", {"desired_achievements": ["a"] * 21}),
])
def test_profile_lists_and_text_are_bounded(client, path, payload):
    uid, h = account(client, "bounds@example.com")
    assert client.put(f"/api/users/{uid}/{path}", json=payload, headers=h).status_code == 422


def test_goal_milestones_and_scenario_allocations_are_bounded(client):
    uid, h = account(client, "lists@example.com")
    goal = {"title": "G", "metric_type": "milestones",
            "target": {"milestones": [{"title": f"m{i}"} for i in range(51)]}}
    assert client.post(f"/api/users/{uid}/goals", json=goal, headers=h).status_code == 422
    scenario = {"name": "S", "allocations": [{"goal_id": 1, "hours_per_week": 1}] * 21}
    assert client.post(f"/api/users/{uid}/scenarios", json=scenario, headers=h).status_code == 422


def test_nan_and_infinity_are_refused(client):
    uid, h = account(client, "nan@example.com")
    for raw in ('{"weekly_hours_available": NaN}', '{"weekly_hours_available": Infinity}'):
        r = client.put(f"/api/users/{uid}/current-self", content=raw,
                       headers={**h, "content-type": "application/json"})
        assert r.status_code == 422


def test_validation_errors_do_not_echo_submitted_values(client):
    secret = "Sup3r-secret-but-short"
    r = client.post("/api/auth/register", json={"email": "not-an-email", "password": secret})
    assert r.status_code == 422
    assert secret not in r.text
    first = r.json()["detail"][0]
    assert set(first) == {"type", "loc", "msg"} and first["loc"][0] == "body"


def test_query_parameters_are_bounded(client):
    uid, h = account(client, "query@example.com")
    assert client.get(f"/api/users/{uid}/memory?limit=100000", headers=h).status_code == 422
    assert client.get(f"/api/users/{uid}/memory?limit=0", headers=h).status_code == 422
    assert client.get(f"/api/users/{uid}/memory?limit=50", headers=h).status_code == 200
    assert client.get(f"/api/users/{uid}/proposals?status=bogus", headers=h).status_code == 422
    assert client.get(f"/api/users/{uid}/proposals?status=superseded", headers=h).status_code == 200


def test_valid_profile_still_accepted(client):
    uid, h = account(client, "valid@example.com")
    r = client.put(f"/api/users/{uid}/current-self", headers=h,
                   json={"weekly_hours_available": 10, "study_days": [0, 2, 4], "constraints": ["work", "note"]})
    assert r.status_code == 200, r.text


# --------------------------------------------------------------------------- rate limits


def _assert_limited(r):
    assert r.status_code == 429
    body = r.json()
    assert body["code"] == "rate_limited" and body["stage"] is None
    assert int(r.headers["retry-after"]) > 0


def test_recovery_preview_is_rate_limited_per_ip(client, monkeypatch):
    monkeypatch.setitem(auth_service.LIMITS, "preview_ip", (3, 60))
    for _ in range(3):
        assert client.post("/api/recovery/preview", json=PREVIEW).status_code == 200
    _assert_limited(client.post("/api/recovery/preview", json=PREVIEW))


def test_demo_endpoints_share_a_per_ip_limit(client, monkeypatch):
    monkeypatch.setitem(auth_service.LIMITS, "demo_ip", (2, 3600))
    assert client.post("/api/demo/seed").status_code == 201
    assert client.post("/api/demo/run-all").status_code == 201
    _assert_limited(client.post("/api/demo/seed"))


def test_anonymous_user_creation_is_rate_limited(client, monkeypatch):
    monkeypatch.setitem(auth_service.LIMITS, "anon_user_ip", (2, 3600))
    for i in range(2):
        assert client.post("/api/users", json={"name": f"A{i}"}).status_code == 201
    _assert_limited(client.post("/api/users", json={"name": "A3"}))


def test_explain_limit_is_per_user_and_strangers_cannot_drain_it(client, monkeypatch):
    monkeypatch.setitem(auth_service.LIMITS, "explain_user", (2, 3600))
    owner, h_owner = account(client, "owner@example.com")
    _, h_other = account(client, "other@example.com")
    url = f"/api/users/{owner}/whatif/compare"
    for _ in range(5):  # a stranger is refused by the ownership check and uses up nothing
        assert client.post(url, json={"scenario_ids": [1, 2]}, headers=h_other).status_code == 404
    for _ in range(2):
        assert client.post(url, json={"scenario_ids": [1, 2]}, headers=h_owner).status_code != 429
    _assert_limited(client.post(url, json={"scenario_ids": [1, 2]}, headers=h_owner))
    # reality check shares the same per-user quota
    _assert_limited(client.post(f"/api/users/{owner}/plans/1/reality-check", json={}, headers=h_owner))


def test_auth_limits_keep_their_auth_error_shape(client, monkeypatch):
    monkeypatch.setitem(auth_service.LIMITS, "login_ip", (1, 300))
    client.post("/api/auth/login", json={"email": "a@example.com", "password": "x"})
    r = client.post("/api/auth/login", json={"email": "a@example.com", "password": "x"})
    assert r.status_code == 429 and r.json()["stage"] == "auth"


def test_limiter_forgets_idle_keys_when_full():
    now = [0.0]
    rl = auth_service.RateLimiter(clock=lambda: now[0], max_keys=3, max_window_seconds=3600)
    for key in ("a", "b", "c"):
        rl.hit(key, 5, 60)
    assert len(rl) == 3
    now[0] = 4000.0
    rl.hit("d", 5, 60)
    assert len(rl) == 1  # a, b, c were idle longer than the longest window


# --------------------------------------------------------------------------- headers & production defaults


def test_api_responses_carry_security_headers(client):
    r = client.get("/api/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"
    assert r.headers["cache-control"] == "no-store"
    assert "strict-transport-security" not in r.headers  # development is plain HTTP


def test_error_responses_carry_security_headers_too(client):
    r = client.post("/api/auth/register", content=b"x" * (70 * 1024), headers={"content-type": "application/json"})
    assert r.status_code == 413 and r.headers["x-content-type-options"] == "nosniff"


def test_hsts_only_in_production(client, monkeypatch):
    monkeypatch.setenv("MIRROR_ENV", "production")
    assert client.get("/api/health").headers["strict-transport-security"].startswith("max-age=")


def test_api_docs_open_in_development(client):
    assert client.get("/docs").status_code == 200
    assert client.get("/openapi.json").status_code == 200


def test_api_docs_hidden_in_production_unless_enabled(client, monkeypatch):
    monkeypatch.setenv("MIRROR_ENV", "production")
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404
    monkeypatch.setenv("MIRROR_DOCS_ENABLED", "1")
    assert client.get("/openapi.json").status_code == 200


def test_demo_is_off_by_default_in_production(client, monkeypatch):
    monkeypatch.setenv("MIRROR_ENV", "production")
    assert client.post("/api/demo/seed").status_code == 404
    monkeypatch.setenv("MIRROR_DEMO_ENABLED", "1")
    assert client.post("/api/demo/seed").status_code == 201


def test_production_refuses_development_database_password():
    dev = "postgresql+psycopg://mirror:mirror@db:5432/mirror_ai"
    with pytest.raises(RuntimeError, match="database password"):
        Settings(env="production", database_url=dev).validate()
    Settings(env="development", database_url=dev).validate()  # fine locally
    Settings(env="production", database_url="postgresql+psycopg://mirror:Xk3-long-random@db/mirror_ai").validate()


def test_demo_defaults():
    assert Settings(env="development").demo_enabled is True
    assert Settings(env="production").demo_enabled is False
    assert Settings(env="production", demo_enabled_flag="1").demo_enabled is True
    assert Settings(env="development", demo_enabled_flag="0").demo_enabled is False
