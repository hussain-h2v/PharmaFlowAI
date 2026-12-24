from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints

from ..auth import allow
from ..context import Actor
from ..db import one, rows, tenant_tx
from ..errors import not_found
from ..jsonutil import ok
from ..services import approvals, orders
from ..services.idempotency import run_once

router = APIRouter()
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]


class LineIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: UUID
    qty: StrictInt


class OrderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_id: UUID
    lines: list[LineIn] = Field(max_length=200)
    note: str = Field("", max_length=1000)


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "reject"]
    reason: str = Field("", max_length=500)
    quantities: dict[UUID, StrictInt] = Field(default_factory=dict)


class ReasonIn(BaseModel):
    reason: Reason


class ReviewIn(BaseModel):
    mode: Literal["agents", "rules"]


@router.post("/orders")
def create_order(body: OrderIn, user: Actor = Depends(allow("orders:write")), idempotency_key: str | None = Header(None)):
    with tenant_tx(user.tenant_id) as conn:
        status, result = run_once(conn, user, "order.create", idempotency_key, body.model_dump(), lambda: orders.create(
            conn, user, body.customer_id, [line.model_dump() for line in body.lines], body.note.strip()))
    return ok(result, status)


LIST = """
SELECT o.id, o.order_no, o.state, o.exception_reason, o.created_at, o.updated_at, p.name AS customer, p.code AS customer_code,
       u.name AS created_by, r.id AS recommendation_id, r.action, r.expires_at,
       coalesce((SELECT jsonb_agg(f->>'code') FROM jsonb_array_elements(r.assessment->'flags') f
                 WHERE f->>'severity' <> 'notice'), '[]') AS flags,
       coalesce(r.assessment->'required_roles', '[]') AS required_roles,
       (SELECT sum(requested_qty) FROM order_line l WHERE l.order_id=o.id) AS requested,
       (SELECT sum(allocated_qty) FROM order_line l WHERE l.order_id=o.id) AS allocated,
       (SELECT a.status FROM agent_run a WHERE a.order_id=o.id ORDER BY a.queued_at DESC LIMIT 1) AS run_status
FROM sales_order o JOIN party p ON p.id=o.customer_id JOIN app_user u ON u.id=o.created_by
LEFT JOIN recommendation r ON r.order_id=o.id AND r.status='open'
"""


@router.get("/orders")
def list_orders(state: str | None = None, user: Actor = Depends(allow("orders:read"))):
    states = state.split(",") if state else None
    with tenant_tx(user.tenant_id) as conn:
        return ok(rows(conn, LIST + "WHERE (%s::text[] IS NULL OR o.state = ANY(%s)) ORDER BY o.created_at DESC LIMIT 200",
                       (states, states)))


@router.get("/exceptions")
def exceptions(user: Actor = Depends(allow("orders:read"))):
    """Everything stuck: blocked orders, failed picks and reviews the agents could not finish."""
    with tenant_tx(user.tenant_id) as conn:
        found = rows(conn, f"""SELECT * FROM ({LIST}) q WHERE state IN ('exception','manual_review')
                               OR (state='pending_review' AND run_status='failed') ORDER BY created_at""")
    return ok(found)


@router.get("/orders/{order_id}")
def get_order(order_id: UUID, user: Actor = Depends(allow("orders:read"))):
    with tenant_tx(user.tenant_id) as conn:
        order = one(conn, """SELECT o.*, p.name AS customer, p.code AS customer_code, u.name AS created_by_name
                             FROM sales_order o JOIN party p ON p.id=o.customer_id JOIN app_user u ON u.id=o.created_by
                             WHERE o.id=%s""", (order_id,))
        if not order:
            raise not_found("Order")
        lines = rows(conn, """SELECT l.id, l.line_no, p.sku, p.name, p.strength, p.unit, l.requested_qty, l.allocated_qty,
                                l.unit_price, l.gst_rate
                              FROM order_line l JOIN product p ON p.id=l.product_id WHERE l.order_id=%s ORDER BY l.line_no""",
                     (order_id,))
        recs = rows(conn, """SELECT r.*, a.decision, a.reason AS decision_reason, a.created_at AS decided_at, u.name AS decided_by
                             FROM recommendation r LEFT JOIN approval a ON a.recommendation_id=r.id
                             LEFT JOIN app_user u ON u.id=a.approver_id
                             WHERE r.order_id=%s ORDER BY r.created_at DESC""", (order_id,))
        runs = rows(conn, """SELECT id, status, attempts, model_version, tokens_in, tokens_out, error, queued_at, finished_at
                             FROM agent_run WHERE order_id=%s ORDER BY queued_at DESC""", (order_id,))
        calls = rows(conn, """SELECT run_id, agent, tool, outcome, latency_ms, created_at FROM agent_tool_call
                              WHERE run_id = ANY(%s) ORDER BY id""", ([r["id"] for r in runs],))
        reserved = rows(conn, """SELECT r.line_id, b.batch_no, b.expiry, r.qty, r.status FROM reservation r
                                 JOIN batch b ON b.id=r.batch_id WHERE r.order_id=%s ORDER BY b.expiry""", (order_id,))
        timeline = rows(conn, """SELECT id, actor_type, actor_label, action, after, created_at FROM audit_event
                                 WHERE correlation_id=%s ORDER BY id""", (order["correlation_id"],))
    for run in runs:
        run["tool_calls"] = [c for c in calls if c["run_id"] == run["id"]]
    if not user.can("receivables:read"):
        # Operations sees that credit is a problem and how much is overdue, not the ledger behind it.
        for rec in recs:
            rec["assessment"]["credit"] = None
            for flag in rec["assessment"]["flags"]:
                flag["evidence"] = [e for e in flag["evidence"] if e["type"] != "invoice"]
            for finding in rec["findings"]:
                finding["evidence"] = [e for e in finding["evidence"] if e["type"] != "invoice"]
    return ok({**order, "lines": lines, "recommendations": recs, "runs": runs, "reservations": reserved, "timeline": timeline})


@router.post("/orders/{order_id}/review")
def review(order_id: UUID, body: ReviewIn, user: Actor = Depends(allow("orders:write", "approvals:decide"))):
    with tenant_tx(user.tenant_id) as conn:
        return ok(orders.review(conn, user, order_id, body.mode))


@router.post("/orders/{order_id}/cancel")
def cancel(order_id: UUID, body: ReasonIn, user: Actor = Depends(allow("orders:write"))):
    with tenant_tx(user.tenant_id) as conn:
        return ok(orders.cancel(conn, user, order_id, body.reason))


@router.post("/orders/{order_id}/reopen")
def reopen(order_id: UUID, user: Actor = Depends(allow("orders:write"))):
    with tenant_tx(user.tenant_id) as conn:
        return ok(orders.reopen(conn, user, order_id))


@router.post("/recommendations/{rec_id}/decision")
def decide(rec_id: UUID, body: DecisionIn, user: Actor = Depends(allow("approvals:decide")),
           idempotency_key: str | None = Header(None)):
    edits = {str(k): v for k, v in body.quantities.items()}
    with tenant_tx(user.tenant_id) as conn:
        status, result = run_once(conn, user, f"decide:{rec_id}", idempotency_key, body.model_dump(mode="json"),
                                  lambda: approvals.decide(conn, user, rec_id, body.decision, body.reason, edits))
    return ok(result, status)


# Warehouse: no prices, no credit, only what to pick ---------------------------

@router.get("/fulfilment")
def pick_list(user: Actor = Depends(allow("fulfil:read"))):
    with tenant_tx(user.tenant_id) as conn:
        found = rows(conn, """SELECT o.id, o.order_no, o.state, o.updated_at, p.name AS customer
                              FROM sales_order o JOIN party p ON p.id=o.customer_id
                              WHERE o.state IN ('reserved','picking') ORDER BY o.updated_at""")
        picks = rows(conn, """SELECT r.order_id, p.sku, p.name, p.strength, p.unit, b.batch_no, b.expiry, r.qty
                              FROM reservation r JOIN batch b ON b.id=r.batch_id JOIN product p ON p.id=r.product_id
                              WHERE r.status='active' AND r.order_id = ANY(%s) ORDER BY p.sku, b.expiry""",
                     ([o["id"] for o in found],))
    for order in found:
        order["picks"] = [p for p in picks if p["order_id"] == order["id"]]
    return ok(found)


@router.post("/fulfilment/{order_id}/pick")
def pick(order_id: UUID, user: Actor = Depends(allow("fulfil:write"))):
    with tenant_tx(user.tenant_id) as conn:
        return ok(orders.start_picking(conn, user, order_id))


@router.post("/fulfilment/{order_id}/dispatch")
def dispatch(order_id: UUID, user: Actor = Depends(allow("fulfil:write")), idempotency_key: str | None = Header(None)):
    with tenant_tx(user.tenant_id) as conn:
        status, result = run_once(conn, user, "order.dispatch", idempotency_key, {"order_id": order_id},
                                  lambda: orders.dispatch(conn, user, order_id))
    return ok(result, status)


@router.post("/fulfilment/{order_id}/problem")
def problem(order_id: UUID, body: ReasonIn, user: Actor = Depends(allow("fulfil:write"))):
    with tenant_tx(user.tenant_id) as conn:
        return ok(orders.report_failure(conn, user, order_id, body.reason))
