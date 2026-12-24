from datetime import UTC, datetime
from uuid import UUID, uuid4

from ..context import Actor
from ..db import one
from ..errors import AppError, not_found
from ..jsonutil import jsonb
from . import audit, orders, policy, recommendations, rules


def _record(conn, actor: Actor, rec: dict, decision: str, reason: str, result: dict) -> UUID:
    approval_id = uuid4()
    conn.execute("""INSERT INTO approval (id, tenant_id, recommendation_id, order_id, approver_id, decision, reason, result)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                 (approval_id, actor.tenant_id, rec["id"], rec["order_id"], actor.id, decision, reason, jsonb(result)))
    conn.execute("UPDATE recommendation SET status='decided' WHERE id=%s", (rec["id"],))
    return approval_id


def _trim(line: dict, qty: int) -> list[dict]:
    picks = []
    for pick in line["allocations"]:  # already earliest expiry first
        take = min(qty, pick["qty"])
        if take:
            picks.append({**pick, "qty": take})
            qty -= take
    return picks


def decide(conn, actor: Actor, rec_id: UUID, decision: str, reason: str, edits: dict[str, int]) -> tuple[int, dict]:
    found = one(conn, "SELECT order_id FROM recommendation WHERE id=%s", (rec_id,))
    if not found:
        raise not_found("Recommendation")
    order = orders.lock_order(conn, found["order_id"])
    rec = one(conn, "SELECT * FROM recommendation WHERE id=%s", (rec_id,))
    if rec["status"] != "open":
        raise AppError(409, "not_open", "This recommendation was already decided or replaced. Reload the order.")
    reason = reason.strip()

    if decision == "reject":
        if not reason:
            raise AppError(422, "reason_required", "Say why the order is rejected.")
        approval_id = _record(conn, actor, rec, "rejected", reason, {"state": "rejected"})
        orders.set_state(conn, actor, order, "rejected", "order.rejected", reason=reason,
                         after={"approval_id": approval_id, "recommendation_id": rec_id})
        return 200, {"order_id": order["id"], "state": "rejected"}

    # Check again on current data, holding the customer and batch rows until commit.
    fresh = rules.assess(conn, order["id"], lock=True)
    expired = rec["expires_at"] <= datetime.now(UTC)
    if expired or fresh["fingerprint"] != rec["fingerprint"]:
        new_id = recommendations.from_rules(conn, actor, order, fresh)
        why = "expired" if expired else "changed"
        audit.record(conn, actor, "approval.stale", "order", order["id"], correlation_id=order["correlation_id"],
                     before={"recommendation_id": rec_id}, after={"recommendation_id": new_id, "why": why})
        message = ("This approval request expired." if expired
                   else "Stock, credit, licence or policy changed since this was prepared.")
        return 409, {"error": {"code": "stale", "message": f"{message} Nothing was reserved. Review the updated one.",
                               "details": {"recommendation_id": str(new_id)}}}
    if fresh["action"] == "manual_review":
        raise AppError(422, "manual_review", "This order is blocked. Fix the cause, then check it again.")
    if actor.role not in fresh["required_roles"]:
        raise AppError(403, "approver_not_allowed",
                       f"This one needs approval from: {', '.join(fresh['required_roles'])}.")
    exceptions = [f["code"] for f in fresh["flags"] if f["severity"] == "exception"]
    if exceptions:
        _, current = policy.current(conn)
        if order["created_by"] == actor.id and not current.allow_self_approval_of_exceptions:
            raise AppError(403, "self_approval", "You entered this order, so someone else must approve its exceptions.")
        if not reason:
            raise AppError(422, "reason_required", "This order has exceptions. Say why you are approving it.")

    known = {str(line["line_id"]) for line in fresh["lines"]}
    if set(edits) - known:
        raise AppError(422, "invalid_edit", "An edited line is not on this order.")
    chosen = {}
    for line in fresh["lines"]:
        qty = edits.get(str(line["line_id"]), line["proposed"])
        if not 0 <= qty <= line["proposed"]:
            raise AppError(422, "invalid_edit", f"{line['sku']} can be set from 0 to {line['proposed']}.")
        chosen[line["line_id"]] = qty
    if not any(chosen.values()):
        raise AppError(422, "invalid_edit", "Reserve at least one unit, or reject the order.")
    edited = any(chosen[line["line_id"]] != line["proposed"] for line in fresh["lines"])

    reserved = []
    for line in fresh["lines"]:
        conn.execute("UPDATE order_line SET allocated_qty=%s WHERE id=%s", (chosen[line["line_id"]], line["line_id"]))
        for pick in _trim(line, chosen[line["line_id"]]):
            conn.execute("""INSERT INTO reservation (tenant_id, order_id, line_id, batch_id, product_id, qty)
                            VALUES (%s,%s,%s,%s,%s,%s)""",
                         (actor.tenant_id, order["id"], line["line_id"], pick["batch_id"], line["product_id"], pick["qty"]))
            reserved.append({"sku": line["sku"], "batch_no": pick["batch_no"], "batch_id": pick["batch_id"], "qty": pick["qty"]})
    result = {"state": "reserved", "reserved": reserved, "exceptions_accepted": exceptions}
    approval_id = _record(conn, actor, rec, "edited" if edited else "approved", reason, result)
    orders.set_state(conn, actor, order, "reserved", "order.approved", reason=reason,
                     after={"approval_id": approval_id, "recommendation_id": rec_id, "edited": edited,
                            "reserved": reserved, "exceptions_accepted": exceptions})
    return 200, {"order_id": order["id"], "state": "reserved", "reserved": reserved}
