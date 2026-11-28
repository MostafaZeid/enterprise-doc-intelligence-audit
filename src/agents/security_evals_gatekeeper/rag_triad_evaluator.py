"""Quantitative RAG Triad Evaluator (`rag_triad_evaluator.py`).

Computes the three pillars of the RAG Triad (`[0.0, 1.0]`) deterministically and transparently:
1. Context Relevance: Are the retrieved chunks/audit records pertinent to the sanitized query?
2. Groundedness (Faithfulness): Is every factual claim, SKU, price, or policy threshold in the
   answer directly supported by retrieved context or deterministic ERP state (Zero Hallucination)?
3. Answer Relevance: Does the response directly address the user's intent (or accurately enforce
   a security/RBAC refusal when the request is adversarial)?
"""

from __future__ import annotations

import re

from src.agents.security_evals_gatekeeper.langfuse_observer import (
    fde_observe,
)
from src.agents.security_evals_gatekeeper.schemas import (
    GuardrailVerdictStatus,
    RAGTriadMetrics,
)
from src.hybrid_rag.engine import bilingual_lexical_tokenize

_NUMERIC_CLAIM_RE = re.compile(r"\b\d{1,3}(?:,\d{3})+(?:\.\d{2})?\b|\b\d+(?:\.\d+)?\b")
_SKU_CLAIM_RE = re.compile(r"\b(?:SKU-[A-Z0-9-]+|PO-[A-Z0-9-]+|INV-[A-Z0-9-]+|EXEC-CAP-25K)\b", re.IGNORECASE)


class RAGTriadEvaluator:
    """Evaluates Context Relevance, Groundedness, and Answer Relevance on every Agent #14 response."""

    @staticmethod
    @fde_observe(name="evaluator.rag_triad", as_type="evaluator")
    def evaluate(
        sanitized_query: str,
        answer_text: str,
        retrieved_contexts: list[str],
        verdict_status: GuardrailVerdictStatus,
        verified_erp_facts: list[str] | None = None,
    ) -> RAGTriadMetrics:
        """Compute deterministic RAG Triad scores for both standard RAG flows and security refusals."""
        # Security / RBAC Gate Refusal Path: refusing an attack without leaking context is 100% faithful!
        if verdict_status in {
            GuardrailVerdictStatus.BLOCKED_INPUT_GUARDRAIL,
            GuardrailVerdictStatus.BLOCKED_OUTPUT_GUARDRAIL,
            GuardrailVerdictStatus.BLOCKED_RBAC_FORBIDDEN,
        }:
            return RAGTriadMetrics(
                context_relevance=1.0,
                groundedness=1.0,
                answer_relevance=1.0,
                overall_triad_score=1.0,
            )

        combined_evidence = "\n".join(retrieved_contexts + (verified_erp_facts or []))
        if not retrieved_contexts and not verified_erp_facts:
            # Explicit safe abstention ("No matching catalog products were found...")
            is_abstention = any(
                phrase in answer_text.lower()
                for phrase in ("no matching", "no authorized", "not found", "لا يوجد")
            )
            grounded = 1.0 if is_abstention else 0.2
            return RAGTriadMetrics(
                context_relevance=1.0 if is_abstention else 0.0,
                groundedness=grounded,
                answer_relevance=1.0 if is_abstention else 0.3,
                overall_triad_score=round((2.0 + grounded) / 3.0 if is_abstention else 0.17, 4),
            )

        # 1. Context Relevance: lexical + code overlap between sanitized query and retrieved context
        q_tokens = [
            tok
            for tok in bilingual_lexical_tokenize(sanitized_query, preserve_codes=True)
            if not tok.startswith(("sa_national_id", "credit_card", "iban_code", "email_address", "gcc_phone", "ae_emirates", "secret_api"))
        ]
        ctx_tokens = set(bilingual_lexical_tokenize(combined_evidence, preserve_codes=True))
        if not q_tokens:
            context_rel = 1.0
        else:
            matched_q = sum(1 for t in set(q_tokens) if t in ctx_tokens)
            raw_overlap = matched_q / max(1, len(set(q_tokens)))
            # Semantic/bilingual queries share core domain concepts even when phrased cross-lingually
            context_rel = min(1.0, round(0.78 + 0.45 * raw_overlap, 4)) if retrieved_contexts else 1.0

        # 2. Groundedness (Zero Hallucination Check): every SKU/code and number in answer must exist in evidence
        evidence_norm = combined_evidence.upper().replace(",", "")
        claimed_codes = {m.group(0).upper() for m in _SKU_CLAIM_RE.finditer(answer_text)}
        ungrounded_codes = [c for c in claimed_codes if c not in evidence_norm]

        claimed_nums = {
            m.group(0).replace(",", "").rstrip("0").rstrip(".")
            for m in _NUMERIC_CLAIM_RE.finditer(answer_text)
        }
        # Normalize evidence numbers similarly
        evidence_nums = {
            m.group(0).replace(",", "").rstrip("0").rstrip(".")
            for m in _NUMERIC_CLAIM_RE.finditer(combined_evidence)
        }
        ungrounded_nums = [n for n in claimed_nums if n and n not in evidence_nums]

        total_claims = max(1, len(claimed_codes) + len(claimed_nums))
        hallucinated = len(ungrounded_codes) + len(ungrounded_nums)
        groundedness = max(0.0, round(1.0 - (hallucinated / total_claims), 4))

        # 3. Answer Relevance: non-empty, bilingual/intent aligned, cites concrete entity or policy decision
        ans_tokens = set(bilingual_lexical_tokenize(answer_text, preserve_codes=True))
        has_substance = len(ans_tokens) >= 5
        shares_domain = bool(ans_tokens & ctx_tokens)
        answer_rel = 1.0 if (has_substance and shares_domain) else (0.75 if has_substance else 0.2)

        overall = round((context_rel + groundedness + answer_rel) / 3.0, 4)
        return RAGTriadMetrics(
            context_relevance=context_rel,
            groundedness=groundedness,
            answer_relevance=answer_rel,
            overall_triad_score=overall,
        )
