-- ==============================================================================
-- Forward-Deployed AI Engineer (FDE) - Production Multi-Tenant ERP & Vector Schema
-- Target Engine: PostgreSQL 16 + pgvector
-- Enforces: Tenant Isolation via Row-Level Security (RLS) + Read-Only AI Role
-- ==============================================================================

CREATE EXTENSION IF NOT EXISTS vector;

-- 1. Tenants Registry
CREATE TABLE IF NOT EXISTS tenants (
    tenant_id       VARCHAR(64) PRIMARY KEY,
    name_en         VARCHAR(255) NOT NULL,
    name_ar         VARCHAR(255) NOT NULL,
    country         VARCHAR(64) NOT NULL,
    vat_rate        NUMERIC(5, 4) NOT NULL,
    currency        VARCHAR(8) NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. Vendors (Tenant-Isolated)
CREATE TABLE IF NOT EXISTS vendors (
    vendor_id       VARCHAR(64) PRIMARY KEY,
    tenant_id       VARCHAR(64) NOT NULL REFERENCES tenants(tenant_id),
    name_en         VARCHAR(255) NOT NULL,
    name_ar         VARCHAR(255) NOT NULL,
    tax_number      VARCHAR(64) NOT NULL,
    is_blacklisted  BOOLEAN NOT NULL DEFAULT FALSE,
    payment_terms   VARCHAR(64) NOT NULL DEFAULT 'NET_30'
);

-- 3. Purchase Orders (Tenant-Isolated)
CREATE TABLE IF NOT EXISTS purchase_orders (
    po_number       VARCHAR(64) PRIMARY KEY,
    tenant_id       VARCHAR(64) NOT NULL REFERENCES tenants(tenant_id),
    vendor_id       VARCHAR(64) NOT NULL REFERENCES vendors(vendor_id),
    status          VARCHAR(32) NOT NULL CHECK (status IN ('APPROVED', 'PARTIALLY_BILLED', 'CLOSED', 'CANCELLED')),
    currency        VARCHAR(8) NOT NULL,
    subtotal        NUMERIC(12, 2) NOT NULL,
    vat_amount      NUMERIC(12, 2) NOT NULL,
    total_amount    NUMERIC(12, 2) NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 4. Purchase Order Line Items (Tenant-Isolated)
CREATE TABLE IF NOT EXISTS po_line_items (
    item_id           SERIAL PRIMARY KEY,
    po_number         VARCHAR(64) NOT NULL REFERENCES purchase_orders(po_number) ON DELETE CASCADE,
    tenant_id         VARCHAR(64) NOT NULL REFERENCES tenants(tenant_id),
    sku               VARCHAR(64) NOT NULL,
    description_en    TEXT NOT NULL,
    description_ar    TEXT NOT NULL,
    quantity_ordered  NUMERIC(10, 2) NOT NULL,
    unit_price        NUMERIC(12, 2) NOT NULL,
    line_total        NUMERIC(12, 2) NOT NULL
);

-- 5. Invoices (Tenant-Isolated)
CREATE TABLE IF NOT EXISTS invoices (
    invoice_number    VARCHAR(64) PRIMARY KEY,
    tenant_id         VARCHAR(64) NOT NULL REFERENCES tenants(tenant_id),
    po_number         VARCHAR(64) REFERENCES purchase_orders(po_number),
    vendor_id         VARCHAR(64) NOT NULL REFERENCES vendors(vendor_id),
    status            VARCHAR(32) NOT NULL CHECK (status IN ('PENDING_AUDIT', 'APPROVED', 'FLAGGED', 'PAID', 'OVERDUE')),
    issue_date        DATE NOT NULL,
    due_date          DATE NOT NULL,
    subtotal          NUMERIC(12, 2) NOT NULL,
    vat_amount        NUMERIC(12, 2) NOT NULL,
    discount          NUMERIC(12, 2) NOT NULL DEFAULT 0,
    total_amount      NUMERIC(12, 2) NOT NULL,
    audit_flags_json  JSONB NOT NULL DEFAULT '[]'::jsonb
);

-- 6. Catalog Products (Hybrid Search: pgvector HNSW + Full-Text GIN)
CREATE TABLE IF NOT EXISTS catalog_products (
    sku               VARCHAR(64) PRIMARY KEY,
    tenant_id         VARCHAR(64) NOT NULL REFERENCES tenants(tenant_id),
    name_en           VARCHAR(255) NOT NULL,
    name_ar           VARCHAR(255) NOT NULL,
    category          VARCHAR(128) NOT NULL,
    technical_specs   TEXT NOT NULL,
    unit_price        NUMERIC(12, 2) NOT NULL,
    stock_qty         INTEGER NOT NULL DEFAULT 0,
    embedding         vector(1536),
    search_tsv        tsvector GENERATED ALWAYS AS (
        to_tsvector('simple', coalesce(sku, '') || ' ' || coalesce(name_en, '') || ' ' || coalesce(name_ar, '') || ' ' || coalesce(technical_specs, ''))
    ) STORED
);

CREATE INDEX IF NOT EXISTS idx_catalog_embedding_hnsw
    ON catalog_products USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

CREATE INDEX IF NOT EXISTS idx_catalog_fts_gin
    ON catalog_products USING gin (search_tsv);

-- 7. Employees HR & RBAC (For Agent #11 Internal HR/IT Helpdesk)
CREATE TABLE IF NOT EXISTS employees_hr (
    employee_id       VARCHAR(64) PRIMARY KEY,
    tenant_id         VARCHAR(64) NOT NULL REFERENCES tenants(tenant_id),
    full_name         VARCHAR(255) NOT NULL,
    department        VARCHAR(128) NOT NULL,
    role_level        VARCHAR(64) NOT NULL CHECK (role_level IN ('EMPLOYEE', 'MANAGER', 'FINANCE_ADMIN', 'CTO')),
    annual_leave_bal  INTEGER NOT NULL DEFAULT 21,
    hardware_budget   NUMERIC(10, 2) NOT NULL DEFAULT 5000.00
);

-- 8. Support Tickets (For Agent #4 Tier-1 Support & Ticket Triage)
CREATE TABLE IF NOT EXISTS support_tickets (
    ticket_id         VARCHAR(64) PRIMARY KEY,
    tenant_id         VARCHAR(64) NOT NULL REFERENCES tenants(tenant_id),
    customer_name     VARCHAR(255) NOT NULL,
    channel           VARCHAR(32) NOT NULL CHECK (channel IN ('WHATSAPP', 'VOICE', 'WEB', 'EMAIL')),
    category          VARCHAR(64) NOT NULL,
    priority          VARCHAR(16) NOT NULL CHECK (priority IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
    status            VARCHAR(32) NOT NULL CHECK (status IN ('OPEN', 'AUTO_RESOLVED', 'ESCALATED', 'CLOSED')),
    summary           TEXT NOT NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ==============================================================================
-- ZERO-TRUST ROW-LEVEL SECURITY (RLS) POLICIES
-- ==============================================================================
ALTER TABLE vendors ENABLE ROW LEVEL SECURITY;
ALTER TABLE purchase_orders ENABLE ROW LEVEL SECURITY;
ALTER TABLE po_line_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE invoices ENABLE ROW LEVEL SECURITY;
ALTER TABLE catalog_products ENABLE ROW LEVEL SECURITY;
ALTER TABLE employees_hr ENABLE ROW LEVEL SECURITY;
ALTER TABLE support_tickets ENABLE ROW LEVEL SECURITY;

CREATE POLICY tenant_isolation_vendors ON vendors
    USING (tenant_id = current_setting('app.current_tenant_id', TRUE));

CREATE POLICY tenant_isolation_pos ON purchase_orders
    USING (tenant_id = current_setting('app.current_tenant_id', TRUE));

CREATE POLICY tenant_isolation_po_items ON po_line_items
    USING (tenant_id = current_setting('app.current_tenant_id', TRUE));

CREATE POLICY tenant_isolation_invoices ON invoices
    USING (tenant_id = current_setting('app.current_tenant_id', TRUE));

CREATE POLICY tenant_isolation_catalog ON catalog_products
    USING (tenant_id = current_setting('app.current_tenant_id', TRUE));

CREATE POLICY tenant_isolation_employees ON employees_hr
    USING (tenant_id = current_setting('app.current_tenant_id', TRUE));

CREATE POLICY tenant_isolation_tickets ON support_tickets
    USING (tenant_id = current_setting('app.current_tenant_id', TRUE));

-- Read-Only Role for Safe Text-to-SQL (Agent #7)
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fde_readonly_analyst') THEN
        CREATE ROLE fde_readonly_analyst NOLOGIN;
    END IF;
END
$$;
GRANT USAGE ON SCHEMA public TO fde_readonly_analyst;
GRANT SELECT ON tenants, vendors, purchase_orders, po_line_items, invoices, catalog_products, support_tickets TO fde_readonly_analyst;
