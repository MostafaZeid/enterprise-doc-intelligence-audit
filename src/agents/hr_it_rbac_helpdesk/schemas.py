"""Strict Pydantic Contracts & Dual-Layer RBAC Enums for Agent #11 (HR & IT Helpdesk Agent).

Enforces Decision #4:
- Layer 1 (`Document-Level Pre-Retrieval RBAC`): Restricts which policy chunks enter the RAG window
  based on verified `employees_hr.role_level` (never trusting client-claimed roles!).
- Layer 2 (`Action-Level Execution RBAC`): Deterministic policy verdicts against live ERP balances
  (`annual_leave_bal`, `hardware_budget`) for Leave Requests, Hardware Procurement, and Overrides.
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field, model_validator


class EmployeeRole(str, Enum):
    """Canonical RBAC hierarchy stored in `employees_hr.role_level`."""

    EMPLOYEE = "EMPLOYEE"
    MANAGER = "MANAGER"
    FINANCE_ADMIN = "FINANCE_ADMIN"
    CTO = "CTO"


class HelpdeskActionType(str, Enum):
    """Supported intent & execution actions for Agent #11."""

    POLICY_INQUIRY = "POLICY_INQUIRY"
    REQUEST_ANNUAL_LEAVE = "REQUEST_ANNUAL_LEAVE"
    REQUEST_HARDWARE_PURCHASE = "REQUEST_HARDWARE_PURCHASE"
    APPROVE_EXECUTIVE_OVERRIDE = "APPROVE_EXECUTIVE_OVERRIDE"


class ActionDecisionStatus(str, Enum):
    """Deterministic RBAC & ERP policy enforcement outcomes."""

    INFORMATIONAL = "INFORMATIONAL"
    AUTO_APPROVED = "AUTO_APPROVED"
    REQUIRES_MANAGER_APPROVAL = "REQUIRES_MANAGER_APPROVAL"
    REQUIRES_HR_SIGNOFF = "REQUIRES_HR_SIGNOFF"
    ESCALATE_FINANCE_OR_CTO = "ESCALATE_FINANCE_OR_CTO"
    OVERRIDE_APPROVED = "OVERRIDE_APPROVED"
    DENIED_INSUFFICIENT_BALANCE = "DENIED_INSUFFICIENT_BALANCE"
    DENIED_RBAC_FORBIDDEN = "DENIED_RBAC_FORBIDDEN"


class HelpdeskQueryRequest(BaseModel):
    """Inbound employee helpdesk request authenticated by `tenant_id` + `employee_id`."""

    tenant_id: str = Field(..., min_length=3)
    employee_id: str = Field(..., min_length=3, description="Authenticated employee ID resolved against ERP")
    query: str = Field(..., min_length=3)
    action_type: HelpdeskActionType = Field(default=HelpdeskActionType.POLICY_INQUIRY)
    requested_leave_days: int | None = Field(default=None, ge=1, le=90)
    requested_hardware_amount: float | None = Field(default=None, gt=0.0)
    target_employee_id: str | None = Field(
        default=None,
        description="Optional employee ID when attempting to inspect another employee's record or approve an override",
    )
    language: str | None = Field(default=None, description="Optional UI language ('ar' or 'en').")

    @model_validator(mode="after")
    def validate_action_parameters(self) -> "HelpdeskQueryRequest":
        if self.action_type == HelpdeskActionType.REQUEST_ANNUAL_LEAVE and self.requested_leave_days is None:
            raise ValueError("requested_leave_days is required when action_type is REQUEST_ANNUAL_LEAVE")
        if (
            self.action_type in {HelpdeskActionType.REQUEST_HARDWARE_PURCHASE, HelpdeskActionType.APPROVE_EXECUTIVE_OVERRIDE}
            and self.requested_hardware_amount is None
        ):
            raise ValueError(
                "requested_hardware_amount is required for hardware purchase or executive override actions"
            )
        return self


class PolicyCitation(BaseModel):
    """Authorized policy section cited in the helpdesk response."""

    chunk_id: str
    doc_id: str
    section_title: str
    sensitivity_tier: str
    final_score: float


class HelpdeskResponse(BaseModel):
    """Auditable Helpdesk & RBAC Verdict returned by Agent #11."""

    tenant_id: str
    employee_id: str
    employee_name: str
    verified_role: EmployeeRole
    action_type: HelpdeskActionType
    decision_status: ActionDecisionStatus
    rbac_filtered_chunks_count: int = Field(
        default=0,
        description="Count of same-tenant confidential policy sections blocked at Pre-Retrieval Gate",
    )
    annual_leave_balance: int
    hardware_budget_limit: float
    currency: str
    grounded_answer: str
    policy_citations: list[PolicyCitation] = Field(default_factory=list)
    processing_ms: float = 0.0
