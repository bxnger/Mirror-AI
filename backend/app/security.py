"""HTTP-level protection that applies to every request: body size limit, security headers, docs gate.

Pure ASGI middleware (no BaseHTTPMiddleware), so a large body is refused before FastAPI parses it,
including chunked uploads that send no Content-Length.
"""
from __future__ import annotations

import json

from .config import get_settings

RECOVERY_PREFIX = "/api/recovery/"
RECOVERY_MAX_BODY_BYTES = 32 * 1024  # public, user-less preview: tighter than the global limit
DOCS_PATHS = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"})

# A JSON API response is never rendered as a page, so it may load nothing and be framed nowhere.
API_CSP = "default-src 'none'; frame-ancestors 'none'"
HSTS = "max-age=31536000; includeSubDomains"


def body_limit_for(path: str) -> int:
    if path.startswith(RECOVERY_PREFIX):
        return RECOVERY_MAX_BODY_BYTES
    return get_settings().max_body_bytes


async def _send_json(send, status: int, payload: dict, headers: list[tuple[bytes, bytes]] | None = None) -> None:
    body = json.dumps(payload).encode("utf-8")
    await send({
        "type": "http.response.start",
        "status": status,
        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
        + (headers or []),
    })
    await send({"type": "http.response.body", "body": body})


def _too_large(limit: int) -> dict:
    return {"detail": f"Request body too large (max {limit} bytes).", "stage": None, "code": "body_too_large"}


class BodySizeLimitMiddleware:
    """413 for any request body over the limit, whether announced by Content-Length or streamed."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = body_limit_for(scope["path"])
        length = dict(scope["headers"]).get(b"content-length")
        if length is not None:
            if not length.isdigit() or int(length) > limit:
                await _send_json(send, 413, _too_large(limit))
                return
            # The server (uvicorn/h11) guarantees the body matches a valid Content-Length.
            await self.app(scope, receive, send)
            return

        # No Content-Length (chunked): read up to the limit first, then replay what was read.
        messages, size = [], 0
        while True:
            message = await receive()
            if message["type"] != "http.request":  # client disconnected
                messages.append(message)
                break
            size += len(message.get("body", b""))
            if size > limit:
                await _send_json(send, 413, _too_large(limit))
                return
            messages.append(message)
            if not message.get("more_body", False):
                break

        async def replay():
            if messages:
                return messages.pop(0)
            return await receive()

        await self.app(scope, replay, send)


class SecurityHeadersMiddleware:
    """Hardening headers on every response; Swagger/ReDoc/OpenAPI hidden unless enabled."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        settings = get_settings()
        path = scope["path"]
        is_api = path.startswith("/api/")

        extra = [
            (b"x-content-type-options", b"nosniff"),
            (b"x-frame-options", b"DENY"),
            (b"referrer-policy", b"no-referrer"),
        ]
        if is_api:
            extra.append((b"content-security-policy", API_CSP.encode()))
        if settings.is_production:
            extra.append((b"strict-transport-security", HSTS.encode()))

        if path in DOCS_PATHS and not settings.docs_enabled:
            await _send_json(send, 404, {"detail": "Not Found"}, extra)
            return

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                headers += [(k, v) for k, v in extra if k not in present]
                # API responses carry private data and tokens: never store them in any cache.
                if is_api and b"cache-control" not in present:
                    headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)
