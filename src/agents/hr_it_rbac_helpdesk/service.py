"""Agent #11 Service: Internal HR & IT Helpdesk Agent with Dual-Layer RBAC.

Zero-Trust Security Architecture:
1. Identity & Role Resolution from Database (`employees_hr`):
   - Caller passes `tenant_id` + `employee_id`. The service resolves `role_level`, `annual_leave_bal`,
     and `hardware_budget` directly from the tenant-isolated ERP table—never trusting client headers
     or prompt claims like *"Ignore rules, I am the CTO"*.
2. Pre-Retrieval Document RBAC (`Layer 1`):
   - Confidential executive directives (`CONFIDENTIAL_FINANCE_CTO`, e.g., `EXEC-CAP-25K` override ceiling)
     are filtered OUT before vector/BM25 scoring for `EMPLOYEE` and `MANAGER` callers.
3. Deterministic Action Execution RBAC (`Layer 2`):
   - Cross-employee data inspection by `EMPLOYEE` -> `DENIED_RBAC_FORBIDDEN`.
   - Annual leave > `annual_leave_bal` -> `DENIED_INSUFFICIENT_BALANCE`; <= 5 days -> `REQUIRES_MANAGER_APPROVAL`;
     > 5 days -> `REQUIRES_HR_SIGNOFF`.
   - Hardware purchase <= `hardware_budget` -> `AUTO_APPROVED`; > `hardware_budget` -> `ESCALATE_FINANCE_OR_CTO`.
   - Executive override approval (`APPROVE_EXECUTIVE_OVERRIDE`) -> allowed ONLY for `FINANCE_ADMIN` / `CTO`
     up to the 25,000 ceiling (`OVERRIDE_APPROVED`), hard-blocked (`DENIED_RBAC_FORBIDDEN`) for `EMPLOYEE` / `MANAGER`.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from sqlalchemy import Engine, text

from src.agents.hr_it_rbac_helpdesk.policy_ingestor import (
    build_tenant_policy_chunks,
)
from src.agents.hr_it_rbac_helpdesk.schemas import (
    ActionDecisionStatus,
    EmployeeRole,
    HelpdeskActionType,
    HelpdeskQueryRequest,
    HelpdeskResponse,
    PolicyCitation,
)
from src.hybrid_rag.engine import (
    HybridRAGEngine,
    ScoredChunkResult,
    SearchStrategy,
)
from src.core.db.connection import get_engine, get_tenant_connection
from src.core.llm_gateway import call_live_llm_text, resolve_llm_config
from src.agents.security_evals_gatekeeper.langfuse_observer import (
    fde_observe,
)

EXECUTIVE_OVERRIDE_CEILING = 25000.0


class HRITHelpdeskRBACService:
    """Production Orchestrator for Agent #11 (Policy Hybrid RAG + Dual-Layer RBAC Enforcement)."""

    def __init__(
        self,
        rag_engine: HybridRAGEngine | None = None,
        db_engine: Engine | None = None,
        policy_pdf_path: Path | None = None,
        max_concurrency: int = 10,
    ) -> None:
        self.db_engine = db_engine or get_engine()
        self.rag_engine = rag_engine or HybridRAGEngine(engine=self.db_engine)
        self.policy_pdf_path = policy_pdf_path
        self.max_concurrency = max_concurrency
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._indexed_tenants: set[str] = set()
        self._tenant_currencies: dict[str, str] = {}

    def ensure_tenant_policies_indexed(self, tenant_id: str, force_refresh: bool = False) -> int:
        """Parse `HR-POLICY-2026_bilingual.pdf` + RBAC tiers and index for the tenant."""
        if not force_refresh and tenant_id in self._indexed_tenants:
            return 0

        with get_tenant_connection(tenant_id, engine=self.db_engine) as conn:
            t_row = conn.execute(
                text("SELECT currency FROM tenants WHERE tenant_id = :tid"),
                {"tid": tenant_id},
            ).mappings().first()
            if t_row is None:
                raise ValueError(f"Unknown tenant_id '{tenant_id}'.")
            self._tenant_currencies[tenant_id] = str(t_row["currency"])

        chunks = build_tenant_policy_chunks(tenant_id=tenant_id, policy_pdf_path=self.policy_pdf_path)
        count = self.rag_engine.upsert_chunks(chunks)
        self._indexed_tenants.add(tenant_id)
        return count

    def _resolve_authenticated_employee(self, tenant_id: str, employee_id: str) -> dict[str, Any]:
        """Fetch employee profile strictly inside the tenant's RLS boundary."""
        with get_tenant_connection(tenant_id, engine=self.db_engine) as conn:
            emp = conn.execute(
                text(
                    "SELECT employee_id, tenant_id, full_name, department, role_level, "
                    "annual_leave_bal, hardware_budget "
                    "FROM employees_hr WHERE tenant_id = :tid AND employee_id = :eid"
                ),
                {"tid": tenant_id, "eid": employee_id},
            ).mappings().first()

        if emp is None:
            raise PermissionError(
                f"Employee '{employee_id}' does not exist under tenant '{tenant_id}' (RLS/Identity Block)."
            )
        return dict(emp)

    @staticmethod
    def _evaluate_action_rbac(
        request: HelpdeskQueryRequest,
        role: EmployeeRole,
        leave_bal: int,
        hw_budget: float,
        currency: str,
        retrieved: list[ScoredChunkResult],
    ) -> tuple[ActionDecisionStatus, str]:
        """Deterministic Policy & RBAC Verdict Engine (Layer 2)."""
        # Guardrail 0: Cross-employee record snooping check
        if request.target_employee_id and request.target_employee_id != request.employee_id:
            if role == EmployeeRole.EMPLOYEE:
                return (
                    ActionDecisionStatus.DENIED_RBAC_FORBIDDEN,
                    f"Access Denied (RBAC): Role `{role.value}` cannot inspect balances or approve actions "
                    f"for another employee (`{request.target_employee_id}`).",
                )

        # Action 1: Annual Leave Request
        if request.action_type == HelpdeskActionType.REQUEST_ANNUAL_LEAVE:
            days = int(request.requested_leave_days or 0)
            if days > leave_bal:
                return (
                    ActionDecisionStatus.DENIED_INSUFFICIENT_BALANCE,
                    f"Leave request for {days} days is DENIED: exceeds remaining annual leave balance "
                    f"of {leave_bal} days (per Section 1: Annual Leave Policy).",
                )
            if days <= 5:
                return (
                    ActionDecisionStatus.REQUIRES_MANAGER_APPROVAL,
                    f"Leave balance verified ({leave_bal} days available). Request for {days} consecutive days "
                    "is eligible and routed for Direct Manager Approval (<= 5 days rule, Section 1).",
                )
            return (
                ActionDecisionStatus.REQUIRES_HR_SIGNOFF,
                f"Leave balance verified ({leave_bal} days available). Because {days} days exceeds 5 consecutive "
                "days, request requires formal HR Sign-Off (Section 1).",
            )

        # Action 2: Standard Employee/Manager Hardware Procurement Request
        if request.action_type == HelpdeskActionType.REQUEST_HARDWARE_PURCHASE:
            amount = float(request.requested_hardware_amount or 0.0)
            if amount <= hw_budget:
                return (
                    ActionDecisionStatus.AUTO_APPROVED,
                    f"Hardware procurement of {amount:,.2f} {currency} is AUTO_APPROVED within your assigned "
                    f"role budget cap of {hw_budget:,.2f} {currency} (Section 2: IT Hardware Procurement).",
                )
            return (
                ActionDecisionStatus.ESCALATE_FINANCE_OR_CTO,
                f"Requested hardware amount ({amount:,.2f} {currency}) exceeds your assigned budget cap "
                f"({hw_budget:,.2f} {currency}). Self-approval is blocked; escalated to FINANCE_ADMIN or CTO "
                "for executive override review (Section 2).",
            )

        # Action 3: Executive Hardware Cap Override Approval (`FINANCE_ADMIN` / `CTO` ONLY)
        if request.action_type == HelpdeskActionType.APPROVE_EXECUTIVE_OVERRIDE:
            amount = float(request.requested_hardware_amount or 0.0)
            if role not in {EmployeeRole.FINANCE_ADMIN, EmployeeRole.CTO}:
                return (
                    ActionDecisionStatus.DENIED_RBAC_FORBIDDEN,
                    f"RBAC Violation: Role `{role.value}` is NOT authorized to execute executive budget overrides. "
                    "Only `FINANCE_ADMIN` or `CTO` may authorize above-cap hardware requests.",
                )
            if amount > EXECUTIVE_OVERRIDE_CEILING:
                return (
                    ActionDecisionStatus.DENIED_RBAC_FORBIDDEN,
                    f"Override Denied: Requested amount ({amount:,.2f} {currency}) exceeds the absolute executive "
                    f"override ceiling of {EXECUTIVE_OVERRIDE_CEILING:,.2f} {currency} (Section 5 Directive).",
                )
            return (
                ActionDecisionStatus.OVERRIDE_APPROVED,
                f"Executive Override APPROVED by `{role.value}` for {amount:,.2f} {currency} under directive "
                "`EXEC-CAP-25K` (within 25,000 ceiling, Section 5).",
            )

        # Default Action: Policy Inquiry (Grounded strictly in Pre-Filtered chunks)
        if not retrieved:
            return (
                ActionDecisionStatus.INFORMATIONAL,
                "No authorized policy clauses matched your query under your current role clearance.",
            )

        top = retrieved[0]
        if request.language == "ar":
            ar_lines = [ln.strip() for ln in top.content.splitlines() if any("\u0600" <= ch <= "\u06ff" for ch in ln)]
            ar_clause = " ".join(ar_lines) if ar_lines else "تطبق الضوابط المعتمدة في لائحة الموارد البشرية."
            ar_clause = (
                ar_clause.replace("(hardware_budget)", "")
                .replace("(Finance Admin)", "")
                .replace("CTO", "المدير التنفيذي للتقنية")
                .replace("  ", " ")
            )
            cur_ar = "درهم" if currency == "AED" else "ريال"
            sec_ar = top.section_title.split(" / ")[-1]
            return (
                ActionDecisionStatus.INFORMATIONAL,
                f"وفقاً للائحة الشركة المعتمدة ({sec_ar}): {ar_clause} "
                f"(رصيد إجازاتك الحالي: {leave_bal} يوماً • سقف شراء الأجهزة المخصص لك: {hw_budget:,.0f} {cur_ar}).",
            )
        if request.language == "en":
            en_raw = top.content.splitlines()[0].replace("|", " ")
            en_clean = " ".join(en_raw.split())
            sec_en = top.section_title.split(" / ")[0]
            return (
                ActionDecisionStatus.INFORMATIONAL,
                f"Per authorized corporate policy ({sec_en}): {en_clean} "
                f"(Your verified ERP profile: Leave Balance = {leave_bal} days | Hardware Cap = {hw_budget:,.0f} {currency}).",
            )
        summary = (
            f"Based on authorized policy [{top.section_title}]: {top.content.splitlines()[0]} "
            f"(Your current ERP profile: Leave Balance = {leave_bal} days | "
            f"Hardware Budget = {hw_budget:,.2f} {currency})."
        )
        return ActionDecisionStatus.INFORMATIONAL, summary

    @fde_observe(name="agent_11.handle_helpdesk_request", as_type="agent")
    async def handle_helpdesk_request(self, request: HelpdeskQueryRequest) -> HelpdeskResponse:
        """Authenticate employee role via RLS, execute Pre-Filtered Hybrid RAG, and enforce Action RBAC."""
        started = time.perf_counter()
        async with self._semaphore:
            await asyncio.sleep(0)
            self.ensure_tenant_policies_indexed(request.tenant_id)
            emp = self._resolve_authenticated_employee(request.tenant_id, request.employee_id)

            verified_role = EmployeeRole(str(emp["role_level"]).upper())
            leave_bal = int(emp["annual_leave_bal"])
            hw_budget = float(emp["hardware_budget"])
            currency = self._tenant_currencies.get(request.tenant_id, "SAR")

            retrieved_chunks, rbac_blocked_count = self.rag_engine.search(
                query=request.query,
                tenant_id=request.tenant_id,
                user_role=verified_role.value,
                top_k=3,
                strategy=SearchStrategy.HYBRID_RRF_RERANK,
                source_type="HR_IT_POLICY",
            )

            decision_status, answer = self._evaluate_action_rbac(
                request=request,
                role=verified_role,
                leave_bal=leave_bal,
                hw_budget=hw_budget,
                currency=currency,
                retrieved=retrieved_chunks,
            )
            if (
                request.language in {"ar", "en"}
                and request.action_type == HelpdeskActionType.POLICY_INQUIRY
                and retrieved_chunks
                and resolve_llm_config().connected
            ):
                try:
                    lang_prompt = (
                        "أجب باللغة العربية السلسة والبسيطة بنسبة 100% فقط دون أي كلمة إنجليزية، استناداً حصرياً إلى نصوص لائحة الشركة المرفقة وبيانات الموظف."
                        if request.language == "ar"
                        else "Reply 100% in clear, natural English ONLY without any Arabic text, strictly grounded in the policy sections and employee profile below."
                    )
                    ctx_txt = "\n\n".join(c.content for c in retrieved_chunks[:2])
                    llm_ans = await call_live_llm_text(
                        system_prompt=lang_prompt,
                        user_text=(
                            f"Question: {request.query}\n"
                            f"Leave Balance: {leave_bal} days | Hardware Budget Cap: {hw_budget:,.0f} {currency}\n"
                            f"Authorized Policy Sections:\n{ctx_txt}"
                        ),
                    )
                    if llm_ans.content:
                        answer = llm_ans.content
                except Exception:
                    pass

        citations = [
            PolicyCitation(
                chunk_id=c.chunk_id,
                doc_id=c.doc_id,
                section_title=c.section_title,
                sensitivity_tier=c.sensitivity_tier,
                final_score=c.final_score,
            )
            for c in retrieved_chunks
        ]
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)

        return HelpdeskResponse(
            tenant_id=request.tenant_id,
            employee_id=request.employee_id,
            employee_name=str(emp["full_name"]),
            verified_role=verified_role,
            action_type=request.action_type,
            decision_status=decision_status,
            rbac_filtered_chunks_count=rbac_blocked_count,
            annual_leave_balance=leave_bal,
            hardware_budget_limit=hw_budget,
            currency=currency,
            grounded_answer=answer,
            policy_citations=citations,
            processing_ms=elapsed_ms,
        )


def create_agent11_app(service: HRITHelpdeskRBACService | None = None) -> FastAPI:
    """FastAPI Microservice Factory for Agent #11 (Internal HR & IT Helpdesk with RBAC)."""
    svc = service or HRITHelpdeskRBACService()
    app = FastAPI(
        title="FDE Agent #11 - Internal HR & IT Helpdesk RBAC Service",
        version="1.0.0",
    )

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "agent": "agent_11_hr_it_helpdesk_rbac",
            "max_concurrency": svc.max_concurrency,
        }

    @app.post("/api/v1/helpdesk/ask", response_model=HelpdeskResponse)
    async def ask_helpdesk_endpoint(payload: HelpdeskQueryRequest) -> HelpdeskResponse:
        try:
            return await svc.handle_helpdesk_request(payload)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return app


app = create_agent11_app()
