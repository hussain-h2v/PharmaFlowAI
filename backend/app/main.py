import json
import logging
import time
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError

from .config import settings
from .db import pool, system_tx
from .errors import AppError
from .jsonutil import ok
from .routers import account, agents, orders, records
from .services.masters import explain

log = logging.getLogger("pharmaflow.api")


@asynccontextmanager
async def lifespan(_: FastAPI):
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    settings()
    yield
    pool().close()
    pool.cache_clear()


app = FastAPI(title="PharmaFlow API", version="0.1.0", lifespan=lifespan)
for module in (account, orders, records):
    app.include_router(module.router, prefix="/api")
app.include_router(agents.router)


def _error(status: int, code: str, message: str, details: dict | None = None):
    return ok({"error": {"code": code, "message": message, "details": details or {}}}, status)


@app.middleware("http")
async def trace(request: Request, call_next):
    try:
        request.state.request_id = UUID(request.headers.get("x-request-id", ""))
    except ValueError:
        request.state.request_id = uuid4()
    started = time.monotonic()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = str(request.state.request_id)
        return response
    finally:
        # Path only: query strings, bodies and headers can hold business data or secrets.
        log.info(json.dumps({"request_id": str(request.state.request_id), "method": request.method,
                             "path": request.url.path, "status": status, "ms": round((time.monotonic() - started) * 1000)}))


@app.exception_handler(AppError)
async def app_error(_: Request, exc: AppError):
    return _error(exc.status, exc.code, exc.message, exc.details)


@app.exception_handler(RequestValidationError)
async def invalid(_: Request, exc: RequestValidationError):
    problems = [{"field": ".".join(str(p) for p in e["loc"][1:]), "reason": explain(e)} for e in exc.errors()]
    first = problems[0]
    return _error(422, "invalid_request", f"{first['field'] or 'Request'}: {first['reason']}", {"problems": problems})


@app.exception_handler(psycopg.errors.CheckViolation)
async def check_violation(_: Request, exc: psycopg.errors.CheckViolation):
    if exc.diag.constraint_name == "batch_no_oversell":
        return _error(409, "not_enough_stock", "That would take the batch below what is on hand or already reserved.")
    return _error(422, "invalid_value", "A value is outside the allowed range.")


@app.exception_handler(psycopg.errors.DataError)
async def bad_data(_: Request, exc: psycopg.errors.DataError):
    return _error(422, "invalid_value", "A value could not be stored.")


@app.exception_handler(psycopg.errors.UniqueViolation)
async def duplicate(_: Request, exc: psycopg.errors.UniqueViolation):
    return _error(409, "duplicate", "Someone just saved the same record. Reload and check.")


@app.exception_handler(Exception)
async def unexpected(request: Request, exc: Exception):
    log.exception("unhandled request_id=%s", getattr(request.state, "request_id", ""))
    return _error(500, "internal", "Something went wrong and nothing was saved. Try again.")


@app.get("/healthz")
def health():
    with system_tx() as conn:
        conn.execute("SELECT 1")
    return ok({"ok": True})
