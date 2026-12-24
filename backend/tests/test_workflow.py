"""FR-02 to FR-09: the order-to-fulfilment workflow and its exceptions."""
from datetime import date, timedelta

import pytest
from tests.conftest import idem


def flags(order):
    return {f["code"] for f in order["recommendations"][0]["assessment"]["flags"]}


def picks(order):
    return [(p["batch_no"], p["qty"]) for line in order["recommendations"][0]["assessment"]["lines"] for p in line["allocations"]]


def test_prd_example(tenant):
    """300 ordered, 220 available, ₹25,000 overdue: propose a partial fill, flag credit, wait."""
    order = tenant.proposed({"PCM-500": 300}, customer="CUST-01")
    rec = order["recommendations"][0]
    assert (order["state"], rec["source"], rec["action"]) == ("awaiting_approval", "agent", "reserve_partial")
    assert {"insufficient_stock", "overdue_balance"} <= flags(order)
    assert rec["assessment"]["credit"]["overdue"] == "25000.00"
    assert picks(order) == [("P2401", 80), ("P2407", 140)]  # earliest expiry first; P2310 is too close to expiry
    assert tenant.stock("PCM-500")["reserved"] == 0  # nothing happens until a person decides
    assert rec["assessment"]["required_roles"] == ["owner"]
    assert tenant.decide(order, role="operations", reason="ship it").status_code == 403
    assert tenant.decide(order).json()["error"]["code"] == "reason_required"
    assert tenant.decide(order, reason="Payment promised").status_code == 200
    assert tenant.stock("PCM-500")["reserved"] == 220
    trail = [e["action"] for e in tenant.get(order["id"])["timeline"]]
    assert trail == ["order.created", "recommendation.created", "order.approved"]


def test_pick_and_dispatch_moves_stock_through_the_ledger(tenant):
    order = tenant.proposed({"PCM-500": 100})
    assert tenant.decide(order, role="operations").status_code == 200
    warehouse = tenant.as_("warehouse")
    path = f"/api/fulfilment/{order['id']}"
    assert warehouse.post(f"{path}/dispatch", headers=idem()).status_code == 409  # not picked yet
    assert warehouse.post(f"{path}/pick").status_code == 200
    key = idem()
    assert warehouse.post(f"{path}/dispatch", headers=key).status_code == 200
    assert warehouse.post(f"{path}/dispatch", headers=key).status_code == 200  # a retry, not a second dispatch
    moves = tenant.sql("SELECT qty, kind, reason, actor_id, product_id, batch_id FROM stock_movement WHERE kind='dispatch' ORDER BY qty")
    assert [m["qty"] for m in moves] == [-80, -20]
    assert all(m["reason"] and m["actor_id"] and m["product_id"] and m["batch_id"] for m in moves)
    stock = tenant.stock("PCM-500")
    assert (stock["on_hand"], stock["reserved"]) == (155, 0)
    assert warehouse.get("/api/stock/reconciliation").json() == {"differences": []}


@pytest.mark.parametrize(("lines", "reason"), [
    ([], "Add at least one product."),
    ([("PCM-500", 0)], "Quantity must be between 1 and 1,000,000."),
    ([("PCM-500", -5)], "Quantity must be between 1 and 1,000,000."),
    ([("PCM-500", 1), ("PCM-500", 2)], "PCM-500 is on the order twice. Combine the lines."),
])
def test_bad_orders_are_refused_with_a_reason(tenant, lines, reason):
    reply = tenant.as_("operations").post("/api/orders", headers=idem(), json={
        "customer_id": str(tenant.customers["CUST-02"]),
        "lines": [{"product_id": str(tenant.products[s]), "qty": q} for s, q in lines]})
    assert reply.status_code == 422
    assert reply.json()["error"]["message"] == reason


def test_an_expired_licence_blocks_until_it_is_fixed(tenant):
    order = tenant.proposed({"PCM-500": 10}, customer="CUST-03")
    assert order["state"] == "manual_review"
    assert "licence_expired" in flags(order)
    assert tenant.decide(order, reason="let it through").json()["error"]["code"] == "manual_review"
    assert [o["id"] for o in tenant.as_("owner").get("/api/exceptions").json()] == [order["id"]]
    tenant.owner_sql("UPDATE party SET licence_expiry=%s WHERE code='CUST-03'", (date.today() + timedelta(days=300),))
    tenant.as_("operations").post(f"/api/orders/{order['id']}/review", json={"mode": "rules"})
    assert tenant.decide(tenant.get(order["id"])).status_code == 200


def test_expired_and_quarantined_batches_are_never_offered(tenant):
    batches = {b["batch_no"]: b["id"] for b in tenant.as_("owner").get("/api/batches").json()}
    tenant.owner_sql("UPDATE batch SET expiry=%s WHERE batch_no='P2401'", (date.today() - timedelta(days=1),))
    tenant.as_("warehouse").put(f"/api/batches/{batches['P2407']}/status", json={"status": "quarantined", "reason": "Recall notice"})
    order = tenant.proposed({"PCM-500": 10})
    assert picks(order) == []
    assert order["state"] == "manual_review"
    excluded = order["recommendations"][0]["assessment"]["lines"][0]["excluded_batches"]
    assert {b["batch_no"]: b["reason"] for b in excluded} == {
        "P2401": "expired", "P2310": "short_shelf_life", "P2407": "quarantined"}


def test_an_approval_on_changed_stock_is_refused_and_refreshed(tenant):
    order = tenant.proposed({"PCM-500": 100})
    batch = next(b["id"] for b in tenant.as_("owner").get("/api/batches").json() if b["batch_no"] == "P2401")
    tenant.as_("warehouse").post(f"/api/batches/{batch}/adjustments", headers=idem(), json={"qty": -30, "reason": "Damaged in store"})
    reply = tenant.decide(order)
    assert (reply.status_code, reply.json()["error"]["code"]) == (409, "stale")
    assert tenant.stock("PCM-500")["reserved"] == 0
    fresh = tenant.get(order["id"])
    assert fresh["recommendations"][0]["id"] == reply.json()["error"]["details"]["recommendation_id"]
    assert picks(fresh) == [("P2401", 50), ("P2407", 50)]
    assert tenant.decide(order).json()["error"]["code"] == "not_open"
    assert tenant.decide(fresh).status_code == 200


def test_an_approval_is_refused_when_credit_or_policy_changed(tenant):
    order = tenant.proposed({"PCM-500": 10})
    tenant.as_("finance").post("/api/invoices", headers=idem(), json={
        "customer_id": str(tenant.customers["CUST-02"]), "invoice_no": "INV-LATE", "amount": "500",
        "invoice_date": str(date.today() - timedelta(days=90))})
    assert tenant.decide(order).json()["error"]["code"] == "stale"
    assert "overdue_balance" in flags(tenant.get(order["id"]))
    other = tenant.proposed({"CTZ-10": 10}, customer="CUST-02")
    rules = tenant.as_("admin").get("/api/policy").json()["rules"]
    assert tenant.as_("admin").put("/api/policy", json={**rules, "overdue_tolerance": 1000}).json() == {"version": 2}
    assert tenant.decide(other, reason="ok to go").json()["error"]["code"] == "stale"


def test_an_expired_request_is_refused(tenant):
    order = tenant.proposed({"PCM-500": 10})
    tenant.owner_sql("UPDATE recommendation SET expires_at=now() - interval '1 minute' WHERE order_id=%s", (order["id"],))
    assert "expired" in tenant.decide(order).json()["error"]["message"]


def test_people_cannot_approve_exceptions_on_their_own_orders(tenant):
    order = tenant.proposed({"PCM-500": 300}, role="owner")
    assert tenant.decide(order, reason="I say so").json()["error"]["code"] == "self_approval"
    clean = tenant.proposed({"CTZ-10": 5}, role="owner")
    assert tenant.decide(clean).status_code == 200


def test_controlled_products_need_the_owner(tenant):
    order = tenant.proposed({"ALP-05": 5})
    assert "controlled_product" in flags(order)
    assert tenant.decide(order, role="operations", reason="routine").status_code == 403
    assert tenant.decide(order, role="owner", reason="Register checked").status_code == 200


def test_an_approver_can_reduce_but_not_raise(tenant):
    order = tenant.proposed({"PCM-500": 100})
    line = order["lines"][0]["id"]
    assert tenant.decide(order, quantities={line: 101}).json()["error"]["code"] == "invalid_edit"
    assert tenant.decide(order, quantities={line: 0}).json()["error"]["code"] == "invalid_edit"
    assert tenant.decide(order, quantities={line: 90}).status_code == 200
    after = tenant.get(order["id"])
    assert after["recommendations"][0]["decision"] == "edited"
    assert sorted((r["batch_no"], r["qty"]) for r in after["reservations"]) == [("P2401", 80), ("P2407", 10)]


def test_reject_needs_a_reason_and_reserves_nothing(tenant):
    order = tenant.proposed({"PCM-500": 10})
    assert tenant.decide(order, decision="reject").status_code == 422
    assert tenant.decide(order, decision="reject", reason="Duplicate of a phone order").json()["state"] == "rejected"
    assert tenant.stock("PCM-500")["reserved"] == 0


def test_a_failed_pick_surfaces_and_returns_stock_when_reopened(tenant):
    order = tenant.proposed({"PCM-500": 50})
    tenant.decide(order)
    warehouse, ops = tenant.as_("warehouse"), tenant.as_("operations")
    warehouse.post(f"/api/fulfilment/{order['id']}/pick")
    warehouse.post(f"/api/fulfilment/{order['id']}/problem", json={"reason": "Carton crushed"})
    stuck = ops.get("/api/exceptions").json()
    assert [(o["id"], o["exception_reason"]) for o in stuck] == [(order["id"], "Carton crushed")]
    assert tenant.stock("PCM-500")["reserved"] == 50
    ops.post(f"/api/orders/{order['id']}/reopen")
    assert tenant.stock("PCM-500")["reserved"] == 0
    assert tenant.get(order["id"])["state"] == "pending_review"


def test_dispatch_checks_licence_and_batch_again(tenant):
    order = tenant.proposed({"PCM-500": 10})
    tenant.decide(order)
    warehouse = tenant.as_("warehouse")
    warehouse.post(f"/api/fulfilment/{order['id']}/pick")
    batch = tenant.sql("SELECT batch_id FROM reservation WHERE order_id=%s", (order["id"],))[0]["batch_id"]
    warehouse.put(f"/api/batches/{batch}/status", json={"status": "quarantined", "reason": "Recall notice"})
    reply = warehouse.post(f"/api/fulfilment/{order['id']}/dispatch", headers=idem())
    assert reply.json()["error"]["code"] == "dispatch_blocked"
    assert tenant.stock("PCM-500")["on_hand"] == 255


def test_credit_counts_reserved_orders_that_are_not_invoiced(tenant):
    first = tenant.proposed({"AMX-250": 500})  # 500 x 62 + 5% = 32,550
    assert first["recommendations"][0]["assessment"]["order_value"] == "32550.00"
    tenant.decide(first)
    second = tenant.proposed({"CTZ-10": 600})  # 8,946 more; with 8,200 invoiced that is 49,696
    credit = second["recommendations"][0]["assessment"]["credit"]
    assert (credit["committed_orders"], credit["exposure_after"]) == ("32550.00", "49696.00")
    assert "credit_limit_exceeded" not in flags(second)
    third = tenant.proposed({"PCM-500": 100})
    tenant.decide(second)
    assert tenant.decide(third).json()["error"]["code"] == "stale"
    assert "credit_limit_exceeded" in flags(tenant.get(third["id"]))


def test_payments_reduce_the_balance_and_cannot_overpay(tenant):
    finance = tenant.as_("finance")
    invoice = next(i for i in finance.get("/api/invoices?status=overdue").json() if i["invoice_no"] == "INV-1001")
    path = f"/api/invoices/{invoice['id']}/entries"
    assert finance.post(path, headers=idem(), json={"kind": "payment", "amount": "5000.50"}).json()["outstanding"] == "9999.50"
    assert finance.post(path, headers=idem(), json={"kind": "payment", "amount": "9999.51"}).json()["error"]["code"] == "overpaid"


def test_alerts_filter_by_type_status_and_date(tenant):
    owner = tenant.as_("owner")
    assert {a["type"] for a in owner.get("/api/alerts").json()} == {"near_expiry", "low_stock", "overdue", "licence"}
    overdue = owner.get("/api/alerts?type=overdue").json()
    assert len(overdue) == 2
    first = min(a["date"] for a in overdue)
    assert len(owner.get(f"/api/alerts?type=overdue&before={first}").json()) == 1
    assert [a["subject"] for a in owner.get("/api/alerts?type=licence&status=expired").json()] == ["CUST-03"]
    assert {a["type"] for a in tenant.as_("warehouse").get("/api/alerts").json()} == {"near_expiry", "low_stock"}


def test_cancelling_a_reserved_order_returns_its_stock(tenant):
    order = tenant.proposed({"PCM-500": 50})
    tenant.decide(order)
    assert tenant.as_("operations").post(f"/api/orders/{order['id']}/cancel", json={"reason": "Customer called"}).status_code == 200
    assert tenant.stock("PCM-500")["reserved"] == 0
