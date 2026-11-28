"""Agent #6 Service: LangGraph Contract Risk StateGraph & Durable HITL Checkpointer (`service.py`).

Release Production Architecture:
1. **Modern `LangGraph` `StateGraph` (`langgraph >= 1.2`)**:
   - Nodes: `ingest_contract_pdf` -> `scan_contract_risks` -> (`hitl_approval_gate` | `finalize_contract_record`).
   - Uses native **`langgraph.types.interrupt(...)`** inside `hitl_approval_gate` to suspend execution
     cleanly to disk (`SQLAlchemyCheckpointSaver`) for 48+ hours without holding worker threads or sockets!
   - Resumes from the exact suspended super-step via **`Command(resume=...)`** even if the Python process
     was killed (`SIGKILL`) and restarted from a fresh `ContractReviewHITLService()` instance.
2. **Temporal / Inngest Durable Activity Memoization (`DurableWorkflowRunner`)**:
   - Wraps PDF parsing and LLM/Risk scanning in `run_durable_step(...)` so resuming after a crash or
     human interrupt consumes **`0` duplicate analysis tokens**.
3. **Multi-Provider LLM Failover (`call_llm_json_with_resilient_fallback`)**:
   - Automatically fails over (`Primary Cloud -> Secondary Backup -> Sovereign Deterministic`) if an upstream
     LLM API returns `HTTP 429 / 503` or times out.
4. **Zero-Trust RBAC & Tenant Isolation**:
   - Verifies approver role in `employees_hr` (`MANAGER`, `FINANCE_ADMIN`, `CTO`) and enforces `tenant_id`
     isolation on both the checkpoint saver and thread summary index.
"""

from __future__ import annotations

import asyncio
import operator
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any, Callable, TypedDict

from bidi.algorithm import get_display
from fastapi import FastAPI, HTTPException, Query
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pypdf import PdfReader
from sqlalchemy import Engine, text

from src.agents.contract_hitl_reviewer.schemas import (
    ContractAnalyzeRequest,
    ContractClauseFinding,
    ContractHITLDecisionRequest,
    ContractReviewThread,
    ContractRiskLevel,
    ContractWorkflowStatus,
    HITLDecisionAction,
)
from src.agents.security_evals_gatekeeper.langfuse_observer import (
    fde_observe,
)
from src.core.data_generator.generate_invoices_and_contracts import ARTIFACTS_DIR
from src.core.db.connection import get_engine, get_tenant_connection
from src.core.durable_execution import (
    DurableWorkflowRunner,
    SQLAlchemyCheckpointSaver,
)
from src.core.llm_gateway import call_llm_json_with_resilient_fallback

CHECKPOINT_INDEX_DDL = """
CREATE TABLE IF NOT EXISTS contract_hitl_checkpoints (
    thread_id        TEXT PRIMARY KEY,
    tenant_id        TEXT NOT NULL,
    filename         TEXT NOT NULL,
    workflow_status  TEXT NOT NULL,
    state_json       TEXT NOT NULL,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
)
"""

RISK_PATTERNS: list[dict[str, Any]] = [
    {
        "category": "Unlimited Liability",
        "severity": ContractRiskLevel.CRITICAL,
        "regex": re.compile(
            r"(unlimited\s+liability|uncapped\s+and\s+unlimited\s+liability|waiving\s+all\s+statutory\s+liability\s+caps|مسؤولية\s+غير\s+محدودة)",
            re.IGNORECASE,
        ),
        "explanation": "Exposes the company to uncapped financial damages including indirect and consequential losses.",
        "redline": "Cap aggregate vendor/client liability at 100% of total fees paid in the preceding 12 months, excluding indirect damages.",
    },
    {
        "category": "Auto-Renewal with 30% Price Escalation",
        "severity": ContractRiskLevel.HIGH,
        "regex": re.compile(
            r"(automatically\s+renew.*?(?:\d+%\s+annual\s+price\s+escalation|price\s+escalation|price\s+hike)|تجديد\s+تلقائي)",
            re.IGNORECASE | re.DOTALL,
        ),
        "explanation": "Locks procurement into multi-year auto-renewal with steep automatic price increases and an onerous notice window.",
        "redline": "Require mutual written consent for renewal and cap annual CPI price adjustments at <= 3% with 30-day email cancellation notice.",
    },
    {
        "category": "Unilateral Termination Without Notice",
        "severity": ContractRiskLevel.HIGH,
        "regex": re.compile(
            r"(terminate\s+services\s+immediately\s+without\s+prior\s+notice|without\s+prior\s+notice\s+or\s+refund|الفسخ\s+المنفرد)",
            re.IGNORECASE,
        ),
        "explanation": "Allows supplier to abruptly halt critical infrastructure delivery without notice while retaining prepaid funds.",
        "redline": "Require minimum 60-day prior written termination notice and full pro-rata refund of any unearned prepaid retainers.",
    },
    {
        "category": "Excessive Late Payment Penalty / Indemnity",
        "severity": ContractRiskLevel.MEDIUM,
        "regex": re.compile(
            r"(compounded\s+daily\s+penalty|non-refundable\s+penalty\s+of\s+[2-9]\d%|غرامة\s+تأخير\s+يومية)",
            re.IGNORECASE,
        ),
        "explanation": "Imposes punitive financial penalties disproportionate to commercial norms.",
        "redline": "Limit undisputed late payment remedies to standard commercial terms after a 15-business-day cure period.",
    },
]


class ContractGraphState(TypedDict, total=False):
    """Typed LangGraph State for Agent #6 Durable Contract Review & HITL Approval."""

    thread_id: str
    tenant_id: str
    document_path: str
    filename: str
    submitted_by: str
    language: str
    full_text: str
    contract_title: str
    estimated_value_sar: float | None
    risk_clauses: list[dict[str, Any]]
    overall_risk_level: str
    requires_hitl_approval: bool
    workflow_status: str
    executive_summary: str
    reviewed_by: str | None
    reviewer_role: str | None
    reviewer_notes: str | None
    analysis_tokens_consumed: int
    resume_tokens_consumed: int
    llm_provider_used: str
    llm_fallback_triggered: bool
    created_at: str
    updated_at: str
    visited_nodes: Annotated[list[str], operator.add]


def _extract_contract_text(pdf_path: Path) -> str:
    reader = PdfReader(str(pdf_path))
    lines_out: list[str] = []
    for page in reader.pages:
        raw = page.extract_text() or ""
        for line in raw.splitlines():
            s = line.strip()
            if not s:
                continue
            if any("\ufe70" <= ch <= "\ufeff" for ch in s):
                try:
                    s = get_display(s)
                except Exception:
                    pass
            lines_out.append(s)
    return "\n".join(lines_out)


class ContractReviewHITLService:
    """Production LangGraph Orchestrator for Agent #6 (`StateGraph` + `interrupt()` + `SQLAlchemyCheckpointSaver`)."""

    def __init__(
        self,
        db_engine: Engine | None = None,
        checkpointer: SQLAlchemyCheckpointSaver | None = None,
        durable_runner: DurableWorkflowRunner | None = None,
        primary_llm_override: Callable[..., Any] | None = None,
        secondary_llm_override: Callable[..., Any] | None = None,
        max_concurrency: int = 5,
    ) -> None:
        self.db_engine = db_engine or get_engine()
        self.checkpointer = checkpointer or SQLAlchemyCheckpointSaver(engine=self.db_engine)
        self.durable_runner = durable_runner or DurableWorkflowRunner(engine=self.db_engine)
        self.primary_llm_override = primary_llm_override
        self.secondary_llm_override = secondary_llm_override
        self.max_concurrency = max_concurrency
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._analysis_execution_count = 0
        self._ensure_checkpoint_table()
        self._compiled_graph = self._build_state_graph()

    @property
    def analysis_execution_count(self) -> int:
        """Counter proving upstream PDF/LLM risk scanning is NEVER re-executed on HITL resume."""
        return self._analysis_execution_count

    def _ensure_checkpoint_table(self) -> None:
        with self.db_engine.begin() as conn:
            conn.execute(text(CHECKPOINT_INDEX_DDL))

    def _resolve_document_path(self, doc_path_str: str) -> Path:
        candidate = Path(doc_path_str)
        if candidate.exists() and candidate.is_file():
            return candidate.resolve()
        fallback = (ARTIFACTS_DIR / candidate.name).resolve()
        if fallback.exists() and fallback.is_file():
            return fallback
        raise FileNotFoundError(f"Contract PDF not found: {doc_path_str}")

    @staticmethod
    def _scan_clauses(full_text: str) -> tuple[str, float | None, list[ContractClauseFinding]]:
        lines = [ln.strip() for ln in full_text.splitlines() if ln.strip()]
        title = lines[0][:120] if lines else "Enterprise Commercial Agreement"

        val_match = re.search(r"([\d,]+\.\d{2})\s*(?:SAR|AED|USD|EUR)", full_text, re.IGNORECASE)
        est_value = float(val_match.group(1).replace(",", "")) if val_match else None

        paragraphs = re.split(r"\n(?=\d+\.\s)", full_text)
        findings: list[ContractClauseFinding] = []

        for idx, rule in enumerate(RISK_PATTERNS, start=1):
            matched_excerpt: str | None = None
            clause_id = f"CLAUSE-RISK-{idx:02d}"
            for para in paragraphs:
                if rule["regex"].search(para):
                    compact = " ".join(para.splitlines())
                    num_m = re.match(r"^(\d+)\.", compact)
                    if num_m:
                        clause_id = f"Clause {num_m.group(1)}"
                    matched_excerpt = compact[:320]
                    break
            if matched_excerpt is None and rule["regex"].search(full_text):
                m = rule["regex"].search(full_text)
                if m:
                    start = max(0, m.start() - 60)
                    end = min(len(full_text), m.end() + 140)
                    matched_excerpt = " ".join(full_text[start:end].splitlines())

            if matched_excerpt:
                findings.append(
                    ContractClauseFinding(
                        clause_id=clause_id,
                        category=rule["category"],
                        severity=rule["severity"],
                        verbatim_excerpt=matched_excerpt,
                        risk_explanation=rule["explanation"],
                        recommended_redline=rule["redline"],
                    )
                )

        return title, est_value, findings

    def _build_state_graph(self):
        """Construct and compile the durable LangGraph `StateGraph` for Contract Review & HITL."""

        async def ingest_contract_pdf(state: ContractGraphState) -> dict[str, Any]:
            pdf_path = Path(state["document_path"])
            step_out, _ = await self.durable_runner.run_durable_step(
                workflow_id=state["thread_id"],
                tenant_id=state["tenant_id"],
                step_key="step_1_ingest_contract_pdf",
                input_payload={"filename": pdf_path.name},
                fn=lambda: {
                    "filename": pdf_path.name,
                    "full_text": _extract_contract_text(pdf_path),
                },
            )
            return {
                "filename": str(step_out["filename"]),
                "full_text": str(step_out["full_text"]),
                "visited_nodes": ["ingest_contract_pdf"],
            }

        async def scan_contract_risks(state: ContractGraphState) -> dict[str, Any]:
            full_text = state["full_text"]
            want_ar = state.get("language", "").lower() == "ar"

            async def _execute_scan_activity() -> dict[str, Any]:
                self._analysis_execution_count += 1
                title, est_val, det_findings = self._scan_clauses(full_text)
                lang_instr = (
                    "Return ALL fields (`clause_id`, `category`, `risk_explanation`, `recommended_redline`) in clear, natural Arabic ONLY."
                    if want_ar
                    else "Return ALL fields in clear, professional English ONLY."
                )

                fallback_report = await call_llm_json_with_resilient_fallback(
                    system_prompt=(
                        f"You are an Enterprise Legal Contract Risk Auditor. {lang_instr} "
                        "Identify high-risk commercial or legal clauses in the contract and return JSON: "
                        '{"clauses": [{"clause_id": "...", "category": "...", "severity": "HIGH", '
                        '"verbatim_excerpt": "...", "risk_explanation": "...", "recommended_redline": "..."}]}'
                    ),
                    user_text=full_text[:12000],
                    deterministic_fallback_fn=lambda: {
                        "clauses": [f.model_dump(mode="json") for f in det_findings]
                    },
                    primary_override_fn=self.primary_llm_override,
                    secondary_override_fn=self.secondary_llm_override,
                )

                merged_findings = list(det_findings)
                existing_cats = {f.category.lower() for f in merged_findings}
                for raw_item in fallback_report.parsed_payload.get("clauses", []):
                    try:
                        parsed = ContractClauseFinding.model_validate(raw_item)
                        if parsed.category.lower() not in existing_cats:
                            merged_findings.append(parsed)
                            existing_cats.add(parsed.category.lower())
                    except Exception:
                        continue

                severities = {f.severity for f in merged_findings}
                if ContractRiskLevel.CRITICAL in severities or len(merged_findings) >= 2:
                    overall_risk = ContractRiskLevel.HIGH
                    requires_hitl = True
                    wf_status = ContractWorkflowStatus.PAUSED_AWAITING_HITL
                elif ContractRiskLevel.HIGH in severities:
                    overall_risk = ContractRiskLevel.HIGH
                    requires_hitl = True
                    wf_status = ContractWorkflowStatus.PAUSED_AWAITING_HITL
                elif ContractRiskLevel.MEDIUM in severities:
                    overall_risk = ContractRiskLevel.MEDIUM
                    requires_hitl = True
                    wf_status = ContractWorkflowStatus.PAUSED_AWAITING_HITL
                else:
                    overall_risk = ContractRiskLevel.LOW
                    requires_hitl = False
                    wf_status = ContractWorkflowStatus.AUTO_APPROVED_LOW_RISK

                if merged_findings:
                    cats = ", ".join(f.category for f in merged_findings)
                    summary = (
                        f"Detected {len(merged_findings)} high-risk clause(s) ({cats}). "
                        f"Execution checkpointed ({state['thread_id']}) and PAUSED awaiting Finance Admin / Legal HITL sign-off."
                    )
                else:
                    summary = "No high-risk clauses detected. Contract meets standard procurement guardrails (Auto-Approved)."

                return {
                    "contract_title": title,
                    "estimated_value_sar": est_val,
                    "risk_clauses": [f.model_dump(mode="json") for f in merged_findings],
                    "overall_risk_level": overall_risk.value,
                    "requires_hitl_approval": requires_hitl,
                    "workflow_status": wf_status.value,
                    "executive_summary": summary,
                    "analysis_tokens_consumed": fallback_report.total_tokens,
                    "llm_provider_used": fallback_report.winning_provider,
                    "llm_fallback_triggered": fallback_report.fallback_triggered,
                }

            step_out, _ = await self.durable_runner.run_durable_step(
                workflow_id=state["thread_id"],
                tenant_id=state["tenant_id"],
                step_key="step_2_scan_contract_risks",
                input_payload={"filename": state["filename"], "language": state.get("language", "")},
                fn=_execute_scan_activity,
            )
            return {
                **step_out,
                "visited_nodes": ["scan_contract_risks"],
            }

        def route_after_risk_scan(state: ContractGraphState) -> str:
            if state.get("requires_hitl_approval"):
                return "hitl_approval_gate"
            return "finalize_contract_record"

        def hitl_approval_gate(state: ContractGraphState) -> dict[str, Any]:
            """Pause durable LangGraph execution until human CFO / Legal Counsel sends `Command(resume=...)`."""
            interrupt_request = {
                "thread_id": state["thread_id"],
                "tenant_id": state["tenant_id"],
                "filename": state["filename"],
                "overall_risk_level": state["overall_risk_level"],
                "flagged_categories": [c["category"] for c in state.get("risk_clauses", [])],
                "sla_wait_window_hours": 48,
                "required_roles": ["MANAGER", "FINANCE_ADMIN", "CTO"],
            }
            human_signal: dict[str, Any] = interrupt(interrupt_request)

            decision = str(human_signal["decision"])
            if decision == HITLDecisionAction.APPROVE.value:
                new_status = ContractWorkflowStatus.APPROVED_BY_HUMAN.value
            elif decision == HITLDecisionAction.APPROVE_WITH_REDLINES.value:
                new_status = ContractWorkflowStatus.APPROVED_WITH_REDLINES.value
            else:
                new_status = ContractWorkflowStatus.REJECTED_BY_HUMAN.value

            reviewer_display = str(human_signal["reviewed_by"])
            reviewer_role = str(human_signal["reviewer_role"])
            notes = str(human_signal["reviewer_notes"])
            now_iso = datetime.now(timezone.utc).isoformat()

            return {
                "workflow_status": new_status,
                "reviewed_by": reviewer_display,
                "reviewer_role": reviewer_role,
                "reviewer_notes": notes,
                "resume_tokens_consumed": 0,
                "updated_at": now_iso,
                "executive_summary": f"[{new_status}] Signed off by {reviewer_display} ({reviewer_role}): {notes}",
                "visited_nodes": ["hitl_approval_gate"],
            }

        def finalize_contract_record(state: ContractGraphState) -> dict[str, Any]:
            now_iso = datetime.now(timezone.utc).isoformat()
            return {
                "updated_at": state.get("updated_at") or now_iso,
                "visited_nodes": ["finalize_contract_record"],
            }

        builder = StateGraph(ContractGraphState)
        builder.add_node("ingest_contract_pdf", ingest_contract_pdf)
        builder.add_node("scan_contract_risks", scan_contract_risks)
        builder.add_node("hitl_approval_gate", hitl_approval_gate)
        builder.add_node("finalize_contract_record", finalize_contract_record)

        builder.add_edge(START, "ingest_contract_pdf")
        builder.add_edge("ingest_contract_pdf", "scan_contract_risks")
        builder.add_conditional_edges(
            "scan_contract_risks",
            route_after_risk_scan,
            {
                "hitl_approval_gate": "hitl_approval_gate",
                "finalize_contract_record": "finalize_contract_record",
            },
        )
        builder.add_edge("hitl_approval_gate", "finalize_contract_record")
        builder.add_edge("finalize_contract_record", END)

        return builder.compile(checkpointer=self.checkpointer)

    def _graph_config(self, thread_id: str, tenant_id: str) -> RunnableConfig:
        return {
            "configurable": {
                "thread_id": thread_id,
                "tenant_id": tenant_id,
            }
        }

    def _state_snapshot_to_thread(
        self,
        values: dict[str, Any],
        checkpoint_id: str | None,
        interrupt_payload: dict[str, Any] | None,
        processing_ms: float = 0.0,
    ) -> ContractReviewThread:
        clauses = [ContractClauseFinding.model_validate(c) for c in values.get("risk_clauses", [])]
        dedup_nodes: list[str] = []
        for n in values.get("visited_nodes", []):
            if not dedup_nodes or dedup_nodes[-1] != n:
                dedup_nodes.append(n)

        return ContractReviewThread(
            thread_id=str(values["thread_id"]),
            tenant_id=str(values["tenant_id"]),
            filename=str(values["filename"]),
            contract_title=str(values.get("contract_title") or "Enterprise Commercial Agreement"),
            estimated_value_sar=values.get("estimated_value_sar"),
            overall_risk_level=ContractRiskLevel(str(values["overall_risk_level"])),
            requires_hitl_approval=bool(values["requires_hitl_approval"]),
            workflow_status=ContractWorkflowStatus(str(values["workflow_status"])),
            risk_clauses=clauses,
            executive_summary=str(values["executive_summary"]),
            submitted_by=str(values["submitted_by"]),
            reviewed_by=values.get("reviewed_by"),
            reviewer_role=values.get("reviewer_role"),
            reviewer_notes=values.get("reviewer_notes"),
            created_at=str(values["created_at"]),
            updated_at=str(values["updated_at"]),
            processing_ms=processing_ms,
            checkpoint_id=checkpoint_id,
            langgraph_nodes_visited=dedup_nodes,
            pending_interrupt_payload=interrupt_payload,
            analysis_tokens_consumed=int(values.get("analysis_tokens_consumed") or 0),
            resume_tokens_consumed=int(values.get("resume_tokens_consumed") or 0),
            llm_provider_used=str(values.get("llm_provider_used") or "SOVEREIGN_DETERMINISTIC_FALLBACK"),
            llm_fallback_triggered=bool(values.get("llm_fallback_triggered") or False),
        )

    def _save_checkpoint_index(self, thread: ContractReviewThread) -> None:
        payload = thread.model_dump_json()
        with get_tenant_connection(thread.tenant_id, engine=self.db_engine) as conn:
            conn.execute(
                text("DELETE FROM contract_hitl_checkpoints WHERE thread_id = :tid AND tenant_id = :ten"),
                {"tid": thread.thread_id, "ten": thread.tenant_id},
            )
            conn.execute(
                text(
                    "INSERT INTO contract_hitl_checkpoints "
                    "(thread_id, tenant_id, filename, workflow_status, state_json, created_at, updated_at) "
                    "VALUES (:thread_id, :tenant_id, :filename, :workflow_status, :state_json, :created_at, :updated_at)"
                ),
                {
                    "thread_id": thread.thread_id,
                    "tenant_id": thread.tenant_id,
                    "filename": thread.filename,
                    "workflow_status": thread.workflow_status.value,
                    "state_json": payload,
                    "created_at": thread.created_at,
                    "updated_at": thread.updated_at,
                },
            )

    @fde_observe(name="agent_6.analyze_contract", as_type="agent")
    async def analyze_contract(self, request: ContractAnalyzeRequest) -> ContractReviewThread:
        """Execute LangGraph Contract StateGraph; interrupts to DB if HIGH/CRITICAL clauses are found."""
        started = time.perf_counter()
        pdf_path = self._resolve_document_path(request.document_path)
        now_iso = datetime.now(timezone.utc).isoformat()
        thread_id = f"HITL-{uuid.uuid4().hex[:10].upper()}"
        cfg = self._graph_config(thread_id=thread_id, tenant_id=request.tenant_id)

        initial_state: ContractGraphState = {
            "thread_id": thread_id,
            "tenant_id": request.tenant_id,
            "document_path": str(pdf_path),
            "filename": pdf_path.name,
            "submitted_by": request.submitted_by,
            "language": request.language or "en",
            "reviewed_by": None,
            "reviewer_role": None,
            "reviewer_notes": None,
            "resume_tokens_consumed": 0,
            "created_at": now_iso,
            "updated_at": now_iso,
            "visited_nodes": [],
        }

        async with self._semaphore:
            await self._compiled_graph.ainvoke(initial_state, config=cfg)
            snapshot = await self._compiled_graph.aget_state(cfg)

        checkpoint_id = (snapshot.config.get("configurable") or {}).get("checkpoint_id")
        interrupt_payload: dict[str, Any] | None = None
        if snapshot.tasks:
            for task in snapshot.tasks:
                if getattr(task, "interrupts", None):
                    raw_val = task.interrupts[0].value
                    if isinstance(raw_val, dict):
                        interrupt_payload = raw_val
                    break

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        thread = self._state_snapshot_to_thread(
            values=dict(snapshot.values),
            checkpoint_id=str(checkpoint_id) if checkpoint_id else None,
            interrupt_payload=interrupt_payload,
            processing_ms=elapsed_ms,
        )
        await asyncio.to_thread(self._save_checkpoint_index, thread)
        return thread

    def list_threads(self, tenant_id: str) -> list[ContractReviewThread]:
        """List all persisted HITL contract threads strictly scoped to `tenant_id`."""
        with get_tenant_connection(tenant_id, engine=self.db_engine) as conn:
            rows = conn.execute(
                text(
                    "SELECT state_json FROM contract_hitl_checkpoints "
                    "WHERE tenant_id = :ten ORDER BY updated_at DESC"
                ),
                {"ten": tenant_id},
            ).fetchall()
        return [ContractReviewThread.model_validate_json(r[0]) for r in rows]

    def get_thread(self, tenant_id: str, thread_id: str) -> ContractReviewThread:
        with get_tenant_connection(tenant_id, engine=self.db_engine) as conn:
            row = conn.execute(
                text(
                    "SELECT state_json FROM contract_hitl_checkpoints "
                    "WHERE tenant_id = :ten AND thread_id = :tid"
                ),
                {"ten": tenant_id, "tid": thread_id},
            ).first()
        if row is None:
            raise KeyError(f"Contract HITL thread '{thread_id}' not found under tenant '{tenant_id}'.")
        return ContractReviewThread.model_validate_json(row[0])

    @fde_observe(name="agent_6.decide_hitl_thread", as_type="agent")
    async def decide_hitl_thread(
        self,
        thread_id: str,
        request: ContractHITLDecisionRequest,
    ) -> ContractReviewThread:
        """Resume a paused LangGraph contract thread via `Command(resume=...)` after RBAC verification."""
        started = time.perf_counter()
        with get_tenant_connection(request.tenant_id, engine=self.db_engine) as conn:
            emp = conn.execute(
                text(
                    "SELECT employee_id, full_name, role_level FROM employees_hr "
                    "WHERE tenant_id = :ten AND employee_id = :eid"
                ),
                {"ten": request.tenant_id, "eid": request.reviewer_employee_id},
            ).mappings().first()

        if emp is None:
            raise PermissionError(
                f"Reviewer '{request.reviewer_employee_id}' does not exist in tenant '{request.tenant_id}'."
            )

        role = str(emp["role_level"]).upper()
        if role not in {"MANAGER", "FINANCE_ADMIN", "CTO"}:
            raise PermissionError(
                f"RBAC Block: Role '{role}' is not authorized to sign off on high-risk contracts. "
                "Requires MANAGER, FINANCE_ADMIN, or CTO."
            )

        # Verify thread belongs to this tenant before waking the LangGraph checkpointer
        existing_thread = await asyncio.to_thread(self.get_thread, request.tenant_id, thread_id)
        cfg = self._graph_config(thread_id=thread_id, tenant_id=request.tenant_id)

        resume_payload = {
            "decision": request.decision.value,
            "reviewed_by": f"{emp['full_name']} ({emp['employee_id']})",
            "reviewer_role": role,
            "reviewer_notes": request.reviewer_notes,
        }

        async with self._semaphore:
            snapshot_before = await self._compiled_graph.aget_state(cfg)
            if snapshot_before.values and snapshot_before.next:
                # True LangGraph resume from `SQLAlchemyCheckpointSaver` across restarts!
                await self._compiled_graph.ainvoke(Command(resume=resume_payload), config=cfg)
                snapshot_after = await self._compiled_graph.aget_state(cfg)
                checkpoint_id = (snapshot_after.config.get("configurable") or {}).get("checkpoint_id")
                elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
                updated = self._state_snapshot_to_thread(
                    values=dict(snapshot_after.values),
                    checkpoint_id=str(checkpoint_id) if checkpoint_id else existing_thread.checkpoint_id,
                    interrupt_payload=None,
                    processing_ms=elapsed_ms,
                )
            else:
                # Backward-compatible fallback if resuming a legacy pre-LangGraph row
                if request.decision == HITLDecisionAction.APPROVE:
                    new_status = ContractWorkflowStatus.APPROVED_BY_HUMAN
                elif request.decision == HITLDecisionAction.APPROVE_WITH_REDLINES:
                    new_status = ContractWorkflowStatus.APPROVED_WITH_REDLINES
                else:
                    new_status = ContractWorkflowStatus.REJECTED_BY_HUMAN
                now_iso = datetime.now(timezone.utc).isoformat()
                updated = existing_thread.model_copy(
                    update={
                        "workflow_status": new_status,
                        "reviewed_by": resume_payload["reviewed_by"],
                        "reviewer_role": role,
                        "reviewer_notes": request.reviewer_notes,
                        "updated_at": now_iso,
                        "pending_interrupt_payload": None,
                        "resume_tokens_consumed": 0,
                        "executive_summary": (
                            f"[{new_status.value}] Signed off by {emp['full_name']} ({role}): {request.reviewer_notes}"
                        ),
                    }
                )

        await asyncio.to_thread(self._save_checkpoint_index, updated)
        return updated


def create_agent6_app(service: ContractReviewHITLService | None = None) -> FastAPI:
    """FastAPI Microservice Factory for Agent #6 (LangGraph Contract Review & Durable HITL Approval)."""
    svc = service or ContractReviewHITLService()
    app = FastAPI(
        title="FDE Agent #6 - LangGraph Contract Review & Durable HITL Approval Service",
        version="2.0.0",
    )

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "agent": "agent_6_contract_hitl",
            "orchestrator": "langgraph_stategraph_v1",
            "checkpointer": "SQLAlchemyCheckpointSaver",
        }

    @app.post("/api/v1/contracts/analyze", response_model=ContractReviewThread)
    async def analyze_contract_endpoint(payload: ContractAnalyzeRequest) -> ContractReviewThread:
        try:
            return await svc.analyze_contract(payload)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/v1/contracts/threads", response_model=list[ContractReviewThread])
    async def list_threads_endpoint(tenant_id: str = Query(default="TENANT_KSA_01")) -> list[ContractReviewThread]:
        return svc.list_threads(tenant_id)

    @app.post("/api/v1/contracts/threads/{thread_id}/decide", response_model=ContractReviewThread)
    async def decide_thread_endpoint(
        thread_id: str,
        payload: ContractHITLDecisionRequest,
    ) -> ContractReviewThread:
        try:
            return await svc.decide_hitl_thread(thread_id, payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    return app


app = create_agent6_app()
