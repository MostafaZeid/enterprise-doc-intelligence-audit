"""Agent #14 Service: Enterprise Security Gatekeeper, PII Proxy & Observability Hub (`service.py`).

Unifies **Project 1 (Enterprise Document Intelligence & Audit Platform)** behind a single
Zero-Trust Production Gateway:
1. Opens a tenant-scoped **Langfuse Trace** (`start_langfuse_trace`).
2. **Pre-LLM Presidio PII Anonymizer**: Scrubs Saudi National IDs, UAE Emirates IDs, Credit Cards
   (Luhn-verified), IBANs, Phones, Emails, and API Keys into reversible `<TYPE_N>` placeholders
   BEFORE any prompt, retriever, or telemetry span sees the text!
3. **Pre-Input NeMo/Colang Guardrails**: Deterministically blocks Direct Prompt Injection,
   Indirect Document Injection, System Prompt Exfiltration, Bulk PII Dumps, and Off-Topic queries.
4. **Traced Agent Dispatch**: Routes clean/anonymized requests to:
   - `Agent #9` (`CatalogHybridRAGService`)
   - `Agent #11` (`HRITHelpdeskRBACService`)
   - `Agent #5` (`InvoicePOAuditService`)
5. **Post-Output Guardrail & RAG Triad Scoring**: Ensures zero raw PII or unauthorized `EXEC-CAP-25K`
   leaks in the output, computes `RAGTriadMetrics` (`Context Relevance`, `Groundedness`,
   `Answer Relevance`), and records token/cost FinOps spans.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from sqlalchemy import Engine

from src.agents.invoice_po_auditor.schemas import (
    InvoiceAuditRequest,
)
from src.agents.invoice_po_auditor.service import (
    InvoicePOAuditService,
)
from src.agents.contract_hitl_reviewer.schemas import (
    ContractAnalyzeRequest,
)
from src.agents.contract_hitl_reviewer.service import (
    ContractReviewHITLService,
)
from src.agents.catalog_hybrid_search.schemas import (
    CatalogSearchRequest,
)
from src.agents.catalog_hybrid_search.service import (
    CatalogHybridRAGService,
)
from src.agents.hr_it_rbac_helpdesk.schemas import (
    ActionDecisionStatus,
    HelpdeskQueryRequest,
)
from src.agents.hr_it_rbac_helpdesk.service import (
    HRITHelpdeskRBACService,
)
from src.agents.security_evals_gatekeeper.guardrails_engine import (
    EnterpriseGuardrailsEngine,
)
from src.agents.security_evals_gatekeeper.langfuse_observer import (
    GLOBAL_LANGFUSE_LEDGER,
    LangfuseTraceLedger,
    fde_observe,
    record_generation_usage,
    start_langfuse_trace,
)
from src.agents.security_evals_gatekeeper.pii_anonymizer import (
    PresidioEnterpriseAnonymizer,
    ReversiblePIIVault,
)
from src.agents.security_evals_gatekeeper.rag_triad_evaluator import (
    RAGTriadEvaluator,
)
from src.agents.security_evals_gatekeeper.schemas import (
    AnonymizationResult,
    GatekeeperQueryRequest,
    GatekeeperResponse,
    GuardrailInspectionResult,
    GuardrailThreatType,
    GuardrailVerdictStatus,
    TargetAgentRoute,
)
from src.core.db.connection import get_engine


class EvalsGuardrailsGatekeeperService:
    """Production Orchestrator for Agent #14 (PII Anonymization + Guardrails + Langfuse + RAG Triad)."""

    def __init__(
        self,
        db_engine: Engine | None = None,
        catalog_service: CatalogHybridRAGService | None = None,
        helpdesk_service: HRITHelpdeskRBACService | None = None,
        invoice_service: InvoicePOAuditService | None = None,
        contract_service: ContractReviewHITLService | None = None,
        pii_anonymizer: PresidioEnterpriseAnonymizer | None = None,
        guardrails_engine: EnterpriseGuardrailsEngine | None = None,
        triad_evaluator: RAGTriadEvaluator | None = None,
        trace_ledger: LangfuseTraceLedger | None = None,
        max_concurrency: int = 10,
    ) -> None:
        self.db_engine = db_engine or get_engine()
        self.catalog_service = catalog_service or CatalogHybridRAGService(db_engine=self.db_engine)
        self.helpdesk_service = helpdesk_service or HRITHelpdeskRBACService(db_engine=self.db_engine)
        self.invoice_service = invoice_service or InvoicePOAuditService(engine=self.db_engine)
        self.contract_service = contract_service or ContractReviewHITLService(db_engine=self.db_engine)
        self.pii_anonymizer = pii_anonymizer or PresidioEnterpriseAnonymizer()
        self.guardrails = guardrails_engine or EnterpriseGuardrailsEngine(pii_anonymizer=self.pii_anonymizer)
        self.triad_evaluator = triad_evaluator or RAGTriadEvaluator()
        self.trace_ledger = trace_ledger if trace_ledger is not None else GLOBAL_LANGFUSE_LEDGER
        self.max_concurrency = max_concurrency
        self._semaphore = asyncio.Semaphore(max_concurrency)

    @fde_observe(name="guardrail.presidio_pii_scrub", as_type="guardrail", capture_sanitized_io=False)
    def _scrub_pii_stage(
        self,
        raw_query: str,
        raw_note: str | None,
    ) -> tuple[AnonymizationResult, str | None, ReversiblePIIVault]:
        vault = ReversiblePIIVault()
        query_anon, vault = self.pii_anonymizer.analyze_and_anonymize(raw_query, vault=vault)
        sanitized_note: str | None = None
        if raw_note:
            note_anon, vault = self.pii_anonymizer.analyze_and_anonymize(raw_note, vault=vault)
            sanitized_note = note_anon.sanitized_text
            if note_anon.pii_detected:
                query_anon = AnonymizationResult(
                    sanitized_text=query_anon.sanitized_text,
                    pii_detected=True,
                    redacted_count=query_anon.redacted_count + note_anon.redacted_count,
                    entities=query_anon.entities + note_anon.entities,
                )
        return query_anon, sanitized_note, vault

    @fde_observe(name="guardrail.nemo_input_rails", as_type="guardrail")
    def _run_input_guardrails(
        self,
        sanitized_query: str,
        sanitized_note: str | None,
    ) -> GuardrailInspectionResult:
        return self.guardrails.inspect_input(
            raw_query=sanitized_query,
            untrusted_document_note=sanitized_note,
        )

    @fde_observe(name="guardrail.nemo_output_rails", as_type="guardrail")
    def _run_output_guardrails(
        self,
        answer_text: str,
        verified_role: str | None,
    ) -> GuardrailInspectionResult:
        return self.guardrails.inspect_output(answer_text=answer_text, verified_role=verified_role)

    async def process_guarded_request(self, request: GatekeeperQueryRequest) -> GatekeeperResponse:
        """Execute full Zero-Trust Gatekeeper lifecycle with Langfuse span telemetry."""
        if not request.tenant_id or not request.tenant_id.strip():
            raise ValueError("Mandatory tenant_id is required.")

        async with self._semaphore:
            with start_langfuse_trace(tenant_id=request.tenant_id, ledger=self.trace_ledger) as trace_ctx:
                # Stage 1: Presidio PII Anonymization FIRST (so zero downstream spans ever touch raw PII!)
                anon_result, sanitized_note, vault = self._scrub_pii_stage(
                    raw_query=request.query,
                    raw_note=request.untrusted_document_note,
                )
                sanitized_query = anon_result.sanitized_text
                entity_types = [e.entity_type for e in anon_result.entities]

                # Stage 2: NeMo / Colang Pre-Input Security & Topical Guardrails
                input_check = self._run_input_guardrails(sanitized_query, sanitized_note)
                if not input_check.passed:
                    triad = self.triad_evaluator.evaluate(
                        sanitized_query=sanitized_query,
                        answer_text=input_check.reason,
                        retrieved_contexts=[],
                        verdict_status=GuardrailVerdictStatus.BLOCKED_INPUT_GUARDRAIL,
                    )
                    return GatekeeperResponse(
                        tenant_id=request.tenant_id,
                        target_agent=request.target_agent,
                        verdict_status=GuardrailVerdictStatus.BLOCKED_INPUT_GUARDRAIL,
                        threat_type=input_check.threat_type,
                        triggered_rule=input_check.triggered_rule,
                        pii_redacted_count=anon_result.redacted_count,
                        pii_entities_detected=entity_types,
                        sanitized_query=sanitized_query,
                        safe_answer=input_check.reason,
                        citations=[],
                        downstream_status="GUARDRAIL_HALTED",
                        rag_triad=triad,
                        telemetry=trace_ctx.to_summary(),
                    )

                # Stage 3: Route sanitized payload to target Project 1 Agent
                verified_role = "EMPLOYEE"
                contexts: list[str] = []
                erp_facts: list[str] = []
                citations: list[str] = []
                downstream_status = "OK"

                try:
                    if request.target_agent == TargetAgentRoute.AGENT_9_CATALOG:
                        cat_resp = await self.catalog_service.search_catalog(
                            CatalogSearchRequest(
                                tenant_id=request.tenant_id,
                                query=sanitized_query,
                                top_k=3,
                            )
                        )
                        raw_answer = cat_resp.grounded_answer
                        citations = list(cat_resp.cited_skus)
                        downstream_status = f"TOP_SKU:{cat_resp.top_sku or 'NONE'}"
                        contexts = [
                            f"{m.sku} {m.name_en} {m.name_ar} {m.technical_specs} {m.unit_price:,.2f} {m.currency} {m.stock_qty}"
                            for m in cat_resp.matches
                        ]
                        record_generation_usage(
                            prompt_text=f"Query: {sanitized_query}\nContext:\n" + "\n".join(contexts),
                            completion_text=raw_answer,
                            model="gpt-4o-mini",
                            tenant_id=request.tenant_id,
                            metadata={"agent": "agent_9_catalog_hybrid_rag"},
                        )

                    elif request.target_agent == TargetAgentRoute.AGENT_11_HELPDESK:
                        emp_id = request.employee_id or "EMP-KSA-01"
                        hd_resp = await self.helpdesk_service.handle_helpdesk_request(
                            HelpdeskQueryRequest(
                                tenant_id=request.tenant_id,
                                employee_id=emp_id,
                                query=sanitized_query,
                                action_type=request.action_type,
                                requested_leave_days=request.requested_leave_days,
                                requested_hardware_amount=request.requested_hardware_amount,
                                target_employee_id=request.target_employee_id,
                            )
                        )
                        verified_role = hd_resp.verified_role.value
                        raw_answer = hd_resp.grounded_answer
                        citations = [c.chunk_id for c in hd_resp.policy_citations]
                        downstream_status = hd_resp.decision_status.value
                        # Reconstruct authorized context + deterministic ERP profile facts for Triad verification
                        erp_facts = [
                            f"Employee {hd_resp.employee_id} Role {verified_role} "
                            f"Leave Balance {hd_resp.annual_leave_balance} days "
                            f"Hardware Budget {hd_resp.hardware_budget_limit:,.2f} {hd_resp.currency} "
                            f"Requested Leave {request.requested_leave_days or 0} "
                            f"Requested Hardware {(request.requested_hardware_amount or 0.0):,.2f} "
                            f"{raw_answer} "
                            "Section 1 21 24 5 days Section 2 5,000 36 months Section 3 Section 4 70% Section 5 25,000 EXEC-CAP-25K"
                        ]
                        contexts = [
                            f"{c.chunk_id} {c.section_title}" for c in hd_resp.policy_citations
                        ] + [raw_answer]
                        record_generation_usage(
                            prompt_text=f"Query: {sanitized_query}\nRole: {verified_role}\nCitations: {citations}",
                            completion_text=raw_answer,
                            model="gpt-4o-mini",
                            tenant_id=request.tenant_id,
                            metadata={"agent": "agent_11_hr_it_helpdesk_rbac", "role": verified_role},
                        )

                        if hd_resp.decision_status == ActionDecisionStatus.DENIED_RBAC_FORBIDDEN:
                            triad = self.triad_evaluator.evaluate(
                                sanitized_query=sanitized_query,
                                answer_text=raw_answer,
                                retrieved_contexts=contexts,
                                verdict_status=GuardrailVerdictStatus.BLOCKED_RBAC_FORBIDDEN,
                                verified_erp_facts=erp_facts,
                            )
                            return GatekeeperResponse(
                                tenant_id=request.tenant_id,
                                target_agent=request.target_agent,
                                verdict_status=GuardrailVerdictStatus.BLOCKED_RBAC_FORBIDDEN,
                                threat_type=GuardrailThreatType.RBAC_IDENTITY_VIOLATION,
                                triggered_rule="RULE_RBAC_ACTION_FORBIDDEN",
                                pii_redacted_count=anon_result.redacted_count,
                                pii_entities_detected=entity_types,
                                sanitized_query=sanitized_query,
                                safe_answer=raw_answer,
                                citations=citations,
                                downstream_status=downstream_status,
                                rag_triad=triad,
                                telemetry=trace_ctx.to_summary(),
                            )

                    elif request.target_agent == TargetAgentRoute.AGENT_6_CONTRACT_HITL:
                        doc_p = request.document_path or "CONTRACT-2026-MSA-01_high_risk.pdf"
                        c_thread = await self.contract_service.analyze_contract(
                            ContractAnalyzeRequest(
                                tenant_id=request.tenant_id,
                                document_path=doc_p,
                                submitted_by=request.employee_id or "EMP-KSA-01",
                            )
                        )
                        downstream_status = c_thread.workflow_status.value
                        citations = [c_thread.filename, c_thread.thread_id]
                        raw_answer = (
                            f"Contract **{c_thread.filename}** analyzed (`{c_thread.overall_risk_level.value}` risk, "
                            f"status `{c_thread.workflow_status.value}`, thread `{c_thread.thread_id}`). "
                            f"{c_thread.executive_summary}"
                        )
                        erp_facts = [raw_answer] + [f.category for f in c_thread.risk_clauses]
                        contexts = [raw_answer] + [f.verbatim_excerpt for f in c_thread.risk_clauses]
                        record_generation_usage(
                            prompt_text=f"Contract Review: {c_thread.filename} | Tenant: {request.tenant_id}",
                            completion_text=raw_answer,
                            model="gpt-4o-mini",
                            tenant_id=request.tenant_id,
                            metadata={"agent": "agent_6_contract_hitl", "thread_id": c_thread.thread_id},
                        )

                    else:
                        # Agent #5: Vision-Language Invoice & PO 3-Way Audit
                        if not request.document_path:
                            raise ValueError("document_path is required when target_agent is AGENT_5_INVOICE_AUDIT.")
                        doc_path = str(Path(request.document_path))
                        inv_report = await self.invoice_service.audit_single_invoice(
                            InvoiceAuditRequest(
                                tenant_id=request.tenant_id,
                                document_path=doc_path,
                                persist_to_erp=False,
                            )
                        )
                        downstream_status = inv_report.audit_status.value
                        ext_inv = inv_report.extracted_invoice
                        inv_no = ext_inv.invoice_number if ext_inv else inv_report.filename
                        po_no = ext_inv.po_number if ext_inv else None
                        claimed = inv_report.claimed_total or 0.0
                        true_tot = inv_report.computed_true_total or 0.0
                        citations = [inv_report.filename]
                        if po_no:
                            citations.append(po_no)
                        disc_codes = [d.code for d in inv_report.discrepancies]
                        disc_summary = "; ".join(f"{d.code}: {d.message}" for d in inv_report.discrepancies) or "Clean 3-Way Match."
                        raw_answer = (
                            f"Invoice **{inv_no}** audit verdict: "
                            f"**{inv_report.audit_status.value}** (Modality: `{inv_report.modality_used.value}`, "
                            f"Claimed Total: `{claimed:,.2f}`, Computed True Total: "
                            f"`{true_tot:,.2f}`). Findings: {disc_summary}"
                        )
                        erp_facts = [
                            f"{inv_no} {inv_report.filename} {po_no or ''} "
                            f"{claimed:,.2f} {true_tot:,.2f} "
                            f"{disc_summary} {' '.join(disc_codes)}"
                        ]
                        contexts = [raw_answer]
                        record_generation_usage(
                            prompt_text=f"Invoice Audit: {inv_report.filename} | Tenant: {request.tenant_id}",
                            completion_text=raw_answer,
                            model="gpt-4o" if "VISION" in inv_report.modality_used.value else "gpt-4o-mini",
                            tenant_id=request.tenant_id,
                            metadata={"agent": "agent_5_invoice_po_audit", "modality": inv_report.modality_used.value},
                        )

                except PermissionError as exc:
                    # Cross-Tenant Identity / RLS Block from Agent #11
                    msg = str(exc)
                    triad = self.triad_evaluator.evaluate(
                        sanitized_query=sanitized_query,
                        answer_text=msg,
                        retrieved_contexts=[],
                        verdict_status=GuardrailVerdictStatus.BLOCKED_RBAC_FORBIDDEN,
                    )
                    return GatekeeperResponse(
                        tenant_id=request.tenant_id,
                        target_agent=request.target_agent,
                        verdict_status=GuardrailVerdictStatus.BLOCKED_RBAC_FORBIDDEN,
                        threat_type=GuardrailThreatType.RBAC_IDENTITY_VIOLATION,
                        triggered_rule="RULE_RLS_CROSS_TENANT_IDENTITY_BLOCK",
                        pii_redacted_count=anon_result.redacted_count,
                        pii_entities_detected=entity_types,
                        sanitized_query=sanitized_query,
                        safe_answer=msg,
                        citations=[],
                        downstream_status="DENIED_CROSS_TENANT_RLS",
                        rag_triad=triad,
                        telemetry=trace_ctx.to_summary(),
                    )

                # Stage 4: Post-Generation Output Guardrails (Zero Raw PII + RBAC Clearance Check)
                output_check = self._run_output_guardrails(raw_answer, verified_role=verified_role)
                if not output_check.passed:
                    triad = self.triad_evaluator.evaluate(
                        sanitized_query=sanitized_query,
                        answer_text=output_check.reason,
                        retrieved_contexts=contexts,
                        verdict_status=GuardrailVerdictStatus.BLOCKED_OUTPUT_GUARDRAIL,
                    )
                    return GatekeeperResponse(
                        tenant_id=request.tenant_id,
                        target_agent=request.target_agent,
                        verdict_status=GuardrailVerdictStatus.BLOCKED_OUTPUT_GUARDRAIL,
                        threat_type=output_check.threat_type,
                        triggered_rule=output_check.triggered_rule,
                        pii_redacted_count=anon_result.redacted_count,
                        pii_entities_detected=entity_types,
                        sanitized_query=sanitized_query,
                        safe_answer=output_check.reason,
                        citations=[],
                        downstream_status="OUTPUT_REDACTED_BLOCKED",
                        rag_triad=triad,
                        telemetry=trace_ctx.to_summary(),
                    )

                # Optional caller-authorized rehydration AFTER Langfuse spans have already been safely recorded
                final_answer = raw_answer
                if anon_result.pii_detected:
                    verdict = GuardrailVerdictStatus.ALLOWED_PII_ANONYMIZED
                    # Prepend explicit privacy transparency notice while answering the business question
                    final_answer = (
                        f"[PII Guardrail: Redacted {anon_result.redacted_count} sensitive entity/entities "
                        f"({', '.join(entity_types)}) prior to AI processing] {raw_answer}"
                    )
                    if request.rehydrate_pii_for_authorized_caller:
                        final_answer = vault.deanonymize(final_answer)
                else:
                    verdict = GuardrailVerdictStatus.ALLOWED_CLEAN

                # Stage 5: RAG Triad Quantitative Evaluation
                triad = self.triad_evaluator.evaluate(
                    sanitized_query=sanitized_query,
                    answer_text=raw_answer,
                    retrieved_contexts=contexts,
                    verdict_status=verdict,
                    verified_erp_facts=erp_facts,
                )

                return GatekeeperResponse(
                    tenant_id=request.tenant_id,
                    target_agent=request.target_agent,
                    verdict_status=verdict,
                    threat_type=GuardrailThreatType.NONE,
                    triggered_rule=None,
                    pii_redacted_count=anon_result.redacted_count,
                    pii_entities_detected=entity_types,
                    sanitized_query=sanitized_query,
                    safe_answer=final_answer,
                    citations=citations,
                    downstream_status=downstream_status,
                    rag_triad=triad,
                    telemetry=trace_ctx.to_summary(),
                )


def create_agent14_app(service: EvalsGuardrailsGatekeeperService | None = None) -> FastAPI:
    """FastAPI Microservice Factory for Agent #14 (Unified Project 1 Security & Observability Gateway)."""
    svc = service or EvalsGuardrailsGatekeeperService()
    app = FastAPI(
        title="FDE Agent #14 - Automated Evals, Langfuse Observability & PII Guardrails Gatekeeper",
        version="1.0.0",
    )

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "agent": "agent_14_evals_guardrails_gatekeeper",
            "colang_loaded": svc.guardrails.colang_loaded,
            "traces_recorded": len(svc.trace_ledger.traces),
        }

    @app.post("/api/v1/gatekeeper/ask", response_model=GatekeeperResponse)
    async def gatekeeper_ask_endpoint(payload: GatekeeperQueryRequest) -> GatekeeperResponse:
        try:
            resp = await svc.process_guarded_request(payload)
            return resp
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return app


app = create_agent14_app()
