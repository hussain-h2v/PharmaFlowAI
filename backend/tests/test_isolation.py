"""FR-01, FR-09: tenants, roles and the append-only trail."""
import psycopg
import pytest
from tests.conftest import idem, work

from app.auth import issue_agent_token
from app.db import system_tx

TABLES = """SELECT c.table_name FROM information_schema.columns c JOIN information_schema.tables t USING (table_schema, table_name)
            WHERE table_schema='public' AND column_name='tenant_id' AND table_type='BASE TABLE'
            AND table_name NOT IN ('tenant_directory','agent_job')"""


def test_database_hides_rows_without_a_tenant_and_from_other_tenants(tenant, other):
    order = tenant.proposed({"PCM-500": 10})
    tenant.decide(order)
    with system_tx() as conn:
        tables = [r["table_name"] for r in conn.execute(TABLES)]
        assert len(tables) > 20
        for table in tables:
            assert conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"] == 0, table
    for table in tables:
        rows = other.sql(f"SELECT DISTINCT tenant_id FROM {table}")
        assert {r["tenant_id"] for r in rows} <= {other.id}, table


def test_database_refuses_writes_into_another_tenant(tenant, other):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        tenant.sql("INSERT INTO warehouse (tenant_id, code, name) VALUES (%s,'X','X')", (other.id,))
    # Row security does not cover foreign key checks, so the keys themselves carry the tenant.
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        tenant.sql("""INSERT INTO invoice (tenant_id, customer_id, invoice_no, invoice_date, due_date, amount)
                      VALUES (%s,%s,'X-1',now(),now(),1)""", (tenant.id, other.customers["CUST-01"]))


def test_api_role_cannot_bypass_isolation(server):
    with system_tx() as conn:
        role = conn.execute("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname=current_user").fetchone()
    assert role == {"rolsuper": False, "rolbypassrls": False}


def test_api_answers_not_found_for_another_tenants_records(tenant, other):
    order = tenant.proposed({"PCM-500": 10})
    batch = tenant.as_("owner").get("/api/batches").json()[0]["id"]
    invoice = tenant.as_("owner").get("/api/invoices").json()[0]["id"]
    intruder = other.as_("owner")
    assert intruder.get(f"/api/orders/{order['id']}").status_code == 404
    assert other.decide(order).status_code == 404
    assert intruder.post(f"/api/orders/{order['id']}/cancel", json={"reason": "mine now"}).status_code == 404
    assert intruder.post(f"/api/batches/{batch}/adjustments", headers=idem(), json={"qty": 5, "reason": "mine now"}).status_code == 404
    assert intruder.get(f"/api/batches/{batch}/movements").json() == []
    assert intruder.post(f"/api/invoices/{invoice}/entries", headers=idem(), json={"kind": "payment", "amount": "1"}).status_code == 404
    reply = intruder.post("/api/orders", headers=idem(), json={
        "customer_id": str(tenant.customers["CUST-01"]), "lines": [{"product_id": str(tenant.products["PCM-500"]), "qty": 1}]})
    assert reply.status_code == 422
    assert {p["reason"] for p in reply.json()["error"]["details"]["problems"]} == {"Customer not found.", "Product not found."}


ENDPOINTS = {  # path -> roles that may read it
    "/api/orders": {"owner", "operations", "finance"},
    "/api/exceptions": {"owner", "operations", "finance"},
    "/api/batches": {"owner", "operations", "warehouse"},
    "/api/invoices": {"owner", "finance"},
    "/api/parties": {"owner", "operations", "finance"},
    "/api/fulfilment": {"owner", "operations", "warehouse"},
    "/api/users": {"admin"},
    "/api/policy": {"owner", "admin"},
    "/api/audit": {"owner", "admin"},
    "/api/imports": {"owner", "admin"},
    "/api/exports/receivables.csv": {"owner", "finance"},
    "/api/exports/stock.csv": {"owner", "operations", "warehouse"},
}


def test_each_role_reads_only_its_own_area(tenant):
    for path, allowed in ENDPOINTS.items():
        for role in ("owner", "operations", "finance", "warehouse", "admin"):
            expected = 200 if role in allowed else 403
            assert tenant.as_(role).get(path).status_code == expected, (role, path)


def test_roles_cannot_act_outside_their_area(tenant):
    order = tenant.proposed({"PCM-500": 10})
    assert tenant.decide(order, role="warehouse").status_code == 403
    assert tenant.decide(order, role="admin").status_code == 403
    assert tenant.order({"PCM-500": 1}, role="finance").status_code == 403
    tenant.decide(order)
    assert tenant.as_("operations").post(f"/api/fulfilment/{order['id']}/pick").status_code == 403


def test_views_are_cut_to_the_role(tenant):
    order = tenant.proposed({"PCM-500": 10}, customer="CUST-01")
    seen = tenant.get(order["id"], role="operations")
    assert seen["recommendations"][0]["assessment"]["credit"] is None
    assert "INV-1001" not in str(seen)
    assert "unit_price" not in tenant.as_("warehouse").get("/api/products").json()[0]
    assert "outstanding" not in tenant.as_("operations").get("/api/parties").json()[0]
    types = {e["entity_type"] for e in tenant.as_("admin").get("/api/audit").json()}
    assert types <= {"user", "policy", "integration"}


def test_only_the_owner_sets_credit_terms(tenant):
    customer = next(p for p in tenant.as_("owner").get("/api/parties").json() if p["code"] == "CUST-01")
    body = {k: customer[k] for k in ("kind", "code", "name", "phone", "gstin", "licence_no", "licence_expiry",
                                     "payment_terms_days", "credit_limit", "status")}
    path = f"/api/parties/{customer['id']}"
    assert tenant.as_("operations").put(path, json={**body, "phone": "0000000000"}).status_code == 200
    assert tenant.as_("operations").put(path, json={**body, "credit_limit": "999999"}).status_code == 403
    assert tenant.as_("owner").put(path, json={**body, "credit_limit": "999999"}).status_code == 200
    event = tenant.as_("owner").get("/api/audit").json()[0]
    assert (event["action"], event["before"]["credit_limit"], event["after"]["credit_limit"]) == (
        "customer.updated", "100000.00", "999999")


def test_a_deactivated_user_is_out_at_once(tenant):
    assert tenant.as_("finance").get("/api/invoices").status_code == 200
    tenant.as_("admin").patch(f"/api/users/{tenant.actors['finance'].id}", json={"active": False})
    assert tenant.as_("finance").get("/api/invoices").status_code == 401


def test_sign_in_is_required_limited_and_guarded_against_csrf(tenant, server):
    assert server.get("/api/orders").status_code == 401
    assert tenant.as_("owner").post("/api/logout", headers={"X-Requested-With": ""}).status_code == 200
    assert tenant.as_("operations").post("/api/orders", headers={**idem(), "X-Requested-With": "other"}, json={}).status_code == 403
    bad = {"workspace": tenant.slug, "email": "admin@demo.example", "password": "wrong"}
    codes = [server.post("/api/login", json=bad).status_code for _ in range(11)]
    assert codes == [401] * 10 + [429]


def test_trail_and_ledger_cannot_be_changed(tenant):
    tenant.decide(tenant.proposed({"PCM-500": 10}))
    for table, column in [("audit_event", "action"), ("stock_movement", "reason"), ("approval", "reason"), ("invoice_entry", "reference")]:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            tenant.sql(f"UPDATE {table} SET {column}='x'")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            tenant.sql(f"DELETE FROM {table}")
    with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
        tenant.owner_sql("UPDATE audit_event SET action='x'")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        tenant.sql("UPDATE batch SET on_hand=9999")


def test_agent_tokens_open_one_tool_on_one_order(tenant, other, server):
    order_id = tenant.order({"PCM-500": 10}).json()["id"]
    job = server.post("/internal/agent/claim", headers={"X-Worker-Secret": "w" * 40}).json()["job"]
    assert job["order_id"] == order_id

    def call(agent, method, path, **kwargs):
        return server.request(method, path, headers={"Authorization": f"Bearer {job['tokens'][agent]}",
                                                     "X-Requested-With": "pharmaflow"}, **kwargs).status_code

    assert call("inventory", "GET", "/internal/agent/tools/inventory") == 200
    assert call("inventory", "GET", "/internal/agent/tools/finance") == 403
    assert call("order", "GET", "/internal/agent/tools/finance") == 403
    assert call("supervisor", "GET", "/api/orders") == 401
    assert server.get("/api/orders", cookies={"pharmaflow_session": job["tokens"]["supervisor"]}).status_code == 401
    assert server.post("/internal/agent/claim", headers={"X-Worker-Secret": "guess"}).status_code == 401
    # A token naming another tenant finds nothing, because the run is not in that tenant.
    forged = issue_agent_token(other.id, job["run_id"], order_id, "inventory")
    assert server.get("/internal/agent/tools/inventory", headers={"Authorization": f"Bearer {forged}"}).status_code >= 400
    refused = tenant.get(order_id)["runs"][0]["tool_calls"]
    assert {(c["agent"], c["outcome"]) for c in refused} >= {("inventory", "tool_not_allowed"), ("order", "tool_not_allowed")}


def test_worker_has_no_database_settings():
    from agents.config import WorkerSettings
    assert not [f for f in WorkerSettings.model_fields if "database" in f]


def test_empty_queue(server):
    assert work() is False
