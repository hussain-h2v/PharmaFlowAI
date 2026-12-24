"""Tests run against a real PostgreSQL: isolation and locking cannot be faked.

Set TEST_OWNER_DATABASE_URL to an empty database whose role may create roles.
"""
import os
from uuid import uuid4

OWNER = os.environ.get("TEST_OWNER_DATABASE_URL", "postgresql://pharmaflow_owner:owner-dev@127.0.0.1/pharmaflow_test")
host = OWNER.split("@", 1)[1]
os.environ |= {
    "OWNER_DATABASE_URL": OWNER, "DATABASE_URL": f"postgresql://pharmaflow_app:app-dev@{host}",
    "SESSION_SECRET": "t" * 40, "AGENT_TOKEN_SECRET": "a" * 40, "WORKER_SECRET": "w" * 40, "COOKIE_SECURE": "false",
}

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from agents.worker import run_one  # noqa: E402
from app import cli  # noqa: E402
from app.db import bind_tenant, system_tx, tenant_tx  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def server():
    cli.migrate()
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


@pytest.fixture(autouse=True)
def empty_queue(server):
    """The queue is shared between tenants, so leftovers would reach the next test."""
    with system_tx() as conn:
        conn.execute("DELETE FROM agent_job")


class Tenant:
    """One seeded demo tenant and a signed-in client per role."""

    def __init__(self):
        slug = f"t{uuid4().hex[:12]}"
        with cli.connect() as conn:
            seed = _seed(conn, slug)
        self.slug, self.actors, self.products, self.customers = slug, seed["actors"], seed["products"], seed["customers"]
        self.id = self.actors["owner"].tenant_id
        self._clients = {}

    def as_(self, role: str) -> TestClient:
        if role not in self._clients:
            client = TestClient(app, headers={"X-Requested-With": "pharmaflow"}, raise_server_exceptions=False)
            local = {"operations": "ops"}.get(role, role)
            reply = client.post("/api/login", json={"workspace": self.slug, "email": f"{local}@demo.example",
                                                    "password": cli.DEMO_PASSWORD})
            assert reply.status_code == 200, reply.text
            self._clients[role] = client
        return self._clients[role]

    def order(self, lines: dict[str, int], customer="CUST-02", role="operations", note="", key=None):
        return self.as_(role).post("/api/orders", headers=idem(key), json={
            "customer_id": str(self.customers[customer]), "note": note,
            "lines": [{"product_id": str(self.products[sku]), "qty": qty} for sku, qty in lines.items()]})

    def get(self, order_id: str, role="owner") -> dict:
        return self.as_(role).get(f"/api/orders/{order_id}").json()

    def proposed(self, lines, writer=None, **kwargs) -> dict:
        """Place an order, let the agents run, return the order."""
        order_id = self.order(lines, **kwargs).json()["id"]
        work(writer)
        return self.get(order_id)

    def decide(self, order: dict, role="owner", decision="approve", reason="", quantities=None, key=None):
        return self.as_(role).post(f"/api/recommendations/{order['recommendations'][0]['id']}/decision", headers=idem(key),
                                   json={"decision": decision, "reason": reason, "quantities": quantities or {}})

    def sql(self, query, params=()):
        """As the API's own database role, inside this tenant."""
        with tenant_tx(self.id) as conn:
            cursor = conn.execute(query, params)
            return cursor.fetchall() if cursor.description else None

    def owner_sql(self, query, params=()):
        with cli.connect() as conn:
            bind_tenant(conn, self.id)
            conn.execute(query, params)

    def stock(self, sku: str) -> dict:
        return next(p for p in self.as_("owner").get("/api/products").json() if p["sku"] == sku)


def _seed(conn, slug):
    original = cli.create_tenant
    try:
        cli.create_tenant = lambda c, _slug, *rest: original(c, slug, *rest)
        return cli.seed_demo(conn)
    finally:
        cli.create_tenant = original


def idem(key=None) -> dict:
    return {"Idempotency-Key": key or uuid4().hex}


def work(writer=None) -> bool:
    return run_one(TestClient(app, raise_server_exceptions=False), "w" * 40, writer)


@pytest.fixture
def tenant(server):
    return Tenant()


@pytest.fixture
def other(server):
    return Tenant()
