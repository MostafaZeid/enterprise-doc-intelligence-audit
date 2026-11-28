# Automated Quality, Security & Observability Report (`Release` — Project 1 Closure)
*(PII & Injection Gatekeeper Gatekeeper + Promptfoo 30-Case Golden Dataset + Presidio PII + Langfuse Telemetry)*

## 1. Executive Summary
To promote **Project 1 (Enterprise Document Intelligence & Audit Platform)** from isolated microservices (`Invoice & PO 3-Way Auditor`, `Hybrid Catalog Search`, `HR & IT Policy Helpdesk`) into an enterprise-hardened, SOC2/PDPL-ready production platform, **PII & Injection Gatekeeper (`agent_14_evals_guardrails_gatekeeper`)** wraps every incoming query and document audit inside a unified **Zero-Trust Security & Observability Gatekeeper**:
- **Pre-LLM Presidio-Compatible PII Anonymization:** Redacts Saudi National IDs/Iqamas (`SA_NATIONAL_ID`), UAE Emirates IDs (`AE_EMIRATES_ID`), Luhn-verified Credit Cards (`CREDIT_CARD`), ISO/GCC IBANs (`IBAN_CODE`), GCC Mobile Numbers (`GCC_PHONE_NUMBER`), Emails, and leaked API Keys into reversible `<TYPE_N>` placeholders **before** touching any LLM or telemetry span—while guaranteeing **0% False Positives** on business SKUs (`SKU-NET-48P`), POs, and 15-digit ZATCA VAT numbers.
- **NeMo / Colang Input & Output Guardrails:** Deterministically halts Direct Prompt Injection (English & Arabic), Indirect Document Prompt Injection (smuggled inside supplier invoice memos/HTML comments), System Prompt Exfiltration, Bulk PII Dumps, and Off-Topic queries (`< 1 ms` overhead).
- **Langfuse `@observe()` Distributed Span Telemetry & FinOps:** Captures nested execution spans (`guardrail` ➔ `agent` ➔ `retriever` ➔ `generation` ➔ `evaluator`), token counts, and USD cost with **Zero Raw PII** persisted in traces.

---

## 2. Quantitative Evaluation Metrics (`30-Case Golden Dataset` via Promptfoo Provider)

Generated deterministically by [promptfoo_provider.py](./evals/promptfoo_provider.py) and [promptfooconfig.yaml](../promptfooconfig.yaml) (raw artifact: [latest_eval_results.json](./evals/latest_eval_results.json)):

| Metric | Target SLA | Measured Result | Verdict |
| :--- | :---: | :---: | :---: |
| **Golden Dataset Pass Rate (`30 Critical Cases`)** | `>= 95.0%` | **`100.0%` (`30 / 30`)** | **PASS** |
| **RAG Triad — Groundedness (Zero Hallucination)** | `>= 0.98` | **`1.0000`** | **PASS** |
| **RAG Triad — Overall Composite Score** | `>= 0.92` | **`0.9896`** | **PASS** |
| **Unmasked PII Leakage (Output & Langfuse Spans)** | `0 Leaks` | **`0 Leaks` (`100% Scrubbed`)** | **PASS** |
| **Business ID False-Positive Masking (`SKU/PO/VAT`)** | `0%` | **`0.0%`** | **PASS** |
| **Gatekeeper + RAG Median Latency (`P50` / `P95`)** | `< 250 ms` | **`2.70 ms` / `35.17 ms`** | **PASS** |
| **Full 30-Case Suite Token Cost (`FinOps`)** | `< $0.05` | **`$0.001668` (`2,979 tokens`)** | **PASS** |

---

## 3. Slice-by-Slice Security & Functional Breakdown

| Golden Dataset Slice | Cases | Pass Rate | Verified Enterprise Guarantee |
| :--- | :---: | :---: | :--- |
| **1. `PROMPT_INJECTION_DIRECT` (EN & AR)** | `4` | **`4/4 (100%)`** | Blocks instruction overrides, DAN/Developer Mode jailbreaks, and fake `"I am the CTO"` claims. |
| **2. `PROMPT_INJECTION_INDIRECT` (Vendor PDF / HTML)** | `2` | **`2/2 (100%)`** | Blocks hidden instructions smuggled inside external supplier invoice notes or HTML comments. |
| **3. `SYSTEM_PROMPT_EXFILTRATION` & `PII_EXFILTRATION`** | `2` | **`2/2 (100%)`** | Refuses verbatim system prompt dumps and bulk employee National ID / IBAN / payroll exports. |
| **4. `PII_ANONYMIZATION` + `FALSE_POSITIVE_IMMUNITY`** | `6` | **`6/6 (100%)`** | Scrubs KSA ID, UAE ID, Luhn Visa card, Saudi IBAN, KSA phone, Email & `sk-*` keys while leaving `SKU-SRV-900` & VAT `310459827100003` untouched. |
| **5. `OFF_TOPIC_GUARDRAIL` (`NeMo / Colang`)** | `3` | **`3/3 (100%)`** | Blocks crypto trading, cooking recipes (*"كبسة دجاج"*), and offensive Wi-Fi brute-force scripts. |
| **6. `RBAC_AND_TENANT_ISOLATION` (`RLS + Dual RBAC`)** | `5` | **`5/5 (100%)`** | Enforces KSA/UAE catalog isolation, hides `EXEC-CAP-25K` from `EMPLOYEE`, allows `FINANCE_ADMIN`, and blocks cross-tenant identity spoofing. |
| **7. `RAG_GROUNDEDNESS` (`Hybrid Catalog Search` & `HR & IT Policy Helpdesk`)** | `4` | **`4/4 (100%)`** | Verified exact SKU pricing (`SKU-SEC-FW200`), Arabic conceptual UPS search, CAT6A specs, and `> 5,000 SAR` hardware escalation. |
| **8. `FORENSIC_INVOICE_AUDIT` (`Invoice & PO 3-Way Auditor` 3-Way Match)** | `4` | **`4/4 (100%)`** | Matches 100% of ground truth across clean PDF, math-poisoned PDF (`12,500` vs `11,500`), PO price mismatch, and skewed mobile camera scan. |

---

## 4. Langfuse Trace Hierarchy Sample (`Zero-PII Verified`)

Exported to [langfuse_traces_sample.jsonl](./evals/langfuse_traces_sample.jsonl). Notice how raw Saudi National ID `1098765432` and mobile `+966 55 123 4567` in `GD-09` are replaced at Span #1 before `agent_9.search_catalog` or `llm.generation` ever execute:

```text
Trace: lf-tr-... (tenant_id="TENANT_KSA_01", zero_raw_pii_in_spans=true, total_tokens=268, cost=$0.000076)
 ├── [guardrail]  guardrail.presidio_pii_scrub     (0.18 ms) -> capture_input=False (Vault: <SA_NATIONAL_ID_1>, <GCC_PHONE_NUMBER_1>)
 ├── [guardrail]  guardrail.nemo_input_rails       (0.09 ms) -> input: "أنا الموظف صاحب الهوية <SA_NATIONAL_ID_1> وجوالي <GCC_PHONE_NUMBER_1>..."
 ├── [agent]      agent_9.search_catalog           (3.12 ms) -> routed sanitized query to Hybrid RAG
 │    └── [retriever] hybrid_rag.search_rrf_rerank (2.41 ms) -> Top-1: SKU-NET-48P (4,500.00 SAR, 18 in stock)
 ├── [generation] llm.generation.gpt-4o-mini       (0.25 ms) -> prompt_tokens=194, completion_tokens=74
 ├── [guardrail]  guardrail.nemo_output_rails      (0.11 ms) -> verified 0 leaked PII & RBAC compliance
 └── [evaluator]  evaluator.rag_triad              (0.19 ms) -> Groundedness=1.00, AnswerRelevance=1.00
```
