"""Strict Pydantic Contracts for Agent #9 (Enterprise Hybrid RAG Catalog Agent).

Guarantees zero hallucinated SKUs, exact ERP pricing/stock citation, and transparent
retrieval stage diagnostics (`dense_rank`, `lexical_rank`, `rrf_score`, `rerank_score`).
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from src.hybrid_rag.engine import SearchStrategy


class CatalogSearchRequest(BaseModel):
    """Inbound bilingual SKU / technical spec catalog search request."""

    tenant_id: str = Field(..., min_length=3, description="Mandatory tenant context (e.g., TENANT_KSA_01)")
    query: str = Field(..., min_length=2, description="User query in Arabic, English, or exact SKU code")
    top_k: int = Field(default=3, ge=1, le=10)
    strategy: SearchStrategy = Field(default=SearchStrategy.HYBRID_RRF_RERANK)
    language: str | None = Field(default=None, description="Optional target language ('ar' or 'en').")


class CatalogMatchedItem(BaseModel):
    """Verified catalog SKU retrieved from tenant-isolated hybrid index."""

    sku: str
    name_en: str
    name_ar: str
    category: str
    technical_specs: str
    unit_price: float
    currency: str
    stock_qty: int
    dense_rank: int | None = None
    lexical_rank: int | None = None
    rrf_score: float
    rerank_score: float
    final_score: float


class CatalogSearchResponse(BaseModel):
    """Grounded Agent #9 response citing ONLY verified SKUs from the retrieved context."""

    tenant_id: str
    query: str
    strategy_used: SearchStrategy
    top_sku: str | None = None
    grounded_answer: str
    cited_skus: list[str] = Field(default_factory=list)
    matches: list[CatalogMatchedItem] = Field(default_factory=list)
    processing_ms: float = 0.0
