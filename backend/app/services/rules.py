"""Deterministic order checks: stock, FEFO allocation, licence and credit.

This is the only place these are worked out. Agents read the results; they
never compute them, and an approval runs the same function again on fresh data.
"""
import hashlib
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from ..db import one, rows
from ..errors import not_found
from ..jsonutil import dumps
from . import policy

PAISA = Decimal("0.01")
# Orders that already commit us to the customer but may not be invoiced yet.
COMMITTED = ("reserved", "picking", "exception", "dispatched")


def money(value) -> Decimal:
    return Decimal(value).quantize(PAISA, ROUND_HALF_UP)


def rupees(value) -> str:
    """Indian digit grouping: 1,25,000.00"""
    sign = "-" if value < 0 else ""
    whole, paise = f"{abs(money(value)):.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return f"{sign}₹{','.join([*groups, tail])}" + ("" if paise == "00" else f".{paise}")


def today(conn) -> date:
    zone = one(conn, "SELECT timezone FROM tenant")["timezone"]
    return datetime.now(ZoneInfo(zone)).date()


def line_value(qty: int, unit_price: Decimal, gst_rate: Decimal) -> Decimal:
    return money(qty * unit_price * (100 + gst_rate) / 100)


def allocate_fefo(batches: list[dict], wanted: int) -> list[dict]:
    """First expiry, first out. `batches` must already be eligible and sorted."""
    picks = []
    for batch in batches:
        take = min(wanted, batch["available"])
        if take > 0:
            picks.append({"batch_id": batch["id"], "batch_no": batch["batch_no"], "expiry": batch["expiry"], "qty": take})
            wanted -= take
    return picks


def _ref(kind: str, row_id, label: str) -> dict:
    return {"type": kind, "id": str(row_id), "label": label}


def _flag(code: str, severity: str, message: str, facts: dict, evidence: list[dict]) -> dict:
    """severity: block (cannot be approved), exception (needs a reason), notice."""
    return {"code": code, "severity": severity, "message": message, "facts": facts, "evidence": evidence}


def _stock(conn, order_id: UUID, rules: policy.PolicyRules, as_of: date, lock: bool) -> tuple[list, list]:
    lines = rows(conn, """SELECT l.id, l.line_no, l.requested_qty, l.unit_price, l.gst_rate, l.product_id,
                                 p.sku, p.name, p.strength, p.unit, p.controlled, p.active
                          FROM order_line l JOIN product p ON p.id = l.product_id
                          WHERE l.order_id=%s ORDER BY l.line_no""", (order_id,))
    # One fixed lock order over every batch of the order, so two approvals
    # that share products queue up instead of deadlocking.
    batches = rows(conn, """SELECT id, product_id, batch_no, expiry, status, on_hand - reserved AS available
                            FROM batch WHERE product_id = ANY(%s) ORDER BY id""" + (" FOR UPDATE" if lock else ""),
                   ([line["product_id"] for line in lines],))
    usable_from = as_of + timedelta(days=rules.min_shelf_life_days)
    result, flags = [], []
    for line in lines:
        eligible, excluded = [], []
        for batch in sorted((b for b in batches if b["product_id"] == line["product_id"] and b["available"] > 0),
                            key=lambda b: (b["expiry"], b["batch_no"])):
            reason = ("quarantined" if batch["status"] != "active"
                      else "expired" if batch["expiry"] <= as_of
                      else "short_shelf_life" if batch["expiry"] < usable_from else None)
            if reason:
                excluded.append({"batch_id": batch["id"], "batch_no": batch["batch_no"], "expiry": batch["expiry"],
                                 "available": batch["available"], "reason": reason})
            else:
                eligible.append(batch)
        available = sum(b["available"] for b in eligible)
        picks = allocate_fefo(eligible, line["requested_qty"]) if line["active"] else []
        proposed = sum(p["qty"] for p in picks)
        sku, short = line["sku"], line["requested_qty"] - proposed
        product_ref = _ref("product", line["product_id"], sku)
        result.append({
            "line_id": line["id"], "line_no": line["line_no"], "product_id": line["product_id"], "sku": sku,
            "name": line["name"], "strength": line["strength"], "unit": line["unit"],
            "requested": line["requested_qty"], "available": available, "proposed": proposed, "short": short,
            "unit_price": line["unit_price"], "gst_rate": line["gst_rate"],
            "value": line_value(proposed, line["unit_price"], line["gst_rate"]),
            "allocations": picks, "excluded_batches": excluded})
        if not line["active"]:
            flags.append(_flag("product_inactive", "exception", f"{sku} is no longer sold.", {"sku": sku}, [product_ref]))
        elif short:
            flags.append(_flag(
                "insufficient_stock", "exception",
                f"{sku}: {line['requested_qty']} ordered, {available} available, {short} short.",
                {"sku": sku, "requested": line["requested_qty"], "available": available, "short": short},
                [product_ref, *(_ref("batch", b["id"], b["batch_no"]) for b in eligible)]))
        if excluded and short:
            held = sum(b["available"] for b in excluded)
            flags.append(_flag(
                "stock_excluded", "notice",
                f"{sku}: {held} units not offered because they are expired, quarantined or too close to expiry.",
                {"sku": sku, "units": held},
                [_ref("batch", b["batch_id"], b["batch_no"]) for b in excluded]))
        near = [p for p in picks if p["expiry"] < as_of + timedelta(days=rules.near_expiry_days)]
        for pick in near:
            flags.append(_flag(
                "near_expiry", "notice", f"{sku}: batch {pick['batch_no']} expires on {pick['expiry']:%d %b %Y}.",
                {"sku": sku, "batch_no": pick["batch_no"], "expiry": pick["expiry"]},
                [_ref("batch", pick["batch_id"], pick["batch_no"])]))
        if line["controlled"]:
            flags.append(_flag("controlled_product", "exception", f"{sku} is marked as a controlled product.",
                               {"sku": sku}, [product_ref]))
    if not any(line["proposed"] for line in result):
        flags.append(_flag("nothing_to_allocate", "block", "No line on this order can be filled from usable stock.",
                           {}, [_ref("product", line["product_id"], line["sku"]) for line in result]))
    return result, flags


def _licence(customer: dict, rules: policy.PolicyRules, as_of: date) -> tuple[dict, list]:
    ref, code = [_ref("party", customer["id"], customer["code"])], customer["code"]
    expiry = customer["licence_expiry"]
    if customer["status"] == "on_hold":
        flags = [_flag("customer_on_hold", "block", f"{code} is on hold.", {"customer": code}, ref)]
    else:
        flags = []
    if not customer["licence_no"] or not expiry:
        status = "missing"
        flags.append(_flag("licence_missing", "block", f"{code} has no drug licence number and expiry on file.",
                           {"customer": code}, ref))
    elif expiry < as_of:
        status = "expired"
        flags.append(_flag("licence_expired", "block", f"{code}'s drug licence expired on {expiry:%d %b %Y}.",
                           {"customer": code, "expiry": expiry}, ref))
    elif expiry < as_of + timedelta(days=rules.licence_reminder_days):
        status = "expiring"
        flags.append(_flag("licence_expiring", "notice", f"{code}'s drug licence expires on {expiry:%d %b %Y}.",
                           {"customer": code, "expiry": expiry}, ref))
    else:
        status = "valid"
    return {"number": customer["licence_no"], "expiry": expiry, "status": status}, flags


def _credit(conn, customer: dict, order_id: UUID, order_value: Decimal, rules, as_of: date) -> tuple[dict, list]:
    open_invoices = rows(conn, """SELECT id, invoice_no, due_date, outstanding FROM receivable
                                  WHERE customer_id=%s AND outstanding > 0 ORDER BY due_date, invoice_no""",
                         (customer["id"],))
    committed = one(conn, """
        SELECT coalesce(sum(round(l.allocated_qty * l.unit_price * (100 + l.gst_rate) / 100, 2)), 0) AS value
        FROM sales_order o JOIN order_line l ON l.order_id = o.id
        WHERE o.customer_id=%s AND o.id<>%s AND o.state = ANY(%s)
          AND NOT EXISTS (SELECT 1 FROM invoice i WHERE i.order_id = o.id)""",
                    (customer["id"], order_id, list(COMMITTED)))["value"]
    late = [i for i in open_invoices if i["due_date"] < as_of]
    outstanding = sum((i["outstanding"] for i in open_invoices), Decimal(0))
    overdue = sum((i["outstanding"] for i in late), Decimal(0))
    exposure, limit = outstanding + committed + order_value, customer["credit_limit"]
    flags, code = [], customer["code"]
    if overdue > rules.overdue_tolerance:
        flags.append(_flag("overdue_balance", "exception",
                           f"{code} has {rupees(overdue)} overdue across {len(late)} invoice{'s' * (len(late) != 1)}.",
                           {"customer": code, "overdue": money(overdue), "invoices": len(late)},
                           [_ref("invoice", i["id"], i["invoice_no"]) for i in late]))
    if exposure > limit:
        flags.append(_flag("credit_limit_exceeded", "exception",
                           f"This order takes {code} to {rupees(exposure)}, over the {rupees(limit)} credit limit.",
                           {"customer": code, "exposure": money(exposure), "limit": money(limit)},
                           [_ref("party", customer["id"], code),
                            *(_ref("invoice", i["id"], i["invoice_no"]) for i in open_invoices)]))
    return {"terms_days": customer["payment_terms_days"], "credit_limit": limit, "outstanding": money(outstanding),
            "overdue": money(overdue), "committed_orders": money(committed), "order_value": money(order_value),
            "exposure_after": money(exposure), "overdue_invoices": late}, flags


CREDIT_FLAGS = {"overdue_balance", "credit_limit_exceeded"}


def required_approvers(flags: list[dict], rules: policy.PolicyRules) -> list[str]:
    """Roles that may approve. With several exceptions, a role must be allowed for every one."""
    codes = {f["code"] for f in flags if f["severity"] == "exception"}
    allowed = set(rules.approvers_clean) if not codes else {"owner", "operations", "finance"}
    if codes & CREDIT_FLAGS:
        allowed &= set(rules.approvers_credit)
    if codes & {"insufficient_stock", "product_inactive"}:
        allowed &= set(rules.approvers_partial)
    if "controlled_product" in codes:
        allowed &= set(rules.approvers_controlled)
    # The owner is the fallback when a tenant's lists do not overlap.
    return sorted(allowed) or ["owner"]


def assess(conn, order_id: UUID, *, lock: bool = False) -> dict:
    """Everything the approver needs, computed from current records.

    With lock=True the customer and batch rows stay locked until the caller's
    transaction ends, so what was checked is what gets reserved.
    """
    order = one(conn, "SELECT id, order_no, customer_id FROM sales_order WHERE id=%s", (order_id,))
    if not order:
        raise not_found("Order")
    customer = one(conn, "SELECT * FROM party WHERE id=%s" + (" FOR UPDATE" if lock else ""), (order["customer_id"],))
    version, rules = policy.current(conn)
    as_of = today(conn)
    lines, stock_flags = _stock(conn, order_id, rules, as_of, lock)
    licence, licence_flags = _licence(customer, rules, as_of)
    order_value = sum((line["value"] for line in lines), Decimal(0))
    credit, credit_flags = _credit(conn, customer, order_id, order_value, rules, as_of)
    flags = licence_flags + stock_flags + credit_flags
    if any(f["severity"] == "block" for f in flags):
        action = "manual_review"
    elif any(line["short"] for line in lines):
        action = "reserve_partial"
    else:
        action = "reserve_full"
    # Changes exactly when something the approver relied on changes.
    basis = [version, action, [[line["line_id"], line["allocations"]] for line in lines],
             [[f["code"], f["facts"]] for f in flags]]
    return {
        "order_id": order_id, "order_no": order["order_no"], "as_of": as_of, "policy_version": version,
        "customer": {"id": customer["id"], "code": customer["code"], "name": customer["name"]},
        "action": action, "lines": lines, "licence": licence, "credit": credit, "flags": flags,
        "required_roles": required_approvers(flags, rules), "order_value": money(order_value),
        "expiry_minutes": rules.approval_expiry_minutes,
        "fingerprint": hashlib.sha256(dumps(basis).encode()).hexdigest()}
