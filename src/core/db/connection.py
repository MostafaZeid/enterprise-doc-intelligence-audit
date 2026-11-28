"""Multi-tenant database connection and isolation manager.

Supports zero-setup local SQLite (`erp_sandbox.db`) out of the box and seamlessly
upgrades to PostgreSQL + pgvector + RLS when `DATABASE_URL` is configured.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.engine import Connection

ROOT_DIR = Path(__file__).resolve().parents[2]
ARTIFACTS_DIR = ROOT_DIR / "src.core" / "generated_artifacts"
DEFAULT_SQLITE_PATH = ARTIFACTS_DIR / "erp_sandbox.db"

SQLITE_DDL = """
CREATE TABLE IF NOT EXISTS tenants (
    tenant_id       TEXT PRIMARY KEY,
    name_en         TEXT NOT NULL,
    name_ar         TEXT NOT NULL,
    country         TEXT NOT NULL,
    vat_rate        REAL NOT NULL,
    currency        TEXT NOT NULL,
    created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS vendors (
    vendor_id       TEXT PRIMARY KEY,
    tenant_id       TEXT NOT NULL REFERENCES tenants(tenant_id),
    name_en         TEXT NOT NULL,
    name_ar         TEXT NOT NULL,
    tax_number      TEXT NOT NULL,
    is_blacklisted  INTEGER NOT NULL DEFAULT 0,
    payment_terms   TEXT NOT NULL DEFAULT 'NET_30'
);

CREATE TABLE IF NOT EXISTS purchase_orders (
    po_number       TEXT PRIMARY KEY,
    tenant_id       TEXT NOT NULL REFERENCES tenants(tenant_id),
    vendor_id       TEXT NOT NULL REFERENCES vendors(vendor_id),
    status          TEXT NOT NULL,
    currency        TEXT NOT NULL,
    subtotal        REAL NOT NULL,
    vat_amount      REAL NOT NULL,
    total_amount    REAL NOT NULL,
    created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS po_line_items (
    item_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    po_number         TEXT NOT NULL REFERENCES purchase_orders(po_number) ON DELETE CASCADE,
    tenant_id         TEXT NOT NULL REFERENCES tenants(tenant_id),
    sku               TEXT NOT NULL,
    description_en    TEXT NOT NULL,
    description_ar    TEXT NOT NULL,
    quantity_ordered  REAL NOT NULL,
    unit_price        REAL NOT NULL,
    line_total        REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS invoices (
    invoice_number    TEXT PRIMARY KEY,
    tenant_id         TEXT NOT NULL REFERENCES tenants(tenant_id),
    po_number         TEXT REFERENCES purchase_orders(po_number),
    vendor_id         TEXT NOT NULL REFERENCES vendors(vendor_id),
    status            TEXT NOT NULL,
    issue_date        TEXT NOT NULL,
    due_date          TEXT NOT NULL,
    subtotal          REAL NOT NULL,
    vat_amount        REAL NOT NULL,
    discount          REAL NOT NULL DEFAULT 0.0,
    total_amount      REAL NOT NULL,
    audit_flags_json  TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS catalog_products (
    sku               TEXT PRIMARY KEY,
    tenant_id         TEXT NOT NULL REFERENCES tenants(tenant_id),
    name_en           TEXT NOT NULL,
    name_ar           TEXT NOT NULL,
    category          TEXT NOT NULL,
    technical_specs   TEXT NOT NULL,
    unit_price        REAL NOT NULL,
    stock_qty         INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS employees_hr (
    employee_id       TEXT PRIMARY KEY,
    tenant_id         TEXT NOT NULL REFERENCES tenants(tenant_id),
    full_name         TEXT NOT NULL,
    department        TEXT NOT NULL,
    role_level        TEXT NOT NULL,
    annual_leave_bal  INTEGER NOT NULL DEFAULT 21,
    hardware_budget   REAL NOT NULL DEFAULT 5000.00
);

CREATE TABLE IF NOT EXISTS support_tickets (
    ticket_id         TEXT PRIMARY KEY,
    tenant_id         TEXT NOT NULL REFERENCES tenants(tenant_id),
    customer_name     TEXT NOT NULL,
    channel           TEXT NOT NULL,
    category          TEXT NOT NULL,
    priority          TEXT NOT NULL,
    status            TEXT NOT NULL,
    summary           TEXT NOT NULL,
    created_at        TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def get_database_url(db_path: Path | None = None) -> str:
    """Resolve the database URL from env or fallback to the local SQLite sandbox."""
    env_url = os.getenv("DATABASE_URL", "").strip()
    if env_url and db_path is None:
        return env_url
    target = db_path or DEFAULT_SQLITE_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{target.as_posix()}"


def get_engine(db_path: Path | None = None) -> Engine:
    """Create a SQLAlchemy engine for PostgreSQL or local SQLite (with WAL & 30s busy_timeout)."""
    url = get_database_url(db_path)
    is_sqlite = url.startswith("sqlite")
    connect_args = {"check_same_thread": False, "timeout": 30.0} if is_sqlite else {}
    engine = create_engine(url, connect_args=connect_args, future=True)
    if is_sqlite:
        @event.listens_for(engine, "connect")
        def _configure_sqlite_concurrency(dbapi_conn: Any, _conn_record: Any) -> None:
            cursor = dbapi_conn.cursor()
            try:
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA synchronous=NORMAL")
                cursor.execute("PRAGMA busy_timeout=30000")
            except Exception:
                pass
            finally:
                cursor.close()

    return engine


def init_schema(engine: Engine | None = None) -> None:
    """Initialize schema tables for SQLite (or run schema.sql statements on Postgres)."""
    eng = engine or get_engine()
    if eng.dialect.name == "sqlite":
        with eng.begin() as conn:
            for stmt in [s.strip() for s in SQLITE_DDL.split(";") if s.strip()]:
                conn.execute(text(stmt))
    else:
        schema_file = Path(__file__).resolve().parent / "schema.sql"
        sql_text = schema_file.read_text(encoding="utf-8")
        with eng.begin() as conn:
            conn.execute(text(sql_text))


@contextmanager
def get_tenant_connection(
    tenant_id: str,
    engine: Engine | None = None,
) -> Iterator[Connection]:
    """Yield a connection bound to a strict tenant_id context.

    On PostgreSQL, sets `app.current_tenant_id` for RLS enforcement.
    """
    if not tenant_id or not tenant_id.strip():
        raise ValueError("Mandatory tenant_id cannot be empty.")

    eng = engine or get_engine()
    with eng.begin() as conn:
        if eng.dialect.name == "postgresql":
            conn.execute(
                text("SELECT set_config('app.current_tenant_id', :tid, true)"),
                {"tid": tenant_id},
            )
        yield conn


def fetch_tenant_rows(
    table: str,
    tenant_id: str,
    where_clause: str = "",
    params: dict[str, Any] | None = None,
    engine: Engine | None = None,
) -> list[dict[str, Any]]:
    """Query rows from a tenant-scoped table with mandatory tenant_id enforcement."""
    allowed_tables = {
        "vendors",
        "purchase_orders",
        "po_line_items",
        "invoices",
        "catalog_products",
        "employees_hr",
        "support_tickets",
    }
    if table not in allowed_tables:
        raise ValueError(f"Unsupported or non-tenant table: {table}")

    query_params = dict(params or {})
    query_params["tenant_id"] = tenant_id
    sql = f"SELECT * FROM {table} WHERE tenant_id = :tenant_id"
    if where_clause:
        sql += f" AND ({where_clause})"

    with get_tenant_connection(tenant_id, engine=engine) as conn:
        result = conn.execute(text(sql), query_params)
        return [dict(row._mapping) for row in result]
