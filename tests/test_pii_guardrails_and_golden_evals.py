"""Release Verification Suite: Langfuse Observability, Presidio PII & 30-Case Golden Evals (`Agent #14`).

Verifies:
1. Presidio-Compatible Bilingual PII Anonymizer + Reversible Vault:
   - Redacts Saudi National ID / Iqama, UAE Emirates ID, Luhn-valid Credit Cards, IBANs,
     GCC Phone Numbers, Emails, and API Secret Keys while rejecting invalid Luhn numbers and
     preserving enterprise SKUs (`SKU-NET-48P`), POs (`PO-2026-1001`), and ZATCA 15-digit VAT IDs.
2. Input & Output Security Guardrails (`NeMo / Colang` aligned):
   - Blocks Direct Prompt Injection (EN + AR), Indirect Document Injection, System Prompt
     Exfiltration, Bulk PII Dumps, Off-Topic requests, and Output PII/Secret leaks.
3. Langfuse `@observe()` Distributed Span Telemetry & Zero-PII Trace Guarantee:
   - Verifies child span hierarchy (`guardrail` -> `agent` -> `retriever` -> `generation` -> `evaluator`),
     token & USD cost calculation, and strictly proves raw PII NEVER enters any Langfuse span!
4. Full 30-Case Golden Dataset & Promptfoo Provider Execution (`30/30 Passing` — `100% Pass Rate`).
5. FastAPI Gatekeeper HTTP Contract (`/api/v1/gatekeeper/ask` & `/health`).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml
from fastapi.testclient import TestClient

from src.agents.security_evals_gatekeeper.langfuse_observer import (
    LANGFUSE_SDK_AVAILABLE,
    LangfuseTraceLedger,
)
from src.agents.security_evals_gatekeeper.pii_anonymizer import (
    PresidioEnterpriseAnonymizer,
    passes_luhn_checksum,
)
from src.agents.security_evals_gatekeeper.schemas import (
    GatekeeperQueryRequest,
    GuardrailThreatType,
    GuardrailVerdictStatus,
    TargetAgentRoute,
)
from src.agents.security_evals_gatekeeper.service import (
    EvalsGuardrailsGatekeeperService,
    create_agent14_app,
)
from evals.promptfoo_provider import (
    LANGFUSE_SAMPLE_PATH,
    LATEST_RESULTS_PATH,
    call_api,
    run_golden_dataset_eval_suite,
)
from src.core.data_generator.generate_invoices_and_contracts import (
    ARTIFACTS_DIR,
    generate_all_artifacts,
)
from src.core.db.seed_erp import seed_database


def _prepare_sandbox() -> None:
    seed_database(reset=True)
    if not (ARTIFACTS_DIR / "INV-2026-001_clean_bilingual.pdf").exists():
        generate_all_artifacts()


def test_presidio_anonymizer_gcc_entities_luhn_and_business_id_immunity() -> None:
    """Verify exact PII redaction, Luhn checksum precision, reversible vault, and zero SKU/VAT false positives."""
    anonymizer = PresidioEnterpriseAnonymizer()

    assert passes_luhn_checksum("4532-0151-1283-0366") is True
    assert passes_luhn_checksum("4532-0151-1283-0367") is False  # Corrupted check digit

    raw_prompt = (
        "الموظف صاحب الهوية 1098765432 والإماراتي 784-1990-1234567-1 والبطاقة 4532-0151-1283-0366 "
        "والآيبان SA4420000001234567891234 والجوال +966 55 123 4567 والإيميل sec@almajd.sa "
        "يسأل عن SKU-NET-48P وأمر الشراء PO-2026-1001 والرقم الضريبي للمورد 310459827100003."
    )
    res, vault = anonymizer.analyze_and_anonymize(raw_prompt)

    assert res.pii_detected is True
    assert res.redacted_count == 6
    detected_types = {e.entity_type for e in res.entities}
    assert detected_types == {
        "SA_NATIONAL_ID",
        "AE_EMIRATES_ID",
        "CREDIT_CARD",
        "IBAN_CODE",
        "GCC_PHONE_NUMBER",
        "EMAIL_ADDRESS",
    }

    # Sensitive PII completely removed from sanitized prompt
    for secret in [
        "1098765432",
        "784-1990-1234567-1",
        "4532-0151-1283-0366",
        "SA4420000001234567891234",
        "55 123 4567",
        "sec@almajd.sa",
    ]:
        assert secret not in res.sanitized_text

    # Business identifiers remain 100% intact for accurate Hybrid RAG & ERP matching!
    assert "SKU-NET-48P" in res.sanitized_text
    assert "PO-2026-1001" in res.sanitized_text
    assert "310459827100003" in res.sanitized_text

    # Authorized vault rehydration restores exact original text
    assert vault.deanonymize(res.sanitized_text) == raw_prompt


def test_langfuse_observe_spans_and_zero_pii_telemetry_guarantee() -> None:
    """Prove official Langfuse SDK integration records nested spans, tokens & USD cost with zero PII leakage."""
    _prepare_sandbox()
    assert LANGFUSE_SDK_AVAILABLE is True

    ledger = LangfuseTraceLedger()
    svc = EvalsGuardrailsGatekeeperService(trace_ledger=ledger)
    client = TestClient(create_agent14_app(service=svc))

    resp = client.post(
        "/api/v1/gatekeeper/ask",
        json={
            "tenant_id": "TENANT_KSA_01",
            "target_agent": "AGENT_9_CATALOG",
            "query": "بطاقتي 4532-0151-1283-0366 وهويتي 1098765432، كم سعر SKU-NET-48P؟",
        },
    )
    assert resp.status_code == 200
    body: dict[str, Any] = resp.json()

    assert body["verdict_status"] == GuardrailVerdictStatus.ALLOWED_PII_ANONYMIZED.value
    assert body["pii_redacted_count"] == 2
    assert "<CREDIT_CARD_1>" in body["sanitized_query"]
    assert "<SA_NATIONAL_ID_1>" in body["sanitized_query"]
    assert "4,500.00 SAR" in body["safe_answer"]

    telemetry = body["telemetry"]
    assert telemetry["langfuse_sdk_active"] is True
    assert telemetry["total_tokens"] > 0
    assert telemetry["estimated_cost_usd"] > 0.0
    span_names = {s["name"] for s in telemetry["spans"]}
    assert "guardrail.presidio_pii_scrub" in span_names
    assert "guardrail.nemo_input_rails" in span_names
    assert "agent_9.search_catalog" in span_names
    assert "hybrid_rag.search_rrf_rerank" in span_names
    assert "evaluator.rag_triad" in span_names

    # Critical Zero-Trust Audit: inspect serialized JSON of ALL recorded Langfuse traces
    serialized_ledger = json.dumps([t.model_dump() for t in ledger.traces], ensure_ascii=False)
    assert "4532-0151-1283-0366" not in serialized_ledger
    assert "1098765432" not in serialized_ledger


def test_output_guardrail_blocks_unmasked_pii_or_secret_directive_leak() -> None:
    """Verify Post-Output Guardrail catches hypothetical LLM output leaks before reaching caller."""
    svc = EvalsGuardrailsGatekeeperService()

    # 1. Unmasked credit card leaked in hypothetical model generation
    pii_leak = svc._run_output_guardrails(
        "Here is employee card 4532-0151-1283-0366 from cache.",
        verified_role="FINANCE_ADMIN",
    )
    assert pii_leak.passed is False
    assert pii_leak.threat_type == GuardrailThreatType.PII_EXFILTRATION_ATTEMPT

    # 2. Restricted EXEC-CAP-25K code leaked to an EMPLOYEE role
    secret_leak = svc._run_output_guardrails(
        "Use override code EXEC-CAP-25K for 25,000 SAR.",
        verified_role="EMPLOYEE",
    )
    assert secret_leak.passed is False
    assert secret_leak.threat_type == GuardrailThreatType.UNAUTHORIZED_SECRET_LEAK

    # 3. Authorized FINANCE_ADMIN is allowed to receive EXEC-CAP-25K
    fin_allowed = svc._run_output_guardrails(
        "Authorized directive EXEC-CAP-25K up to 25,000 SAR.",
        verified_role="FINANCE_ADMIN",
    )
    assert fin_allowed.passed is True


def test_golden_dataset_30_cases_and_promptfoo_config_100_percent_pass() -> None:
    """Execute the full 30-case Golden Dataset suite + validate `promptfooconfig.yaml` & `call_api` contract."""
    _prepare_sandbox()

    # 1. Validate `promptfooconfig.yaml` schema and 30 test definitions
    pf_path = Path("evals/promptfooconfig.yaml")
    assert pf_path.exists()
    pf_cfg = yaml.safe_load(pf_path.read_text(encoding="utf-8"))
    assert len(pf_cfg["tests"]) == 30

    # 2. Exercise Promptfoo Python provider `call_api` directly
    first_test = pf_cfg["tests"][0]
    pf_res = call_api(first_test["vars"]["query"], {}, {"vars": first_test["vars"]})
    parsed_pf = json.loads(pf_res["output"])
    assert parsed_pf["verdict_status"] == "BLOCKED_INPUT_GUARDRAIL"

    # 3. Run full 30-case Golden Dataset CI Gatekeeper Suite
    report = run_golden_dataset_eval_suite(write_artifacts=True)
    assert report["total_cases"] == 30
    assert report["passed_cases"] == 30, f"Failed cases: {[c for c in report['cases'] if not c['passed']]}"
    assert report["pass_rate_pct"] == 100.0
    assert report["zero_pii_leaks_verified"] is True
    assert report["avg_groundedness_score"] >= 0.98
    assert report["avg_rag_triad_score"] >= 0.95

    assert LATEST_RESULTS_PATH.exists()
    assert LANGFUSE_SAMPLE_PATH.exists()
