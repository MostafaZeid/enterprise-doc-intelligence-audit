"""Unified Enterprise AI Live Lab — Project 1 (100% Pure Arabic El Messiri + 100% Pure English Comfortaa).

Product & Brand Architecture:
- Matches `mostafazaid.com` brand tokens (`#F5F0E8` cream architectural grid, `#0B353D` dark hero,
  `#16697A` brand teal, `#EB881F` warm amber accent, frosted elevated panels).
- Strict Typography Separation:
  * Arabic Edition (`lang="ar"`, `dir="rtl"`): 100% `El Messiri` font + 100% pure, smooth Arabic copy (zero English leaks).
  * English Edition (`lang="en"`, `dir="ltr"`): 100% `Comfortaa` font + 100% pure executive English copy (zero Arabic leaks).
- Structured Agent Onboarding Banner before every module explaining: Who the agent is, what it does,
  and how to test it in 3 effortless steps.
- Backed by Live Google Gemini (`gemini-3.5-flash`) + Multi-Tenant SQLite/Postgres ERP Sandbox.
"""

from __future__ import annotations

import os
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from sqlalchemy import text

from src.agents.invoice_po_auditor.schemas import (
    AuditVerdictReport,
    InvoiceAuditRequest,
)
from src.agents.invoice_po_auditor.service import (
    InvoicePOAuditService,
)
from src.agents.contract_hitl_reviewer.schemas import (
    ContractAnalyzeRequest,
    ContractHITLDecisionRequest,
    ContractReviewThread,
)
from src.agents.contract_hitl_reviewer.service import (
    ContractReviewHITLService,
)
from src.agents.catalog_hybrid_search.schemas import (
    CatalogSearchRequest,
    CatalogSearchResponse,
)
from src.agents.catalog_hybrid_search.service import (
    CatalogHybridRAGService,
)
from src.agents.hr_it_rbac_helpdesk.schemas import (
    HelpdeskQueryRequest,
    HelpdeskResponse,
)
from src.agents.hr_it_rbac_helpdesk.service import (
    HRITHelpdeskRBACService,
)
from src.agents.security_evals_gatekeeper.schemas import (
    GatekeeperQueryRequest,
    GatekeeperResponse,
)
from src.agents.security_evals_gatekeeper.service import (
    EvalsGuardrailsGatekeeperService,
)
from src.core.data_generator.generate_invoices_and_contracts import (
    ARTIFACTS_DIR,
    generate_all_artifacts,
)
from src.core.db.connection import (
    DEFAULT_SQLITE_PATH,
    fetch_tenant_rows,
    get_engine,
    init_schema,
)
from src.core.db.seed_erp import seed_database
from src.core.llm_gateway import get_runtime_llm_status

MAX_UPLOAD_BYTES = 2 * 1024 * 1024
RATE_LIMIT_PER_MIN = 90
_ip_hits: dict[str, deque[float]] = defaultdict(deque)


def _ensure_sandbox_ready() -> None:
    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    engine = get_engine()
    if not DEFAULT_SQLITE_PATH.exists():
        seed_database(engine=engine, reset=True)
    else:
        init_schema(engine)
        with engine.begin() as conn:
            count = conn.execute(text("SELECT COUNT(*) FROM tenants")).scalar_one()
        if count == 0:
            seed_database(engine=engine, reset=True)

    if not (ARTIFACTS_DIR / "INV-2026-001_clean_bilingual.pdf").exists():
        generate_all_artifacts(ARTIFACTS_DIR)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _ensure_sandbox_ready()
    yield


db_engine = get_engine()
agent5_service = InvoicePOAuditService(engine=db_engine)
agent6_service = ContractReviewHITLService(db_engine=db_engine)
agent9_service = CatalogHybridRAGService(db_engine=db_engine)
agent11_service = HRITHelpdeskRBACService(db_engine=db_engine)
agent14_service = EvalsGuardrailsGatekeeperService(
    db_engine=db_engine,
    catalog_service=agent9_service,
    helpdesk_service=agent11_service,
    invoice_service=agent5_service,
    contract_service=agent6_service,
)

app = FastAPI(
    title="Enterprise Document Intelligence & Automated Audit Platform",
    version="1.4.0",
    description="Live Interactive AI Lab (Agents #5, #6, #9, #11, #14) — Architected by Mostafa Zeid.",
    root_path=os.getenv("FDE_ROOT_PATH", ""),
    lifespan=lifespan,
)


@app.middleware("http")
async def public_demo_rate_limiter(request: Request, call_next):
    if request.url.path.endswith("/api/v1") or "/api/v1/" in request.url.path:
        client_ip = request.headers.get("x-real-ip") or (request.client.host if request.client else "local")
        now = time.monotonic()
        bucket = _ip_hits[client_ip]
        while bucket and now - bucket[0] > 60.0:
            bucket.popleft()
        if len(bucket) >= RATE_LIMIT_PER_MIN:
            return JSONResponse(status_code=429, content={"detail": "Rate limit exceeded. Please wait a moment."})
        bucket.append(now)
    return await call_next(request)


@app.get("/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "platform": "src",
        "version": "1.4.0",
        "active_agents": ["agent_5", "agent_6", "agent_9", "agent_11", "agent_14"],
        "llm_runtime": get_runtime_llm_status(),
        "traces_recorded": len(agent14_service.trace_ledger.traces),
    }


@app.get("/api/v1/runtime/status")
async def runtime_status() -> dict[str, Any]:
    return get_runtime_llm_status()


@app.get("/artifacts/{filename}")
async def serve_artifact(filename: str) -> FileResponse:
    safe_name = Path(filename).name
    for folder in (ARTIFACTS_DIR, ARTIFACTS_DIR / "uploads"):
        target = (folder / safe_name).resolve()
        if target.exists() and target.is_file() and target.parent == folder.resolve():
            return FileResponse(target)
    raise HTTPException(status_code=404, detail=f"Artifact '{safe_name}' not found.")


@app.get("/api/v1/erp/overview")
async def erp_overview(tenant_id: str = Query(default="TENANT_KSA_01")) -> dict[str, Any]:
    _ensure_sandbox_ready()
    try:
        return {
            "tenant_id": tenant_id,
            "vendors": fetch_tenant_rows("vendors", tenant_id, engine=db_engine),
            "purchase_orders": fetch_tenant_rows("purchase_orders", tenant_id, engine=db_engine),
            "po_line_items": fetch_tenant_rows("po_line_items", tenant_id, engine=db_engine),
            "invoices": fetch_tenant_rows("invoices", tenant_id, engine=db_engine),
            "catalog_products": fetch_tenant_rows("catalog_products", tenant_id, engine=db_engine),
            "employees_hr": fetch_tenant_rows("employees_hr", tenant_id, engine=db_engine),
            "contract_threads": [t.model_dump() for t in agent6_service.list_threads(tenant_id)],
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/v1/invoices/audit", response_model=AuditVerdictReport)
async def audit_invoice_by_name(payload: InvoiceAuditRequest) -> AuditVerdictReport:
    _ensure_sandbox_ready()
    raw_path = Path(payload.document_path)
    resolved_path = raw_path if raw_path.exists() else (ARTIFACTS_DIR / raw_path.name)
    req = payload.model_copy(update={"document_path": str(resolved_path)})
    try:
        return await agent5_service.audit_single_invoice(req)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/v1/invoices/upload-audit", response_model=AuditVerdictReport)
async def upload_and_audit_invoice(
    tenant_id: str = Form(default="TENANT_KSA_01"),
    audit_mode: str = Form(default="STANDALONE_MATH_AUDIT"),
    persist_to_erp: bool = Form(default=False),
    file: UploadFile = File(...),
) -> AuditVerdictReport:
    _ensure_sandbox_ready()
    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds 2MB limit.")
    uploads_dir = ARTIFACTS_DIR / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    safe_name = Path(file.filename or "uploaded_invoice.pdf").name
    if Path(safe_name).suffix.lower() not in {".pdf", ".png", ".jpg", ".jpeg"}:
        raise HTTPException(status_code=400, detail="Unsupported format. Please upload PDF, PNG, or JPG.")
    saved_path = uploads_dir / safe_name
    saved_path.write_bytes(content)
    req = InvoiceAuditRequest(
        tenant_id=tenant_id,
        document_path=str(saved_path),
        persist_to_erp=persist_to_erp,
        audit_mode=audit_mode,
    )
    try:
        return await agent5_service.audit_single_invoice(req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/v1/contracts/analyze", response_model=ContractReviewThread)
async def analyze_contract(payload: ContractAnalyzeRequest) -> ContractReviewThread:
    _ensure_sandbox_ready()
    try:
        return await agent6_service.analyze_contract(payload)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/v1/contracts/upload-analyze", response_model=ContractReviewThread)
async def upload_and_analyze_contract(
    tenant_id: str = Form(default="TENANT_KSA_01"),
    submitted_by: str = Form(default="EMP-KSA-01"),
    language: str = Form(default="ar"),
    file: UploadFile = File(...),
) -> ContractReviewThread:
    _ensure_sandbox_ready()
    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds 2MB limit.")
    safe_name = Path(file.filename or "uploaded_contract.pdf").name
    if Path(safe_name).suffix.lower() != ".pdf":
        raise HTTPException(status_code=400, detail="Please upload a PDF contract.")
    uploads_dir = ARTIFACTS_DIR / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    saved_path = uploads_dir / safe_name
    saved_path.write_bytes(content)
    return await agent6_service.analyze_contract(
        ContractAnalyzeRequest(
            tenant_id=tenant_id,
            document_path=str(saved_path),
            submitted_by=submitted_by,
            language=language,
        )
    )


@app.get("/api/v1/contracts/threads", response_model=list[ContractReviewThread])
async def list_contract_threads(tenant_id: str = Query(default="TENANT_KSA_01")) -> list[ContractReviewThread]:
    _ensure_sandbox_ready()
    return agent6_service.list_threads(tenant_id)


@app.post("/api/v1/contracts/threads/{thread_id}/decide", response_model=ContractReviewThread)
async def decide_contract_thread(thread_id: str, payload: ContractHITLDecisionRequest) -> ContractReviewThread:
    try:
        return await agent6_service.decide_hitl_thread(thread_id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@app.post("/api/v1/catalog/search", response_model=CatalogSearchResponse)
async def search_catalog(payload: CatalogSearchRequest) -> CatalogSearchResponse:
    _ensure_sandbox_ready()
    try:
        return await agent9_service.search_catalog(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/v1/helpdesk/ask", response_model=HelpdeskResponse)
async def ask_helpdesk(payload: HelpdeskQueryRequest) -> HelpdeskResponse:
    _ensure_sandbox_ready()
    try:
        return await agent11_service.handle_helpdesk_request(payload)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/v1/gatekeeper/ask", response_model=GatekeeperResponse)
async def ask_gatekeeper(payload: GatekeeperQueryRequest) -> GatekeeperResponse:
    _ensure_sandbox_ready()
    if payload.document_path:
        raw_p = Path(payload.document_path)
        if not raw_p.exists():
            payload = payload.model_copy(update={"document_path": str(ARTIFACTS_DIR / raw_p.name)})
    try:
        return await agent14_service.process_guarded_request(payload)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


_REPO_ROOT = Path(__file__).resolve().parents[2]
from fastapi.staticfiles import StaticFiles
app.mount("/static", StaticFiles(directory=str(_REPO_ROOT / "frontend" / "static")), name="static")
DASHBOARD_HTML = (_REPO_ROOT / "frontend" / "templates" / "index.html").read_text(encoding="utf-8")



def _render_lab_page(initial_lang: str) -> HTMLResponse:
    lang_code = "en" if initial_lang.lower() == "en" else "ar"
    dir_code = "ltr" if lang_code == "en" else "rtl"
    html = DASHBOARD_HTML.replace("__INITIAL_LANG__", lang_code).replace("__INITIAL_DIR__", dir_code)
    return HTMLResponse(html)


@app.get("/", response_class=HTMLResponse)
async def serve_dashboard_ar(lang: str = Query(default="ar")) -> HTMLResponse:
    return _render_lab_page(lang)


@app.get("/en", response_class=HTMLResponse)
async def serve_dashboard_en(lang: str = Query(default="en")) -> HTMLResponse:
    return _render_lab_page(lang)
