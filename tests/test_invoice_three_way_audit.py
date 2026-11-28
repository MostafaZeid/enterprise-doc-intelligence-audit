"""Release Verification & Ground-Truth Evals (`Agent #5 - Invoice & PO 3-Way Audit`):

Verifies:
1. 100% Ground-Truth accuracy (Zero False Approvals) across all 4 sandbox invoice artifacts
   in `manifest_ground_truth.json`:
   - `INV-2026-001_clean_bilingual.pdf`     -> `APPROVED` (`LAYOUT_AWARE_PDF`)
   - `INV-2026-002_math_error_poisoned.pdf` -> `FLAGGED_MATH_ERROR` (catches 12,500 vs 11,500 SAR fraud)
   - `INV-2026-003_po_price_mismatch.pdf`   -> `FLAGGED_PO_MISMATCH` (catches 12x4800 vs PO 10x4200)
   - `INV-2026-004_mobile_skewed_scan.png`  -> `APPROVED` (`VISION_MULTIMODAL` + deskew preprocessing)
2. Valid Partial Shipment support (`billed_qty <= quantity_ordered` at contracted PO unit price).
3. Blacklisted Vendor immediate block (`VND-KSA-999` -> `FLAGGED_VENDOR_RISK`).
4. Zero-Trust Cross-Tenant RLS Isolation (`TENANT_UAE_02` cannot match `TENANT_KSA_01` POs/Vendors).
5. FastAPI Sidecar `/api/v1/invoices/audit` + ERP persistence (`invoices` table upsert).
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi.testclient import TestClient

from src.agents.invoice_po_auditor.audit_engine import (
    execute_three_way_audit,
)
from src.agents.invoice_po_auditor.document_router import (
    PreparedDocumentPayload,
)
from src.agents.invoice_po_auditor.schemas import (
    AuditStatus,
    ExtractedInvoiceRaw,
    ExtractedRawLineItem,
    IngestionModality,
    InvoiceAuditRequest,
)
from src.agents.invoice_po_auditor.service import (
    InvoicePOAuditService,
    create_agent5_app,
)
from src.core.contracts.financial_models import SupportedCurrency
from src.core.data_generator.generate_invoices_and_contracts import (
    ARTIFACTS_DIR,
    generate_all_artifacts,
)
from src.core.db.connection import fetch_tenant_rows
from src.core.db.seed_erp import seed_database


def _ensure_sandbox_ready() -> dict[str, Any]:
    seed_database(reset=True)
    manifest_path = ARTIFACTS_DIR / "manifest_ground_truth.json"
    if not manifest_path.exists():
        return generate_all_artifacts()
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def test_agent5_matches_100_percent_manifest_ground_truth() -> None:
    """Evaluate Agent #5 against all 4 generated invoices in `manifest_ground_truth.json`."""
    manifest = _ensure_sandbox_ready()
    tenant_id = manifest["tenant_id"]
    invoice_docs = [
        doc for doc in manifest["documents"] if doc["doc_type"] in {"INVOICE", "INVOICE_IMAGE_SCAN"}
    ]
    assert len(invoice_docs) == 4

    svc = InvoicePOAuditService(max_concurrency=5, max_retries=2)
    requests = [
        InvoiceAuditRequest(
            tenant_id=tenant_id,
            document_path=str(ARTIFACTS_DIR / doc["filename"]),
            persist_to_erp=True,
        )
        for doc in invoice_docs
    ]

    reports = asyncio.run(svc.audit_batch(requests))
    by_name = {r.filename: r for r in reports}

    for expected in invoice_docs:
        fname = expected["filename"]
        report = by_name[fname]

        assert report.audit_status.value == expected["expected_status"], (
            f"Mismatch on {fname}: got {report.audit_status}, expected {expected['expected_status']}"
        )
        assert report.math_valid is expected["expected_math_valid"]
        assert report.po_match is expected["expected_po_match"]
        assert report.erp_persisted is True

        if expected["doc_type"] == "INVOICE":
            assert report.modality_used == IngestionModality.LAYOUT_AWARE_PDF
        else:
            assert report.modality_used == IngestionModality.VISION_MULTIMODAL
            assert report.deskew_applied is True

        if "expected_total" in expected:
            assert report.computed_true_total == expected["expected_total"]
            assert report.claimed_total == expected["expected_total"]

        if "true_total" in expected and "claimed_total" in expected:
            assert report.computed_true_total == expected["true_total"]
            assert report.claimed_total == expected["claimed_total"]
            codes = {d.code for d in report.discrepancies}
            assert "GRAND_TOTAL_TAMPERED" in codes

        if fname == "INV-2026-003_po_price_mismatch.pdf":
            codes = {d.code for d in report.discrepancies}
            assert "UNIT_PRICE_EXCEEDS_PO" in codes
            assert "QUANTITY_EXCEEDS_PO" in codes

    # Verify ERP persistence in `invoices` table
    ksa_invoices = fetch_tenant_rows("invoices", tenant_id)
    inv_status_map = {row["invoice_number"]: row["status"] for row in ksa_invoices}
    assert inv_status_map["INV-2026-001"] == "APPROVED"
    assert inv_status_map["INV-2026-002"] == "FLAGGED"
    assert inv_status_map["INV-2026-003"] == "FLAGGED"
    assert inv_status_map["INV-2026-004"] == "APPROVED"


def test_partial_shipment_approved_while_blacklisted_vendor_and_cross_tenant_blocked() -> None:
    """Verify valid partial billing, blacklisted vendor block, and cross-tenant Zero-Trust isolation."""
    _ensure_sandbox_ready()

    # 1. Valid Partial Shipment: PO-2026-1002 ordered 10 units @ 1,000 SAR; vendor ships & bills 4 units @ 1,000 SAR
    partial_raw = ExtractedInvoiceRaw(
        invoice_number="INV-2026-PARTIAL-01",
        po_number="PO-2026-1002",
        vendor_name="Jeddah Heavy Hardware Corp",
        vendor_tax_number="300891234500003",
        issue_date="2026-11-20",
        currency=SupportedCurrency.SAR,
        items=[
            ExtractedRawLineItem(
                sku="SKU-CAB-CAT6A",
                description="Shielded CAT6A Roll 305m (Batch 1 of 2)",
                quantity=4.0,
                unit_price=1000.0,
                line_total=4000.0,
            )
        ],
        subtotal=4000.0,
        vat_rate=0.15,
        vat_amount=600.0,
        claimed_total=4600.0,
    )
    partial_report = execute_three_way_audit(
        tenant_id="TENANT_KSA_01",
        filename="partial_shipment.pdf",
        modality_used=IngestionModality.LAYOUT_AWARE_PDF,
        deskew_applied=False,
        attempts_used=1,
        raw=partial_raw,
    )
    assert partial_report.audit_status == AuditStatus.APPROVED
    assert partial_report.math_valid is True
    assert partial_report.po_match is True

    # 2. Blacklisted Shell Vendor (`VND-KSA-999` / tax `399999999900003`) -> FLAGGED_VENDOR_RISK
    blacklisted_raw = ExtractedInvoiceRaw(
        invoice_number="INV-2026-SHELL-99",
        po_number="PO-2026-1001",
        vendor_name="Shadow Shell Logistics",
        vendor_tax_number="399999999900003",
        issue_date="2026-11-21",
        currency=SupportedCurrency.SAR,
        items=[
            ExtractedRawLineItem(
                sku="SKU-NET-48P",
                description="48P Switch",
                quantity=1.0,
                unit_price=4500.0,
                line_total=4500.0,
            )
        ],
        subtotal=4500.0,
        vat_rate=0.15,
        vat_amount=675.0,
        claimed_total=5175.0,
    )
    blk_report = execute_three_way_audit(
        tenant_id="TENANT_KSA_01",
        filename="shell_vendor.pdf",
        modality_used=IngestionModality.LAYOUT_AWARE_PDF,
        deskew_applied=False,
        attempts_used=1,
        raw=blacklisted_raw,
    )
    assert blk_report.audit_status == AuditStatus.FLAGGED_VENDOR_RISK
    assert blk_report.vendor_valid is False
    assert any(d.code == "VENDOR_BLACKLISTED" for d in blk_report.discrepancies)

    # 3. Cross-Tenant Leakage Attempt: submitting KSA invoice under `TENANT_UAE_02` session -> blocked!
    cross_tenant_report = execute_three_way_audit(
        tenant_id="TENANT_UAE_02",
        filename="cross_tenant_attack.pdf",
        modality_used=IngestionModality.LAYOUT_AWARE_PDF,
        deskew_applied=False,
        attempts_used=1,
        raw=partial_raw,
    )
    assert cross_tenant_report.audit_status != AuditStatus.APPROVED
    assert cross_tenant_report.vendor_valid is False
    assert cross_tenant_report.po_match is False


def test_agent5_schema_self_correction_and_fastapi_endpoint() -> None:
    """Verify structural retry recovery without altering vendor figures, plus FastAPI HTTP contract."""
    _ensure_sandbox_ready()

    class FlakyVisionExtractor:
        def __init__(self) -> None:
            self.feedback_seen: list[str | None] = []

        async def extract_invoice_json(
            self,
            prepared: PreparedDocumentPayload,
            tenant_id: str,
            validation_feedback: str | None = None,
            attempt: int = 1,
        ) -> dict[str, Any]:
            self.feedback_seen.append(validation_feedback)
            if attempt == 1:
                # Malformed schema on attempt 1 (missing items & negative subtotal)
                return {"invoice_number": "INV-2026-002", "subtotal": -10}
            # Attempt 2 returns valid schema while faithfully preserving the vendor's 12,500 SAR fraud!
            return {
                "invoice_number": "INV-2026-002",
                "po_number": "PO-2026-1002",
                "vendor_name": "Jeddah Heavy Hardware Corp",
                "vendor_tax_number": "300891234500003",
                "issue_date": "2026-11-16",
                "currency": "SAR",
                "items": [
                    {
                        "sku": "SKU-CAB-CAT6A",
                        "description": "Shielded CAT6A Cable Roll 305m",
                        "quantity": 10.0,
                        "unit_price": 1000.0,
                        "line_total": 10000.0,
                    }
                ],
                "subtotal": 10000.0,
                "discount": 0.0,
                "vat_rate": 0.15,
                "vat_amount": 1500.0,
                "claimed_total": 12500.0,
            }

    flaky = FlakyVisionExtractor()
    svc = InvoicePOAuditService(backend=flaky, max_concurrency=5, max_retries=2)
    client = TestClient(create_agent5_app(svc))

    resp = client.post(
        "/api/v1/invoices/audit",
        json={
            "tenant_id": "TENANT_KSA_01",
            "document_path": str(ARTIFACTS_DIR / "INV-2026-002_math_error_poisoned.pdf"),
            "persist_to_erp": False,
        },
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["attempts_used"] == 2
    assert payload["audit_status"] == "FLAGGED_MATH_ERROR"
    assert payload["computed_true_total"] == 11500.0
    assert payload["claimed_total"] == 12500.0
    assert flaky.feedback_seen[1] is not None
