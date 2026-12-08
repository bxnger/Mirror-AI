"""Runtime configuration, read from environment variables (see .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _load_dotenv() -> None:
    """Minimal .env support (repo root or backend/), without overriding real env variables."""
    here = Path(__file__).resolve()
    for path in (here.parents[2] / ".env", here.parents[1] / ".env"):
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            value = value.strip().strip('"').strip("'")
            if value:
                os.environ.setdefault(key.strip(), value)


_load_dotenv()


def _normalize_db_url(url: str) -> str:
    # Heroku/Render style URLs -> SQLAlchemy psycopg3 driver.
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


DEV_DB_PASSWORDS = frozenset({"mirror", "postgres", "password"})  # docker-compose / common defaults


def _db_password(url: str) -> str | None:
    from sqlalchemy.engine import make_url

    try:
        return make_url(url).password
    except Exception:  # noqa: BLE001 - an unparsable URL fails later with a clear driver error
        return None


def _llm_mode() -> str:
    """'on' | 'off' | 'auto' (auto = enabled when an Anthropic credential is present)."""
    raw = os.getenv("MIRROR_LLM", "auto").strip().lower()
    return raw if raw in {"on", "off", "auto"} else "auto"


@dataclass(frozen=True)
class Settings:
    database_url: str = field(
        default_factory=lambda: _normalize_db_url(os.getenv("DATABASE_URL", "sqlite:///./mirror_ai.db"))
    )
    llm_mode: str = field(default_factory=_llm_mode)
    llm_model: str = field(default_factory=lambda: os.getenv("MIRROR_LLM_MODEL", "claude-opus-5-5"))
    llm_effort: str = field(default_factory=lambda: os.getenv("MIRROR_LLM_EFFORT", "medium"))
    llm_timeout_seconds: float = field(default_factory=lambda: float(os.getenv("MIRROR_LLM_TIMEOUT", "90")))
    # accounts / security
    env: str = field(default_factory=lambda: os.getenv("MIRROR_ENV", "development").strip().lower())
    auth_required_flag: str | None = field(default_factory=lambda: os.getenv("MIRROR_AUTH_REQUIRED"))
    demo_enabled_flag: str | None = field(default_factory=lambda: os.getenv("MIRROR_DEMO_ENABLED"))
    docs_enabled_flag: str | None = field(default_factory=lambda: os.getenv("MIRROR_DOCS_ENABLED"))
    max_body_bytes: int = field(default_factory=lambda: int(os.getenv("MIRROR_MAX_BODY_BYTES", str(64 * 1024))))
    trust_proxy: bool = field(default_factory=lambda: os.getenv("MIRROR_TRUST_PROXY", "0") == "1")
    access_ttl_seconds: int = field(default_factory=lambda: int(os.getenv("MIRROR_ACCESS_TTL", "900")))
    refresh_ttl_seconds: int = field(default_factory=lambda: int(os.getenv("MIRROR_REFRESH_TTL", str(30 * 86400))))

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def auth_required(self) -> bool:
        """Legacy anonymous users are refused. Always on in production."""
        return self.is_production or self.auth_required_flag == "1"

    @property
    def demo_enabled(self) -> bool:
        """Fictional demo data. Off by default in production; MIRROR_DEMO_ENABLED=1 turns it on explicitly."""
        if self.demo_enabled_flag in {"0", "1"}:
            return self.demo_enabled_flag == "1"
        return not self.is_production

    @property
    def docs_enabled(self) -> bool:
        """Swagger UI, ReDoc and /openapi.json. Off by default in production; MIRROR_DOCS_ENABLED=1 turns them on."""
        if self.docs_enabled_flag in {"0", "1"}:
            return self.docs_enabled_flag == "1"
        return not self.is_production

    def validate(self) -> None:
        if self.is_production and self.auth_required_flag == "0":
            raise RuntimeError("MIRROR_AUTH_REQUIRED=0 is not allowed with MIRROR_ENV=production")
        if self.access_ttl_seconds <= 0 or self.refresh_ttl_seconds <= self.access_ttl_seconds:
            raise RuntimeError("token TTLs must satisfy 0 < access < refresh")
        if not 1024 <= self.max_body_bytes <= 10 * 1024 * 1024:
            raise RuntimeError("MIRROR_MAX_BODY_BYTES must be between 1 KiB and 10 MiB")
        if self.is_production and _db_password(self.database_url) in DEV_DB_PASSWORDS:
            raise RuntimeError("the development database password is not allowed with MIRROR_ENV=production; "
                               "set POSTGRES_PASSWORD / DATABASE_URL")

    @property
    def llm_enabled(self) -> bool:
        if self.llm_mode == "off":
            return False
        if self.llm_mode == "on":
            return True
        return bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"))


def get_settings() -> Settings:
    return Settings()
