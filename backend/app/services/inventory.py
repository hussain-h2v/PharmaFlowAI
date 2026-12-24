from datetime import date
from uuid import UUID, uuid4

from ..context import Actor
from ..db import one, rows
from ..errors import AppError, not_found
from . import audit


def _move(conn, actor: Actor, batch: dict, qty: int, kind: str, reason: str) -> dict:
    movement = one(conn, """INSERT INTO stock_movement (tenant_id, batch_id, product_id, qty, kind, reason, actor_id)
                            VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                   (actor.tenant_id, batch["id"], batch["product_id"], qty, kind, reason, actor.id))
    after = one(conn, "SELECT on_hand, reserved FROM batch WHERE id=%s", (batch["id"],))
    audit.record(conn, actor, f"stock.{kind}", "batch", batch["id"],
                 before={"on_hand": after["on_hand"] - qty},
                 after={"on_hand": after["on_hand"], "qty": qty, "reason": reason, "movement_id": movement["id"]})
    return {"batch_id": batch["id"], "movement_id": movement["id"], **after}


def receive(conn, actor: Actor, product_id: UUID, batch_no: str, expiry: date, qty: int, reason: str,
            kind: str = "receipt") -> tuple[int, dict]:
    if qty <= 0:
        raise AppError(422, "invalid_quantity", "Received quantity must be more than zero.")
    if not one(conn, "SELECT id FROM product WHERE id=%s", (product_id,)):
        raise not_found("Product")
    warehouse = one(conn, "SELECT id FROM warehouse ORDER BY code LIMIT 1")["id"]
    conn.execute("""INSERT INTO batch (id, tenant_id, product_id, warehouse_id, batch_no, expiry)
                    VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (tenant_id, product_id, warehouse_id, batch_no) DO NOTHING""",
                 (uuid4(), actor.tenant_id, product_id, warehouse, batch_no, expiry))
    batch = one(conn, """SELECT id, product_id, expiry FROM batch
                         WHERE product_id=%s AND warehouse_id=%s AND batch_no=%s FOR UPDATE""",
                (product_id, warehouse, batch_no))
    if batch["expiry"] != expiry:
        raise AppError(409, "expiry_mismatch",
                       f"Batch {batch_no} is already recorded with expiry {batch['expiry']:%d %b %Y}. Check the pack.")
    return 201, _move(conn, actor, batch, qty, kind, reason)


def adjust(conn, actor: Actor, batch_id: UUID, qty: int, reason: str) -> tuple[int, dict]:
    batch = one(conn, "SELECT id, product_id FROM batch WHERE id=%s FOR UPDATE", (batch_id,))
    if not batch:
        raise not_found("Batch")
    if qty == 0:
        raise AppError(422, "invalid_quantity", "The change cannot be zero.")
    return 201, _move(conn, actor, batch, qty, "adjustment", reason)


def set_batch_status(conn, actor: Actor, batch_id: UUID, status: str, reason: str) -> dict:
    batch = one(conn, "SELECT id, status FROM batch WHERE id=%s FOR UPDATE", (batch_id,))
    if not batch:
        raise not_found("Batch")
    conn.execute("UPDATE batch SET status=%s WHERE id=%s", (status, batch_id))
    audit.record(conn, actor, "batch.status_changed", "batch", batch_id,
                 before={"status": batch["status"]}, after={"status": status, "reason": reason})
    return {"id": batch_id, "status": status}


def reconcile(conn) -> list[dict]:
    """Batches whose balance disagrees with the ledger or open reservations. Should always be empty."""
    return rows(conn, """
        SELECT * FROM (
          SELECT b.id, b.batch_no, b.on_hand, b.reserved,
            coalesce((SELECT sum(m.qty) FROM stock_movement m WHERE m.batch_id=b.id), 0) AS ledger,
            coalesce((SELECT sum(r.qty) FROM reservation r WHERE r.batch_id=b.id AND r.status='active'), 0) AS held
          FROM batch b) x
        WHERE on_hand <> ledger OR reserved <> held""")
