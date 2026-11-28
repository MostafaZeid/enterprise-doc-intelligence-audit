"""Strict Pydantic Contracts for Agent #6: Legal Contract Review & Durable LangGraph HITL Approval.

Implements Stateful LangGraph Checkpointing & Human-in-the-Loop (`interrupt` + `Command(resume=...)`):
- Parses bilingual (Arabic/English) PDF contracts (`CONTRACT-2026-MSA-01_high_risk.pdf` or custom uploads).
- Flags dangerous legal/financial clauses (`Unlimited Liability`, `Auto-Renewal Price Escalation`,
  `Unilateral Termination`, etc.) with concrete redline recommendations.
- Suspends LangGraph execution via `langgraph.types.interrupt(...)`, persisting checkpoint blobs
  and step memoization into PostgreSQL/SQLite (`SQLAlchemyCheckpointSaver`) so execution survives
  process kills/restarts and resumes 48+ hours later upon RBAC-verified CFO / Legal decision with
  **zero duplicate upstream token consumption**.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class ContractRiskLevel(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class ContractWorkflowStatus(StrEnum):
    AUTO_APPROVED_LOW_RISK = "AUTO_APPROVED_LOW_RISK"
    PAUSED_AWAITING_HITL = "PAUSED_AWAITING_HITL"
    APPROVED_BY_HUMAN = "APPROVED_BY_HUMAN"
    APPROVED_WITH_REDLINES = "APPROVED_WITH_REDLINES"
    REJECTED_BY_HUMAN = "REJECTED_BY_HUMAN"


class HITLDecisionAction(StrEnum):
    APPROVE = "APPROVE"
    APPROVE_WITH_REDLINES = "APPROVE_WITH_REDLINES"
    REJECT = "REJECT"


class ContractClauseFinding(BaseModel):
    """Structured legal/financial risk clause identified in a contract."""

    clause_id: str = Field(description="Clause number or identifier.")
    category: str = Field(
        description="Canonical risk label (e.g., Unlimited Liability, Auto-Renewal with 30% Price Escalation)."
    )
    severity: ContractRiskLevel
    verbatim_excerpt: str = Field(description="Exact text excerpt from the PDF contract.")
    risk_explanation: str = Field(description="Why this clause exposes the company to financial/legal risk.")
    recommended_redline: str = Field(description="Suggested protective wording for Legal/Procurement.")


class ContractAnalyzeRequest(BaseModel):
    """Inbound contract analysis request."""

    tenant_id: str = Field(..., min_length=3, description="Mandatory tenant isolation ID.")
    document_path: str = Field(..., min_length=3, description="PDF path or sandbox filename.")
    submitted_by: str = Field(default="EMP-KSA-01", description="Employee submitting the contract.")
    language: str | None = Field(default=None, description="Optional UI language ('ar' or 'en') for localized risk output.")


class ContractHITLDecisionRequest(BaseModel):
    """Human-in-the-Loop resume signal sent by Finance Admin / Legal / CTO."""

    tenant_id: str = Field(..., min_length=3)
    reviewer_employee_id: str = Field(
        default="EMP-KSA-02",
        description="Authenticated approver employee_id (must hold MANAGER, FINANCE_ADMIN, or CTO role).",
    )
    decision: HITLDecisionAction
    reviewer_notes: str = Field(
        default="Reviewed flagged clauses and recorded executive decision.",
        min_length=3,
    )


class ContractReviewThread(BaseModel):
    """Durable, LangGraph-checkpointed contract review state persisted across server restarts."""

    thread_id: str
    tenant_id: str
    filename: str
    contract_title: str
    estimated_value_sar: float | None = None
    overall_risk_level: ContractRiskLevel
    requires_hitl_approval: bool
    workflow_status: ContractWorkflowStatus
    risk_clauses: list[ContractClauseFinding] = Field(default_factory=list)
    executive_summary: str
    submitted_by: str
    reviewed_by: str | None = None
    reviewer_role: str | None = None
    reviewer_notes: str | None = None
    created_at: str
    updated_at: str
    processing_ms: float = 0.0
    # Release — LangGraph & Durable Execution Telemetry
    checkpoint_id: str | None = Field(
        default=None,
        description="Latest LangGraph checkpoint UUID persisted in SQLAlchemyCheckpointSaver.",
    )
    langgraph_nodes_visited: list[str] = Field(
        default_factory=list,
        description="Ordered trace of LangGraph StateGraph nodes executed across runs.",
    )
    pending_interrupt_payload: dict[str, Any] | None = Field(
        default=None,
        description="Active LangGraph interrupt() payload when paused awaiting human approval.",
    )
    analysis_tokens_consumed: int = Field(
        default=0,
        description="Tokens consumed during initial PDF clause extraction & synthesis.",
    )
    resume_tokens_consumed: int = Field(
        default=0,
        description="Tokens consumed upon HITL resume (guaranteed 0 re-analysis tokens).",
    )
    llm_provider_used: str = Field(
        default="SOVEREIGN_DETERMINISTIC_FALLBACK",
        description="Winning provider in the Primary -> Secondary -> Sovereign fallback chain.",
    )
    llm_fallback_triggered: bool = Field(
        default=False,
        description="True if a primary LLM provider failed and automatic failover succeeded.",
    )
