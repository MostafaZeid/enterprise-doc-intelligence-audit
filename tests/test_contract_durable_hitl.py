"""Durable LangGraph Contract Review & HITL Approval Verification."""

from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from src.agents.contract_hitl_reviewer.schemas import (
    ContractAnalyzeRequest,
    ContractHITLDecisionRequest,
    ContractWorkflowStatus,
    HITLDecisionAction,
)
from src.agents.contract_hitl_reviewer.service import ContractReviewHITLService
from src.core.data_generator.generate_invoices_and_contracts import generate_all_artifacts
from src.core.db.connection import get_engine
from src.core.db.seed_erp import seed_database
from src.gateway.app import app


@pytest.mark.anyio
async def test_contract_kill_and_restart_hitl_and_portal(tmp_path: Path) -> None:
    generate_all_artifacts()
    db_file = tmp_path / "hitl_restart.db"
    eng1 = get_engine(db_path=db_file)
    seed_database(engine=eng1, reset=True)

    svc1 = ContractReviewHITLService(db_engine=eng1)
    paused = await svc1.analyze_contract(
        ContractAnalyzeRequest(
            tenant_id="TENANT_KSA_01",
            document_path="CONTRACT-2026-MSA-01_high_risk.pdf",
            submitted_by="EMP-KSA-01",
        )
    )
    assert paused.workflow_status == ContractWorkflowStatus.PAUSED_AWAITING_HITL
    eng1.dispose()

    eng2 = get_engine(db_path=db_file)
    svc2 = ContractReviewHITLService(db_engine=eng2)
    resumed = await svc2.decide_hitl_thread(
        paused.thread_id,
        ContractHITLDecisionRequest(
            tenant_id="TENANT_KSA_01",
            reviewer_employee_id="EMP-KSA-02",
            decision=HITLDecisionAction.APPROVE_WITH_REDLINES,
        ),
    )
    assert resumed.workflow_status == ContractWorkflowStatus.APPROVED_WITH_REDLINES
    assert resumed.resume_tokens_consumed == 0
    eng2.dispose()

    client = TestClient(app)
    assert client.get("/health").status_code == 200
    assert client.get("/").status_code == 200
    assert client.get("/en").status_code == 200
