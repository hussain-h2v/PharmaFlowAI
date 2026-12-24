from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..db import one
from ..jsonutil import jsonb
from . import audit

ApproverRole = Literal["owner", "operations", "finance"]


class PolicyRules(BaseModel):
    """Tenant approval policy. Defaults are placeholders until the pilot's real policy is agreed."""

    model_config = ConfigDict(extra="forbid")

    min_shelf_life_days: int = Field(60, ge=0, le=730)
    near_expiry_days: int = Field(120, ge=0, le=730)
    licence_reminder_days: int = Field(60, ge=0, le=365)
    overdue_tolerance: int = Field(0, ge=0, description="Rupees overdue before an order is flagged")
    approval_expiry_minutes: int = Field(240, ge=5, le=10080)
    approvers_clean: list[ApproverRole] = Field(["owner", "operations"], min_length=1)
    approvers_partial: list[ApproverRole] = Field(["owner", "operations"], min_length=1)
    approvers_credit: list[ApproverRole] = Field(["owner", "finance"], min_length=1)
    approvers_controlled: list[ApproverRole] = Field(["owner"], min_length=1)
    allow_self_approval_of_exceptions: bool = False


def current(conn) -> tuple[int, PolicyRules]:
    row = one(conn, "SELECT version, rules FROM policy_version ORDER BY version DESC LIMIT 1")
    return row["version"], PolicyRules(**row["rules"])


def publish(conn, actor, rules: PolicyRules) -> int:
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"policy:{actor.tenant_id}",))
    row = one(conn, "SELECT version, rules FROM policy_version ORDER BY version DESC LIMIT 1")
    version = row["version"] + 1 if row else 1
    conn.execute("INSERT INTO policy_version (tenant_id, version, rules, created_by) VALUES (%s,%s,%s,%s)",
                 (actor.tenant_id, version, jsonb(rules.model_dump()), actor.id))
    audit.record(conn, actor, "policy.published", "policy", version,
                 before=row and row["rules"], after=rules.model_dump())
    return version
