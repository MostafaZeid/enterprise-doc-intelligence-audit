"""Multi-Tenant RLS Isolation & Sandbox Ground-Truth Verification."""

from src.core.db.connection import fetch_tenant_rows
from src.core.db.seed_erp import seed_database


def test_multi_tenant_rls_isolation() -> None:
    counts = seed_database(reset=True)
    assert counts["tenants"] == 2
    ksa_pos = fetch_tenant_rows("purchase_orders", "TENANT_KSA_01")
    uae_pos = fetch_tenant_rows("purchase_orders", "TENANT_UAE_02")
    assert all(r["tenant_id"] == "TENANT_KSA_01" for r in ksa_pos)
    assert all(r["tenant_id"] == "TENANT_UAE_02" for r in uae_pos)
    assert {r["po_number"] for r in ksa_pos}.isdisjoint({r["po_number"] for r in uae_pos})
