from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from ..context import Actor
from ..db import one
from ..errors import AppError, not_found
from . import audit


def _customer(conn, customer_id: UUID) -> dict:
    # Same lock an approval takes, so a new invoice or payment cannot slip past its credit check.
    customer = one(conn, "SELECT * FROM party WHERE id=%s AND kind='customer' FOR UPDATE", (customer_id,))
    if not customer:
        raise not_found("Customer")
    return customer


def add_invoice(conn, actor: Actor, *, customer_id: UUID, invoice_no: str, invoice_date: date, amount: Decimal,
                due_date: date | None = None, order_id: UUID | None = None, source: str = "manual") -> tuple[int, dict]:
    customer = _customer(conn, customer_id)
    due_date = due_date or invoice_date + timedelta(days=customer["payment_terms_days"])
    if due_date < invoice_date:
        raise AppError(422, "invalid_due_date", "The due date is before the invoice date.")
    if order_id:
        order = one(conn, "SELECT customer_id, state FROM sales_order WHERE id=%s", (order_id,))
        if not order or order["customer_id"] != customer_id:
            raise AppError(422, "invalid_order", "That order does not belong to this customer.")
    if one(conn, "SELECT id FROM invoice WHERE invoice_no=%s", (invoice_no,)):
        raise AppError(409, "duplicate_invoice", f"Invoice {invoice_no} is already recorded.")
    invoice_id = uuid4()
    conn.execute("""INSERT INTO invoice (id, tenant_id, customer_id, invoice_no, invoice_date, due_date, amount, order_id, source)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                 (invoice_id, actor.tenant_id, customer_id, invoice_no, invoice_date, due_date, amount, order_id, source))
    audit.record(conn, actor, "invoice.recorded", "invoice", invoice_id,
                 after={"invoice_no": invoice_no, "customer": customer["code"], "amount": amount, "due_date": due_date})
    return 201, {"id": invoice_id, "due_date": due_date}


def add_entry(conn, actor: Actor, invoice_id: UUID, kind: str, amount: Decimal, reference: str) -> tuple[int, dict]:
    invoice = one(conn, "SELECT customer_id, invoice_no FROM invoice WHERE id=%s", (invoice_id,))
    if not invoice:
        raise not_found("Invoice")
    _customer(conn, invoice["customer_id"])
    outstanding = one(conn, "SELECT outstanding FROM receivable WHERE id=%s", (invoice_id,))["outstanding"]
    if amount > outstanding:
        raise AppError(422, "overpaid", f"Only {outstanding} is outstanding on {invoice['invoice_no']}.")
    conn.execute("""INSERT INTO invoice_entry (tenant_id, invoice_id, kind, amount, reference, actor_id)
                    VALUES (%s,%s,%s,%s,%s,%s)""", (actor.tenant_id, invoice_id, kind, amount, reference, actor.id))
    audit.record(conn, actor, f"invoice.{kind}", "invoice", invoice_id, before={"outstanding": outstanding},
                 after={"outstanding": outstanding - amount, "amount": amount, "reference": reference})
    return 201, {"invoice_id": invoice_id, "outstanding": outstanding - amount}
