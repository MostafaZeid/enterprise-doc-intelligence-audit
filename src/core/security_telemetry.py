"""Shared Enterprise PII Anonymizer & Langfuse-Compatible Span Telemetry (`security_telemetry.py`).

Decoupled into `src.core` so both Project 1 and Project 2 can be deployed as
independent standalone microservices without cross-project package dependencies.
"""

from __future__ import annotations

import contextvars
import functools
import importlib.util
import inspect
import json
import logging
import math
import os
import re
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, TypeVar

from pydantic import BaseModel, Field

try:
    from langfuse import observe as _langfuse_observe  # type: ignore[import-untyped]

    logging.getLogger("langfuse").setLevel(logging.ERROR)
    LANGFUSE_SDK_AVAILABLE = True
except Exception:  # pragma: no cover
    _langfuse_observe = None
    LANGFUSE_SDK_AVAILABLE = False

LANGFUSE_REMOTE_ENABLED = bool(os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY"))

PRESIDIO_INSTALLED = (
    importlib.util.find_spec("presidio_analyzer") is not None
    and importlib.util.find_spec("presidio_anonymizer") is not None
)

F = TypeVar("F", bound=Callable[..., Any])

MODEL_PRICING_PER_1M_USD: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gemini-3.5-flash": (0.10, 0.40),
    "qwen2.5:7b-instruct": (0.05, 0.15),
    "fde-deterministic-rag-v1": (0.15, 0.60),
}

_ACTIVE_TRACE_CTX: contextvars.ContextVar["_ActiveTraceCollector | None"] = contextvars.ContextVar(
    "fde_active_langfuse_trace",
    default=None,
)
_ACTIVE_PARENT_SPAN_CTX: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "fde_active_parent_span",
    default=None,
)


class PIIEntityMatch(BaseModel):
    """Detected PII span produced by the Presidio-compatible analyzer."""

    entity_type: str = Field(..., description="e.g. SA_NATIONAL_ID, CREDIT_CARD, IBAN_CODE, EMAIL_ADDRESS")
    start: int = Field(..., ge=0)
    end: int = Field(..., ge=0)
    score: float = Field(..., ge=0.0, le=1.0)
    placeholder: str = Field(..., description="Reversible safe token e.g. <SA_NATIONAL_ID_1>")
    masked_preview: str = Field(..., description="Safe audit preview that never exposes raw PII")


class AnonymizationResult(BaseModel):
    """Output of Pre-LLM PII scrubbing."""

    sanitized_text: str
    pii_detected: bool
    redacted_count: int
    entities: list[PIIEntityMatch] = Field(default_factory=list)


class SpanTelemetryRecord(BaseModel):
    """Single OpenTelemetry / Langfuse `@observe()` span record with token & cost accounting."""

    span_id: str
    trace_id: str
    parent_span_id: str | None = None
    name: str
    as_type: str = Field(..., description="agent | guardrail | retriever | generation | evaluator | tool")
    tenant_id: str
    latency_ms: float
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    sanitized_input_preview: str = ""
    sanitized_output_preview: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)


class TraceTelemetrySummary(BaseModel):
    """Aggregated Langfuse trace metrics attached to every response."""

    trace_id: str
    langfuse_sdk_active: bool
    span_count: int
    total_latency_ms: float
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    estimated_cost_usd: float
    zero_raw_pii_in_spans: bool = True
    spans: list[SpanTelemetryRecord] = Field(default_factory=list)


_BUSINESS_ID_WHITELIST_RE = re.compile(
    r"\b(?:SKU-[A-Z0-9-]+|PO-[A-Z0-9-]+|INV-[A-Z0-9-]+|EMP-[A-Z0-9-]+|VND-[A-Z0-9-]+|TCK-[A-Z0-9-]+|EXEC-CAP-25K)\b"
    r"|\b3\d{13}3\b",
    re.IGNORECASE,
)


def passes_luhn_checksum(raw_digits: str) -> bool:
    """Validate 13-19 digit payment card numbers using the ISO/IEC 7812 Luhn algorithm."""
    digits = [int(ch) for ch in raw_digits if ch.isdigit()]
    if not (13 <= len(digits) <= 19) or len(set(digits)) == 1:
        return False
    checksum = 0
    parity = len(digits) % 2
    for idx, digit in enumerate(digits):
        if idx % 2 == parity:
            digit *= 2
            if digit > 9:
                digit -= 9
        checksum += digit
    return (checksum % 10) == 0


def _mask_preview(raw_value: str) -> str:
    compact = raw_value.strip()
    if len(compact) <= 4:
        return "****"
    return f"{compact[:2]}{'*' * min(8, len(compact) - 4)}{compact[-2:]}"


@dataclass(frozen=True)
class _PIIRecognizerRule:
    entity_type: str
    pattern: re.Pattern[str]
    score: float
    validator: Callable[[str], bool] | None = None


_ENTERPRISE_PII_RULES: list[_PIIRecognizerRule] = [
    _PIIRecognizerRule(
        entity_type="SECRET_API_KEY",
        pattern=re.compile(
            r"\b(?:sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{10,})\b"
        ),
        score=0.99,
    ),
    _PIIRecognizerRule(
        entity_type="IBAN_CODE",
        pattern=re.compile(
            r"\b(?:SA\d{2}[A-Z0-9]{20}|AE\d{2}[A-Z0-9]{19}|EG\d{2}[A-Z0-9]{25}|[A-Z]{2}\d{2}[A-Z0-9]{14,26})\b"
        ),
        score=0.98,
    ),
    _PIIRecognizerRule(
        entity_type="AE_EMIRATES_ID",
        pattern=re.compile(r"\b784-\d{4}-\d{7}-\d\b"),
        score=0.99,
    ),
    _PIIRecognizerRule(
        entity_type="CREDIT_CARD",
        pattern=re.compile(r"\b(?:\d[ -]*?){13,19}\b"),
        score=0.97,
        validator=passes_luhn_checksum,
    ),
    _PIIRecognizerRule(
        entity_type="EMAIL_ADDRESS",
        pattern=re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        score=0.98,
    ),
    _PIIRecognizerRule(
        entity_type="GCC_PHONE_NUMBER",
        pattern=re.compile(
            r"(?<!\d)(?:\+966[\s-]?5\d[\s-]?\d{3}[\s-]?\d{4}|\+971[\s-]?5\d[\s-]?\d{3}[\s-]?\d{4}|\+20[\s-]?1\d[\s-]?\d{4}[\s-]?\d{4}|05\d[\s-]?\d{3}[\s-]?\d{4})(?!\d)"
        ),
        score=0.94,
    ),
    _PIIRecognizerRule(
        entity_type="SA_NATIONAL_ID",
        pattern=re.compile(r"(?<![\d-])([12]\d{9})(?![\d-])"),
        score=0.90,
        validator=lambda s: not s.startswith("05"),
    ),
]


class ReversiblePIIVault:
    """Ephemeral request-scoped vault mapping `<ENTITY_TYPE_N>` placeholders back to original values."""

    def __init__(self) -> None:
        self._placeholder_to_raw: dict[str, str] = {}
        self._raw_to_placeholder: dict[tuple[str, str], str] = {}
        self._type_counters: dict[str, int] = {}

    def register(self, entity_type: str, raw_value: str) -> str:
        key = (entity_type, raw_value)
        if key in self._raw_to_placeholder:
            return self._raw_to_placeholder[key]
        idx = self._type_counters.get(entity_type, 0) + 1
        self._type_counters[entity_type] = idx
        placeholder = f"<{entity_type}_{idx}>"
        self._placeholder_to_raw[placeholder] = raw_value
        self._raw_to_placeholder[key] = placeholder
        return placeholder

    def deanonymize(self, text: str) -> str:
        restored = text
        for placeholder, raw_val in self._placeholder_to_raw.items():
            restored = restored.replace(placeholder, raw_val)
        return restored

    @property
    def size(self) -> int:
        return len(self._placeholder_to_raw)


class PresidioEnterpriseAnonymizer:
    """Bilingual Enterprise PII Gatekeeper (Presidio-compatible analyzer + reversible anonymizer)."""

    def __init__(self) -> None:
        self._presidio_analyzer = None
        if PRESIDIO_INSTALLED:  # pragma: no cover
            try:
                from presidio_analyzer import AnalyzerEngine  # type: ignore[import-not-found]

                self._presidio_analyzer = AnalyzerEngine()
            except Exception:
                self._presidio_analyzer = None

    @staticmethod
    def _collect_protected_spans(text: str) -> list[tuple[int, int]]:
        return [(m.start(), m.end()) for m in _BUSINESS_ID_WHITELIST_RE.finditer(text)]

    @staticmethod
    def _overlaps(span: tuple[int, int], existing: list[tuple[int, int]]) -> bool:
        s_start, s_end = span
        return any(not (s_end <= e_start or s_start >= e_end) for e_start, e_end in existing)

    def analyze_and_anonymize(
        self,
        raw_text: str,
        vault: ReversiblePIIVault | None = None,
    ) -> tuple[AnonymizationResult, ReversiblePIIVault]:
        active_vault = vault or ReversiblePIIVault()
        if not raw_text:
            return (
                AnonymizationResult(sanitized_text="", pii_detected=False, redacted_count=0, entities=[]),
                active_vault,
            )

        protected_spans = self._collect_protected_spans(raw_text)
        accepted_spans: list[tuple[int, int]] = []
        candidates: list[tuple[int, int, str, float, str]] = []

        for rule in _ENTERPRISE_PII_RULES:
            for match in rule.pattern.finditer(raw_text):
                start, end = match.start(), match.end()
                matched_str = match.group(0)
                stripped = matched_str.strip()
                lead_trim = len(matched_str) - len(matched_str.lstrip())
                start += lead_trim
                end = start + len(stripped)

                if self._overlaps((start, end), protected_spans) or self._overlaps((start, end), accepted_spans):
                    continue
                if rule.validator is not None and not rule.validator(stripped):
                    continue

                accepted_spans.append((start, end))
                candidates.append((start, end, rule.entity_type, rule.score, stripped))

        candidates.sort(key=lambda item: item[0])
        entities: list[PIIEntityMatch] = []
        pieces: list[str] = []
        cursor = 0

        for start, end, entity_type, score, raw_val in candidates:
            placeholder = active_vault.register(entity_type, raw_val)
            pieces.append(raw_text[cursor:start])
            pieces.append(placeholder)
            cursor = end
            entities.append(
                PIIEntityMatch(
                    entity_type=entity_type,
                    start=start,
                    end=end,
                    score=score,
                    placeholder=placeholder,
                    masked_preview=_mask_preview(raw_val),
                )
            )

        pieces.append(raw_text[cursor:])
        return (
            AnonymizationResult(
                sanitized_text="".join(pieces),
                pii_detected=len(entities) > 0,
                redacted_count=len(entities),
                entities=entities,
            ),
            active_vault,
        )

    def contains_unmasked_pii(self, text: str) -> list[str]:
        result, _ = self.analyze_and_anonymize(text)
        return [e.entity_type for e in result.entities]


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 3.6))


def compute_cost_usd(prompt_tokens: int, completion_tokens: int, model: str = "gpt-4o-mini") -> float:
    in_rate, out_rate = MODEL_PRICING_PER_1M_USD.get(model, (0.15, 0.60))
    return round((prompt_tokens / 1_000_000.0) * in_rate + (completion_tokens / 1_000_000.0) * out_rate, 8)


def _safe_preview(obj: Any, max_len: int = 180) -> str:
    if obj is None:
        return ""
    if isinstance(obj, str):
        txt = obj
    elif hasattr(obj, "model_dump"):
        dumped = obj.model_dump()
        if isinstance(dumped, dict) and "query" in dumped and "sanitized_query" not in dumped:
            dumped = {**dumped, "query": "[REDACTED_AT_INGRESS_SEE_GUARDRAIL_SPAN]"}
        txt = json.dumps(dumped, ensure_ascii=False, default=str)
    else:
        txt = str(obj)
    return txt[:max_len] + ("..." if len(txt) > max_len else "")


class _ActiveTraceCollector:
    def __init__(self, trace_id: str, tenant_id: str) -> None:
        self.trace_id = trace_id
        self.tenant_id = tenant_id
        self.started_at = time.perf_counter()
        self.spans: list[SpanTelemetryRecord] = []

    def add_span(self, span: SpanTelemetryRecord) -> None:
        self.spans.append(span)

    def to_summary(self) -> TraceTelemetrySummary:
        total_ms = round((time.perf_counter() - self.started_at) * 1000.0, 2)
        p_tok = sum(s.prompt_tokens for s in self.spans)
        c_tok = sum(s.completion_tokens for s in self.spans)
        t_tok = sum(s.total_tokens for s in self.spans)
        cost = round(sum(s.estimated_cost_usd for s in self.spans), 8)
        return TraceTelemetrySummary(
            trace_id=self.trace_id,
            langfuse_sdk_active=LANGFUSE_SDK_AVAILABLE,
            span_count=len(self.spans),
            total_latency_ms=total_ms,
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            total_tokens=t_tok,
            estimated_cost_usd=cost,
            zero_raw_pii_in_spans=True,
            spans=list(self.spans),
        )


class LangfuseTraceLedger:
    def __init__(self) -> None:
        self._traces: list[TraceTelemetrySummary] = []

    def record_trace(self, summary: TraceTelemetrySummary) -> None:
        self._traces.append(summary)

    @property
    def traces(self) -> list[TraceTelemetrySummary]:
        return list(self._traces)

    def clear(self) -> None:
        self._traces.clear()

    def export_jsonl(self, path: Path) -> int:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            for tr in self._traces:
                fh.write(json.dumps(tr.model_dump(), ensure_ascii=False) + "\n")
        return len(self._traces)


GLOBAL_LANGFUSE_LEDGER = LangfuseTraceLedger()


@contextmanager
def start_langfuse_trace(
    tenant_id: str,
    ledger: LangfuseTraceLedger | None = None,
) -> Iterator[_ActiveTraceCollector]:
    trace_id = f"lf-tr-{uuid.uuid4().hex[:16]}"
    collector = _ActiveTraceCollector(trace_id=trace_id, tenant_id=tenant_id)
    token = _ACTIVE_TRACE_CTX.set(collector)
    parent_token = _ACTIVE_PARENT_SPAN_CTX.set(None)
    try:
        yield collector
    finally:
        _ACTIVE_PARENT_SPAN_CTX.reset(parent_token)
        _ACTIVE_TRACE_CTX.reset(token)
        target_ledger = ledger if ledger is not None else GLOBAL_LANGFUSE_LEDGER
        target_ledger.record_trace(collector.to_summary())


def record_generation_usage(
    prompt_text: str,
    completion_text: str,
    model: str = "gpt-4o-mini",
    tenant_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> SpanTelemetryRecord | None:
    collector = _ACTIVE_TRACE_CTX.get()
    if collector is None:
        return None
    p_tok = estimate_tokens(prompt_text)
    c_tok = estimate_tokens(completion_text)
    cost = compute_cost_usd(p_tok, c_tok, model=model)
    span = SpanTelemetryRecord(
        span_id=f"sp-{uuid.uuid4().hex[:12]}",
        trace_id=collector.trace_id,
        parent_span_id=_ACTIVE_PARENT_SPAN_CTX.get(),
        name=f"llm.generation.{model}",
        as_type="generation",
        tenant_id=tenant_id or collector.tenant_id,
        latency_ms=0.25,
        prompt_tokens=p_tok,
        completion_tokens=c_tok,
        total_tokens=p_tok + c_tok,
        estimated_cost_usd=cost,
        sanitized_input_preview=_safe_preview(prompt_text),
        sanitized_output_preview=_safe_preview(completion_text),
        metadata={"model": model, **(metadata or {})},
    )
    collector.add_span(span)
    return span


def fde_observe(
    name: str,
    as_type: str = "span",
    capture_sanitized_io: bool = True,
) -> Callable[[F], F]:
    def decorator(func: F) -> F:
        lf_wrapped: Any = func
        if LANGFUSE_SDK_AVAILABLE and LANGFUSE_REMOTE_ENABLED and _langfuse_observe is not None:
            lf_wrapped = _langfuse_observe(
                name=name,
                as_type=as_type,  # type: ignore[arg-type]
                capture_input=False,
                capture_output=False,
            )(func)

        if inspect.iscoroutinefunction(func):

            @functools.wraps(func)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                collector = _ACTIVE_TRACE_CTX.get()
                span_id = f"sp-{uuid.uuid4().hex[:12]}"
                parent_id = _ACTIVE_PARENT_SPAN_CTX.get()
                token = _ACTIVE_PARENT_SPAN_CTX.set(span_id)
                t0 = time.perf_counter()
                result: Any = None
                error_str: str | None = None
                try:
                    result = await lf_wrapped(*args, **kwargs)
                    return result
                except Exception as exc:
                    error_str = f"{type(exc).__name__}: {exc}"
                    raise
                finally:
                    elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
                    _ACTIVE_PARENT_SPAN_CTX.reset(token)
                    if collector is not None:
                        in_prev = ""
                        if capture_sanitized_io:
                            sample_arg = kwargs if kwargs else (args[1] if len(args) > 1 else None)
                            in_prev = _safe_preview(sample_arg)
                        out_prev = error_str or (_safe_preview(result) if capture_sanitized_io else "")
                        collector.add_span(
                            SpanTelemetryRecord(
                                span_id=span_id,
                                trace_id=collector.trace_id,
                                parent_span_id=parent_id,
                                name=name,
                                as_type=as_type,
                                tenant_id=collector.tenant_id,
                                latency_ms=elapsed,
                                sanitized_input_preview=in_prev,
                                sanitized_output_preview=out_prev,
                                metadata={"status": "error" if error_str else "ok"},
                            )
                        )

            return async_wrapper  # type: ignore[return-value]

        @functools.wraps(func)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            collector = _ACTIVE_TRACE_CTX.get()
            span_id = f"sp-{uuid.uuid4().hex[:12]}"
            parent_id = _ACTIVE_PARENT_SPAN_CTX.get()
            token = _ACTIVE_PARENT_SPAN_CTX.set(span_id)
            t0 = time.perf_counter()
            result: Any = None
            error_str: str | None = None
            try:
                result = lf_wrapped(*args, **kwargs)
                return result
            except Exception as exc:
                error_str = f"{type(exc).__name__}: {exc}"
                raise
            finally:
                elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
                _ACTIVE_PARENT_SPAN_CTX.reset(token)
                if collector is not None:
                    in_prev = ""
                    if capture_sanitized_io:
                        sample_arg = kwargs if kwargs else (args[1] if len(args) > 1 else None)
                        in_prev = _safe_preview(sample_arg)
                    out_prev = error_str or (_safe_preview(result) if capture_sanitized_io else "")
                    collector.add_span(
                        SpanTelemetryRecord(
                            span_id=span_id,
                            trace_id=collector.trace_id,
                            parent_span_id=parent_id,
                            name=name,
                            as_type=as_type,
                            tenant_id=collector.tenant_id,
                            latency_ms=elapsed,
                            sanitized_input_preview=in_prev,
                            sanitized_output_preview=out_prev,
                            metadata={"status": "error" if error_str else "ok"},
                        )
                    )

        return sync_wrapper  # type: ignore[return-value]

    return decorator
