import threading
import time
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error
from fastapi import Depends, Request

from .config import settings
from .context import Actor
from .db import one, system_tx, tenant_tx
from .errors import AppError
from .permissions import PERMISSIONS

COOKIE = "pharmaflow_session"
_hasher = PasswordHasher()
_DUMMY_HASH = _hasher.hash("no such user")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def _verify(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except Argon2Error:
        return False


class LoginLimiter:
    """Ten failed sign-ins per account per 15 minutes. Per process: use Redis once the API scales out."""

    LIMIT, WINDOW = 10, 900

    def __init__(self):
        self._failures: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, account: str) -> None:
        with self._lock:
            failures = self._failures.get(account)
            while failures and failures[0] < time.monotonic() - self.WINDOW:
                failures.popleft()
            if failures and len(failures) >= self.LIMIT:
                raise AppError(429, "too_many_attempts", "Too many failed sign-ins. Try again in 15 minutes.")

    def failed(self, account: str) -> None:
        with self._lock:
            if len(self._failures) > 10_000:
                self._failures.clear()
            self._failures[account].append(time.monotonic())


limiter = LoginLimiter()


def login(workspace: str, email: str, password: str) -> str:
    workspace, email = workspace.strip().lower(), email.strip().lower()
    account = f"{workspace}/{email}"
    limiter.check(account)
    with system_tx() as conn:
        found = one(conn, "SELECT tenant_id FROM tenant_directory WHERE slug=%s", (workspace,))
    user = None
    if found:
        with tenant_tx(found["tenant_id"]) as conn:
            user = one(conn, "SELECT id, tenant_id, password_hash, active FROM app_user WHERE email=%s", (email,))
    # Verify something either way, so timing does not reveal which accounts exist.
    valid = _verify(user["password_hash"] if user else _DUMMY_HASH, password)
    if not (user and valid and user["active"]):
        limiter.failed(account)
        raise AppError(401, "bad_credentials", "Workspace, email or password is wrong.")
    return jwt.encode({"typ": "session", "sub": str(user["id"]), "tid": str(user["tenant_id"]),
                       "exp": datetime.now(UTC) + timedelta(hours=settings().session_hours)},
                      settings().session_secret, "HS256")


def _decode(token: str, secret: str, typ: str) -> dict:
    try:
        claims = jwt.decode(token, secret, algorithms=["HS256"], options={"require": ["exp", "tid"]})
    except jwt.PyJWTError:
        claims = {}
    if claims.get("typ") != typ:
        raise AppError(401, "not_signed_in", "Sign in to continue.")
    return claims


def request_id(request: Request) -> UUID:
    return request.state.request_id


def current_user(request: Request) -> Actor:
    if request.method not in ("GET", "HEAD") and request.headers.get("x-requested-with") != "pharmaflow":
        # A cross-site form cannot set this header, which closes CSRF alongside SameSite.
        raise AppError(403, "csrf", "Missing X-Requested-With header.")
    claims = _decode(request.cookies.get(COOKIE, ""), settings().session_secret, "session")
    tenant_id = UUID(claims["tid"])
    # Role and status come from the database each time, so a change applies at once.
    with tenant_tx(tenant_id) as conn:
        user = one(conn, "SELECT id, name, role, active FROM app_user WHERE id=%s", (claims["sub"],))
    if not user or not user["active"]:
        raise AppError(401, "not_signed_in", "Sign in to continue.")
    return Actor(tenant_id=tenant_id, type="user", id=user["id"], label=user["name"], role=user["role"],
                 permissions=frozenset(PERMISSIONS[user["role"]]), request_id=request_id(request))


def allow(*permissions: str):
    """Dependency: the signed-in user, if they hold any of `permissions`."""

    def check(user: Actor = Depends(current_user)) -> Actor:
        if not any(user.can(p) for p in permissions):
            raise AppError(403, "forbidden", "Your role does not allow this.")
        return user

    return check


# Agent tokens: one per agent per run, each good for that agent's tools on one order.
def issue_agent_token(tenant_id: UUID, run_id: UUID, order_id: UUID, agent: str) -> str:
    return jwt.encode({"typ": "agent", "tid": str(tenant_id), "run": str(run_id), "order": str(order_id),
                       "agent": agent, "jti": str(uuid4()),
                       "exp": datetime.now(UTC) + timedelta(seconds=settings().agent_lease_seconds)},
                      settings().agent_token_secret, "HS256")


def agent_claims(request: Request) -> dict:
    header = request.headers.get("authorization", "")
    return _decode(header.removeprefix("Bearer "), settings().agent_token_secret, "agent")
