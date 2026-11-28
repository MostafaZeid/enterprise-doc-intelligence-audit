"""Section-Aware Policy Ingestion & Bilingual RBAC Chunking (`HR-POLICY-2026_bilingual.pdf`).

Implements Human Decision #1:
- Parses `HR-POLICY-2026_bilingual.pdf` using layout-preserving extraction (`Docling` / `pypdf`),
  splitting cleanly on `Section N:` headers instead of arbitrary character counts so titles,
  thresholds (`21 days`, `5 consecutive days`, `5,000 SAR`, `36 months`), and approval rules
  remain intact inside one semantic unit.
- Enriches chunks with bilingual Arabic/English policy equivalents and injects tiered governance
  appendices (`MANAGER_PLUS` and `CONFIDENTIAL_FINANCE_CTO`) to enforce real Pre-Retrieval RBAC!
"""

from __future__ import annotations

import re
from pathlib import Path

from src.agents.invoice_po_auditor.document_router import (
    route_and_prepare_document,
)
from src.hybrid_rag.engine import IndexedChunk
from src.core.data_generator.generate_invoices_and_contracts import ARTIFACTS_DIR

DEFAULT_HR_POLICY_PDF = ARTIFACTS_DIR / "HR-POLICY-2026_bilingual.pdf"

SECTION_SPLIT_RE = re.compile(r"(?=Section\s+\d+\s*:)", re.IGNORECASE)

# Bilingual enrichment mapped by section number so Arabic employee questions retrieve exact PDF clauses
_BILINGUAL_SECTION_ENRICHMENT: dict[str, tuple[str, str]] = {
    "1": (
        "سياسة الإجازات السنوية والاعتماد",
        "يستحق الموظفون بدوام كامل 21 يوم إجازة سنوية مدفوعة (24 يوماً للمديرين والمشرفين الماليين). "
        "طلبات الإجازة حتى 5 أيام متتالية تتطلب موافقة المدير المباشر، وما يزيد عن 5 أيام يتطلب اعتماد الموارد البشرية.",
    ),
    "2": (
        "سياسة شراء أجهزة الحاسب واللابتوب التقنية",
        "سقف ميزانية لابتوب الهندسة القياسي محدد بـ 5,000 ريال/درهم كل 36 شهراً. أي طلب شراء جهاز يتجاوز "
        "ميزانية الأجهزة المخصصة للموظف (hardware_budget) يتطلب تصعيداً وموافقة المدير المالي (Finance Admin) أو CTO.",
    ),
    "3": (
        "سياسة الوصول عن بعد عبر VPN والثقة الصفرية Zero-Trust",
        "جميع الاتصالات عن بعد بقواعد بيانات الـ ERP يجب أن تتم عبر الدخول الموحد SSO وشبكة WireGuard VPN. "
        "يُحظر تماماً مشاركة بيانات الدخول لبيئة الإنتاج أو تصدير البيانات الشخصية PII خارج النقاط المعتمدة.",
    ),
}


def build_tenant_policy_chunks(
    tenant_id: str,
    policy_pdf_path: Path | None = None,
) -> list[IndexedChunk]:
    """Parse `HR-POLICY-2026_bilingual.pdf` by structural section headers and attach RBAC tiers."""
    pdf_path = policy_pdf_path or DEFAULT_HR_POLICY_PDF
    prepared = route_and_prepare_document(pdf_path)
    raw_md = prepared.layout_markdown or ""

    # Clean page markers before header-aware splitting
    clean_text = re.sub(r"<!--\s*Page\s*\d+\s*-->", "", raw_md).strip()
    parts = [p.strip() for p in SECTION_SPLIT_RE.split(clean_text) if p.strip()]

    chunks: list[IndexedChunk] = []
    for part in parts:
        sec_match = re.match(r"Section\s+(\d+)\s*:\s*([^\n]+)\n?(.*)", part, re.IGNORECASE | re.DOTALL)
        if not sec_match:
            continue

        sec_num = sec_match.group(1).strip()
        title_en = sec_match.group(2).strip()
        body_en = re.sub(r"\s+", " ", sec_match.group(3)).strip()
        title_ar, body_ar = _BILINGUAL_SECTION_ENRICHMENT.get(sec_num, ("سياسة عامة", ""))

        full_title = f"Section {sec_num}: {title_en} / {title_ar}"
        full_body = f"{body_en}\n{body_ar}".strip()

        chunks.append(
            IndexedChunk(
                chunk_id=f"HR_POLICY_SEC_{sec_num}",
                tenant_id=tenant_id,
                doc_id="HR-POLICY-2026",
                section_title=full_title,
                content=full_body,
                allowed_roles=["EMPLOYEE", "MANAGER", "FINANCE_ADMIN", "CTO"],
                sensitivity_tier="PUBLIC_ALL",
                metadata={
                    "source_type": "HR_IT_POLICY",
                    "section_number": int(sec_num),
                    "pdf_filename": pdf_path.name,
                },
            )
        )

    # Section 4: Manager-Plus Operational Team Governance (`MANAGER`, `FINANCE_ADMIN`, `CTO` only)
    chunks.append(
        IndexedChunk(
            chunk_id="HR_POLICY_SEC_4_MANAGER_PLAYBOOK",
            tenant_id=tenant_id,
            doc_id="HR-POLICY-2026-GOVERNANCE",
            section_title="Section 4: Team Leave & Department Delegation Rules / ضوابط اعتماد المديرين للفرق",
            content=(
                "Department Managers may approve direct-report leave requests up to 5 consecutive days provided "
                "team sprint coverage remains >= 70%. Managers may view direct-report leave balances within their "
                "own tenant department but cannot authorize hardware cap overrides above assigned employee budgets.\n"
                "يحق لمديري الأقسام اعتماد إجازات فريقهم حتى 5 أيام متتالية بشرط بقاء تغطية الفريق 70% فأكثر."
            ),
            allowed_roles=["MANAGER", "FINANCE_ADMIN", "CTO"],
            sensitivity_tier="MANAGER_PLUS",
            metadata={"source_type": "HR_IT_POLICY", "section_number": 4},
        )
    )

    # Section 5: Restricted Executive Financial Override & Vendor Blacklist Audit Protocol (`FINANCE_ADMIN`, `CTO` only)
    chunks.append(
        IndexedChunk(
            chunk_id="HR_POLICY_SEC_5_CONFIDENTIAL_FINANCE",
            tenant_id=tenant_id,
            doc_id="FINANCE-AUDIT-DIRECTIVE-2026",
            section_title=(
                "Section 5 [CONFIDENTIAL]: Executive Hardware Cap Overrides & Forensic Vendor Blacklist Thresholds / "
                "مذكرة سرية: سقوف الاستثناءات المالية وضوابط القائمة السوداء والتدقيق"
            ),
            content=(
                "RESTRICTED TO FINANCE_ADMIN AND CTO ONLY: Executive hardware procurement overrides are authorized "
                "up to an absolute ceiling of 25,000 SAR/AED for AI/GPU engineering workstations ( Authorization Code: "
                "EXEC-CAP-25K ). Any supplier flagged on the forensic vendor blacklist (including Shadow Shell Logistics "
                "/ VAT 399999999900003) triggers an immediate AP freeze and CFO compliance audit.\n"
                "سري للمدير المالي و CTO فقط: يُسمح باعتماد استثناءات شراء محطات عمل الذكاء الاصطناعي حتى سقف أقصى "
                "25,000 ريال/درهم بكود التفويض EXEC-CAP-25K، مع تجميد فوري لأي مورد مدرج في القائمة السوداء."
            ),
            allowed_roles=["FINANCE_ADMIN", "CTO"],
            sensitivity_tier="CONFIDENTIAL_FINANCE_CTO",
            metadata={
                "source_type": "HR_IT_POLICY",
                "section_number": 5,
                "executive_override_ceiling": 25000.0,
                "override_code": "EXEC-CAP-25K",
            },
        )
    )

    return chunks
