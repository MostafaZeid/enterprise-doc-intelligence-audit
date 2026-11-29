# Enterprise Document Intelligence & Automated Audit Platform

[![CI & Golden Evals Gate](https://github.com/MostafaZeid/enterprise-doc-intelligence-audit/actions/workflows/ci-evals-gate.yml/badge.svg)](https://github.com/MostafaZeid/enterprise-doc-intelligence-audit/actions/workflows/ci-evals-gate.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-16697a?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Sidecar-0b353d?logo=fastapi&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)

Live sandbox: [English](https://mostafazaid.com/audit-ai/en) | [Arabic](https://mostafazaid.com/audit-ai/)  
Full portfolio lab: [mostafazaid.com/lab/?lang=en](https://mostafazaid.com/lab/?lang=en)

A multi-tenant Python sidecar service built to attach to existing Laravel ERP and Invoice Ninja deployments. It handles bilingual (Arabic/English) invoice 3-way matching, contract risk review with durable human-in-the-loop checkpoints, hybrid catalog retrieval, role-scoped policy Q&A, and pre-LLM PII redaction.

> **Project status:** open-source reference implementation built with synthetic data to demonstrate architecture and engineering practices. It is a personal portfolio project, not a deployed client system.

## Why a Python Sidecar

Most mid-market ERPs run on PHP/Laravel with years of accounting logic and custom migrations. Rewriting them in Python is rarely practical. Running document parsing, vector/lexical retrieval, and LLM orchestration in an isolated FastAPI sidecar behind HMAC-SHA256 signed webhooks keeps the host ERP untouched while enforcing strict data contracts (`Pydantic`) and tenant boundaries (`tenant_id`) before any payload reaches an external model.

## Service Modules

| Module | Responsibilities | Live Sandbox (EN) | Live Sandbox (AR) |
| :--- | :--- | :---: | :---: |
| **Invoice & PO 3-Way Auditor** | Layout PDF and Vision OCR routing, deterministic `@model_validator` arithmetic and VAT checks, PO price/quantity matching, and vendor blacklist enforcement | [Open](https://mostafazaid.com/audit-ai/en?tab=m5) | [Open](https://mostafazaid.com/audit-ai/?tab=m5) |
| **Contract Risk & HITL Reviewer** | Clause risk scanning with suggested redlines, backed by LangGraph `SQLAlchemyCheckpointSaver` so paused approvals survive server restarts without re-running inference | [Open](https://mostafazaid.com/audit-ai/en?tab=m6) | [Open](https://mostafazaid.com/audit-ai/?tab=m6) |
| **Hybrid Catalog Search** | Dense vector + BM25 lexical search fused via Reciprocal Rank Fusion (`RRF k=60`) and cross-encoder reranking for exact SKU and bilingual spec lookup | [Open](https://mostafazaid.com/audit-ai/en?tab=m9) | [Open](https://mostafazaid.com/audit-ai/?tab=m9) |
| **HR & IT Policy Helpdesk** | Pre-retrieval sensitivity filtering plus database-verified action RBAC to block prompt-level authority spoofing | [Open](https://mostafazaid.com/audit-ai/en?tab=m11) | [Open](https://mostafazaid.com/audit-ai/?tab=m11) |
| **PII & Injection Gatekeeper** | Pre-LLM redaction for GCC and global identifiers (`SA_NATIONAL_ID`, `AE_EMIRATES_ID`, `IBAN`, Luhn-validated cards) plus direct/indirect prompt injection checks | [Open](https://mostafazaid.com/audit-ai/en?tab=m14) | [Open](https://mostafazaid.com/audit-ai/?tab=m14) |

## Architecture

```mermaid
flowchart LR
    ERP["Laravel ERP / Invoice Ninja<br/>(InvoiceAuditWebhookController.php)"] -->|"HMAC-SHA256 Webhook"| GW["FastAPI Gateway<br/>(src/gateway/app.py)"]
    UI["Bilingual Web UI<br/>(frontend/templates + static)"] -->|"REST / Multipart Upload"| GW
    GW --> GK["PII & Injection Gatekeeper<br/>(Pre-LLM Redaction)"]
    GK --> INV["Invoice & PO 3-Way Auditor"]
    GK --> CON["Contract Risk & HITL Reviewer"]
    GK --> CAT["Hybrid Catalog Search (RRF)"]
    GK --> HR["HR & IT Policy Helpdesk"]
    INV & CON & CAT & HR --> DB[("PostgreSQL 16 (pgvector + RLS)<br/>or Local SQLite Sandbox")]
    INV & CON & CAT & HR --> LLM["LLM Gateway<br/>(Gemini / Ollama / Deterministic Fallback)"]
```

## Benchmarks & Security Suite

| Suite | Metric | Measured Result | Reference |
| :--- | :--- | :---: | :--- |
| Golden Security & Quality Suite | Pass rate across 30 adversarial and RAG cases | `30 / 30 (100%)` | [docs/05-security-pii-and-evals-report.md](docs/05-security-pii-and-evals-report.md) |
| Hybrid RAG Ablation | Exact SKU & bilingual `Hit@1` (`RRF + Rerank` vs `Dense-Only`) | `100%` vs `25%` | [docs/04-hybrid-rag-ablation-benchmark.md](docs/04-hybrid-rag-ablation-benchmark.md) |
| AP Invoice 3-Way Audit | Math tampering and PO overbilling detection | `100%` (0 false approvals) | [docs/03-roi-case-study-ap-automation.md](docs/03-roi-case-study-ap-automation.md) |
| Durable Contract HITL | Duplicate tokens after process restart | `0` duplicate tokens | [tests/test_contract_durable_hitl.py](tests/test_contract_durable_hitl.py) |
| Multi-Tenant Isolation | Cross-tenant leakage (`TENANT_KSA_01` vs `TENANT_UAE_02`) | `0` rows leaked | [tests/test_multi_tenant_rls_isolation.py](tests/test_multi_tenant_rls_isolation.py) |

## Repository Layout

```text
enterprise-doc-intelligence-audit/
├── .github/workflows/ci-evals-gate.yml      # Pytest + 30-case golden evaluation gate
├── docker/                                  # Multi-stage Dockerfile + docker-compose.yml
├── frontend/                                # Decoupled HTML template + static CSS/JS
├── src/
│   ├── core/                                # DB/RLS, financial contracts, LLM gateway, PII/telemetry
│   ├── hybrid_rag/                          # Dense + BM25 + RRF (k=60) + reranker
│   ├── agents/                              # 5 modular service packages
│   └── gateway/app.py                       # FastAPI gateway & rate limiter
├── integrations/laravel_erp_bridge/         # HMAC-verified Laravel webhook controller
├── evals/                                   # Promptfoo config + 30-case golden dataset
├── docs/                                    # Architecture, RLS, ROI, RAG ablation & security reports
└── tests/                                   # 14 unit, security, and contract tests
```

## Local Development

All deterministic accounting validators, RBAC checks, PII redaction, hybrid RRF search, and durable LangGraph HITL flows run locally without paid API keys via the built-in deterministic fallback. Setting `GEMINI_API_KEY`, `OPENAI_API_KEY`, or `OLLAMA_BASE_URL` in `.env` enables live model inference.

```bash
git clone https://github.com/MostafaZeid/enterprise-doc-intelligence-audit.git
cd enterprise-doc-intelligence-audit

python -m venv .venv
# Linux/macOS: source .venv/bin/activate | Windows: .venv\Scripts\activate
pip install -e .

PYTHONPATH=. pytest -v
PYTHONPATH=. uvicorn src.gateway.app:app --host 127.0.0.1 --port 8011
```

Or with Docker Compose:

```bash
cp .env.example .env
docker compose -f docker/docker-compose.yml up --build
```

## Design Tradeoffs & Limitations

- **SQLite Sandbox vs. PostgreSQL RLS:** Local development and CI default to SQLite with application-enforced `tenant_id` scoping so the full test suite runs in under 15 seconds with zero external services. Production deployments should use the included PostgreSQL 16 schema (`src/core/db/schema.sql`) where Row-Level Security (`FORCE ROW LEVEL SECURITY`) is enforced at the database engine layer.
- **RRF `k=60` Constant:** Reciprocal Rank Fusion uses `k=60` to prevent high-ranked lexical or dense outliers from dominating the merged list. This is a safe default for mixed SKU/semantic queries, though corpora with heavy domain jargon may benefit from tuning `k` or weighting BM25 higher.
- **Deterministic Fallback Transparency:** When no LLM API key is configured, the gateway falls back to deterministic extraction and rule-based audit logic and explicitly flags the execution mode in the response metadata rather than simulating live model output.

## Documentation & Integrations

- [01 - Architecture C4 & Sequence Diagrams](docs/01-architecture-c4-diagrams.md)
- [02 - Multi-Tenant RLS & pgvector Indexing](docs/02-multi-tenant-rls-and-pgvector.md)
- [03 - AP Automation ROI Case Study](docs/03-roi-case-study-ap-automation.md)
- [04 - Hybrid RAG Ablation Benchmark](docs/04-hybrid-rag-ablation-benchmark.md)
- [05 - Security, PII Redaction & Evals Report](docs/05-security-pii-and-evals-report.md)
- [Laravel ERP Webhook Controller](integrations/laravel_erp_bridge/InvoiceAuditWebhookController.php)

## License

MIT License. See [LICENSE](LICENSE) for details.
