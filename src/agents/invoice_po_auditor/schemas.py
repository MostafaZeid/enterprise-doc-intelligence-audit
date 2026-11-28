"""Strict Pydantic Contracts for Agent #5: Forensic Invoice Extraction & 3-Way PO Audit.

Architectural Principle (Forensic Extraction vs. Accounting Verdict Separation):
- `ExtractedInvoiceRaw` captures numbers *verbatim* as printed on the supplier's PDF/scan
  (without forcing `subtotal + vat == claimed_total` during extraction, which would cause an LLM
  retry loop to silently "fix" a fraudulent vendor invoice!).
- Stage 1 Accounting Gate runs `AuditedFinancialTotals` from `src.core.contracts`
  against the verbatim extracted figures to deterministically catch math tampering (`FLAGGED_MATH_ERROR`).
- Stage 2 ERP 3-Way Match verifies tenant-isolated Vendor status (`is_blacklisted`) and
  Purchase Order (`purchase_orders` + `po_line_items`) price/quantity tolerances.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, field_validator

from src.core.contracts.financial_models import SupportedCurrency


class IngestionModality(StrEnum):
    """How the raw document was parsed before structured extraction."""

    LAYOUT_AWARE_PDF = "LAYOUT_AWARE_PDF"  # Docling / Layout-preserving digital PDF table parser
    VISION_MULTIMODAL = "VISION_MULTIMODAL"  # Skewed mobile camera scan / low-text scanned PDF


class AuditStatus(StrEnum):
    """Deterministic audit verdict aligned with `manifest_ground_truth.json` and ERP workflows."""

    APPROVED = "APPROVED"
    FLAGGED_MATH_ERROR = "FLAGGED_MATH_ERROR"
    FLAGGED_VENDOR_RISK = "FLAGGED_VENDOR_RISK"
    FLAGGED_PO_MISMATCH = "FLAGGED_PO_MISMATCH"
    FAILED_EXTRACTION = "FAILED_EXTRACTION"


class ExtractedRawLineItem(BaseModel):
    """Verbatim line item extracted from the supplier document before math/PO verification."""

    sku: str = Field(
        min_length=2,
        description="Catalog SKU code printed on the invoice row (e.g., SKU-NET-48P).",
    )
    description: str = Field(
        min_length=2,
        description="Item description printed on the invoice.",
    )
    quantity: float = Field(
        gt=0,
        description="Billed quantity as printed.",
    )
    unit_price: float = Field(
        gt=0,
        description="Billed unit price as printed.",
    )
    line_total: float = Field(
        gt=0,
        description="Billed line total as printed on the invoice row.",
    )

    @field_validator("sku")
    @classmethod
    def normalize_sku(cls, value: str) -> str:
        return value.strip().upper()


class ExtractedInvoiceRaw(BaseModel):
    """Forensic verbatim representation of a supplier invoice (PDF or skewed mobile scan).

    Intentionally validates types/formats ONLY — cross-field arithmetic is checked in
    Stage 1 (`AuditedFinancialTotals`) so tampered totals are flagged rather than overwritten.
    """

    invoice_number: str = Field(
        min_length=3,
        description="Invoice identifier (e.g., INV-2026-001).",
    )
    po_number: str | None = Field(
        default=None,
        description="Referenced Purchase Order number if present (e.g., PO-2026-1001).",
    )
    vendor_name: str = Field(
        min_length=2,
        description="Supplier legal name (English or Arabic) printed on the invoice.",
    )
    vendor_tax_number: str | None = Field(
        default=None,
        description="Supplier VAT / Tax registration number (e.g., 310459827100003).",
    )
    issue_date: str = Field(
        default="2026-11-15",
        description="ISO date string (YYYY-MM-DD) printed on the invoice.",
    )
    currency: SupportedCurrency = Field(
        default=SupportedCurrency.SAR,
        description="ISO currency code printed on the invoice.",
    )
    items: list[ExtractedRawLineItem] = Field(
        min_length=1,
        description="Non-empty list of verbatim line items printed on the invoice.",
    )
    subtotal: float = Field(
        gt=0,
        description="Verbatim Subtotal printed on the invoice.",
    )
    discount: float = Field(
        default=0.0,
        ge=0,
        description="Verbatim discount amount printed on the invoice (0.0 if none).",
    )
    vat_rate: float = Field(
        default=0.15,
        ge=0.0,
        le=0.30,
        description="Decimal VAT rate printed on the invoice (e.g., 0.15 for 15%).",
    )
    vat_amount: float = Field(
        ge=0,
        description="Verbatim VAT amount printed on the invoice.",
    )
    claimed_total: float = Field(
        gt=0,
        description="Verbatim Grand Total / Total Due claimed by the vendor.",
    )

    @field_validator("invoice_number")
    @classmethod
    def normalize_invoice_no(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("po_number")
    @classmethod
    def normalize_po_no(cls, value: str | None) -> str | None:
        return value.strip().upper() if value and value.strip() else None


class AuditDiscrepancy(BaseModel):
    """Structured forensic finding explaining why an invoice was flagged."""

    code: str = Field(description="Machine-readable violation code (e.g., GRAND_TOTAL_TAMPERED, UNIT_PRICE_EXCEEDS_PO).")
    severity: str = Field(default="CRITICAL", description="CRITICAL | HIGH | WARNING")
    field: str = Field(description="Affected field or SKU.")
    expected_value: Any = Field(default=None, description="Expected mathematical or PO value.")
    actual_value: Any = Field(default=None, description="Actual value claimed on the invoice.")
    message: str = Field(description="Human-readable explanation for Finance / AP auditors.")


class InvoiceAuditRequest(BaseModel):
    """Inbound request contract for Agent #5."""

    tenant_id: str = Field(
        min_length=3,
        description="Mandatory tenant identifier for PostgreSQL RLS / multi-tenant isolation.",
    )
    document_path: str = Field(
        min_length=3,
        description="Path to the PDF or image invoice inside the enterprise sandbox or upload volume.",
    )
    persist_to_erp: bool = Field(
        default=False,
        description="When True, upserts the audited invoice record and flags into the `invoices` table.",
    )
    audit_mode: str = Field(
        default="STRICT_ERP_3WAY",
        description="STRICT_ERP_3WAY (verifies math + ERP vendor + PO) or STANDALONE_MATH_AUDIT (verifies math/VAT on any external invoice).",
    )

    @field_validator("tenant_id")
    @classmethod
    def validate_tenant_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Mandatory tenant_id cannot be empty.")
        return cleaned


class AuditVerdictReport(BaseModel):
    """Complete operational and forensic audit envelope returned by Agent #5."""

    tenant_id: str
    filename: str
    modality_used: IngestionModality
    deskew_applied: bool = False
    attempts_used: int = 1
    audit_status: AuditStatus
    math_valid: bool
    vendor_valid: bool
    po_match: bool
    computed_true_total: float | None = None
    claimed_total: float | None = None
    extracted_invoice: ExtractedInvoiceRaw | None = None
    matched_vendor_id: str | None = None
    discrepancies: list[AuditDiscrepancy] = Field(default_factory=list)
    erp_persisted: bool = False
    processing_ms: float = 0.0
