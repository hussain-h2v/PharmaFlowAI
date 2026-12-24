from uuid import UUID, uuid4

from ..context import Actor
from ..db import one, rows
from ..errors import AppError, not_found
from . import audit, recommendations, rules

MAX_QTY = 1_000_000


def lock_order(conn, order_id: UUID) -> dict:
    """Every state change starts here, so changes to one order happen one at a time."""
    order = one(conn, "SELECT * FROM sales_order WHERE id=%s FOR UPDATE", (order_id,))
    if not order:
        raise not_found("Order")
    return order


def set_state(conn, actor: Actor, order: dict, state: str, action: str, *, reason: str = "", after: dict | None = None):
    conn.execute("UPDATE sales_order SET state=%s, exception_reason=%s, updated_at=now() WHERE id=%s",
                 (state, reason if state == "exception" else "", order["id"]))
    audit.record(conn, actor, action, "order", order["id"], before={"state": order["state"]},
                 after={"state": state, **({"reason": reason} if reason else {}), **(after or {})},
                 correlation_id=order["correlation_id"])
    order["state"] = state


def require_state(order: dict, *states: str) -> None:
    if order["state"] not in states:
        raise AppError(409, "wrong_state",
                       f"{order['order_no']} is {order['state'].replace('_', ' ')}, so this step is not available.",
                       {"state": order["state"]})


def next_number(conn, tenant_id: UUID, name: str) -> int:
    return one(conn, """INSERT INTO counter (tenant_id, name, value) VALUES (%s,%s,1)
                        ON CONFLICT (tenant_id, name) DO UPDATE SET value = counter.value + 1
                        RETURNING value""", (tenant_id, name))["value"]


def create(conn, actor: Actor, customer_id: UUID, lines: list[dict], note: str) -> tuple[int, dict]:
    problems = []
    customer = one(conn, "SELECT id FROM party WHERE id=%s AND kind='customer'", (customer_id,))
    if not customer:
        problems.append({"field": "customer_id", "reason": "Customer not found."})
    if not lines:
        problems.append({"field": "lines", "reason": "Add at least one product."})
    products = {p["id"]: p for p in rows(conn, "SELECT id, sku, unit_price, gst_rate, active FROM product WHERE id = ANY(%s)",
                                         ([line["product_id"] for line in lines],))}
    seen = set()
    for index, line in enumerate(lines):
        product, field = products.get(line["product_id"]), f"lines.{index}"
        if not product:
            problems.append({"field": field, "reason": "Product not found."})
        elif not product["active"]:
            problems.append({"field": field, "reason": f"{product['sku']} is no longer sold."})
        elif line["product_id"] in seen:
            problems.append({"field": field, "reason": f"{product['sku']} is on the order twice. Combine the lines."})
        if not 0 < line["qty"] <= MAX_QTY:
            problems.append({"field": field, "reason": f"Quantity must be between 1 and {MAX_QTY:,}."})
        seen.add(line["product_id"])
    if problems:
        raise AppError(422, "invalid_order", problems[0]["reason"], {"problems": problems})

    order_id, correlation_id = uuid4(), uuid4()
    order_no = f"SO-{next_number(conn, actor.tenant_id, 'order'):05d}"
    conn.execute("""INSERT INTO sales_order (id, tenant_id, order_no, customer_id, note, created_by, correlation_id)
                    VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                 (order_id, actor.tenant_id, order_no, customer_id, note, actor.id, correlation_id))
    for number, line in enumerate(lines, 1):
        product = products[line["product_id"]]
        conn.execute("""INSERT INTO order_line (tenant_id, order_id, line_no, product_id, requested_qty, unit_price, gst_rate)
                        VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                     (actor.tenant_id, order_id, number, line["product_id"], line["qty"],
                      product["unit_price"], product["gst_rate"]))
    audit.record(conn, actor, "order.created", "order", order_id, correlation_id=correlation_id,
                 after={"order_no": order_no, "state": "pending_review", "customer_id": customer_id, "lines": lines})
    recommendations.enqueue(conn, actor, lock_order(conn, order_id))
    return 201, {"id": order_id, "order_no": order_no, "state": "pending_review"}


REVIEWABLE = ("pending_review", "awaiting_approval", "manual_review")


def review(conn, actor: Actor, order_id: UUID, mode: str) -> dict:
    order = lock_order(conn, order_id)
    require_state(order, *REVIEWABLE)
    if mode == "agents":
        recommendations.enqueue(conn, actor, order)
    else:
        recommendations.from_rules(conn, actor, order)
    return {"id": order_id, "state": order["state"]}


def _release(conn, order_id: UUID) -> int:
    released = conn.execute("""UPDATE reservation SET status='released', closed_at=now()
                               WHERE order_id=%s AND status='active'""", (order_id,)).rowcount
    conn.execute("UPDATE order_line SET allocated_qty=0 WHERE order_id=%s", (order_id,))
    return released


def _lock_batches(conn, order_id: UUID) -> list[dict]:
    return rows(conn, """SELECT id, batch_no, expiry, status FROM batch
                         WHERE id IN (SELECT batch_id FROM reservation WHERE order_id=%s AND status='active')
                         ORDER BY id FOR UPDATE""", (order_id,))


def cancel(conn, actor: Actor, order_id: UUID, reason: str) -> dict:
    order = lock_order(conn, order_id)
    require_state(order, *REVIEWABLE, "reserved", "exception")
    _lock_batches(conn, order_id)
    recommendations.withdraw(conn, order_id)
    set_state(conn, actor, order, "cancelled", "order.cancelled", reason=reason,
              after={"reservations_released": _release(conn, order_id)})
    return {"id": order_id, "state": "cancelled"}


def start_picking(conn, actor: Actor, order_id: UUID) -> dict:
    order = lock_order(conn, order_id)
    require_state(order, "reserved")
    set_state(conn, actor, order, "picking", "order.picking_started")
    return {"id": order_id, "state": "picking"}


def report_failure(conn, actor: Actor, order_id: UUID, reason: str) -> dict:
    order = lock_order(conn, order_id)
    require_state(order, "reserved", "picking")
    set_state(conn, actor, order, "exception", "order.pick_failed", reason=reason)
    return {"id": order_id, "state": "exception"}


def reopen(conn, actor: Actor, order_id: UUID) -> dict:
    """Give the stock back and send the order through review and approval again."""
    order = lock_order(conn, order_id)
    require_state(order, "exception")
    _lock_batches(conn, order_id)
    set_state(conn, actor, order, "pending_review", "order.reopened",
              after={"reservations_released": _release(conn, order_id)})
    recommendations.enqueue(conn, actor, order)
    return {"id": order_id, "state": "pending_review"}


def dispatch(conn, actor: Actor, order_id: UUID) -> tuple[int, dict]:
    order = lock_order(conn, order_id)
    require_state(order, "picking")
    as_of = rules.today(conn)
    customer = one(conn, "SELECT code, status, licence_no, licence_expiry FROM party WHERE id=%s FOR UPDATE",
                   (order["customer_id"],))
    # Days can pass between approval and dispatch, so the hard stops are checked again.
    if customer["status"] == "on_hold":
        raise AppError(409, "dispatch_blocked", f"{customer['code']} is on hold. Report a problem on this order instead.")
    if not customer["licence_no"] or not customer["licence_expiry"] or customer["licence_expiry"] < as_of:
        raise AppError(409, "dispatch_blocked",
                       f"{customer['code']}'s drug licence is no longer valid. Report a problem on this order instead.")
    for batch in _lock_batches(conn, order_id):
        if batch["status"] != "active" or batch["expiry"] <= as_of:
            raise AppError(409, "dispatch_blocked",
                           f"Batch {batch['batch_no']} is expired or quarantined. Report a problem on this order instead.")
    picks = rows(conn, """UPDATE reservation SET status='consumed', closed_at=now()
                          WHERE order_id=%s AND status='active' RETURNING batch_id, product_id, qty""", (order_id,))
    for pick in sorted(picks, key=lambda p: p["batch_id"]):
        conn.execute("""INSERT INTO stock_movement (tenant_id, batch_id, product_id, qty, kind, reason, order_id, actor_id)
                        VALUES (%s,%s,%s,%s,'dispatch',%s,%s,%s)""",
                     (actor.tenant_id, pick["batch_id"], pick["product_id"], -pick["qty"],
                      f"Dispatched on {order['order_no']}", order_id, actor.id))
    set_state(conn, actor, order, "dispatched", "order.dispatched", after={"picks": picks})
    return 200, {"id": order_id, "state": "dispatched"}
