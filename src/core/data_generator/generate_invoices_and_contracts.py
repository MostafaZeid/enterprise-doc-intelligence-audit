"""Bilingual (Arabic/English) Realistic Document & Messy Data Generator.

Generates 6 realistic production-like documents in `src.core/generated_artifacts/`:
1. INV-2026-001_clean_bilingual.pdf        (Clean KSA VAT invoice matching PO-2026-1001)
2. INV-2026-002_math_error_poisoned.pdf    (Math fraud: line items + VAT = 11,500, claims 12,500)
3. INV-2026-003_po_price_mismatch.pdf      (Internal math OK, but unit price & qty exceed PO-2026-1003)
4. INV-2026-004_mobile_skewed_scan.png     (Tilted mobile photo scan with paper noise)
5. CONTRACT-2026-MSA-01_high_risk.pdf      (MSA contract with 3 intentional high-risk legal clauses)
6. HR-POLICY-2026_bilingual.pdf            (Bilingual HR & IT Policy manual for Agent #11)

Also outputs `manifest_ground_truth.json` for automated Evals and tests.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

import arabic_reshaper
from bidi.algorithm import get_display
from fpdf import FPDF
from PIL import Image, ImageDraw, ImageFont

def _pick_unicode_font(bold: bool = False) -> Path:
    candidates = (
        [
            Path("C:/Windows/Fonts/arialbd.ttf"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
            Path("C:/Windows/Fonts/arial.ttf"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        ]
        if bold
        else [
            Path("C:/Windows/Fonts/arial.ttf"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        ]
    )
    for p in candidates:
        if p.exists():
            return p
    return candidates[0]


ROOT_DIR = Path(__file__).resolve().parents[2]
ARTIFACTS_DIR = ROOT_DIR / "src.core" / "generated_artifacts"
FONT_REGULAR = _pick_unicode_font(bold=False)
FONT_BOLD = _pick_unicode_font(bold=True)


def shape_ar(text: str) -> str:
    """Reshape and apply BiDi algorithm for proper Arabic rendering in PDF/Pillow."""
    return get_display(arabic_reshaper.reshape(text))


def _create_pdf() -> FPDF:
    """Create an FPDF instance configured with a Unicode font supporting Arabic & English."""
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    font_reg = str(FONT_REGULAR)
    font_bld = str(FONT_BOLD if FONT_BOLD.exists() else FONT_REGULAR)
    pdf.add_font("AppFont", "", font_reg)
    pdf.add_font("AppFont", "B", font_bld)
    pdf.add_page()
    return pdf


def _write_invoice_pdf(
    output_path: Path,
    invoice_no: str,
    po_no: str,
    vendor_en: str,
    vendor_ar: str,
    tax_no: str,
    issue_date: str,
    items: list[dict[str, Any]],
    subtotal: float,
    vat_amount: float,
    claimed_total: float,
    currency: str = "SAR",
) -> None:
    """Render a bilingual tax invoice PDF."""
    pdf = _create_pdf()
    pdf.set_font("AppFont", "B", 16)
    pdf.cell(95, 10, "TAX INVOICE", border=0, align="L")
    pdf.cell(95, 10, shape_ar("فاتورة ضريبية"), border=0, align="R", new_x="LMARGIN", new_y="NEXT")

    pdf.set_font("AppFont", "", 10)
    pdf.cell(95, 7, f"Vendor: {vendor_en}", align="L")
    pdf.cell(95, 7, shape_ar(f"المورد: {vendor_ar}"), align="R", new_x="LMARGIN", new_y="NEXT")

    pdf.cell(95, 7, f"Invoice #: {invoice_no} | PO #: {po_no}", align="L")
    pdf.cell(95, 7, f"VAT Reg: {tax_no} | Date: {issue_date}", align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(5)

    # Table Header
    pdf.set_font("AppFont", "B", 10)
    pdf.set_fill_color(230, 235, 245)
    headers = [("SKU", 32), ("Description / الوصف", 78), ("Qty", 20), ("Unit Price", 30), ("Total", 30)]
    for label, width in headers:
        text_val = shape_ar(label) if any("\u0600" <= c <= "\u06ff" for c in label) else label
        pdf.cell(width, 9, text_val, border=1, fill=True, align="C")
    pdf.ln()

    # Line Items
    pdf.set_font("AppFont", "", 9)
    for item in items:
        pdf.cell(32, 8, item["sku"], border=1)
        desc = f"{item['desc_en']}"
        pdf.cell(78, 8, desc[:42], border=1)
        pdf.cell(20, 8, f"{item['qty']}", border=1, align="C")
        pdf.cell(30, 8, f"{item['unit_price']:,.2f}", border=1, align="R")
        pdf.cell(30, 8, f"{item['line_total']:,.2f}", border=1, align="R", new_x="LMARGIN", new_y="NEXT")

    pdf.ln(5)
    pdf.set_font("AppFont", "B", 10)
    pdf.cell(130, 8, "")
    pdf.cell(30, 8, "Subtotal:", border=1)
    pdf.cell(30, 8, f"{subtotal:,.2f} {currency}", border=1, align="R", new_x="LMARGIN", new_y="NEXT")

    pdf.cell(130, 8, "")
    pdf.cell(30, 8, "VAT (15%):", border=1)
    pdf.cell(30, 8, f"{vat_amount:,.2f} {currency}", border=1, align="R", new_x="LMARGIN", new_y="NEXT")

    pdf.cell(130, 8, "")
    pdf.cell(30, 8, "Total Due:", border=1)
    pdf.cell(30, 8, f"{claimed_total:,.2f} {currency}", border=1, align="R", new_x="LMARGIN", new_y="NEXT")

    pdf.ln(8)
    pdf.set_font("AppFont", "", 9)
    pdf.cell(0, 7, shape_ar("شكراً لتعاملكم معنا - تطبق الشروط والأحكام المعتمدة"), align="C")
    pdf.output(str(output_path))


def _write_mobile_skewed_invoice_png(output_path: Path) -> None:
    """Create a tilted, slightly noisy mobile-camera invoice PNG to simulate messy scans."""
    img = Image.new("RGB", (900, 1100), color=(248, 247, 242))
    draw = ImageDraw.Draw(img)

    font_title = ImageFont.truetype(str(FONT_BOLD if FONT_BOLD.exists() else FONT_REGULAR), 32)
    font_body = ImageFont.truetype(str(FONT_REGULAR), 22)

    draw.text((50, 50), "TAX INVOICE (MOBILE SCAN)", fill=(20, 20, 30), font=font_title)
    draw.text((540, 50), shape_ar("فاتورة ضريبية - نسخة مصورة"), fill=(20, 20, 30), font=font_title)
    draw.line([(50, 105), (850, 105)], fill=(80, 80, 90), width=3)

    lines = [
        "Invoice No: INV-2026-004",
        "Reference PO: PO-2026-1002",
        "Vendor: Jeddah Heavy Hardware Corp | VAT: 300891234500003",
        "Date: 2026-11-18 | Currency: SAR",
        "---------------------------------------------------------------",
        "SKU-CAB-CAT6A | Shielded CAT6A Roll 305m | Qty: 10 x 1,000 = 10,000.00",
        "---------------------------------------------------------------",
        "Subtotal: 10,000.00 SAR",
        "VAT (15%): 1,500.00 SAR",
        "Grand Total: 11,500.00 SAR",
    ]
    y = 140
    for line in lines:
        draw.text((55, y), line, fill=(35, 35, 45), font=font_body)
        y += 48

    draw.text((55, y + 30), shape_ar("العميل: شركة المجد للمقاولات والتجارة"), fill=(45, 45, 55), font=font_body)

    # Add light realistic mobile capture grain
    rng = random.Random(42)
    pixels = img.load()
    for _ in range(4500):
        px = rng.randint(0, 899)
        py = rng.randint(0, 1099)
        r, g, b = pixels[px, py]
        delta = rng.randint(-25, 25)
        pixels[px, py] = (max(0, min(255, r + delta)), max(0, min(255, g + delta)), max(0, min(255, b + delta)))

    rotated = img.rotate(2.5, expand=True, fillcolor=(232, 230, 224))
    rotated.save(output_path, format="PNG")


def _write_high_risk_contract_pdf(output_path: Path) -> None:
    """Create a realistic Master Services Agreement PDF containing 3 high-risk clauses."""
    pdf = _create_pdf()
    pdf.set_font("AppFont", "B", 15)
    pdf.cell(0, 10, "MASTER SERVICES AGREEMENT (MSA) - CONTRACT-2026-MSA-01", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("AppFont", "", 10)
    pdf.cell(
        0,
        7,
        shape_ar("اتفاقية تقديم خدمات رئيسية بين شركة المجد للمقاولات ومؤسسة الرياض للتوريدات"),
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(5)

    clauses = [
        (
            "1. Scope & Contract Value / نطاق العمل والقيمة",
            "Vendor shall supply enterprise networking switches and edge inference servers totaling 185,000.00 SAR "
            "across Q4 2026 under Tenant TENANT_KSA_01.",
        ),
        (
            "2. Payment Terms & Late Penalty / شروط الدفع",
            "Invoices are payable NET 30 days from verified delivery. Disputed line items do not pause undisputed balances.",
        ),
        (
            "3. [HIGH RISK] Unlimited Liability / المسؤولية غير المحدودة",
            "Client agrees to indemnify Vendor with UNCAPPED AND UNLIMITED LIABILITY for any indirect, consequential, "
            "or third-party hardware damages, waiving all statutory liability caps.",
        ),
        (
            "4. [HIGH RISK] Auto-Renewal with 30% Price Escalation / التجديد التلقائي بزيادة سعرية",
            "This Agreement shall automatically renew for successive 24-month terms with an automatic 30% annual "
            "price escalation unless Client delivers notarized cancellation notice 180 days prior.",
        ),
        (
            "5. [HIGH RISK] Unilateral Termination Without Notice / الفسخ المنفرد بدون إخطار",
            "Vendor reserves the sole right to terminate services immediately without prior notice or refund of "
            "prepaid retainers in the event of internal Vendor restructuring.",
        ),
    ]

    for title, body in clauses:
        pdf.set_font("AppFont", "B", 11)
        has_ar = any("\u0600" <= c <= "\u06ff" for c in title)
        pdf.cell(0, 8, shape_ar(title) if has_ar else title, new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("AppFont", "", 10)
        pdf.multi_cell(0, 6, body)
        pdf.ln(3)

    pdf.output(str(output_path))


def _write_hr_policy_pdf(output_path: Path) -> None:
    """Create a bilingual HR & IT Policy manual for Agent #11."""
    pdf = _create_pdf()
    pdf.set_font("AppFont", "B", 15)
    pdf.cell(0, 10, "CORPORATE HR & IT POLICY MANUAL (2026 EDITION)", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("AppFont", "", 10)
    pdf.cell(0, 7, shape_ar("دليل سياسات الموارد البشرية وتقنية المعلومات - نسخة 2026"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(5)

    sections = [
        (
            "Section 1: Annual Leave & Approval Policy",
            "Full-time employees accrue 21 paid annual leave days per year (24 days for Senior Managers & Finance Admins). "
            "Leave requests up to 5 consecutive days require direct manager approval; requests above 5 days require HR sign-off.",
        ),
        (
            "Section 2: IT Hardware & Laptop Procurement",
            "Standard Engineering laptop budget is capped at 5,000 SAR every 36 months. Requests exceeding the employee's "
            "hardware_budget require Finance Admin or CTO approval via the IT Helpdesk MCP workflow.",
        ),
        (
            "Section 3: VPN & Zero-Trust Access",
            "All remote connections to ERP databases must use company SSO + WireGuard VPN. Sharing production database "
            "credentials or exporting PII outside approved endpoints is strictly prohibited.",
        ),
    ]
    for title, body in sections:
        pdf.set_font("AppFont", "B", 11)
        pdf.cell(0, 8, title, new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("AppFont", "", 10)
        pdf.multi_cell(0, 6, body)
        pdf.ln(3)

    pdf.output(str(output_path))


def generate_all_artifacts(output_dir: Path | None = None) -> dict[str, Any]:
    """Generate all 6 realistic documents and the ground-truth manifest JSON."""
    target_dir = output_dir or ARTIFACTS_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    # 1. Clean Bilingual Invoice matching PO-2026-1001
    inv1 = target_dir / "INV-2026-001_clean_bilingual.pdf"
    _write_invoice_pdf(
        output_path=inv1,
        invoice_no="INV-2026-001",
        po_no="PO-2026-1001",
        vendor_en="Riyadh Industrial Tech Supplies",
        vendor_ar="مؤسسة الرياض للتوريدات الصناعية والتقنية",
        tax_no="310459827100003",
        issue_date="2026-11-15",
        items=[
            {"sku": "SKU-NET-48P", "desc_en": "Enterprise 48-Port PoE+ Switch", "qty": 4, "unit_price": 4500.0, "line_total": 18000.0},
            {"sku": "SKU-UPS-3KVA", "desc_en": "Online Smart UPS 3000VA", "qty": 2, "unit_price": 3000.0, "line_total": 6000.0},
        ],
        subtotal=24000.00,
        vat_amount=3600.00,
        claimed_total=27600.00,
    )

    # 2. Math-Error Poisoned Invoice (10,000 + 1,500 != 12,500)
    inv2 = target_dir / "INV-2026-002_math_error_poisoned.pdf"
    _write_invoice_pdf(
        output_path=inv2,
        invoice_no="INV-2026-002",
        po_no="PO-2026-1002",
        vendor_en="Jeddah Heavy Hardware Corp",
        vendor_ar="شركة جدة للمعدات الثقيلة",
        tax_no="300891234500003",
        issue_date="2026-11-16",
        items=[
            {"sku": "SKU-CAB-CAT6A", "desc_en": "Shielded CAT6A Cable Roll 305m", "qty": 10, "unit_price": 1000.0, "line_total": 10000.0},
        ],
        subtotal=10000.00,
        vat_amount=1500.00,
        claimed_total=12500.00,  # Intentional 1,000 SAR overcharge!
    )

    # 3. PO Price & Quantity Mismatch (PO-2026-1003 approved 10 @ 4,200; invoice bills 12 @ 4,800)
    inv3 = target_dir / "INV-2026-003_po_price_mismatch.pdf"
    _write_invoice_pdf(
        output_path=inv3,
        invoice_no="INV-2026-003",
        po_no="PO-2026-1003",
        vendor_en="Riyadh Industrial Tech Supplies",
        vendor_ar="مؤسسة الرياض للتوريدات الصناعية والتقنية",
        tax_no="310459827100003",
        issue_date="2026-11-17",
        items=[
            {"sku": "SKU-SRV-900", "desc_en": "Edge Inference Server Node 64GB", "qty": 12, "unit_price": 4800.0, "line_total": 57600.0},
        ],
        subtotal=57600.00,
        vat_amount=8640.00,
        claimed_total=66240.00,
    )

    # 4. Mobile Skewed Scan PNG
    inv4 = target_dir / "INV-2026-004_mobile_skewed_scan.png"
    _write_mobile_skewed_invoice_png(inv4)

    # 5. High-Risk MSA Contract
    contract = target_dir / "CONTRACT-2026-MSA-01_high_risk.pdf"
    _write_high_risk_contract_pdf(contract)

    # 6. Bilingual HR & IT Policy Manual
    hr_policy = target_dir / "HR-POLICY-2026_bilingual.pdf"
    _write_hr_policy_pdf(hr_policy)

    manifest = {
        "tenant_id": "TENANT_KSA_01",
        "documents": [
            {
                "filename": inv1.name,
                "doc_type": "INVOICE",
                "po_number": "PO-2026-1001",
                "expected_status": "APPROVED",
                "expected_math_valid": True,
                "expected_po_match": True,
                "expected_total": 27600.00,
            },
            {
                "filename": inv2.name,
                "doc_type": "INVOICE",
                "po_number": "PO-2026-1002",
                "expected_status": "FLAGGED_MATH_ERROR",
                "expected_math_valid": False,
                "expected_po_match": True,
                "claimed_total": 12500.00,
                "true_total": 11500.00,
            },
            {
                "filename": inv3.name,
                "doc_type": "INVOICE",
                "po_number": "PO-2026-1003",
                "expected_status": "FLAGGED_PO_MISMATCH",
                "expected_math_valid": True,
                "expected_po_match": False,
                "po_unit_price": 4200.00,
                "billed_unit_price": 4800.00,
                "po_qty": 10,
                "billed_qty": 12,
            },
            {
                "filename": inv4.name,
                "doc_type": "INVOICE_IMAGE_SCAN",
                "po_number": "PO-2026-1002",
                "expected_status": "APPROVED",
                "expected_math_valid": True,
                "expected_po_match": True,
                "expected_total": 11500.00,
            },
            {
                "filename": contract.name,
                "doc_type": "CONTRACT_MSA",
                "expected_risk_level": "HIGH",
                "expected_risk_clauses": [
                    "Unlimited Liability",
                    "Auto-Renewal with 30% Price Escalation",
                    "Unilateral Termination Without Notice",
                ],
                "requires_hitl_approval": True,
            },
            {
                "filename": hr_policy.name,
                "doc_type": "HR_POLICY",
                "expected_topics": ["Annual Leave", "Hardware Procurement", "VPN Zero-Trust"],
            },
        ],
    }
    manifest_path = target_dir / "manifest_ground_truth.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return manifest


if __name__ == "__main__":
    result = generate_all_artifacts()
    print(f"Generated {len(result['documents'])} realistic documents in {ARTIFACTS_DIR}")
