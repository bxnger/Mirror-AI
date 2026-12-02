class LoopError(Exception):
    """A Decision-to-Outcome loop step was called out of order or with invalid data.

    Rendered as {"detail": message, "stage": stage, "code": code}; `code` is a stable machine-readable id.
    """

    def __init__(self, message: str, stage: str | None = None, status_code: int = 409, code: str | None = None,
                 headers: dict[str, str] | None = None):
        super().__init__(message)
        self.message = message
        self.stage = stage
        self.status_code = status_code
        self.code = code
        self.headers = headers


class AuthError(LoopError):
    """Authentication / authorization failure (401, 403, 404 for foreign resources, 429)."""

    def __init__(self, message: str, code: str, status_code: int = 401, headers: dict[str, str] | None = None):
        if status_code == 401:
            headers = {"WWW-Authenticate": "Bearer", **(headers or {})}
        super().__init__(message, stage="auth", status_code=status_code, code=code, headers=headers)
