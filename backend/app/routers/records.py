import csv
import io
import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Header, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from ..auth import allow
from ..context import Actor
from ..db import one, rows, tenant_tx
from ..errors import AppError
from ..jsonutil import ok
from ..services import imports, inventory, masters, policy, receivables, rules
from ..services.idempotency import run_once
from ..services.masters import Code, PartyIn, ProductIn
from .orders import Reason

router = APIRouter()
Amount = Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=2)]


@router.get("/products")
def products(user: Actor = Depends(allow("inventory:read", "orders:read"))):
    price = "p.unit_price, p.gst_rate," if user.can("orders:read") else ""
    with tenant_tx(user.tenant_id) as conn:
        cutoff = rules.today(conn) + timedelta(days=policy.current(conn)[1].min_shelf_life_days)
        return ok(rows(conn, f"""
            SELECT p.id, p.sku, p.name, p.formulation, p.strength, p.unit, p.hsn, {price} p.reorder_level, p.controlled, p.active,
              coalesce(sum(b.on_hand), 0) AS on_hand, coalesce(sum(b.reserved), 0) AS reserved,
              coalesce(sum(b.on_hand - b.reserved), 0) AS available,
              coalesce(sum(b.on_hand - b.reserved) FILTER (WHERE b.status='active' AND b.expiry >= %s), 0) AS sellable
            FROM product p LEFT JOIN batch b ON b.product_id=p.id GROUP BY p.id ORDER BY p.sku""", (cutoff,)))


@router.post("/products")
def add_product(body: ProductIn, user: Actor = Depends(allow("products:write"))):
    with tenant_tx(user.tenant_id) as conn:
        return ok(masters.save_product(conn, user, body), 201)


@router.put("/products/{product_id}")
def edit_product(product_id: UUID, body: ProductIn, user: Actor = Depends(allow("products:write"))):
    with tenant_tx(user.tenant_id) as conn:
        return ok(masters.save_product(conn, user, body, product_id))


BATCHES = """SELECT b.id, b.product_id, p.sku, p.name, w.code AS warehouse, b.batch_no, b.expiry, b.status, b.on_hand,
               b.reserved, b.on_hand - b.reserved AS available
             FROM batch b JOIN product p ON p.id=b.product_id JOIN warehouse w ON w.id=b.warehouse_id"""


@router.get("/batches")
def batches(user: Actor = Depends(allow("inventory:read"))):
    with tenant_tx(user.tenant_id) as conn:
        return ok(rows(conn, BATCHES + " ORDER BY p.sku, b.expiry"))


@router.get("/batches/{batch_id}/movements")
def movements(batch_id: UUID, user: Actor = Depends(allow("inventory:read"))):
    with tenant_tx(user.tenant_id) as conn:
        return ok(rows(conn, """SELECT m.id, p.sku, b.batch_no, m.qty, m.kind, m.reason, u.name AS actor, m.created_at
                                FROM stock_movement m JOIN batch b ON b.id=m.batch_id JOIN product p ON p.id=m.product_id
                                JOIN app_user u ON u.id=m.actor_id WHERE m.batch_id=%s ORDER BY m.id DESC LIMIT 200""",
                       (batch_id,)))


class ReceiptIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: UUID
    batch_no: Code
    expiry: date
    qty: StrictInt = Field(gt=0, le=10_000_000)
    reason: Reason


class AdjustIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    qty: StrictInt = Field(ge=-10_000_000, le=10_000_000)
    reason: Reason


class BatchStatusIn(BaseModel):
    status: Literal["active", "quarantined"]
    reason: Reason


@router.post("/stock/receipts")
def receive(body: ReceiptIn, user: Actor = Depends(allow("inventory:write")), idempotency_key: str | None = Header(None)):
    with tenant_tx(user.tenant_id) as conn:
        status, result = run_once(conn, user, "stock.receipt", idempotency_key, body.model_dump(), lambda: inventory.receive(
            conn, user, body.product_id, body.batch_no, body.expiry, body.qty, body.reason))
    return ok(result, status)


@router.post("/batches/{batch_id}/adjustments")
def adjust(batch_id: UUID, body: AdjustIn, user: Actor = Depends(allow("inventory:write")),
           idempotency_key: str | None = Header(None)):
    with tenant_tx(user.tenant_id) as conn:
        status, result = run_once(conn, user, f"stock.adjust:{batch_id}", idempotency_key, body.model_dump(),
                                  lambda: inventory.adjust(conn, user, batch_id, body.qty, body.reason))
    return ok(result, status)


@router.put("/batches/{batch_id}/status")
def batch_status(batch_id: UUID, body: BatchStatusIn, user: Actor = Depends(allow("inventory:write"))):
    with tenant_tx(user.tenant_id) as conn:
        return ok(inventory.set_batch_status(conn, user, batch_id, body.status, body.reason))


@router.get("/stock/reconciliation")
def reconciliation(user: Actor = Depends(allow("inventory:read"))):
    with tenant_tx(user.tenant_id) as conn:
        return ok({"differences": inventory.reconcile(conn)})


@router.get("/parties")
def parties(kind: Literal["customer", "supplier"] = "customer", user: Actor = Depends(allow("parties:read"))):
    with tenant_tx(user.tenant_id) as conn:
        found = rows(conn, """SELECT p.*, coalesce((SELECT sum(outstanding) FROM receivable r WHERE r.customer_id=p.id), 0) AS outstanding
                              FROM party p WHERE kind=%s ORDER BY code""", (kind,))
    if not user.can("receivables:read"):
        for party in found:
            del party["outstanding"]
    return ok(found)


@router.post("/parties")
def add_party(body: PartyIn, user: Actor = Depends(allow("parties:write"))):
    with tenant_tx(user.tenant_id) as conn:
        return ok(masters.save_party(conn, user, body), 201)


@router.put("/parties/{party_id}")
def edit_party(party_id: UUID, body: PartyIn, user: Actor = Depends(allow("parties:write"))):
    with tenant_tx(user.tenant_id) as conn:
        return ok(masters.save_party(conn, user, body, party_id))


class InvoiceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_id: UUID
    invoice_no: Code
    invoice_date: date
    due_date: date | None = None
    amount: Amount
    order_id: UUID | None = None


class EntryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["payment", "credit_note"]
    amount: Amount
    reference: str = Field("", max_length=100)


INVOICES = """SELECT r.id, r.invoice_no, r.customer_id, p.code AS customer_code, p.name AS customer, r.invoice_date, r.due_date,
                r.amount, r.outstanding, o.order_no,
                CASE WHEN r.outstanding=0 THEN 'paid' WHEN r.due_date < %s THEN 'overdue' ELSE 'open' END AS status
              FROM receivable r JOIN party p ON p.id=r.customer_id LEFT JOIN sales_order o ON o.id=r.order_id"""


@router.get("/invoices")
def invoices(status: Literal["open", "overdue", "paid"] | None = None, user: Actor = Depends(allow("receivables:read"))):
    with tenant_tx(user.tenant_id) as conn:
        found = rows(conn, INVOICES + " ORDER BY r.due_date, r.invoice_no", (rules.today(conn),))
    return ok([i for i in found if not status or i["status"] == status])


@router.post("/invoices")
def add_invoice(body: InvoiceIn, user: Actor = Depends(allow("receivables:write")), idempotency_key: str | None = Header(None)):
    with tenant_tx(user.tenant_id) as conn:
        status, result = run_once(conn, user, "invoice.create", idempotency_key, body.model_dump(),
                                  lambda: receivables.add_invoice(conn, user, **body.model_dump()))
    return ok(result, status)


@router.post("/invoices/{invoice_id}/entries")
def add_entry(invoice_id: UUID, body: EntryIn, user: Actor = Depends(allow("receivables:write")),
              idempotency_key: str | None = Header(None)):
    with tenant_tx(user.tenant_id) as conn:
        status, result = run_once(conn, user, f"invoice.entry:{invoice_id}", idempotency_key, body.model_dump(),
                                  lambda: receivables.add_entry(conn, user, invoice_id, **body.model_dump()))
    return ok(result, status)


def find_alerts(conn, user: Actor) -> list[dict]:
    as_of, (_, limits) = rules.today(conn), policy.current(conn)
    alerts = []
    if user.can("inventory:read"):
        for b in rows(conn, BATCHES + " WHERE b.on_hand > 0 AND b.expiry < %s", (as_of + timedelta(days=limits.near_expiry_days),)):
            expired = b["expiry"] <= as_of
            alerts.append({"type": "near_expiry", "status": "expired" if expired else "expiring", "date": b["expiry"],
                           "subject": f"{b['sku']} batch {b['batch_no']}", "detail": f"{b['on_hand']} on hand"})
        usable = as_of + timedelta(days=limits.min_shelf_life_days)
        for p in rows(conn, """SELECT p.sku, p.reorder_level, coalesce(sum(b.on_hand - b.reserved)
                                 FILTER (WHERE b.status='active' AND b.expiry >= %s), 0) AS sellable
                               FROM product p LEFT JOIN batch b ON b.product_id=p.id WHERE p.active GROUP BY p.id
                               HAVING coalesce(sum(b.on_hand - b.reserved) FILTER (WHERE b.status='active' AND b.expiry >= %s), 0)
                                      < p.reorder_level""", (usable, usable)):
            alerts.append({"type": "low_stock", "status": "out" if p["sellable"] == 0 else "low", "date": as_of,
                           "subject": p["sku"], "detail": f"{p['sellable']} sellable, reorder level {p['reorder_level']}"})
    if user.can("receivables:read"):
        for i in rows(conn, INVOICES + " WHERE r.outstanding > 0 AND r.due_date < %s", (as_of, as_of)):
            alerts.append({"type": "overdue", "status": "overdue", "date": i["due_date"],
                           "subject": f"{i['customer_code']} invoice {i['invoice_no']}",
                           "detail": f"{rules.rupees(i['outstanding'])} outstanding, {(as_of - i['due_date']).days} days late"})
    if user.can("parties:read"):
        for p in rows(conn, """SELECT code, kind, licence_no, licence_expiry FROM party WHERE status='active'
                               AND (licence_no='' OR licence_expiry IS NULL OR licence_expiry < %s)""",
                      (as_of + timedelta(days=limits.licence_reminder_days),)):
            missing = not p["licence_no"] or not p["licence_expiry"]
            status = "missing" if missing else "expired" if p["licence_expiry"] < as_of else "expiring"
            alerts.append({"type": "licence", "status": status, "date": p["licence_expiry"], "subject": p["code"],
                           "detail": f"{p['kind'].capitalize()} drug licence {p['licence_no'] or 'not on file'}"})
    return sorted(alerts, key=lambda a: a["date"] or date.min)


@router.get("/alerts")
def alerts(type: str | None = None, status: str | None = None, before: date | None = None,
           user: Actor = Depends(allow("alerts:read"))):
    with tenant_tx(user.tenant_id) as conn:
        found = find_alerts(conn, user)
    return ok([a for a in found if (not type or a["type"] == type) and (not status or a["status"] == status)
               and (not before or not a["date"] or a["date"] <= before)])


@router.get("/dashboard")
def dashboard(user: Actor = Depends(allow("alerts:read"))):
    with tenant_tx(user.tenant_id) as conn:
        found = find_alerts(conn, user)
        result = {"alerts": {t: sum(a["type"] == t for a in found) for t in sorted({a["type"] for a in found})}}
        if user.can("orders:read") or user.can("fulfil:read"):
            result["orders"] = {r["state"]: r["n"] for r in rows(conn, "SELECT state, count(*) AS n FROM sales_order GROUP BY state")}
        if user.can("receivables:read"):
            result["receivables"] = one(conn, """SELECT coalesce(sum(outstanding), 0) AS outstanding,
                coalesce(sum(outstanding) FILTER (WHERE due_date < %s), 0) AS overdue FROM receivable""", (rules.today(conn),))
        if user.can("orders:read"):
            result["agents"] = one(conn, """
                SELECT count(*) AS runs, count(*) FILTER (WHERE status='failed') AS failed,
                  coalesce(sum(tokens_in + tokens_out), 0) AS tokens,
                  percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM finished_at - queued_at))
                    FILTER (WHERE status='succeeded') AS median_seconds
                FROM agent_run WHERE queued_at > now() - interval '30 days'""")
    return ok(result)


@router.post("/imports")
def import_csv(entity: str = Form(...), source_system: str = Form(..., min_length=1, max_length=60),
               commit: bool = Form(False), mapping: str = Form(""), file: UploadFile = File(...),
               user: Actor = Depends(allow("imports:write"))):
    data = file.file.read(5_000_001)
    if len(data) > 5_000_000:
        raise AppError(413, "file_too_large", "The file is over 5 MB.")
    try:
        chosen = json.loads(mapping) if mapping else None
        if chosen is not None and not (isinstance(chosen, dict) and all(isinstance(v, str) for v in chosen.values())):
            raise ValueError
    except ValueError:
        raise AppError(422, "bad_mapping", "The column mapping is not valid.") from None
    with tenant_tx(user.tenant_id) as conn:
        return ok(imports.run(conn, user, entity, source_system.strip(), file.filename or "upload.csv", data, chosen, commit))


@router.get("/imports")
def import_history(user: Actor = Depends(allow("imports:write"))):
    with tenant_tx(user.tenant_id) as conn:
        return ok(rows(conn, """SELECT r.id, c.source_system, c.entity, r.filename, r.created_at,
                                  r.result - 'errors' - 'conflicts' - 'mapping' AS result,
                                  jsonb_array_length(r.result->'errors') AS errors,
                                  jsonb_array_length(r.result->'conflicts') AS conflicts
                                FROM import_run r JOIN integration_connection c ON c.id=r.connection_id
                                ORDER BY r.created_at DESC LIMIT 50"""))


EXPORTS = {
    "orders": ("orders:read", """SELECT o.order_no, o.state, p.code AS customer_code, p.name AS customer, pr.sku,
                 l.requested_qty, l.allocated_qty, l.unit_price, l.gst_rate, o.created_at
               FROM sales_order o JOIN party p ON p.id=o.customer_id JOIN order_line l ON l.order_id=o.id
               JOIN product pr ON pr.id=l.product_id ORDER BY o.order_no, l.line_no"""),
    "stock": ("inventory:read", BATCHES.replace("b.id, b.product_id, ", "") + " ORDER BY p.sku, b.expiry"),
    "receivables": ("receivables:read", """SELECT r.invoice_no, p.code AS customer_code, p.name AS customer, r.invoice_date,
                      r.due_date, r.amount, r.outstanding FROM receivable r JOIN party p ON p.id=r.customer_id
                    ORDER BY r.due_date"""),
}


def _safe_cell(value):
    # Excel runs text that starts like a formula. Numbers are left alone.
    return "'" + value if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


@router.get("/exports/{name}.csv")
def export(name: Literal["orders", "stock", "receivables"],
           user: Actor = Depends(allow("orders:read", "inventory:read", "receivables:read"))):
    permission, query = EXPORTS[name]
    if not user.can(permission):
        raise AppError(403, "forbidden", "Your role does not allow this.")
    with tenant_tx(user.tenant_id) as conn:
        cursor = conn.execute(query)
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow([c.name for c in cursor.description])
        writer.writerows([_safe_cell(v) for v in row.values()] for row in cursor)
    return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})
