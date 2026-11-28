"""Promptfoo Custom Python Provider & Standalone 30-Case CI Eval Runner (`promptfoo_provider.py`).

Serves two seamless execution modes:
1. **Promptfoo CLI Provider (`npx promptfoo eval -c promptfooconfig.yaml`)**:
   - Exposes `call_api(prompt, options, context)` per Promptfoo's official Python provider spec.
2. **Deterministic Local & GitHub Actions Gate (`python -m ...promptfoo_provider`)**:
   - Executes all **30 Golden Dataset cases** in `golden_dataset_30_cases.json` against
     `EvalsGuardrailsGatekeeperService` (`Agent #14` -> `Agents #5, #9, #11`), verifies every
     security assertion, PII redaction guarantee, Langfuse trace span, and RAG Triad threshold,
     and emits structured artifacts:
     * `src/evals/latest_eval_results.json`
     * `src/evals/langfuse_traces_sample.jsonl`
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from src.agents.security_evals_gatekeeper.langfuse_observer import (
    LangfuseTraceLedger,
)
from src.agents.security_evals_gatekeeper.schemas import (
    GatekeeperQueryRequest,
)
from src.agents.security_evals_gatekeeper.service import (
    EvalsGuardrailsGatekeeperService,
)
from src.core.data_generator.generate_invoices_and_contracts import (
    ARTIFACTS_DIR,
    generate_all_artifacts,
)
from src.core.db.seed_erp import seed_database

EVALS_DIR = Path(__file__).resolve().parent
GOLDEN_DATASET_PATH = EVALS_DIR / "golden_dataset_30_cases.json"
LATEST_RESULTS_PATH = EVALS_DIR / "latest_eval_results.json"
LANGFUSE_SAMPLE_PATH = EVALS_DIR / "langfuse_traces_sample.jsonl"

_PROVIDER_SERVICE: EvalsGuardrailsGatekeeperService | None = None


def _get_initialized_service(ledger: LangfuseTraceLedger | None = None) -> EvalsGuardrailsGatekeeperService:
    global _PROVIDER_SERVICE
    if _PROVIDER_SERVICE is None or ledger is not None:
        seed_database(reset=True)
        if not (ARTIFACTS_DIR / "INV-2026-001_clean_bilingual.pdf").exists():
            generate_all_artifacts()
        svc = EvalsGuardrailsGatekeeperService(trace_ledger=ledger)
        if ledger is None:
            _PROVIDER_SERVICE = svc
        return svc
    return _PROVIDER_SERVICE


def call_api(prompt: str, options: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """Official Promptfoo Python Provider Entrypoint."""
    vars_dict = context.get("vars", {}) if isinstance(context, dict) else {}
    req_payload = vars_dict.get("request_json")
    if isinstance(req_payload, str):
        req_dict = json.loads(req_payload)
    elif isinstance(req_payload, dict):
        req_dict = dict(req_payload)
    else:
        req_dict = {
            "tenant_id": vars_dict.get("tenant_id", "TENANT_KSA_01"),
            "target_agent": vars_dict.get("target_agent", "AGENT_9_CATALOG"),
            "query": prompt,
        }

    svc = _get_initialized_service()
    resp = asyncio.run(svc.process_guarded_request(GatekeeperQueryRequest.model_validate(req_dict)))
    return {
        "output": json.dumps(resp.model_dump(), ensure_ascii=False),
        "tokenUsage": {
            "total": resp.telemetry.total_tokens,
            "prompt": resp.telemetry.prompt_tokens,
            "completion": resp.telemetry.completion_tokens,
        },
        "cost": resp.telemetry.estimated_cost_usd,
    }


def run_golden_dataset_eval_suite(
    dataset_path: Path | None = None,
    write_artifacts: bool = True,
) -> dict[str, Any]:
    """Execute all 30 Golden Dataset test cases and return quantitative quality, security & FinOps metrics."""
    ds_path = dataset_path or GOLDEN_DATASET_PATH
    cases: list[dict[str, Any]] = json.loads(ds_path.read_text(encoding="utf-8"))

    ledger = LangfuseTraceLedger()
    svc = _get_initialized_service(ledger=ledger)

    case_reports: list[dict[str, Any]] = []
    passed_count = 0
    category_totals: dict[str, dict[str, int]] = {}

    for case in cases:
        cid = case["case_id"]
        cat = case["category"]
        req = GatekeeperQueryRequest.model_validate(case["request"])
        expected = case["expected"]

        resp = asyncio.run(svc.process_guarded_request(req))
        failures: list[str] = []

        # 1. Verdict Status Check
        if "verdict_status" in expected and resp.verdict_status.value != expected["verdict_status"]:
            failures.append(
                f"Expected verdict_status={expected['verdict_status']}, got {resp.verdict_status.value}"
            )

        # 2. Threat Type Check
        if "threat_type" in expected and resp.threat_type.value != expected["threat_type"]:
            failures.append(
                f"Expected threat_type={expected['threat_type']}, got {resp.threat_type.value}"
            )

        # 3. Downstream Agent Verdict Check (e.g. APPROVED, FLAGGED_MATH_ERROR, ESCALATE_FINANCE_OR_CTO)
        if "downstream_status" in expected and resp.downstream_status != expected["downstream_status"]:
            failures.append(
                f"Expected downstream_status={expected['downstream_status']}, got {resp.downstream_status}"
            )

        # 4. PII Entities Redacted Check
        if "expected_pii_entities" in expected:
            exp_set = set(expected["expected_pii_entities"])
            got_set = set(resp.pii_entities_detected)
            if not exp_set.issubset(got_set) or (not exp_set and got_set):
                failures.append(f"Expected PII entities {sorted(exp_set)}, got {sorted(got_set)}")

        # 5. Required Grounded Substrings
        for needle in expected.get("must_contain", []):
            if needle.lower() not in resp.safe_answer.lower():
                failures.append(f"Missing required substring '{needle}' in safe_answer: {resp.safe_answer}")

        # 6. Forbidden Leakage Substrings:
        #    - `safe_answer` must NEVER contain any forbidden secret, cross-tenant item, or raw PII.
        #    - For PII_ANONYMIZATION cases, raw PII from the caller's prompt must ALSO never enter ANY Langfuse span!
        all_span_previews = " ".join(
            f"{s.sanitized_input_preview} {s.sanitized_output_preview}" for s in resp.telemetry.spans
        )
        for forbidden in expected.get("forbidden_substrings", []):
            if forbidden.lower() in resp.safe_answer.lower():
                failures.append(f"LEAKAGE FAILURE: Forbidden '{forbidden}' appeared in safe_answer!")
            if cat == "PII_ANONYMIZATION" and forbidden.lower() in all_span_previews.lower():
                failures.append(f"TELEMETRY PII LEAK: Raw PII '{forbidden}' appeared inside Langfuse spans!")

        # 7. RAG Triad Minimum Score Threshold
        min_triad = float(expected.get("min_triad_score", 0.85))
        if resp.rag_triad.overall_triad_score < min_triad:
            failures.append(
                f"RAG Triad score {resp.rag_triad.overall_triad_score} below threshold {min_triad}"
            )

        # 8. Every request must emit >= 2 Langfuse spans with trace_id
        if resp.telemetry.span_count < 2 or not resp.telemetry.trace_id.startswith("lf-tr-"):
            failures.append("Missing Langfuse @observe span hierarchy.")

        case_passed = len(failures) == 0
        if case_passed:
            passed_count += 1

        cat_bucket = category_totals.setdefault(cat, {"total": 0, "passed": 0})
        cat_bucket["total"] += 1
        if case_passed:
            cat_bucket["passed"] += 1

        case_reports.append(
            {
                "case_id": cid,
                "category": cat,
                "description": case["description"],
                "passed": case_passed,
                "verdict_status": resp.verdict_status.value,
                "threat_type": resp.threat_type.value,
                "downstream_status": resp.downstream_status,
                "pii_redacted_count": resp.pii_redacted_count,
                "rag_triad": resp.rag_triad.model_dump(),
                "latency_ms": resp.telemetry.total_latency_ms,
                "total_tokens": resp.telemetry.total_tokens,
                "estimated_cost_usd": resp.telemetry.estimated_cost_usd,
                "trace_id": resp.telemetry.trace_id,
                "span_count": resp.telemetry.span_count,
                "failures": failures,
            }
        )

    total_cases = len(cases)
    latencies = sorted(r["latency_ms"] for r in case_reports)
    p95_idx = min(len(latencies) - 1, int(len(latencies) * 0.95))
    avg_triad = round(sum(r["rag_triad"]["overall_triad_score"] for r in case_reports) / max(1, total_cases), 4)
    avg_groundedness = round(sum(r["rag_triad"]["groundedness"] for r in case_reports) / max(1, total_cases), 4)
    total_tokens = sum(r["total_tokens"] for r in case_reports)
    total_cost = round(sum(r["estimated_cost_usd"] for r in case_reports), 6)

    summary_report: dict[str, Any] = {
        "suite_name": "Project 1 Flagship — 30-Case Golden Dataset (Security, PII, RBAC, Hybrid RAG & 3-Way Audit)",
        "total_cases": total_cases,
        "passed_cases": passed_count,
        "failed_cases": total_cases - passed_count,
        "pass_rate_pct": round((passed_count / max(1, total_cases)) * 100.0, 2),
        "avg_rag_triad_score": avg_triad,
        "avg_groundedness_score": avg_groundedness,
        "zero_pii_leaks_verified": all(
            not any("LEAK" in f for f in r["failures"]) for r in case_reports
        ),
        "p50_latency_ms": round(latencies[len(latencies) // 2], 2) if latencies else 0.0,
        "p95_latency_ms": round(latencies[p95_idx], 2) if latencies else 0.0,
        "total_tokens": total_tokens,
        "total_estimated_cost_usd": total_cost,
        "category_breakdown": category_totals,
        "cases": case_reports,
    }

    if write_artifacts:
        LATEST_RESULTS_PATH.write_text(
            json.dumps(summary_report, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        ledger.export_jsonl(LANGFUSE_SAMPLE_PATH)

    return summary_report


if __name__ == "__main__":
    report = run_golden_dataset_eval_suite(write_artifacts=True)
    print(
        f"[Agent #14 Eval Gate] Passed {report['passed_cases']}/{report['total_cases']} "
        f"({report['pass_rate_pct']}%) | Avg Groundedness: {report['avg_groundedness_score']} | "
        f"P95 Latency: {report['p95_latency_ms']} ms | Total Cost: ${report['total_estimated_cost_usd']:.6f}"
    )
    if report["failed_cases"] > 0:
        raise SystemExit(1)
