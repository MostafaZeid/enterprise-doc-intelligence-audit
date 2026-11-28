"""Agent #9 Service: Enterprise Hybrid RAG Catalog Agent (`Dense + BM25 + RRF k=60 + Reranker`).

Solves Dense Vector Blindness on exact part codes (`SKU-NET-48P`), technical port/wattage specs
(`740W PoE+`, `SFP28`, `305m CAT6A`), and mixed Arabic/English procurement queries while enforcing
hard Multi-Tenant isolation (`TENANT_KSA_01` vs `TENANT_UAE_02`).
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from fastapi import FastAPI, HTTPException
from sqlalchemy import Engine, text

from src.agents.catalog_hybrid_search.schemas import (
    CatalogMatchedItem,
    CatalogSearchRequest,
    CatalogSearchResponse,
)
from src.hybrid_rag.engine import (
    HybridRAGEngine,
    ScoredChunkResult,
)
from src.core.db.connection import get_engine, get_tenant_connection
from src.core.llm_gateway import call_live_llm_text, resolve_llm_config
from src.agents.security_evals_gatekeeper.langfuse_observer import (
    fde_observe,
)


class CatalogHybridRAGService:
    """Production Orchestrator for Agent #9 (Tenant-Isolated Bilingual Catalog Hybrid RAG)."""

    def __init__(
        self,
        rag_engine: HybridRAGEngine | None = None,
        db_engine: Engine | None = None,
        max_concurrency: int = 10,
    ) -> None:
        self.db_engine = db_engine or get_engine()
        self.rag_engine = rag_engine or HybridRAGEngine(engine=self.db_engine)
        self.max_concurrency = max_concurrency
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._indexed_tenants: set[str] = set()
        self._tenant_currencies: dict[str, str] = {}

    def ensure_tenant_indexed(self, tenant_id: str, force_refresh: bool = False) -> int:
        """Lazily index the tenant's `catalog_products` rows and cache tenant currency."""
        if not force_refresh and tenant_id in self._indexed_tenants:
            return 0

        with get_tenant_connection(tenant_id, engine=self.db_engine) as conn:
            row = conn.execute(
                text("SELECT currency FROM tenants WHERE tenant_id = :tid"),
                {"tid": tenant_id},
            ).mappings().first()
            if row is None:
                raise ValueError(f"Unknown tenant_id '{tenant_id}'.")
            self._tenant_currencies[tenant_id] = str(row["currency"])

        count = self.rag_engine.index_tenant_catalog_from_db(tenant_id)
        self._indexed_tenants.add(tenant_id)
        return count

    @staticmethod
    def _synthesize_grounded_answer(
        query: str,
        items: list[CatalogMatchedItem],
        language: str | None = None,
    ) -> tuple[str, list[str]]:
        """Generate a zero-hallucination summary strictly grounded in retrieved SKUs."""
        if not items:
            if language == "ar":
                return ("لم يتم العثور على أي أصناف مطابقة داخل مخزون شركتك المعتمد.", [])
            return (
                "No matching catalog products were found within your authorized tenant inventory.",
                [],
            )

        top = items[0]
        cited = [item.sku for item in items]

        if language == "ar":
            cur_ar = "درهم إماراتي" if top.currency == "AED" else "ريال سعودي"
            answer = (
                f"أفضل صنف مطابق في المخزون هو ({top.name_ar}) برمز {top.sku}، "
                f"بسعر وحدة {top.unit_price:,.2f} {cur_ar}، والكمية المتوفرة حالياً {top.stock_qty} وحدة."
            )
            return answer, cited

        if language == "en":
            answer = (
                f"Top verified match is {top.sku} ({top.name_en}) "
                f"at {top.unit_price:,.2f} {top.currency} with {top.stock_qty} units in stock. "
                f"Specifications: {top.technical_specs}"
            )
            return answer, cited

        has_arabic = any("\u0600" <= ch <= "\u06ff" for ch in query)
        if has_arabic:
            answer = (
                f"أفضل تطابق موثق هو **{top.sku}** ({top.name_ar} / {top.name_en}) "
                f"بسعر وحدة **{top.unit_price:,.2f} {top.currency}** والكمية المتوفرة بالمخزون **{top.stock_qty}** وحدة. "
                f"المواصفات الفنية: {top.technical_specs}"
            )
        else:
            answer = (
                f"Top verified match is **{top.sku}** ({top.name_en} / {top.name_ar}) "
                f"at **{top.unit_price:,.2f} {top.currency}** with **{top.stock_qty}** units in stock. "
                f"Specs: {top.technical_specs}"
            )
        return answer, cited

    def _to_matched_item(self, res: ScoredChunkResult, currency: str) -> CatalogMatchedItem:
        meta = res.metadata
        return CatalogMatchedItem(
            sku=str(meta["sku"]),
            name_en=str(meta["name_en"]),
            name_ar=str(meta["name_ar"]),
            category=str(meta["category"]),
            technical_specs=str(meta["technical_specs"]),
            unit_price=float(meta["unit_price"]),
            currency=currency,
            stock_qty=int(meta["stock_qty"]),
            dense_rank=res.dense_rank,
            lexical_rank=res.lexical_rank,
            rrf_score=res.rrf_score,
            rerank_score=res.rerank_score,
            final_score=res.final_score,
        )

    @fde_observe(name="agent_9.search_catalog", as_type="agent")
    async def search_catalog(self, request: CatalogSearchRequest) -> CatalogSearchResponse:
        """Execute Pre-Filtered Hybrid RRF + Rerank catalog retrieval under Semaphore protection."""
        started = time.perf_counter()
        async with self._semaphore:
            await asyncio.sleep(0)
            self.ensure_tenant_indexed(request.tenant_id)
            currency = self._tenant_currencies.get(request.tenant_id, "SAR")

            scored_chunks, _ = self.rag_engine.search(
                query=request.query,
                tenant_id=request.tenant_id,
                user_role="EMPLOYEE",
                top_k=request.top_k,
                strategy=request.strategy,
                source_type="CATALOG_PRODUCT",
            )

        matched_items = [self._to_matched_item(chunk, currency) for chunk in scored_chunks]
        grounded_answer, cited_skus = self._synthesize_grounded_answer(
            request.query, matched_items, language=request.language
        )
        if matched_items and resolve_llm_config().connected:
            try:
                lang_pref = (request.language or "").lower()
                if lang_pref == "ar":
                    lang_rule = (
                        "أجب باللغة العربية السلسة والبسيطة بنسبة 100% فقط. يمنع استخدام أي كلمات أو عناوين إنجليزية؛ "
                        "اذكر اسم الصنف العربي وسعره بالعملة العربية والكمية المتوفرة ومواصفاته بوضوح واختصار."
                    )
                elif lang_pref == "en":
                    lang_rule = (
                        "Reply 100% in clear, natural business English ONLY (do NOT include any Arabic text). "
                        "State the English product name, SKU code, unit price, stock quantity, and key specs concisely."
                    )
                else:
                    lang_rule = (
                        "Answer strictly using ONLY the verified catalog items below in the same language as the user query."
                    )
                ctx_lines = "\n".join(
                    f"- SKU: {m.sku} | EN: {m.name_en} | AR: {m.name_ar} | Price: {m.unit_price:,.2f} {m.currency} | Stock: {m.stock_qty} | Specs: {m.technical_specs}"
                    for m in matched_items
                )
                llm_res = await call_live_llm_text(
                    system_prompt=f"{lang_rule} Never invent unverified products or numbers.",
                    user_text=f"Query: {request.query}\nVerified Inventory:\n{ctx_lines}",
                )
                if llm_res.content:
                    grounded_answer = llm_res.content
            except Exception:
                pass
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)

        return CatalogSearchResponse(
            tenant_id=request.tenant_id,
            query=request.query,
            strategy_used=request.strategy,
            top_sku=matched_items[0].sku if matched_items else None,
            grounded_answer=grounded_answer,
            cited_skus=cited_skus,
            matches=matched_items,
            processing_ms=elapsed_ms,
        )


def create_agent9_app(service: CatalogHybridRAGService | None = None) -> FastAPI:
    """FastAPI Microservice Factory for Agent #9 (Enterprise Hybrid RAG Catalog Sidecar)."""
    svc = service or CatalogHybridRAGService()
    app = FastAPI(
        title="FDE Agent #9 - Enterprise Hybrid RAG Catalog Service",
        version="1.0.0",
    )

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "agent": "agent_9_catalog_hybrid_rag",
            "rrf_k": svc.rag_engine.rrf_k,
            "max_concurrency": svc.max_concurrency,
        }

    @app.post("/api/v1/catalog/search", response_model=CatalogSearchResponse)
    async def search_catalog_endpoint(payload: CatalogSearchRequest) -> CatalogSearchResponse:
        try:
            return await svc.search_catalog(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return app


app = create_agent9_app()
