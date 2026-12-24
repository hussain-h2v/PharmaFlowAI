class AppError(Exception):
    """A refusal the caller can act on. `code` is stable; `message` is for people."""

    def __init__(self, status: int, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details or {}


def not_found(what: str) -> AppError:
    # The same answer for "does not exist" and "belongs to another tenant".
    return AppError(404, "not_found", f"{what} not found.")
