"""FR-04, FR-08: no overselling, no duplicates, nothing half done."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg
import pytest

from app.services import audit


def together(jobs):
    with ThreadPoolExecutor(len(jobs)) as pool:
        return [f.result() for f in [pool.submit(job) for job in jobs]]


def test_parallel_approvals_cannot_oversell(tenant):
    """Twelve orders of 40 against 220 available. Each was proposed while all the stock was free."""
    orders = [tenant.proposed({"PCM-500": 40}) for _ in range(12)]
    tenant.as_("owner")

    def approve(order):
        for _ in range(30):  # approve, and approve again after each refresh
            reply = tenant.decide(order, reason="Partial is fine")
            if reply.status_code != 409:
                return reply.status_code
            order = tenant.get(order["id"])
        return "gave up"

    results = together([lambda o=o: approve(o) for o in orders])
    assert set(results) <= {200, 422}, results  # 422: nothing left, sent to manual review
    stock = tenant.stock("PCM-500")
    assert stock["reserved"] == 220
    for batch in tenant.sql("SELECT on_hand, reserved FROM batch"):
        assert 0 <= batch["reserved"] <= batch["on_hand"]
    assert tenant.as_("owner").get("/api/stock/reconciliation").json() == {"differences": []}


def test_parallel_retries_create_one_order(tenant):
    tenant.as_("operations")
    key = uuid4().hex
    replies = together([lambda: tenant.order({"PCM-500": 5}, key=key)] * 10)
    assert {r.status_code for r in replies} == {201}
    assert len({r.json()["id"] for r in replies}) == 1
    assert tenant.sql("SELECT count(*) AS n FROM sales_order")[0]["n"] == 1


def test_parallel_retries_approve_once(tenant):
    order = tenant.proposed({"PCM-500": 50})
    tenant.as_("owner")
    key = uuid4().hex
    replies = together([lambda: tenant.decide(order, key=key)] * 8)
    assert {r.status_code for r in replies} == {200}
    assert tenant.stock("PCM-500")["reserved"] == 50


def test_two_approvers_at_once_reserve_once(tenant):
    order = tenant.proposed({"PCM-500": 50})
    tenant.as_("owner"), tenant.as_("operations")
    replies = together([lambda: tenant.decide(order), lambda: tenant.decide(order, role="operations")])
    assert sorted(r.status_code for r in replies) == [200, 409]
    assert tenant.stock("PCM-500")["reserved"] == 50


def test_a_key_cannot_be_reused_for_something_else(tenant):
    key = uuid4().hex
    assert tenant.order({"PCM-500": 5}, key=key).status_code == 201
    assert tenant.order({"PCM-500": 6}, key=key).json()["error"]["code"] == "idempotency_key_reused"


def test_a_failure_halfway_undoes_everything(tenant, monkeypatch):
    order = tenant.proposed({"PCM-500": 100})
    real = audit.record

    def broken(conn, actor, action, *args, **kwargs):
        if action == "order.approved":  # after the reservations are written
            raise RuntimeError("disk full")
        return real(conn, actor, action, *args, **kwargs)

    key = uuid4().hex
    monkeypatch.setattr(audit, "record", broken)
    assert tenant.decide(order, key=key).status_code == 500
    monkeypatch.undo()
    assert tenant.stock("PCM-500")["reserved"] == 0
    assert tenant.get(order["id"])["state"] == "awaiting_approval"
    assert tenant.decide(order, key=key).status_code == 200  # the same key works, since nothing happened


def test_the_database_itself_refuses_to_oversell(tenant):
    batch = tenant.sql("SELECT id, product_id FROM batch WHERE batch_no='P2401'")[0]
    order = tenant.proposed({"PCM-500": 1})
    with pytest.raises(psycopg.errors.CheckViolation):
        tenant.sql("""INSERT INTO reservation (tenant_id, order_id, line_id, batch_id, product_id, qty)
                      VALUES (%s,%s,%s,%s,%s,81)""",
                   (tenant.id, order["id"], order["lines"][0]["id"], batch["id"], batch["product_id"]))
