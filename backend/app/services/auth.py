"""Accounts: Argon2id passwords, opaque rotating sessions, ownership checks, rate limiting, account deletion."""
from __future__ import annotations

import hashlib
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from .. import models as m
from ..config import Settings, get_settings
from .errors import AuthError, LoopError

_hasher = PasswordHasher()  # Argon2id, library defaults (RFC 9106 / OWASP recommended profile)
# verified on unknown emails so a wrong email and a wrong password take the same time
_DUMMY_HASH = _hasher.hash("timing-equaliser-not-a-password")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    """SQLite returns naive datetimes; they are stored in UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# --------------------------------------------------------------------------- passwords


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(stored_hash or _DUMMY_HASH, password) and stored_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


# --------------------------------------------------------------------------- tokens & sessions


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _new_token() -> str:
    return secrets.token_urlsafe(32)  # 256 bits


def issue_session(db: Session, user: m.User, settings: Settings | None = None,
                  family_id: str | None = None) -> tuple[m.AuthSession, str, str]:
    settings = settings or get_settings()
    access, refresh = _new_token(), _new_token()
    now = utcnow()
    sess = m.AuthSession(
        user_id=user.id,
        family_id=family_id or secrets.token_hex(16),
        access_hash=token_hash(access),
        refresh_hash=token_hash(refresh),
        access_expires_at=now + timedelta(seconds=settings.access_ttl_seconds),
        refresh_expires_at=now + timedelta(seconds=settings.refresh_ttl_seconds),
        created_at=now,
    )
    db.add(sess)
    db.flush()
    return sess, access, refresh


def tokens_out(access: str, refresh: str, settings: Settings | None = None) -> dict:
    settings = settings or get_settings()
    return {
        "access_token": access, "refresh_token": refresh, "token_type": "bearer",
        "access_expires_in": settings.access_ttl_seconds, "refresh_expires_in": settings.refresh_ttl_seconds,
    }


def _revoke(db: Session, where, reason: str) -> None:
    db.execute(update(m.AuthSession).where(where, m.AuthSession.revoked_at.is_(None))
               .values(revoked_at=utcnow(), revoke_reason=reason))


def rotate_refresh(db: Session, refresh_token: str) -> tuple[m.User, str, str]:
    sess = db.scalar(select(m.AuthSession).where(m.AuthSession.refresh_hash == token_hash(refresh_token)))
    if sess is None:
        raise AuthError("Invalid refresh token.", "token_invalid")
    if sess.revoked_at is not None:
        if sess.revoke_reason == "rotated":  # stolen copy of an old token: kill the whole login
            _revoke(db, m.AuthSession.family_id == sess.family_id, "reused")
            db.commit()
            raise AuthError("Refresh token was already used; the session has been revoked.", "refresh_reused")
        raise AuthError("Invalid refresh token.", "token_invalid")
    if _aware(sess.refresh_expires_at) <= utcnow():
        raise AuthError("Refresh token expired.", "token_expired")
    user = db.get(m.User, sess.user_id)
    if user is None:
        raise AuthError("Invalid refresh token.", "token_invalid")
    sess.revoked_at, sess.revoke_reason = utcnow(), "rotated"
    _, access, refresh = issue_session(db, user, family_id=sess.family_id)
    return user, access, refresh


def bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        raise AuthError("Malformed Authorization header.", "token_invalid")
    return value.strip()


def session_for_access(db: Session, access_token: str) -> m.AuthSession:
    sess = db.scalar(select(m.AuthSession).where(m.AuthSession.access_hash == token_hash(access_token)))
    if sess is None or sess.revoked_at is not None:
        raise AuthError("Invalid or revoked access token.", "token_invalid")
    if _aware(sess.access_expires_at) <= utcnow():
        raise AuthError("Access token expired.", "token_expired")
    return sess


def logout(db: Session, sess: m.AuthSession) -> None:
    _revoke(db, m.AuthSession.id == sess.id, "logout")


def logout_all(db: Session, user_id: int) -> None:
    _revoke(db, m.AuthSession.user_id == user_id, "logout_all")


# --------------------------------------------------------------------------- ownership


def has_credential(db: Session, user_id: int) -> bool:
    return db.scalar(select(m.Credential.id).where(m.Credential.user_id == user_id)) is not None


def authorize_user(db: Session, user_id: int, principal: m.AuthSession | None,
                   settings: Settings | None = None) -> m.User:
    """The token, never the URL, proves ownership. Foreign accounts look like missing ones (404)."""
    settings = settings or get_settings()
    user = db.get(m.User, user_id)
    if user is None:
        raise AuthError("Пользователь не найден.", "not_found", status_code=404)
    if principal is not None and principal.user_id == user.id:
        return user
    if has_credential(db, user.id):
        if principal is None:
            raise AuthError("Authentication required.", "auth_required")
        raise AuthError("Пользователь не найден.", "not_found", status_code=404)
    if user.is_demo:
        if not settings.demo_enabled:  # demo switched off: its users disappear with it
            raise AuthError("Пользователь не найден.", "not_found", status_code=404)
        return user  # fictional data, never linked to an account
    if principal is not None:  # a logged-in account may not browse other (legacy) users
        raise AuthError("Пользователь не найден.", "not_found", status_code=404)
    if settings.auth_required:
        raise AuthError("Authentication required.", "auth_required")
    return user  # development only: legacy anonymous user (current frontend flow)


# --------------------------------------------------------------------------- account deletion


def delete_user_data(db: Session, user_id: int) -> None:
    """Deletes every row that belongs to the user, children first (works without DB-level cascades)."""
    plan_ids = select(m.Plan.id).where(m.Plan.user_id == user_id)
    scenario_ids = select(m.Scenario.id).where(m.Scenario.user_id == user_id)
    goal_ids = select(m.Goal.id).where(m.Goal.user_id == user_id)
    target_ids = select(m.FutureTarget.id).where(m.FutureTarget.goal_id.in_(goal_ids))
    statements = [
        delete(m.MemoryEvent).where(m.MemoryEvent.user_id == user_id),
        delete(m.AdaptationProposal).where(m.AdaptationProposal.user_id == user_id),
        delete(m.RealityCheck).where(m.RealityCheck.user_id == user_id),
        delete(m.PlanTask).where(m.PlanTask.plan_id.in_(plan_ids)),
    ]
    if hasattr(m, "PlanRevision"):
        statements.append(delete(m.PlanRevision).where(m.PlanRevision.plan_id.in_(plan_ids)))
    statements += [
        update(m.Plan).where(m.Plan.user_id == user_id).values(previous_plan_id=None),
        delete(m.Plan).where(m.Plan.user_id == user_id),
        delete(m.Decision).where(m.Decision.user_id == user_id),
        delete(m.ScenarioComparison).where(m.ScenarioComparison.user_id == user_id),
        delete(m.ScenarioAllocation).where(m.ScenarioAllocation.scenario_id.in_(scenario_ids)),
        update(m.Scenario).where(m.Scenario.user_id == user_id).values(parent_scenario_id=None),
        delete(m.Scenario).where(m.Scenario.user_id == user_id),
        delete(m.Milestone).where(m.Milestone.future_target_id.in_(target_ids)),
        delete(m.FutureTarget).where(m.FutureTarget.goal_id.in_(goal_ids)),
        delete(m.CurrentState).where(m.CurrentState.goal_id.in_(goal_ids)),
        delete(m.Goal).where(m.Goal.user_id == user_id),
        delete(m.CurrentProfile).where(m.CurrentProfile.user_id == user_id),
        delete(m.FutureProfile).where(m.FutureProfile.user_id == user_id),
        delete(m.AuthSession).where(m.AuthSession.user_id == user_id),
        delete(m.Credential).where(m.Credential.user_id == user_id),
        delete(m.User).where(m.User.id == user_id),
    ]
    for stmt in statements:
        db.execute(stmt)
    db.expunge_all()


# --------------------------------------------------------------------------- rate limiting


class RateLimited(Exception):
    def __init__(self, retry_after: int):
        super().__init__(retry_after)
        self.retry_after = retry_after


class RateLimiter:
    """Sliding-window limiter in process memory (single-instance pilot; use Redis for several workers)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, max_keys: int = 50_000,
                 max_window_seconds: int = 3600):
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        self._max_keys = max_keys
        self._max_window = max_window_seconds

    def hit(self, key: str, limit: int, window_seconds: int) -> None:
        """Count one request; raise RateLimited when `limit` requests already happened in the window."""
        now = self._clock()
        with self._lock:
            if key not in self._hits and len(self._hits) >= self._max_keys:
                self._prune(now)
            q = self._hits.setdefault(key, deque())
            while q and q[0] <= now - window_seconds:
                q.popleft()
            if len(q) >= limit:
                raise RateLimited(max(1, int(q[0] + window_seconds - now) + 1))
            q.append(now)

    def _prune(self, now: float) -> None:
        """Forget keys with no hit inside the longest window, so many distinct IPs cannot grow memory forever."""
        stale = [k for k, q in self._hits.items() if not q or q[-1] <= now - self._max_window]
        for k in stale:
            del self._hits[k]

    def __len__(self) -> int:
        return len(self._hits)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()

LIMITS = {
    # accounts
    "register_ip": (5, 3600),
    "login_ip_email": (10, 300),
    "login_ip": (30, 300),
    "refresh_ip": (60, 300),
    # public or expensive endpoints
    "anon_user_ip": (20, 3600),  # POST /api/users (legacy, development only)
    "demo_ip": (20, 3600),  # demo seed / run-all / simulate-week: each writes a set of rows
    "preview_ip": (60, 60),  # POST /api/recovery/preview: public, CPU only
    "explain_user": (60, 3600),  # compare + reality check: may call the LLM
}
AUTH_KINDS = frozenset({"register_ip", "login_ip_email", "login_ip", "refresh_ip"})


def check_rate(kind: str, key: str) -> None:
    limit, window = LIMITS[kind]
    try:
        limiter.hit(f"{kind}:{key}", limit, window)
    except RateLimited as exc:
        headers = {"Retry-After": str(exc.retry_after)}
        if kind in AUTH_KINDS:
            raise AuthError("Too many attempts. Try again later.", "rate_limited", status_code=429,
                            headers=headers) from None
        raise LoopError("Too many requests. Try again later.", status_code=429, code="rate_limited",
                        headers=headers) from None
