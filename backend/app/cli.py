"""Setup commands. These use the owner role; the running API never does.

  python -m app.cli migrate
  python -m app.cli create-tenant --slug acme --name "Acme Pharma" --admin-email a@acme.in --admin-name "A. Rao"
  python -m app.cli seed-demo
"""
import argparse
import getpass
import os
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

from .auth import hash_password
from .config import settings
from .context import Actor
from .db import bind_tenant
from .permissions import PERMISSIONS
from .services import audit, inventory, masters, policy, receivables, rules

MIGRATIONS = Path(__file__).parent.parent / "migrations"


def connect() -> psycopg.Connection:
    if not settings().owner_database_url:
        raise SystemExit("Set OWNER_DATABASE_URL to run setup commands.")
    return psycopg.connect(settings().owner_database_url, row_factory=dict_row)


def _can_connect() -> bool:
    try:
        psycopg.connect(settings().database_url, connect_timeout=5).close()
        return True
    except psycopg.OperationalError:
        return False


def migrate() -> None:
    app = conninfo_to_dict(settings().database_url)
    if app["user"] != "pharmaflow_app":
        raise SystemExit("DATABASE_URL must use the pharmaflow_app role.")
    with connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(727401)")
        role = conn.execute("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname='pharmaflow_app'").fetchone()
        if role and (role["rolsuper"] or role["rolbypassrls"]):
            raise SystemExit("pharmaflow_app can bypass row-level security. Fix the role before continuing.")
        if not role or not _can_connect():  # a changed password is applied here
            verb = "ALTER ROLE pharmaflow_app" if role else (
                "CREATE ROLE pharmaflow_app NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE")
            conn.execute(sql.SQL(verb + " LOGIN PASSWORD {}").format(sql.Literal(app["password"])))
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migration (name text PRIMARY KEY, applied_at timestamptz DEFAULT now())")
        done = {r["name"] for r in conn.execute("SELECT name FROM schema_migration")}
        for path in sorted(MIGRATIONS.glob("*.sql")):
            if path.name not in done:
                conn.execute(path.read_text())
                conn.execute("INSERT INTO schema_migration (name) VALUES (%s)", (path.name,))
                print("applied", path.name)


def create_tenant(conn, slug: str, name: str, users: list[tuple[str, str, str]], password: str) -> dict[str, Actor]:
    """users: (email, name, role). Returns an actor per role."""
    tenant_id = uuid4()
    bind_tenant(conn, tenant_id)
    conn.execute("INSERT INTO tenant (tenant_id, name) VALUES (%s,%s)", (tenant_id, name))
    conn.execute("INSERT INTO tenant_directory (slug, tenant_id) VALUES (%s,%s)", (slug, tenant_id))
    conn.execute("INSERT INTO warehouse (tenant_id, code, name) VALUES (%s,'MAIN','Main warehouse')", (tenant_id,))
    system = Actor(tenant_id=tenant_id, type="system", label="tenant setup")
    policy.publish(conn, system, policy.PolicyRules())
    actors, hashed = {}, hash_password(password)
    for email, person, role in users:
        user_id: UUID = uuid4()
        conn.execute("INSERT INTO app_user (id, tenant_id, email, name, role, password_hash) VALUES (%s,%s,%s,%s,%s,%s)",
                     (user_id, tenant_id, email.lower(), person, role, hashed))
        audit.record(conn, system, "user.created", "user", user_id, after={"email": email, "role": role})
        actors[role] = Actor(tenant_id=tenant_id, type="user", id=user_id, label=person, role=role,
                             permissions=frozenset(PERMISSIONS[role]))
    return actors


DEMO_PASSWORD = "pharmaflow-demo"


def seed_demo(conn) -> dict:
    """Invented data for trying the product. Includes the PRD's example: 300 ordered, 220 available, ₹25,000 overdue."""
    actors = create_tenant(conn, "demo", "Demo Distributors", [
        ("owner@demo.example", "Owner (demo)", "owner"), ("ops@demo.example", "Operations (demo)", "operations"),
        ("finance@demo.example", "Finance (demo)", "finance"), ("warehouse@demo.example", "Warehouse (demo)", "warehouse"),
        ("admin@demo.example", "Admin (demo)", "admin")], DEMO_PASSWORD)
    owner, store, finance = actors["owner"], actors["warehouse"], actors["finance"]
    day = rules.today(conn)
    products = {}
    for sku, name, form, strength, price, reorder, controlled in [
        ("PCM-500", "Paracetamol", "Tablet", "500 mg", "18.50", 200, False),
        ("AMX-250", "Amoxicillin", "Capsule", "250 mg", "62.00", 100, False),
        ("CTZ-10", "Cetirizine", "Tablet", "10 mg", "14.20", 150, False),
        ("ORS-21", "Oral rehydration salts", "Sachet", "21 g", "19.00", 300, False),
        ("ALP-05", "Alprazolam", "Tablet", "0.5 mg", "28.40", 0, True)]:
        products[sku] = masters.save_product(conn, owner, masters.ProductIn(
            sku=sku, name=name, formulation=form, strength=strength, gst_rate=Decimal(5), unit_price=Decimal(price),
            reorder_level=reorder, controlled=controlled))["id"]
    for sku, batch, days, qty in [
        ("PCM-500", "P2401", 100, 80), ("PCM-500", "P2407", 400, 140), ("PCM-500", "P2310", 20, 35),
        ("AMX-250", "A1102", 300, 500), ("CTZ-10", "C0901", 540, 600), ("ORS-21", "R3301", 90, 120), ("ALP-05", "L0042", 365, 90)]:
        inventory.receive(conn, store, products[sku], batch, day + timedelta(days=days), qty, "Opening stock (demo)")
    customers = {}
    for code, name, licence_days, limit in [
        ("CUST-01", "Example Medicals", 400, "100000"), ("CUST-02", "Sample Pharmacy", 700, "50000"),
        ("CUST-03", "Lapsed Licence Stores", -12, "50000")]:
        customers[code] = masters.save_party(conn, owner, masters.PartyIn(
            code=code, name=name, licence_no=f"DEMO-20B-{code[-2:]}", licence_expiry=day + timedelta(days=licence_days),
            credit_limit=Decimal(limit)))["id"]
    masters.save_party(conn, owner, masters.PartyIn(kind="supplier", code="SUPP-01", name="Example Labs",
                                                    licence_no="DEMO-25-01", licence_expiry=day + timedelta(days=45)))
    for number, code, age, amount in [("INV-1001", "CUST-01", 50, "15000"), ("INV-1002", "CUST-01", 38, "10000"),
                                      ("INV-1003", "CUST-02", 5, "8200")]:
        receivables.add_invoice(conn, finance, customer_id=customers[code], invoice_no=number,
                                invoice_date=day - timedelta(days=age), amount=Decimal(amount))
    return {"actors": actors, "products": products, "customers": customers}


def main() -> None:
    parser = argparse.ArgumentParser(prog="app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate")
    commands.add_parser("seed-demo")
    new = commands.add_parser("create-tenant")
    for flag in ("--slug", "--name", "--admin-email", "--admin-name"):
        new.add_argument(flag, required=True)
    args = parser.parse_args()
    if args.command == "migrate":
        migrate()
        return
    with connect() as conn:
        if args.command == "seed-demo":
            if conn.execute("SELECT 1 FROM tenant_directory WHERE slug='demo'").fetchone():
                print("The demo workspace already exists.")
                return
            seed_demo(conn)
            print(f"Workspace: demo. Sign in as owner@, ops@, finance@, warehouse@ or admin@demo.example. Password: {DEMO_PASSWORD}")
        else:
            password = os.environ.get("ADMIN_PASSWORD") or getpass.getpass("First administrator's password: ")
            if len(password) < 12:
                raise SystemExit("Use at least 12 characters.")
            create_tenant(conn, args.slug, args.name, [(args.admin_email, args.admin_name, "admin")], password)
            print(f"Created {args.slug}. The administrator can now add the owner and staff.")


if __name__ == "__main__":
    main()
