"""Read-only ERP adapter: CSV in, canonical records out, nothing written back.

Importing the same file twice changes nothing the second time. Stock, credit
terms and invoice amounts that disagree with PharmaFlow are reported as
conflicts and never overwritten, because the ERP extract may be the older one.
"""
import csv
import io
import re
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from pydantic import ValidationError

from ..context import Actor
from ..db import one
from ..errors import AppError
from ..jsonutil import jsonb
from . import audit, inventory, masters, receivables

MAX_ROWS = 5000
# canonical field -> (required, header names recognised without a mapping)
FIELDS = {
    "products": {"sku": (True, "item code,product code"), "name": (True, "item name,product name,description"),
                 "formulation": (False, "form,type"), "strength": (False, ""), "unit": (False, "uom,pack"),
                 "hsn": (False, "hsn code"), "gst_rate": (False, "gst,gst %,tax rate"),
                 "unit_price": (True, "rate,price,ptr"), "reorder_level": (False, "min stock,minimum stock"),
                 "controlled": (False, "")},
    "customers": {"code": (True, "party code,customer code"), "name": (True, "party name,customer name"),
                  "phone": (False, "mobile"), "gstin": (False, "gst no,gst number"),
                  "licence_no": (False, "drug licence,dl no,license no"),
                  "licence_expiry": (False, "dl expiry,license expiry,licence valid to"),
                  "payment_terms_days": (False, "credit days,terms"), "credit_limit": (False, "")},
    "batches": {"sku": (True, "item code,product code"), "batch_no": (True, "batch,batch number,lot"),
                "expiry": (True, "exp,exp date,expiry date"), "quantity": (True, "qty,stock,closing stock")},
    "invoices": {"invoice_no": (True, "bill no,invoice number"), "customer_code": (True, "party code,customer code"),
                 "invoice_date": (True, "bill date,date"), "due_date": (False, ""),
                 "amount": (True, "bill amount,invoice amount,total"),
                 "outstanding": (False, "balance,pending amount")},
}


class RowError(Exception):
    def __init__(self, column: str, reason: str):
        self.column, self.reason = column, reason


def _norm(header: str) -> str:
    return re.sub(r"[\s_]+", " ", header.strip().lower())


def suggest_mapping(entity: str, headers: list[str]) -> dict[str, str]:
    by_name = {_norm(h): h for h in headers}
    mapping = {}
    for field, (_, aliases) in FIELDS[entity].items():
        for name in [_norm(field), *filter(None, aliases.split(","))]:
            if name in by_name:
                mapping[field] = by_name[name]
                break
    return mapping


def _date(value: str, column: str) -> date:
    for pattern in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d-%b-%Y", "%d %b %Y"):
        try:
            return datetime.strptime(value, pattern).date()
        except ValueError:
            pass
    raise RowError(column, f"'{value[:40]}' is not a date. Use YYYY-MM-DD or DD/MM/YYYY.")


def _decimal(value: str, column: str) -> Decimal:
    try:
        number = Decimal(re.sub(r"[₹,\s]", "", value))
    except InvalidOperation:
        raise RowError(column, f"'{value[:40]}' is not a number.") from None
    if not number.is_finite() or number != number.quantize(Decimal("0.01")):
        raise RowError(column, "Use at most two decimal places.")
    return number


def _int(value: str, column: str) -> int:
    number = _decimal(value, column)
    if number != number.to_integral_value():
        raise RowError(column, f"'{value[:40]}' is not a whole number.")
    return int(number)


def _parse(file: bytes, entity: str, mapping: dict[str, str] | None) -> tuple[dict, list[dict]]:
    try:
        text = file.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise AppError(422, "bad_file", "The file is not UTF-8 text. In Excel, save it as 'CSV UTF-8'.") from None
    reader = csv.DictReader(io.StringIO(text))
    headers = [h for h in reader.fieldnames or [] if h]
    mapping = {k: v for k, v in (mapping or suggest_mapping(entity, headers)).items() if v}
    unknown = [f for f in mapping if f not in FIELDS[entity]] + [h for h in mapping.values() if h not in headers]
    missing = [f for f, (required, _) in FIELDS[entity].items() if required and f not in mapping]
    if unknown or missing:
        raise AppError(422, "bad_mapping", "Match these columns first: " + ", ".join(missing or unknown),
                       {"missing": missing, "unknown": unknown, "headers": headers, "mapping": mapping,
                        "fields": {f: r for f, (r, _) in FIELDS[entity].items()}})
    records = []
    try:
        for row in reader:
            records.append({f: (row.get(h) or "").strip() for f, h in mapping.items()})
            if len(records) > MAX_ROWS:
                raise AppError(422, "too_many_rows", f"Import at most {MAX_ROWS} rows at a time.")
    except csv.Error:
        raise AppError(422, "bad_file", "The file is not valid CSV.") from None
    return mapping, records


def _model(model, values: dict):
    try:
        return model(**values)
    except ValidationError as exc:
        first = exc.errors()[0]
        raise RowError(str(first["loc"][0]) if first["loc"] else "row", masters.explain(first)) from None


def _required(record: dict, entity: str) -> None:
    for field, (required, _) in FIELDS[entity].items():
        if required and not record.get(field):
            raise RowError(field, "This value is missing.")


def _product(conn, actor, r) -> str:
    values = {k: v for k, v in r.items() if v != ""}
    for key in ("gst_rate", "unit_price"):
        if key in values:
            values[key] = _decimal(values[key], key)
    if "reorder_level" in values:
        values["reorder_level"] = _int(values["reorder_level"], "reorder_level")
    if "controlled" in values:
        if values["controlled"].lower() not in ("yes", "no", "true", "false", "1", "0"):
            raise RowError("controlled", "Use yes or no.")
        values["controlled"] = values["controlled"].lower() in ("yes", "true", "1")
    existing = one(conn, "SELECT * FROM product WHERE sku=%s", (values["sku"],))
    if existing:  # columns the file lacks keep their current values
        values = {**{k: existing[k] for k in masters.ProductIn.model_fields}, **values}
    saved = masters.save_product(conn, actor, _model(masters.ProductIn, values), existing and existing["id"])
    return "created" if not existing else "updated" if saved["changed"] else "unchanged"


def _customer(conn, actor, r, conflicts) -> str:
    values = {k: v for k, v in r.items() if v != ""}
    if "licence_expiry" in values:
        values["licence_expiry"] = _date(values["licence_expiry"], "licence_expiry")
    if "credit_limit" in values:
        values["credit_limit"] = _decimal(values["credit_limit"], "credit_limit")
    if "payment_terms_days" in values:
        values["payment_terms_days"] = _int(values["payment_terms_days"], "payment_terms_days")
    existing = one(conn, "SELECT * FROM party WHERE kind='customer' AND code=%s", (values["code"],))
    if existing:
        values = {**{k: existing[k] for k in masters.PartyIn.model_fields}, **values}
    for field in sorted(masters.CREDIT_FIELDS):
        if field not in values:
            continue
        held = existing[field] if existing else masters.PartyIn.model_fields[field].default
        if values[field] != held and (existing or not actor.can("credit:write")):
            conflicts.append(f"{field}: file has {values[field]}, kept {held}. The owner sets this on the customer.")
            values[field] = held
    saved = masters.save_party(conn, actor, _model(masters.PartyIn, values), existing and existing["id"])
    return "created" if not existing else "updated" if saved["changed"] else "unchanged"


def _batch(conn, actor, r, conflicts) -> str:
    product = one(conn, "SELECT id FROM product WHERE sku=%s", (r["sku"],))
    if not product:
        raise RowError("sku", f"Product {r['sku'][:40]} does not exist. Import products first.")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,39}", r["batch_no"]):
        raise RowError("batch_no", "Use letters, digits and . _ / - only.")
    expiry, qty = _date(r["expiry"], "expiry"), _int(r["quantity"], "quantity")
    if not 0 <= qty <= 10_000_000:
        raise RowError("quantity", "Quantity must be zero or more.")
    existing = one(conn, "SELECT expiry, on_hand FROM batch WHERE product_id=%s AND batch_no=%s",
                   (product["id"], r["batch_no"]))
    if existing:
        if existing["expiry"] != expiry:
            conflicts.append(f"expiry: file has {expiry}, kept {existing['expiry']}.")
        if existing["on_hand"] != qty:
            conflicts.append(f"quantity: file has {qty}, PharmaFlow has {existing['on_hand']}. Count it and adjust the batch.")
        return "unchanged"
    if qty == 0:
        return "unchanged"
    inventory.receive(conn, actor, product["id"], r["batch_no"], expiry, qty, "Opening stock from import", kind="import")
    return "created"


def _invoice(conn, actor, r, conflicts) -> str:
    customer = one(conn, "SELECT id FROM party WHERE kind='customer' AND code=%s", (r["customer_code"],))
    if not customer:
        raise RowError("customer_code", f"Customer {r['customer_code'][:40]} does not exist. Import customers first.")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,39}", r["invoice_no"]):
        raise RowError("invoice_no", "Use letters, digits and . _ / - only.")
    amount = _decimal(r["amount"], "amount")
    outstanding = _decimal(r["outstanding"], "outstanding") if r.get("outstanding") else amount
    if amount <= 0 or not 0 <= outstanding <= amount:
        raise RowError("amount", "The amount must be above zero and the balance between zero and the amount.")
    issued = _date(r["invoice_date"], "invoice_date")
    due = _date(r["due_date"], "due_date") if r.get("due_date") else None
    existing = one(conn, "SELECT id, customer_id, amount, outstanding FROM receivable WHERE invoice_no=%s", (r["invoice_no"],))
    if existing:
        if existing["customer_id"] != customer["id"]:
            conflicts.append("customer_code: this invoice is recorded against another customer.")
        if existing["amount"] != amount:
            conflicts.append(f"amount: file has {amount}, kept {existing['amount']}.")
        elif existing["outstanding"] != outstanding:
            conflicts.append(f"outstanding: file has {outstanding}, PharmaFlow has {existing['outstanding']}. "
                             "Record the payment if one is missing.")
        return "unchanged"
    try:
        _, invoice = receivables.add_invoice(conn, actor, customer_id=customer["id"], invoice_no=r["invoice_no"],
                                             invoice_date=issued, due_date=due, amount=amount, source="import")
    except AppError as exc:
        raise RowError("due_date", exc.message) from None
    if outstanding < amount:
        receivables.add_entry(conn, actor, invoice["id"], "import", amount - outstanding, "Paid before import")
    return "created"


def run(conn, actor: Actor, entity: str, source_system: str, filename: str, file: bytes,
        mapping: dict[str, str] | None, commit: bool) -> dict:
    if entity not in FIELDS:
        raise AppError(422, "bad_entity", "Choose products, customers, batches or invoices.")
    if mapping is None:
        saved = one(conn, "SELECT mapping FROM integration_connection WHERE source_system=%s AND entity=%s",
                    (source_system, entity))
        mapping = saved and saved["mapping"]
    mapping, records = _parse(file, entity, mapping)
    result = {"entity": entity, "rows": len(records), "created": 0, "updated": 0, "unchanged": 0,
              "errors": [], "conflicts": [], "mapping": mapping, "committed": commit}
    handler = {"products": lambda c, a, r, _: _product(c, a, r), "customers": _customer,
               "batches": _batch, "invoices": _invoice}[entity]

    class DryRun(Exception):
        pass

    try:
        with conn.transaction():  # a dry run does the real work, then rolls it back
            for number, record in enumerate(records, 2):  # row 1 is the header
                conflicts: list[str] = []
                try:
                    with conn.transaction():
                        _required(record, entity)
                        result[handler(conn, actor, record, conflicts)] += 1
                except RowError as exc:
                    result["errors"].append({"row": number, "column": mapping.get(exc.column, exc.column),
                                             "reason": exc.reason})
                    continue
                result["conflicts"] += [{"row": number, "reason": c} for c in conflicts]
            if not commit:
                raise DryRun
    except DryRun:
        return result
    connection = one(conn, """
        INSERT INTO integration_connection (tenant_id, source_system, entity, mapping, sync_watermark)
        VALUES (%s,%s,%s,%s,%s) ON CONFLICT (tenant_id, source_system, entity)
        DO UPDATE SET mapping=EXCLUDED.mapping, sync_watermark=EXCLUDED.sync_watermark RETURNING id""",
                     (actor.tenant_id, source_system, entity, jsonb(mapping), datetime.now(UTC)))
    run_id = uuid4()
    conn.execute("""INSERT INTO import_run (id, tenant_id, connection_id, filename, result, actor_id)
                    VALUES (%s,%s,%s,%s,%s,%s)""",
                 (run_id, actor.tenant_id, connection["id"], filename[:200], jsonb(result), actor.id))
    audit.record(conn, actor, "import.completed", "integration", run_id, after={
        "entity": entity, "source_system": source_system,
        **{k: result[k] for k in ("rows", "created", "updated", "unchanged")},
        "errors": len(result["errors"]), "conflicts": len(result["conflicts"])})
    return result
