from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field, StringConstraints

from .. import auth
from ..config import settings
from ..context import Actor
from ..db import one, rows, tenant_tx
from ..errors import AppError, not_found
from ..jsonutil import ok
from ..services import audit, policy

router = APIRouter()
Email = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, max_length=200,
                                         pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]
Password = Annotated[str, Field(min_length=12, max_length=200)]
Role = Literal["owner", "operations", "finance", "warehouse", "admin"]


class LoginIn(BaseModel):
    workspace: str = Field(max_length=60)
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


@router.post("/login")
def login(body: LoginIn, response: Response):
    token = auth.login(body.workspace, body.email, body.password)
    response = ok({"ok": True})
    response.set_cookie(auth.COOKIE, token, httponly=True, samesite="lax", secure=settings().cookie_secure,
                        max_age=settings().session_hours * 3600, path="/")
    return response


@router.post("/logout")
def logout():
    response = ok({"ok": True})
    response.delete_cookie(auth.COOKIE, path="/")
    return response


@router.get("/me")
def me(user: Actor = Depends(auth.current_user)):
    with tenant_tx(user.tenant_id) as conn:
        tenant = one(conn, "SELECT name, timezone FROM tenant")
    return ok({"id": user.id, "name": user.label, "role": user.role, "permissions": sorted(user.permissions),
               "tenant": tenant})


class UserIn(BaseModel):
    email: Email
    name: str = Field(min_length=1, max_length=100)
    role: Role
    password: Password


class UserPatch(BaseModel):
    role: Role | None = None
    active: bool | None = None
    password: Password | None = None


@router.get("/users")
def list_users(user: Actor = Depends(auth.allow("users:write"))):
    with tenant_tx(user.tenant_id) as conn:
        return ok(rows(conn, "SELECT id, email, name, role, active FROM app_user ORDER BY name"))


@router.post("/users")
def add_user(body: UserIn, user: Actor = Depends(auth.allow("users:write"))):
    with tenant_tx(user.tenant_id) as conn:
        if one(conn, "SELECT id FROM app_user WHERE email=%s", (body.email,)):
            raise AppError(409, "duplicate_user", "That email already has an account.")
        user_id = uuid4()
        conn.execute("INSERT INTO app_user (id, tenant_id, email, name, role, password_hash) VALUES (%s,%s,%s,%s,%s,%s)",
                     (user_id, user.tenant_id, body.email, body.name, body.role, auth.hash_password(body.password)))
        audit.record(conn, user, "user.created", "user", user_id, after={"email": body.email, "role": body.role})
    return ok({"id": user_id}, 201)


@router.patch("/users/{user_id}")
def change_user(user_id: UUID, body: UserPatch, user: Actor = Depends(auth.allow("users:write"))):
    if user_id == user.id:
        raise AppError(422, "own_account", "Ask another administrator to change your own account.")
    with tenant_tx(user.tenant_id) as conn:
        before = one(conn, "SELECT role, active FROM app_user WHERE id=%s FOR UPDATE", (user_id,))
        if not before:
            raise not_found("User")
        role = body.role or before["role"]
        active = before["active"] if body.active is None else body.active
        conn.execute("UPDATE app_user SET role=%s, active=%s WHERE id=%s", (role, active, user_id))
        if body.password:
            conn.execute("UPDATE app_user SET password_hash=%s WHERE id=%s", (auth.hash_password(body.password), user_id))
        audit.record(conn, user, "user.updated", "user", user_id, before=before,
                     after={"role": role, "active": active, "password_reset": bool(body.password)})
    return ok({"id": user_id})


@router.get("/policy")
def get_policy(user: Actor = Depends(auth.allow("policy:read"))):
    with tenant_tx(user.tenant_id) as conn:
        version, rules = policy.current(conn)
    return ok({"version": version, "rules": rules.model_dump()})


@router.put("/policy")
def put_policy(body: policy.PolicyRules, user: Actor = Depends(auth.allow("policy:write"))):
    with tenant_tx(user.tenant_id) as conn:
        return ok({"version": policy.publish(conn, user, body)})


@router.get("/audit")
def list_audit(before: int | None = None, correlation_id: UUID | None = None,
               user: Actor = Depends(auth.allow("audit:read"))):
    where, params = ["true"], []
    if user.role == "admin":  # configuration events only, never business records
        where.append("entity_type IN ('user','policy','integration')")
    if before:
        where.append("id < %s")
        params.append(before)
    if correlation_id:
        where.append("correlation_id = %s")
        params.append(correlation_id)
    with tenant_tx(user.tenant_id) as conn:
        return ok(rows(conn, f"SELECT * FROM audit_event WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT 100", params))
