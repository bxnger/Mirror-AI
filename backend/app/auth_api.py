"""/api/auth endpoints and the dependencies that protect every private /api/users/{user_id}/… route."""
from __future__ import annotations

from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import models as m
from .config import get_settings
from .db import get_db
from .services import auth
from .services.errors import AuthError


# --------------------------------------------------------------------------- schemas


def _check_timezone(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("unknown IANA timezone") from exc
    return value


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RegisterIn(_In):
    email: EmailStr = Field(max_length=254)
    password: str = Field(min_length=10, max_length=128)
    display_name: str | None = Field(default=None, min_length=1, max_length=80)
    timezone: str | None = Field(default=None, max_length=64)

    _tz = field_validator("timezone")(_check_timezone)

    @model_validator(mode="after")
    def _password_quality(self) -> "RegisterIn":
        if len(set(self.password)) < 3:
            raise ValueError("password is too simple")
        if self.password.strip().lower() == str(self.email).lower():
            raise ValueError("password must differ from the email")
        return self


class LoginIn(_In):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class RefreshIn(_In):
    refresh_token: str = Field(min_length=10, max_length=200)


class AccountPatchIn(_In):
    display_name: str | None = Field(default=None, min_length=1, max_length=80)
    timezone: str | None = Field(default=None, max_length=64)

    _tz = field_validator("timezone")(_check_timezone)


class DeleteAccountIn(_In):
    password: str = Field(min_length=1, max_length=128)


# --------------------------------------------------------------------------- dependencies


def client_ip(request: Request) -> str:
    if get_settings().trust_proxy:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def optional_principal(request: Request, db: Session = Depends(get_db)) -> m.AuthSession | None:
    token = auth.bearer_token(request.headers.get("authorization"))
    if token is None:
        return None
    sess = auth.session_for_access(db, token)
    request.state.principal = sess
    return sess


def require_principal(principal: m.AuthSession | None = Depends(optional_principal)) -> m.AuthSession:
    if principal is None:
        raise AuthError("Authentication required.", "auth_required")
    return principal


def enforce_user_access(user_id: int, db: Session = Depends(get_db),
                        principal: m.AuthSession | None = Depends(optional_principal)) -> None:
    """Router-level guard for every route with a {user_id} path parameter."""
    auth.authorize_user(db, user_id, principal)


Principal = Annotated[m.AuthSession, Depends(require_principal)]


def limit_by_ip(kind: str):
    """Route dependency: rate limit `kind` (services.auth.LIMITS) per client IP."""
    def dependency(request: Request) -> None:
        auth.check_rate(kind, client_ip(request))
    return Depends(dependency)


def limit_by_user(kind: str):
    """Route dependency for {user_id} routes. Runs after the router's ownership check, so a stranger's
    requests are refused (401/404) before they can use up the owner's quota."""
    def dependency(user_id: int) -> None:
        auth.check_rate(kind, str(user_id))
    return Depends(dependency)


def account_out(user: m.User) -> dict:
    return {
        "user_id": user.id,
        "email": user.credential.email if user.credential else None,
        "display_name": user.name,
        "timezone": user.timezone or "UTC",
        "created_at": user.created_at.isoformat() if user.created_at else None,
    }


# --------------------------------------------------------------------------- routes

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/register", status_code=201)
def register(body: RegisterIn, request: Request, db: Session = Depends(get_db)):
    auth.check_rate("register_ip", client_ip(request))
    email = str(body.email).strip().lower()
    if db.scalar(select(m.Credential.id).where(m.Credential.email == email)) is not None:
        raise AuthError("This email is already registered.", "email_taken", status_code=409)
    user = m.User(name=body.display_name or "Student", is_demo=False, timezone=body.timezone or "UTC")
    db.add(user)
    db.flush()
    db.add(m.Credential(user_id=user.id, email=email, password_hash=auth.hash_password(body.password)))
    try:
        db.flush()
    except IntegrityError:  # concurrent registration with the same email
        db.rollback()
        raise AuthError("This email is already registered.", "email_taken", status_code=409) from None
    _, access, refresh = auth.issue_session(db, user)
    db.commit()
    db.refresh(user)
    return {"account": account_out(user), "tokens": auth.tokens_out(access, refresh)}


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    ip = client_ip(request)
    email = body.email.strip().lower()
    auth.check_rate("login_ip", ip)
    auth.check_rate("login_ip_email", f"{ip}|{email}")
    cred = db.scalar(select(m.Credential).where(m.Credential.email == email))
    if not auth.verify_password(cred.password_hash if cred else None, body.password):
        raise AuthError("Invalid email or password.", "invalid_credentials")
    user = db.get(m.User, cred.user_id)
    _, access, refresh = auth.issue_session(db, user)
    db.commit()
    return {"account": account_out(user), "tokens": auth.tokens_out(access, refresh)}


@router.post("/refresh")
def refresh_tokens(body: RefreshIn, request: Request, db: Session = Depends(get_db)):
    auth.check_rate("refresh_ip", client_ip(request))
    user, access, refresh = auth.rotate_refresh(db, body.refresh_token)
    db.commit()
    return {"account": account_out(user), "tokens": auth.tokens_out(access, refresh)}


@router.post("/logout", status_code=204)
def logout(principal: Principal, db: Session = Depends(get_db)):
    auth.logout(db, principal)
    db.commit()
    return Response(status_code=204)


@router.post("/logout-all", status_code=204)
def logout_all(principal: Principal, db: Session = Depends(get_db)):
    auth.logout_all(db, principal.user_id)
    db.commit()
    return Response(status_code=204)


@router.get("/me")
def me(principal: Principal, db: Session = Depends(get_db)):
    return account_out(db.get(m.User, principal.user_id))


@router.patch("/me")
def patch_me(body: AccountPatchIn, principal: Principal, db: Session = Depends(get_db)):
    user = db.get(m.User, principal.user_id)
    if body.display_name is not None:
        user.name = body.display_name
    if body.timezone is not None:
        user.timezone = body.timezone
    db.commit()
    return account_out(user)


@router.delete("/me", status_code=204)
def delete_me(body: DeleteAccountIn, principal: Principal, db: Session = Depends(get_db)):
    user = db.get(m.User, principal.user_id)
    if not auth.verify_password(user.credential.password_hash if user.credential else None, body.password):
        raise AuthError("Password does not match.", "password_mismatch", status_code=403)
    auth.delete_user_data(db, user.id)
    db.commit()
    return Response(status_code=204)
