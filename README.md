# Enterprise Document Intelligence & Automated Audit Platform

[![CI & Golden Evals Gate](https://github.com/MostafaZeid/enterprise-doc-intelligence-audit/actions/workflows/ci-evals-gate.yml/badge.svg)](https://github.com/MostafaZeid/enterprise-doc-intelligence-audit/actions/workflows/ci-evals-gate.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-16697a?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Production_Sidecar-0b353d?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-Durable_HITL-eb881f)

> **Live Zero-Signup Interactive Lab:** [English Edition](https://mostafazaid.com/audit-ai/en) | [النسخة العربية](https://mostafazaid.com/audit-ai/)  
> **Unified 15-Agent Showcase:** [mostafazaid.com/lab/?lang=en](https://mostafazaid.com/lab/?lang=en)

A production-grade, multi-tenant **Brownfield AI Microservice Sidecar** architected to attach directly to existing **Laravel ERP / Invoice Ninja** deployments without rewriting legacy PHP codebases. Consolidates **5 specialized production AI agents** under strict Row-Level Security (`tenant_id`), deterministic Pydantic accounting validators, Pre-LLM PII anonymization, and an automated 30-case Promptfoo evaluation gate.

---

## 1. Direct Deep-Link Access to All 5 Live Production Agents

| Agent | Domain | Core Engineering Guarantees | Live English Lab | Live Arabic Lab |
| :---: | :--- | :--- | :---: | :---: |
| **Agent #5** | Invoice & PO 3-Way Vision Auditor | Layout PDF + Vision OCR, deterministic `@model_validator` math & VAT gate, 3-way PO & blacklist reconciliation | [Launch #5](https://mostafazaid.com/audit-ai/en?tab=m5) | [تجربة #5](https://mostafazaid.com/audit-ai/?tab=m5) |
| **Agent #6** | Contract Risk & Durable HITL | High-risk clause scanner, protective redlines, LangGraph `SQLAlchemyCheckpointSaver` surviving 48h server restarts with `0` duplicate tokens | [Launch #6](https://mostafazaid.com/audit-ai/en?tab=m6) | [تجربة #6](https://mostafazaid.com/audit-ai/?tab=m6) |
| **Agent #9** | Enterprise Hybrid RAG Catalog | Dense vector + BM25 lexical search fused via Reciprocal Rank Fusion (`RRF k=60`) + Cross-Encoder reranker (`100% Hit@1` on exact SKUs) | [Launch #9](https://mostafazaid.com/audit-ai/en?tab=m9) | [تجربة #9](https://mostafazaid.com/audit-ai/?tab=m9) |
| **Agent #11** | Role-Aware HR & IT Helpdesk | Dual-layer RBAC: Pre-Retrieval document sensitivity filtering + DB-verified Action RBAC blocking prompt-level authority spoofing | [Launch #11](https://mostafazaid.com/audit-ai/en?tab=m11) | [تجربة #11](https://mostafazaid.com/audit-ai/?tab=m11) |
| **Agent #14** | PII & Prompt Injection Gatekeeper | Presidio-compatible GCC/Global PII scrubbing (`SA_NATIONAL_ID`, `AE_EMIRATES_ID`, `IBAN`, Luhn `CREDIT_CARD`) + direct/indirect injection shield | [Launch #14](https://mostafazaid.com/audit-ai/en?tab=m14) | [تجربة #14](https://mostafazaid.com/audit-ai/?tab=m14) |

---

## 2. Brownfield Sidecar Architecture (Laravel ERP <-> Python AI Engine)

```mermaid
flowchart LR
    ERP["Laravel ERP / Invoice Ninja<br/>(InvoiceAuditWebhookController.php)"] -->|"HMAC-SHA256 Signed Webhook"| GW["FastAPI Gateway<br/>(src/gateway/app.py)"]
    UI["Bilingual Lab UI<br/>(frontend/templates + static)"] -->|"REST / Multipart Upload"| GW
    GW --> A14["Agent #14: PII Scrubber & Guardrails<br/>(Zero Raw PII to LLMs or Traces)"]
    A14 --> A5["Agent #5: Invoice 3-Way Auditor"]
    A14 --> A6["Agent #6: Contract Durable HITL"]
    A14 --> A9["Agent #9: Hybrid RAG (RRF)"]
    A14 --> A11["Agent #11: Dual-Layer RBAC Helpdesk"]
    A5 & A6 & A9 & A11 --> DB[("PostgreSQL 16 (pgvector + RLS)<br/>or Local SQLite Sandbox")]
    A5 & A6 & A9 & A11 --> LLM["Unified LLM Gateway<br/>(Gemini 3.5 Flash / Ollama / Deterministic Fallback)"]
```

---

## 3. Verified Production Benchmarks & Security Metrics

| Evaluation Suite | Metric | Verified Result | Source Proof |
| :--- | :--- | :---: | :--- |
| **Golden Security & Quality Suite** | Pass Rate across 30 adversarial & RAG cases | **`30 / 30 (100%)`** | [05-security-pii-and-evals-report.md](docs/05-security-pii-and-evals-report.md) |
| **Hybrid RAG Ablation Benchmark** | Exact SKU & Bilingual Spec `Hit@1` (`RRF + Rerank` vs `Dense-Only`) | **`100%` vs `25%`** | [04-hybrid-rag-ablation-benchmark.md](docs/04-hybrid-rag-ablation-benchmark.md) |
| **AP Invoice 3-Way Audit** | Fraudulent math tampering & PO overbilling detection | **`100%` (Zero False Approvals)** | [03-roi-case-study-ap-automation.md](docs/03-roi-case-study-ap-automation.md) |
| **Durable Contract HITL** | Cold-restart resume token overhead after `SIGKILL` | **`0` duplicate tokens** | [test_contract_durable_hitl.py](tests/test_contract_durable_hitl.py) |
| **Multi-Tenant Isolation** | Cross-tenant leakage (`TENANT_KSA_01` SAR vs `TENANT_UAE_02` AED) | **`0` rows leaked** | [test_multi_tenant_rls_isolation.py](tests/test_multi_tenant_rls_isolation.py) |

---

## 4. Clean Repository Structure

```text
enterprise-doc-intelligence-audit/
├── .github/workflows/ci-evals-gate.yml      # Automated CI running pytest + 30-case Golden Evals
├── docker/                                  # Production multi-stage Dockerfile + docker-compose.yml
├── frontend/                                # Decoupled HTML template + static CSS & JS controller
├── src/
│   ├── core/                                # Multi-tenant DB/RLS, financial contracts, LLM gateway, PII/telemetry
│   ├── hybrid_rag/                          # Dense + BM25 + RRF (k=60) + Cross-Encoder engine
│   ├── agents/                              # 5 modular agent packages (#5, #6, #9, #11, #14)
│   └── gateway/app.py                       # Unified FastAPI gateway & rate limiter
├── integrations/laravel_erp_bridge/         # HMAC-verified Laravel InvoiceAuditWebhookController.php
├── evals/                                   # Promptfoo config + 30-case golden dataset
├── docs/                                    # 5 architectural & benchmark reports (01..05)
└── tests/                                   # 14 automated unit, security, and contract tests
```

---

## 5. ⚡ 60-Second CTO Local Verification (Zero Paid API Key Required)

All deterministic accounting checks, RBAC rules, PII redaction, Hybrid RRF search, and Durable LangGraph HITL workflows run locally out-of-the-box via the **Sovereign Deterministic Fallback** mode. Supplying `GEMINI_API_KEY`, `OPENAI_API_KEY`, or `OLLAMA_BASE_URL` in `.env` seamlessly enables live LLM/Vision inference with honest runtime reporting.

```bash
# 1. Clone and enter the repository
git clone https://github.com/MostafaZeid/enterprise-doc-intelligence-audit.git
cd enterprise-doc-intelligence-audit

# 2. Install in an isolated virtual environment
python -m venv .venv
# Linux/macOS: source .venv/bin/activate | Windows: .venv\Scripts\activate
pip install -e .

# 3. Run the complete test & 30-case Golden Evals suite
PYTHONPATH=. pytest -v

# 4. Launch the interactive bilingual portal on http://127.0.0.1:8011
PYTHONPATH=. uvicorn src.gateway.app:app --host 127.0.0.1 --port 8011
```

Or launch via Docker Compose:
```bash
cp .env.example .env
docker compose -f docker/docker-compose.yml up --build
```

---

## 6. Architecture Documentation & Host Integrations

- [01 — Architecture C4 & Sequence Diagrams](docs/01-architecture-c4-diagrams.md)
- [02 — Multi-Tenant RLS & pgvector Indexing](docs/02-multi-tenant-rls-and-pgvector.md)
- [03 — AP Automation ROI Case Study](docs/03-roi-case-study-ap-automation.md)
- [04 — Hybrid RAG Ablation Benchmark (100% vs 25%)](docs/04-hybrid-rag-ablation-benchmark.md)
- [05 — Security, PII Redaction & 30/30 Evals Report](docs/05-security-pii-and-evals-report.md)
- [Laravel ERP Webhook Bridge (`InvoiceAuditWebhookController.php`)](integrations/laravel_erp_bridge/InvoiceAuditWebhookController.php)

---

Architected & Engineered by **Mostafa Zeid** — Forward-Deployed AI Engineer | Senior Full-Stack & Agentic Systems Architect ([mostafazaid.com](https://mostafazaid.com))
