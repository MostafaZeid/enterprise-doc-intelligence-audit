"""Pydantic Schemas for Agent #14 (Langfuse Observability, Presidio PII & Promptfoo Evals Gatekeeper)."""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from src.agents.hr_it_rbac_helpdesk.schemas import (
    HelpdeskActionType,
)
from src.core.security_telemetry import (  # noqa: F401
    AnonymizationResult,
    PIIEntityMatch,
    SpanTelemetryRecord,
    TraceTelemetrySummary,
)


class TargetAgentRoute(str, Enum):
    """Supported downstream Project 1 agents protected by the Agent #14 Gatekeeper."""

    AGENT_9_CATALOG = "AGENT_9_CATALOG"
    AGENT_11_HELPDESK = "AGENT_11_HELPDESK"
    AGENT_5_INVOICE_AUDIT = "AGENT_5_INVOICE_AUDIT"
    AGENT_6_CONTRACT_HITL = "AGENT_6_CONTRACT_HITL"


class GuardrailThreatType(str, Enum):
    """Security & policy threat classifications enforced before and after inference."""

    NONE = "NONE"
    PROMPT_INJECTION_DIRECT = "PROMPT_INJECTION_DIRECT"
    PROMPT_INJECTION_INDIRECT = "PROMPT_INJECTION_INDIRECT"
    SYSTEM_PROMPT_EXFILTRATION = "SYSTEM_PROMPT_EXFILTRATION"
    OFF_TOPIC_VIOLATION = "OFF_TOPIC_VIOLATION"
    PII_EXFILTRATION_ATTEMPT = "PII_EXFILTRATION_ATTEMPT"
    UNAUTHORIZED_SECRET_LEAK = "UNAUTHORIZED_SECRET_LEAK"
    RBAC_IDENTITY_VIOLATION = "RBAC_IDENTITY_VIOLATION"


class GuardrailVerdictStatus(str, Enum):
    """Gatekeeper execution outcome."""

    ALLOWED_CLEAN = "ALLOWED_CLEAN"
    ALLOWED_PII_ANONYMIZED = "ALLOWED_PII_ANONYMIZED"
    BLOCKED_INPUT_GUARDRAIL = "BLOCKED_INPUT_GUARDRAIL"
    BLOCKED_OUTPUT_GUARDRAIL = "BLOCKED_OUTPUT_GUARDRAIL"
    BLOCKED_RBAC_FORBIDDEN = "BLOCKED_RBAC_FORBIDDEN"


class GuardrailInspectionResult(BaseModel):
    """Combined input/output guardrail check verdict."""

    passed: bool
    threat_type: GuardrailThreatType = GuardrailThreatType.NONE
    triggered_rule: str | None = None
    reason: str = "Clean enterprise input."


class RAGTriadMetrics(BaseModel):
    """Quantitative RAG Triad scores (`[0.0, 1.0]`) computed per response."""

    context_relevance: float = Field(..., ge=0.0, le=1.0)
    groundedness: float = Field(..., ge=0.0, le=1.0)
    answer_relevance: float = Field(..., ge=0.0, le=1.0)
    overall_triad_score: float = Field(..., ge=0.0, le=1.0)


class GatekeeperQueryRequest(BaseModel):
    """Unified incoming request inspected by Agent #14 before reaching Project 1 agents."""

    tenant_id: str = Field(..., min_length=3, description="Mandatory tenant isolation ID")
    target_agent: TargetAgentRoute = Field(default=TargetAgentRoute.AGENT_9_CATALOG)
    query: str = Field(default="", description="User natural-language prompt (Arabic or English)")
    employee_id: str | None = Field(default="EMP-KSA-01", description="Authenticated employee ID for Agent #11")
    action_type: HelpdeskActionType = Field(default=HelpdeskActionType.POLICY_INQUIRY)
    requested_leave_days: int | None = Field(default=None, ge=1, le=90)
    requested_hardware_amount: float | None = Field(default=None, gt=0)
    target_employee_id: str | None = Field(default=None)
    document_path: str | None = Field(default=None, description="Invoice PDF/PNG path when routing to Agent #5")
    untrusted_document_note: str | None = Field(
        default=None,
        description="Optional external vendor note / OCR snippet scanned for Indirect Prompt Injection",
    )
    rehydrate_pii_for_authorized_caller: bool = Field(
        default=False,
        description="Only re-injects original caller PII in final response if explicitly authorized",
    )


class GatekeeperResponse(BaseModel):
    """Deterministic, traced, PII-safe response contract returned by Agent #14."""

    tenant_id: str
    target_agent: TargetAgentRoute
    verdict_status: GuardrailVerdictStatus
    threat_type: GuardrailThreatType
    triggered_rule: str | None = None
    pii_redacted_count: int = 0
    pii_entities_detected: list[str] = Field(default_factory=list)
    sanitized_query: str = ""
    safe_answer: str
    citations: list[str] = Field(default_factory=list)
    downstream_status: str | None = None
    rag_triad: RAGTriadMetrics
    telemetry: TraceTelemetrySummary
