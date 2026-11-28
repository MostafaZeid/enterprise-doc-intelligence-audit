# Architecture & C4 Diagrams — Enterprise Document Intelligence & Audit Platform

## 1. System Context (C4 Level 1 — Brownfield AI Sidecar)

```mermaid
flowchart LR
    ERP["Laravel ERP / Invoice Ninja<br/>(Brownfield Host)"] -->|"HMAC-SHA256 Webhook / REST"| GW["FastAPI AI Gateway<br/>(src/gateway/app.py)"]
    UI["Bilingual Executive Lab<br/>(frontend/templates + static)"] -->|"HTTP JSON / File Upload"| GW
    GW --> A14["PII & Injection Gatekeeper: PII & Guardrails Gatekeeper<br/>(Presidio Anonymizer + Injection Shield)"]
    A14 --> A5["Invoice & PO 3-Way Auditor: Invoice & PO 3-Way Auditor"]
    A14 --> A6["Contract Risk & HITL Reviewer: Contract Risk & Durable HITL"]
    A14 --> A9["Hybrid Catalog Search: Hybrid RAG Catalog Search"]
    A14 --> A11["HR & IT Policy Helpdesk: HR/IT Dual-Layer RBAC Helpdesk"]
    A5 & A6 & A9 & A11 --> DB[("PostgreSQL 16 (pgvector + RLS)<br/>or Isolated SQLite Sandbox")]
    A5 & A6 & A9 & A11 --> LLM["Unified LLM Gateway<br/>(Gemini 3.5 Flash / Ollama / Deterministic Fallback)"]
```

## 2. Invoice 3-Way Match & Durable Contract HITL Sequence

```mermaid
sequenceDiagram
    participant Host as Laravel ERP / CFO
    participant GW as FastAPI Gateway
    participant A14 as PII & Injection Gatekeeper (PII & Guardrails)
    participant A5 as Invoice & PO 3-Way Auditor (Invoice Auditor)
    participant DB as Tenant-Isolated ERP DB

    Host->>GW: POST /api/v1/invoices/audit (PDF / Mobile Scan)
    GW->>A14: Scrub PII & scan for indirect prompt injection
    A14->>A5: Forward sanitized document
    A5->>A5: Modality Router (Layout PDF vs Vision OCR)
    A5->>A5: Deterministic Pydantic @model_validator (Math & VAT)
    A5->>DB: Fetch PO & Vendor status under tenant_id RLS
    DB-->>A5: Approved PO lines + blacklist flag
    A5-->>Host: AuditVerdictReport (APPROVED | FLAGGED_MATH_ERROR | FLAGGED_PO_MISMATCH)
```
