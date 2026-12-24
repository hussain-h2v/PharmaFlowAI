from contextlib import contextmanager
from functools import lru_cache
from uuid import UUID

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .config import settings


@lru_cache
def pool() -> ConnectionPool:
    return ConnectionPool(settings().database_url, min_size=2, max_size=20,
                          kwargs={"row_factory": dict_row}, open=True)


@contextmanager
def system_tx():
    """A transaction with no tenant: row security hides every business row."""
    with pool().connection() as conn:
        yield conn


@contextmanager
def tenant_tx(tenant_id: UUID):
    with pool().connection() as conn:
        bind_tenant(conn, tenant_id)
        yield conn


def bind_tenant(conn: Connection, tenant_id: UUID) -> None:
    # `true` scopes it to this transaction, so a pooled connection never leaks it.
    conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant_id),))


def one(conn: Connection, sql: str, params=()) -> dict | None:
    return conn.execute(sql, params).fetchone()


def rows(conn: Connection, sql: str, params=()) -> list[dict]:
    return conn.execute(sql, params).fetchall()
