"""Products, customers and suppliers."""
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID, uuid4

from psycopg import sql
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from ..context import Actor
from ..db import one
from ..errors import AppError, not_found
from . import audit

Code = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,39}$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


def explain(error: dict) -> str:
    """One pydantic error in words a user can act on."""
    if error["type"] == "string_pattern_mismatch":
        return ("Enter a full email address." if "@" in error["ctx"]["pattern"]
                else "Use letters, digits and . _ / - only, with no spaces, up to 40 characters.")
    return error["msg"]


class ProductIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sku: Code
    name: Name
    formulation: Text = ""
    strength: Text = ""
    unit: Name = "strip"
    hsn: Text = ""
    gst_rate: Decimal = Field(Decimal(0), ge=0, le=100, decimal_places=2)
    unit_price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    reorder_level: int = Field(0, ge=0, le=10_000_000)
    controlled: bool = False
    active: bool = True


class PartyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["customer", "supplier"] = "customer"
    code: Code
    name: Name
    phone: Text = ""
    gstin: Text = ""
    licence_no: Text = ""
    licence_expiry: date | None = None
    payment_terms_days: int = Field(30, ge=0, le=365)
    credit_limit: Decimal = Field(Decimal(0), ge=0, max_digits=14, decimal_places=2)
    status: Literal["active", "on_hold"] = "active"


CREDIT_FIELDS = {"credit_limit", "payment_terms_days"}


def _save(conn, actor: Actor, table: str, entity: str, row_id: UUID | None, values: dict, fixed: tuple) -> dict:
    if row_id is None:
        clash = " AND ".join(f"{k}=%s" for k in fixed)
        if one(conn, f"SELECT id FROM {table} WHERE {clash}", [values[k] for k in fixed]):
            raise AppError(409, "duplicate_code", f"{values[fixed[-1]]} already exists.")
        row_id = uuid4()
        columns = {"id": row_id, "tenant_id": actor.tenant_id, **values}
        conn.execute(sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql.Identifier(table), sql.SQL(",").join(map(sql.Identifier, columns)),
            sql.SQL(",").join([sql.Placeholder()] * len(columns))), list(columns.values()))
        audit.record(conn, actor, f"{entity}.created", entity, row_id, after=values)
        return {"id": row_id}
    before = one(conn, f"SELECT * FROM {table} WHERE id=%s FOR UPDATE", (row_id,))
    if not before:
        raise not_found(entity.capitalize())
    if any(before[k] != values[k] for k in fixed):
        raise AppError(422, "code_is_fixed", "Codes cannot change once records refer to them.")
    changed = {k: v for k, v in values.items() if before[k] != v}
    if changed:
        conn.execute(sql.SQL("UPDATE {} SET {} WHERE id=%s").format(
            sql.Identifier(table), sql.SQL(",").join(sql.SQL("{}=%s").format(sql.Identifier(k)) for k in changed)),
            [*changed.values(), row_id])
        audit.record(conn, actor, f"{entity}.updated", entity, row_id,
                     before={k: before[k] for k in changed}, after=changed)
    return {"id": row_id, "changed": sorted(changed)}


def save_product(conn, actor: Actor, body: ProductIn, row_id: UUID | None = None) -> dict:
    return _save(conn, actor, "product", "product", row_id, body.model_dump(), ("sku",))


def save_party(conn, actor: Actor, body: PartyIn, row_id: UUID | None = None) -> dict:
    values = body.model_dump()
    if not actor.can("credit:write"):
        # Credit terms are the owner's to set. Refuse rather than silently drop the change.
        current = (one(conn, "SELECT credit_limit, payment_terms_days FROM party WHERE id=%s", (row_id,)) if row_id
                   else {"credit_limit": Decimal(0), "payment_terms_days": 30})
        if current and any(values[k] != current[k] for k in CREDIT_FIELDS):
            raise AppError(403, "credit_change_not_allowed", "Only the owner can set credit limits and payment terms.")
    return _save(conn, actor, "party", body.kind, row_id, values, ("kind", "code"))
