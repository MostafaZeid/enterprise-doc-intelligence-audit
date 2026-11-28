"""Deterministic Stage-1 Math Gate & Stage-2 Tenant-Isolated 3-Way Match Engine.

Enforces Human Architectural Decisions #2, #3, and #4:
1. Accounting Integrity Check (`AuditedFinancialTotals`):
   - Validates `quantity * unit_price == line_total` per line item.
   - Validates `sum(line_total) - discount == subtotal`, `VAT`, and `claimed_total`.
   - Any discrepancy flags `FLAGGED_MATH_ERROR` and computes the exact `true_total`.
2. Zero-Trust Tenant-Isolated ERP Lookup (`fetch_tenant_rows` / PostgreSQL RLS):
   - Looks up vendor by `tax_number` or name within `tenant_id`.
   - Rejects unknown or blacklisted vendors (`is_blacklisted == 1`) -> `FLAGGED_VENDOR_RISK`.
3. Purchase Order 3-Way Match:
   - Verifies `po_number` exists under `tenant_id`, belongs to the same `vendor_id`,
     is in an active state (`APPROVED` or `PARTIALLY_BILLED`), and matches currency.
   - Line-level check: every billed SKU must exist on the PO, `billed_unit_price <= po_unit_price + 0.01`,
     and `billed_qty <= quantity_ordered` (supports valid partial shipments while blocking over-billing!).
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import Engine, text

from src.agents.invoice_po_auditor.schemas import (
    AuditDiscrepancy,
    AuditStatus,
    AuditVerdictReport,
    ExtractedInvoiceRaw,
    IngestionModality,
)
from src.core.contracts.financial_models import (
    MATH_TOLERANCE,
    AuditedFinancialTotals,
    MonetaryLineItem,
)
from src.core.db.connection import fetch_tenant_rows, get_tenant_connection


def compute_true_invoice_total(raw: ExtractedInvoiceRaw) -> tuple[float, list[AuditDiscrepancy]]:
    """Run deterministic accounting verification and return `(true_total, math_discrepancies)`."""
    discrepancies: list[AuditDiscrepancy] = []

    true_line_totals: list[float] = []
    for item in raw.items:
        expected_line = round(item.quantity * item.unit_price, 2)
        true_line_totals.append(expected_line)
        if abs(item.line_total - expected_line) > MATH_TOLERANCE:
            discrepancies.append(
                AuditDiscrepancy(
                    code="LINE_ITEM_MATH_ERROR",
                    severity="CRITICAL",
                    field=item.sku,
                    expected_value=expected_line,
                    actual_value=item.line_total,
                    message=(
                        f"Line '{item.sku}' math mismatch: {item.quantity} * {item.unit_price:.2f} "
                        f"= {expected_line:.2f}, but invoice claims {item.line_total:.2f}."
                    ),
                )
            )

    true_subtotal = round(sum(true_line_totals), 2)
    if abs(raw.subtotal - true_subtotal) > MATH_TOLERANCE:
        discrepancies.append(
            AuditDiscrepancy(
                code="SUBTOTAL_MISMATCH",
                severity="CRITICAL",
                field="subtotal",
                expected_value=true_subtotal,
                actual_value=raw.subtotal,
                message=f"Sum of line items is {true_subtotal:.2f}, but subtotal printed is {raw.subtotal:.2f}.",
            )
        )

    taxable_base = max(0.0, round(true_subtotal - raw.discount, 2))
    true_vat = round(taxable_base * raw.vat_rate, 2)
    if abs(raw.vat_amount - true_vat) > MATH_TOLERANCE:
        discrepancies.append(
            AuditDiscrepancy(
                code="VAT_CALCULATION_ERROR",
                severity="CRITICAL",
                field="vat_amount",
                expected_value=true_vat,
                actual_value=raw.vat_amount,
                message=(
                    f"Expected VAT ({raw.vat_rate * 100:.1f}% of {taxable_base:.2f}) is {true_vat:.2f}, "
                    f"but invoice claims {raw.vat_amount:.2f}."
                ),
            )
        )

    true_grand_total = round(taxable_base + true_vat, 2)
    if abs(raw.claimed_total - true_grand_total) > MATH_TOLERANCE:
        discrepancies.append(
            AuditDiscrepancy(
                code="GRAND_TOTAL_TAMPERED",
                severity="CRITICAL",
                field="claimed_total",
                expected_value=true_grand_total,
                actual_value=raw.claimed_total,
                message=(
                    f"Grand total fraud/math error: true total is {true_grand_total:.2f} {raw.currency.value}, "
                    f"but vendor claimed {raw.claimed_total:.2f} {raw.currency.value} "
                    f"(overcharge delta: {raw.claimed_total - true_grand_total:+.2f})."
                ),
            )
        )

    # Double-lock via shared core `AuditedFinancialTotals` contract from Release
    if not discrepancies:
        try:
            AuditedFinancialTotals(
                currency=raw.currency,
                items=[
                    MonetaryLineItem(
                        sku=it.sku,
                        description=it.description,
                        quantity=it.quantity,
                        unit_price=it.unit_price,
                        line_total=it.line_total,
                    )
                    for it in raw.items
                ],
                subtotal=raw.subtotal,
                discount=raw.discount,
                vat_rate=raw.vat_rate,
                vat_amount=raw.vat_amount,
                total_amount=raw.claimed_total,
            )
        except ValidationError as exc:
            discrepancies.append(
                AuditDiscrepancy(
                    code="SHARED_CONTRACT_MATH_VIOLATION",
                    severity="CRITICAL",
                    field="total_amount",
                    expected_value=true_grand_total,
                    actual_value=raw.claimed_total,
                    message=str(exc),
                )
            )

    return true_grand_total, discrepancies


def _resolve_tenant_vendor(
    tenant_id: str,
    raw: ExtractedInvoiceRaw,
    engine: Engine | None = None,
) -> tuple[dict[str, Any] | None, list[AuditDiscrepancy]]:
    """Resolve supplier inside the isolated tenant scope and check blacklist status."""
    vendors = fetch_tenant_rows("vendors", tenant_id, engine=engine)
    matched: dict[str, Any] | None = None

    if raw.vendor_tax_number:
        tax_clean = raw.vendor_tax_number.strip()
        matched = next((v for v in vendors if str(v["tax_number"]).strip() == tax_clean), None)

    if matched is None:
        vname_lower = raw.vendor_name.strip().lower()
        matched = next(
            (
                v
                for v in vendors
                if vname_lower in str(v["name_en"]).lower()
                or str(v["name_en"]).lower() in vname_lower
                or vname_lower in str(v["name_ar"])
            ),
            None,
        )

    if matched is None:
        return None, [
            AuditDiscrepancy(
                code="UNREGISTERED_OR_CROSS_TENANT_VENDOR",
                severity="CRITICAL",
                field="vendor_tax_number",
                expected_value=f"Registered active vendor in {tenant_id}",
                actual_value=raw.vendor_tax_number or raw.vendor_name,
                message=f"Vendor '{raw.vendor_name}' (Tax: {raw.vendor_tax_number}) is not registered under tenant {tenant_id}.",
            )
        ]

    if bool(matched.get("is_blacklisted")):
        return matched, [
            AuditDiscrepancy(
                code="VENDOR_BLACKLISTED",
                severity="CRITICAL",
                field="vendor_id",
                expected_value="is_blacklisted=False",
                actual_value=matched["vendor_id"],
                message=f"Vendor '{matched['name_en']}' ({matched['vendor_id']}) is BLACKLISTED. Immediate payment block.",
            )
        ]

    return matched, []


def _verify_po_three_way_match(
    tenant_id: str,
    raw: ExtractedInvoiceRaw,
    matched_vendor: dict[str, Any] | None,
    engine: Engine | None = None,
) -> tuple[bool, list[AuditDiscrepancy]]:
    """Match invoice header & line items against `purchase_orders` and `po_line_items`."""
    if not raw.po_number:
        return False, [
            AuditDiscrepancy(
                code="MISSING_PO_REFERENCE",
                severity="CRITICAL",
                field="po_number",
                expected_value="Valid approved PO number",
                actual_value=None,
                message="Invoice does not reference a Purchase Order number.",
            )
        ]

    po_rows = fetch_tenant_rows(
        "purchase_orders",
        tenant_id,
        where_clause="po_number = :po_no",
        params={"po_no": raw.po_number},
        engine=engine,
    )
    if not po_rows:
        return False, [
            AuditDiscrepancy(
                code="PO_NOT_FOUND_IN_TENANT",
                severity="CRITICAL",
                field="po_number",
                expected_value=f"Existing PO in {tenant_id}",
                actual_value=raw.po_number,
                message=f"Purchase Order '{raw.po_number}' does not exist in tenant '{tenant_id}'.",
            )
        ]

    po = po_rows[0]
    discrepancies: list[AuditDiscrepancy] = []

    if po["status"] not in {"APPROVED", "PARTIALLY_BILLED"}:
        discrepancies.append(
            AuditDiscrepancy(
                code="PO_NOT_OPEN_FOR_BILLING",
                severity="CRITICAL",
                field="po_status",
                expected_value="APPROVED or PARTIALLY_BILLED",
                actual_value=po["status"],
                message=f"PO '{raw.po_number}' has status '{po['status']}' and cannot be billed.",
            )
        )

    if matched_vendor is not None and po["vendor_id"] != matched_vendor["vendor_id"]:
        discrepancies.append(
            AuditDiscrepancy(
                code="PO_VENDOR_MISMATCH",
                severity="CRITICAL",
                field="vendor_id",
                expected_value=po["vendor_id"],
                actual_value=matched_vendor["vendor_id"],
                message=(
                    f"PO '{raw.po_number}' was issued to vendor '{po['vendor_id']}', "
                    f"but invoice is from '{matched_vendor['vendor_id']}'."
                ),
            )
        )

    if str(po["currency"]).upper() != raw.currency.value:
        discrepancies.append(
            AuditDiscrepancy(
                code="PO_CURRENCY_MISMATCH",
                severity="HIGH",
                field="currency",
                expected_value=po["currency"],
                actual_value=raw.currency.value,
                message=f"PO currency is {po['currency']}, but invoice billed in {raw.currency.value}.",
            )
        )

    po_items = fetch_tenant_rows(
        "po_line_items",
        tenant_id,
        where_clause="po_number = :po_no",
        params={"po_no": raw.po_number},
        engine=engine,
    )
    po_sku_map: dict[str, dict[str, Any]] = {str(row["sku"]).upper(): row for row in po_items}

    for inv_item in raw.items:
        po_item = po_sku_map.get(inv_item.sku)
        if po_item is None:
            discrepancies.append(
                AuditDiscrepancy(
                    code="UNORDERED_SKU_BILLED",
                    severity="CRITICAL",
                    field=inv_item.sku,
                    expected_value=list(po_sku_map.keys()),
                    actual_value=inv_item.sku,
                    message=f"SKU '{inv_item.sku}' is not authorized on Purchase Order '{raw.po_number}'.",
                )
            )
            continue

        po_unit_price = float(po_item["unit_price"])
        po_qty = float(po_item["quantity_ordered"])

        if inv_item.unit_price > po_unit_price + MATH_TOLERANCE:
            discrepancies.append(
                AuditDiscrepancy(
                    code="UNIT_PRICE_EXCEEDS_PO",
                    severity="CRITICAL",
                    field=f"{inv_item.sku}.unit_price",
                    expected_value=po_unit_price,
                    actual_value=inv_item.unit_price,
                    message=(
                        f"SKU '{inv_item.sku}' billed unit price ({inv_item.unit_price:.2f}) exceeds "
                        f"PO contracted price ({po_unit_price:.2f})."
                    ),
                )
            )

        if inv_item.quantity > po_qty + 1e-6:
            discrepancies.append(
                AuditDiscrepancy(
                    code="QUANTITY_EXCEEDS_PO",
                    severity="CRITICAL",
                    field=f"{inv_item.sku}.quantity",
                    expected_value=po_qty,
                    actual_value=inv_item.quantity,
                    message=(
                        f"SKU '{inv_item.sku}' billed quantity ({inv_item.quantity}) exceeds "
                        f"PO ordered quantity ({po_qty})."
                    ),
                )
            )

    return len(discrepancies) == 0, discrepancies


def persist_audited_invoice(
    tenant_id: str,
    raw: ExtractedInvoiceRaw,
    vendor_id: str,
    audit_status: AuditStatus,
    discrepancies: list[AuditDiscrepancy],
    engine: Engine | None = None,
) -> None:
    """Upsert audited invoice status and structured flags into ERP `invoices` table."""
    erp_status = "APPROVED" if audit_status == AuditStatus.APPROVED else "FLAGGED"
    try:
        parsed_issue = date.fromisoformat(raw.issue_date)
    except ValueError:
        parsed_issue = date(2026, 11, 15)
    due_str = (parsed_issue + timedelta(days=30)).isoformat()
    flags_payload = json.dumps([d.code for d in discrepancies], ensure_ascii=False)

    with get_tenant_connection(tenant_id, engine=engine) as conn:
        conn.execute(
            text("DELETE FROM invoices WHERE invoice_number = :inv_no AND tenant_id = :tid"),
            {"inv_no": raw.invoice_number, "tid": tenant_id},
        )
        conn.execute(
            text(
                "INSERT INTO invoices (invoice_number, tenant_id, po_number, vendor_id, status, "
                "issue_date, due_date, subtotal, vat_amount, discount, total_amount, audit_flags_json) "
                "VALUES (:invoice_number, :tenant_id, :po_number, :vendor_id, :status, "
                ":issue_date, :due_date, :subtotal, :vat_amount, :discount, :total_amount, :audit_flags_json)"
            ),
            {
                "invoice_number": raw.invoice_number,
                "tenant_id": tenant_id,
                "po_number": raw.po_number,
                "vendor_id": vendor_id,
                "status": erp_status,
                "issue_date": parsed_issue.isoformat(),
                "due_date": due_str,
                "subtotal": raw.subtotal,
                "vat_amount": raw.vat_amount,
                "discount": raw.discount,
                "total_amount": raw.claimed_total,
                "audit_flags_json": flags_payload,
            },
        )


def execute_three_way_audit(
    *,
    tenant_id: str,
    filename: str,
    modality_used: IngestionModality,
    deskew_applied: bool,
    attempts_used: int,
    raw: ExtractedInvoiceRaw,
    persist_to_erp: bool = False,
    audit_mode: str = "STRICT_ERP_3WAY",
    engine: Engine | None = None,
) -> AuditVerdictReport:
    """Run complete deterministic Stage-1 Accounting + Stage-2 Vendor/PO 3-Way Match."""
    true_total, math_discrepancies = compute_true_invoice_total(raw)
    math_valid = len(math_discrepancies) == 0

    if audit_mode == "STANDALONE_MATH_AUDIT":
        verdict = AuditStatus.APPROVED if math_valid else AuditStatus.FLAGGED_MATH_ERROR
        return AuditVerdictReport(
            tenant_id=tenant_id,
            filename=filename,
            modality_used=modality_used,
            deskew_applied=deskew_applied,
            attempts_used=attempts_used,
            audit_status=verdict,
            math_valid=math_valid,
            vendor_valid=True,
            po_match=True,
            computed_true_total=true_total,
            claimed_total=raw.claimed_total,
            extracted_invoice=raw,
            matched_vendor_id="EXTERNAL_STANDALONE",
            discrepancies=math_discrepancies,
            erp_persisted=False,
        )

    matched_vendor, vendor_discrepancies = _resolve_tenant_vendor(tenant_id, raw, engine=engine)
    vendor_valid = len(vendor_discrepancies) == 0

    po_match, po_discrepancies = _verify_po_three_way_match(tenant_id, raw, matched_vendor, engine=engine)

    all_discrepancies = [*math_discrepancies, *vendor_discrepancies, *po_discrepancies]

    # Deterministic Verdict Hierarchy (Human Architectural Decision #4)
    if not math_valid:
        verdict = AuditStatus.FLAGGED_MATH_ERROR
    elif not vendor_valid:
        verdict = AuditStatus.FLAGGED_VENDOR_RISK
    elif not po_match:
        verdict = AuditStatus.FLAGGED_PO_MISMATCH
    else:
        verdict = AuditStatus.APPROVED

    persisted = False
    if persist_to_erp and matched_vendor is not None:
        persist_audited_invoice(
            tenant_id=tenant_id,
            raw=raw,
            vendor_id=str(matched_vendor["vendor_id"]),
            audit_status=verdict,
            discrepancies=all_discrepancies,
            engine=engine,
        )
        persisted = True

    return AuditVerdictReport(
        tenant_id=tenant_id,
        filename=filename,
        modality_used=modality_used,
        deskew_applied=deskew_applied,
        attempts_used=attempts_used,
        audit_status=verdict,
        math_valid=math_valid,
        vendor_valid=vendor_valid,
        po_match=po_match,
        computed_true_total=true_total,
        claimed_total=raw.claimed_total,
        extracted_invoice=raw,
        matched_vendor_id=str(matched_vendor["vendor_id"]) if matched_vendor else None,
        discrepancies=all_discrepancies,
        erp_persisted=persisted,
    )
