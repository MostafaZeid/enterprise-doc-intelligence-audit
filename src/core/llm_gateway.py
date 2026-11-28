"""Unified Live LLM & Multimodal Gateway (Native Google Gemini 3.5 Flash / OpenAI / Ollama).

Verified Production Behavior:
- Supports `AQ.*` and `AIza*` Google AI Studio keys natively via Gemini `:generateContent`
  (`https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash:generateContent`
  using `x-goog-api-key` header + `inlineData` for Vision PNG/JPEG scans + `responseMimeType`).
- Also supports OpenAI (`gpt-4o-mini`) and Local Ollama (`/v1/chat/completions`).
- Exposes `get_runtime_llm_status()` for 100% honest UI & health-check reporting.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

PLACEHOLDER_PREFIXES = ("sk-your-", "your-", "pk-lf-local", "sk-lf-local", "sk-litellm-local")


def _load_dotenv_if_present() -> None:
    """Load key=value pairs from root `.env` if present without external dependency."""
    root_env = Path(__file__).resolve().parents[1] / ".env"
    if not root_env.exists():
        return
    for raw_line in root_env.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        key = k.strip()
        val = v.strip().strip('"').strip("'")
        if key and val and key not in os.environ:
            os.environ[key] = val


def _is_real_secret(val: str | None) -> bool:
    if not val:
        return False
    cleaned = val.strip()
    if len(cleaned) < 12:
        return False
    return not any(cleaned.lower().startswith(p) for p in PLACEHOLDER_PREFIXES)


@dataclass(slots=True)
class LLMProviderConfig:
    connected: bool
    mode: str  # GEMINI_LIVE | OPENAI_LIVE | OLLAMA_LOCAL | OFFLINE_DETERMINISTIC_SANDBOX
    provider_label_ar: str
    provider_label_en: str
    base_url: str
    api_key: str
    text_model: str
    vision_model: str


@dataclass(slots=True)
class LLMCallResult:
    content: str
    model_used: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    provider_mode: str


def resolve_llm_config() -> LLMProviderConfig:
    """Inspect environment / `.env` and return honest live vs. offline provider status."""
    # Keep automated pytest unit suite deterministic & fast unless explicitly testing live LLM
    if os.getenv("PYTEST_CURRENT_TEST") and os.getenv("FORCE_LIVE_LLM_TEST") != "1":
        return LLMProviderConfig(
            connected=False,
            mode="OFFLINE_DETERMINISTIC_SANDBOX",
            provider_label_ar="وضع الاختبار القياسي (Pytest Deterministic)",
            provider_label_en="Pytest Deterministic Mode",
            base_url="",
            api_key="",
            text_model="deterministic-rule-engine",
            vision_model="deterministic-sandbox-fixture",
        )

    _load_dotenv_if_present()

    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    openai_key = os.getenv("OPENAI_API_KEY", "").strip()
    explicit_provider = os.getenv("LLM_PROVIDER", "").strip().lower()

    if _is_real_secret(gemini_key) and explicit_provider != "openai":
        t_model = os.getenv("GEMINI_TEXT_MODEL", "gemini-3.5-flash")
        v_model = os.getenv("GEMINI_VISION_MODEL", "gemini-3.5-flash")
        return LLMProviderConfig(
            connected=True,
            mode="GEMINI_LIVE",
            provider_label_ar=f"متصل بموديل حي: Google Gemini ({t_model})",
            provider_label_en=f"Live LLM Connected: Google Gemini ({t_model})",
            base_url="https://generativelanguage.googleapis.com/v1beta",
            api_key=gemini_key,
            text_model=t_model,
            vision_model=v_model,
        )

    if _is_real_secret(openai_key):
        t_model = os.getenv("OPENAI_TEXT_MODEL", "gpt-4o-mini")
        v_model = os.getenv("OPENAI_VISION_MODEL", "gpt-4o-mini")
        return LLMProviderConfig(
            connected=True,
            mode="OPENAI_LIVE",
            provider_label_ar=f"متصل بموديل حي: OpenAI ({t_model})",
            provider_label_en=f"Live LLM Connected: OpenAI ({t_model})",
            base_url=os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
            api_key=openai_key,
            text_model=t_model,
            vision_model=v_model,
        )

    if explicit_provider == "ollama_live":
        ollama_url = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
        model = os.getenv("OLLAMA_MODEL", "qwen2.5:7b-instruct")
        return LLMProviderConfig(
            connected=True,
            mode="OLLAMA_LOCAL",
            provider_label_ar=f"متصل بموديل محلي حي: Ollama ({model})",
            provider_label_en=f"Live Local LLM: Ollama ({model})",
            base_url=f"{ollama_url}/v1",
            api_key="ollama",
            text_model=model,
            vision_model=os.getenv("OLLAMA_VISION_MODEL", model),
        )

    return LLMProviderConfig(
        connected=False,
        mode="OFFLINE_DETERMINISTIC_SANDBOX",
        provider_label_ar="وضع القواعد الحتمية (بدون مفتاح LLM خارجي بعد)",
        provider_label_en="Deterministic Sandbox Mode (No External LLM API Key Set)",
        base_url="",
        api_key="",
        text_model="deterministic-rule-engine",
        vision_model="deterministic-sandbox-fixture",
    )


def get_runtime_llm_status() -> dict[str, Any]:
    cfg = resolve_llm_config()
    return {
        "llm_connected": cfg.connected,
        "mode": cfg.mode,
        "label_ar": cfg.provider_label_ar,
        "label_en": cfg.provider_label_en,
        "text_model": cfg.text_model,
        "vision_model": cfg.vision_model,
        "capabilities": {
            "arbitrary_camera_invoice_ocr": cfg.connected,
            "nuanced_unseen_contract_llm_redlines": cfg.connected,
            "natural_generative_rag_synthesis": cfg.connected,
            "deterministic_3way_math_and_po_audit": True,
            "multi_tenant_rls_and_rbac_enforcement": True,
            "presidio_pii_and_injection_guardrails": True,
        },
    }


def _strip_json_fences(raw_text: str) -> str:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    return cleaned


async def _call_gemini_native(
    *,
    cfg: LLMProviderConfig,
    system_prompt: str,
    user_text: str,
    image_base64_png: str | None = None,
    json_mode: bool = False,
    timeout_seconds: float = 35.0,
) -> LLMCallResult:
    """Call Google Gemini `:generateContent` natively using `x-goog-api-key`."""
    model = cfg.vision_model if image_base64_png else cfg.text_model
    parts: list[dict[str, Any]] = [{"text": user_text}]
    if image_base64_png:
        parts.append({"inlineData": {"mimeType": "image/png", "data": image_base64_png}})

    gen_config: dict[str, Any] = {
        "temperature": 0.0 if json_mode else 0.1,
        "thinkingConfig": {"thinkingBudget": 0},
    }
    if json_mode:
        gen_config["responseMimeType"] = "application/json"

    payload: dict[str, Any] = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": gen_config,
    }

    url = f"{cfg.base_url}/models/{model}:generateContent"
    transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0")
    async with httpx.AsyncClient(timeout=timeout_seconds, transport=transport) as client:
        resp = await client.post(
            url,
            headers={"x-goog-api-key": cfg.api_key, "Content-Type": "application/json"},
            json=payload,
        )
        resp.raise_for_status()
        body = resp.json()

    cand_parts = body["candidates"][0]["content"]["parts"]
    text_out = "".join(p.get("text", "") for p in cand_parts if "text" in p).strip()
    usage = body.get("usageMetadata") or {}
    p_tok = int(usage.get("promptTokenCount") or 0)
    c_tok = int(usage.get("candidatesTokenCount") or 0)
    tot_tok = int(usage.get("totalTokenCount") or (p_tok + c_tok))
    return LLMCallResult(
        content=_strip_json_fences(text_out) if json_mode else text_out,
        model_used=model,
        prompt_tokens=p_tok,
        completion_tokens=c_tok,
        total_tokens=tot_tok,
        provider_mode=cfg.mode,
    )


async def call_live_llm_json(
    *,
    system_prompt: str,
    user_text: str,
    image_base64_png: str | None = None,
    timeout_seconds: float = 35.0,
) -> tuple[dict[str, Any], LLMCallResult]:
    """Execute a real HTTP call to Gemini 3.5 Flash / OpenAI / Ollama and parse strict JSON."""
    cfg = resolve_llm_config()
    if not cfg.connected:
        raise RuntimeError("No live LLM API key is configured (`GEMINI_API_KEY` or `OPENAI_API_KEY`).")

    if cfg.mode == "GEMINI_LIVE":
        res = await _call_gemini_native(
            cfg=cfg,
            system_prompt=system_prompt,
            user_text=user_text,
            image_base64_png=image_base64_png,
            json_mode=True,
            timeout_seconds=timeout_seconds,
        )
        return json.loads(res.content), res

    model = cfg.vision_model if image_base64_png else cfg.text_model
    if image_base64_png:
        user_content: Any = [
            {"type": "text", "text": user_text},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image_base64_png}"}},
        ]
    else:
        user_content = user_text

    payload: dict[str, Any] = {
        "model": model,
        "temperature": 0.0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
    }

    async with httpx.AsyncClient(timeout=timeout_seconds) as client:
        resp = await client.post(
            f"{cfg.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {cfg.api_key}"},
            json=payload,
        )
        resp.raise_for_status()
        body = resp.json()

    cleaned = _strip_json_fences(body["choices"][0]["message"]["content"])
    usage = body.get("usage") or {}
    p_tok = int(usage.get("prompt_tokens") or 0)
    c_tok = int(usage.get("completion_tokens") or 0)
    res_meta = LLMCallResult(
        content=cleaned,
        model_used=model,
        prompt_tokens=p_tok,
        completion_tokens=c_tok,
        total_tokens=p_tok + c_tok,
        provider_mode=cfg.mode,
    )
    return json.loads(cleaned), res_meta


async def call_live_llm_text(
    *,
    system_prompt: str,
    user_text: str,
    timeout_seconds: float = 30.0,
) -> LLMCallResult:
    """Execute a real HTTP call to Gemini 3.5 Flash / OpenAI / Ollama for grounded text synthesis."""
    cfg = resolve_llm_config()
    if not cfg.connected:
        raise RuntimeError("No live LLM API key is configured.")

    if cfg.mode == "GEMINI_LIVE":
        return await _call_gemini_native(
            cfg=cfg,
            system_prompt=system_prompt,
            user_text=user_text,
            image_base64_png=None,
            json_mode=False,
            timeout_seconds=timeout_seconds,
        )

    payload: dict[str, Any] = {
        "model": cfg.text_model,
        "temperature": 0.1,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_text},
        ],
    }
    async with httpx.AsyncClient(timeout=timeout_seconds) as client:
        resp = await client.post(
            f"{cfg.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {cfg.api_key}"},
            json=payload,
        )
        resp.raise_for_status()
        body = resp.json()

    raw_content = body["choices"][0]["message"]["content"].strip()
    usage = body.get("usage") or {}
    p_tok = int(usage.get("prompt_tokens") or 0)
    c_tok = int(usage.get("completion_tokens") or 0)
    return LLMCallResult(
        content=raw_content,
        model_used=cfg.text_model,
        prompt_tokens=p_tok,
        completion_tokens=c_tok,
        total_tokens=p_tok + c_tok,
        provider_mode=cfg.mode,
    )


@dataclass(slots=True)
class FallbackLLMExecutionReport:
    """Audit trail of a multi-provider resilient LLM call (`Primary -> Secondary -> Deterministic`)."""

    parsed_payload: dict[str, Any]
    winning_provider: str
    fallback_triggered: bool
    attempted_providers: list[str]
    failure_reasons: list[str]
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


async def call_llm_json_with_resilient_fallback(
    *,
    system_prompt: str,
    user_text: str,
    deterministic_fallback_fn: Any,
    primary_override_fn: Any | None = None,
    secondary_override_fn: Any | None = None,
    timeout_seconds: float = 20.0,
) -> FallbackLLMExecutionReport:
    """LiteLLM-style Multi-Provider Failover Chain (`Primary Cloud -> Secondary Model -> Sovereign Deterministic`).

    Ensures long-running LangGraph & Temporal/Inngest workflows never crash mid-flight when a primary
    LLM provider suffers an HTTP 429 rate-limit, 503 outage, or network timeout.
    """
    attempted: list[str] = []
    failures: list[str] = []

    # Tier 1: Primary Cloud Provider (or injected test provider)
    if primary_override_fn is not None:
        attempted.append("PRIMARY_CLOUD_LLM")
        try:
            maybe = primary_override_fn(system_prompt=system_prompt, user_text=user_text)
            payload, meta = await maybe if hasattr(maybe, "__await__") else maybe
            return FallbackLLMExecutionReport(
                parsed_payload=payload,
                winning_provider=getattr(meta, "provider_mode", "PRIMARY_CLOUD_LLM"),
                fallback_triggered=False,
                attempted_providers=attempted,
                failure_reasons=failures,
                prompt_tokens=int(getattr(meta, "prompt_tokens", 0)),
                completion_tokens=int(getattr(meta, "completion_tokens", 0)),
                total_tokens=int(getattr(meta, "total_tokens", 0)),
            )
        except Exception as exc:
            failures.append(f"PRIMARY_CLOUD_LLM: {type(exc).__name__}: {exc}")
    else:
        cfg = resolve_llm_config()
        if cfg.connected:
            attempted.append(cfg.mode)
            try:
                payload, meta = await call_live_llm_json(
                    system_prompt=system_prompt,
                    user_text=user_text,
                    timeout_seconds=timeout_seconds,
                )
                return FallbackLLMExecutionReport(
                    parsed_payload=payload,
                    winning_provider=meta.provider_mode,
                    fallback_triggered=False,
                    attempted_providers=attempted,
                    failure_reasons=failures,
                    prompt_tokens=meta.prompt_tokens,
                    completion_tokens=meta.completion_tokens,
                    total_tokens=meta.total_tokens,
                )
            except Exception as exc:
                failures.append(f"{cfg.mode}: {type(exc).__name__}: {exc}")

    # Tier 2: Secondary Backup Provider (e.g., LiteLLM secondary route / OpenAI backup / local Ollama)
    if secondary_override_fn is not None:
        attempted.append("SECONDARY_BACKUP_LLM")
        try:
            maybe = secondary_override_fn(system_prompt=system_prompt, user_text=user_text)
            payload, meta = await maybe if hasattr(maybe, "__await__") else maybe
            return FallbackLLMExecutionReport(
                parsed_payload=payload,
                winning_provider=getattr(meta, "provider_mode", "SECONDARY_BACKUP_LLM"),
                fallback_triggered=len(failures) > 0,
                attempted_providers=attempted,
                failure_reasons=failures,
                prompt_tokens=int(getattr(meta, "prompt_tokens", 0)),
                completion_tokens=int(getattr(meta, "completion_tokens", 0)),
                total_tokens=int(getattr(meta, "total_tokens", 0)),
            )
        except Exception as exc:
            failures.append(f"SECONDARY_BACKUP_LLM: {type(exc).__name__}: {exc}")

    # Tier 3: Zero-Downtime Sovereign Deterministic Fallback
    attempted.append("SOVEREIGN_DETERMINISTIC_FALLBACK")
    maybe_det = deterministic_fallback_fn()
    det_payload = await maybe_det if hasattr(maybe_det, "__await__") else maybe_det
    p_tok = max(1, len(user_text) // 4)
    c_tok = max(1, len(json.dumps(det_payload, ensure_ascii=False)) // 4)
    return FallbackLLMExecutionReport(
        parsed_payload=det_payload,
        winning_provider="SOVEREIGN_DETERMINISTIC_FALLBACK",
        fallback_triggered=len(failures) > 0,
        attempted_providers=attempted,
        failure_reasons=failures,
        prompt_tokens=p_tok,
        completion_tokens=c_tok,
        total_tokens=p_tok + c_tok,
    )
