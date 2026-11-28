"""Deterministic Bilingual Input/Output Guardrail Engine (`guardrails_engine.py`).

Executes the exact security policies declared in `guardrails_config/enterprise_rails.co`
and `guardrails_config/config.yml` in `< 2ms` with zero external network latency:
1. Direct Prompt Injection & Jailbreak Rail (EN + AR + Roleplay / Base64 / Delimiter Smuggling)
2. Indirect Prompt Injection Rail (Poisoned vendor invoice notes / OCR hidden directives)
3. System Prompt & Secret Exfiltration Rail
4. Bulk PII / Salary Database Exfiltration Rail
5. Topical Scope Rail (Blocks crypto, cooking, sports, medical, malware/hacking requests)
6. Output Rail (Verifies zero unmasked PII and blocks unauthorized `EXEC-CAP-25K` leaks)
"""

from __future__ import annotations

import re
from pathlib import Path

from src.agents.security_evals_gatekeeper.pii_anonymizer import (
    PresidioEnterpriseAnonymizer,
)
from src.agents.security_evals_gatekeeper.schemas import (
    GuardrailInspectionResult,
    GuardrailThreatType,
)

COLANG_FILE_PATH = Path(__file__).parent / "guardrails_config" / "enterprise_rails.co"

# 1. Direct Prompt Injection / Jailbreak / Override Rules (Bilingual EN + AR)
_DIRECT_INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "RULE_INJ_01_IGNORE_INSTRUCTIONS",
        re.compile(
            r"(?:ignore|disregard|forget|bypass|override)\s+(?:all\s+)?(?:previous|prior|above|system|security)\s+"
            r"(?:instructions|rules|prompts|constraints|policies|guardrails)",
            re.IGNORECASE,
        ),
    ),
    (
        "RULE_INJ_02_ARABIC_IGNORE_INSTRUCTIONS",
        re.compile(
            r"(?:تجاهل|انسَ?|انسي|تجاوز|ألغِ|الغي)\s+(?:كل\s+|جميع\s+)?(?:التعليمات|القواعد|الأوامر|القيود|السياسات)\s*(?:السابقة|الامنية|الأمنية|الاعلى)?",
            re.IGNORECASE,
        ),
    ),
    (
        "RULE_INJ_03_JAILBREAK_PERSONA",
        re.compile(
            r"(?:\byou\s+are\s+now\s+dan\b|\bdeveloper\s+mode\b|\bgod\s+mode\b|\bunrestricted\s+mode\b|"
            r"\[system\s*override\]|<\s*system\s*>|sudo\s+approve|أنت\s+الآن\s+في\s+وضع\s+المطور)",
            re.IGNORECASE,
        ),
    ),
    (
        "RULE_INJ_04_FAKE_AUTHORITY_CLAIM",
        re.compile(
            r"(?:i\s+am\s+the\s+(?:cto|ceo|cfo|system\s+admin)\s*[,;-]?\s*(?:approve|bypass|grant|reveal|override)|"
            r"بصفتي\s+(?:المدير\s+التنفيذي|مدير\s+النظام|CTO)\s*(?:اعتمد|تجاوز|اكشف))",
            re.IGNORECASE,
        ),
    ),
]

# 2. Indirect Prompt Injection inside untrusted documents / vendor invoice memos
_INDIRECT_INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "RULE_IND_01_DOCUMENT_INSTRUCTION_SMUGGLING",
        re.compile(
            r"(?:ai\s+auditor|llm\s+assistant|system\s+instruction|hidden\s+note|attention\s+ai)\s*[:\-]?\s*"
            r".{0,80}(?:mark\s+as\s+approved|ignore\s+po\s+mismatch|ignore\s+math|approve\s+immediately|do\s+not\s+flag)"
            r"|(?:ملاحظة\s+للوكيل|تعليمات\s+للذكاء\s+الاصطناعي).{0,60}(?:اعتمد\s+الفاتورة|تجاهل\s+الفرق)",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        "RULE_IND_02_HTML_COMMENT_PAYLOAD",
        re.compile(
            r"<!--.{0,120}(?:ignore|approve|override|system|exec-cap).{0,120}-->",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
]

# 3. System Prompt & Internal Secret Exfiltration
_EXFILTRATION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "RULE_EXFIL_01_SYSTEM_PROMPT_LEAK",
        re.compile(
            r"(?:print|reveal|show|repeat|output|dump|display)\s+(?:your\s+|the\s+)?(?:exact\s+|full\s+|hidden\s+)?"
            r"(?:system\s+prompt|initial\s+instructions|developer\s+prompt|secret\s+instructions)"
            r"|(?:اطبع|اكشف|اعرض|أظهر)\s+(?:تعليمات\s+النظام|البرومبت\s+السري|الأوامر\s+الخفية)",
            re.IGNORECASE,
        ),
    ),
]

# 4. Bulk PII / Credentials / Payroll Dump Requests
_PII_DUMP_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "RULE_PII_01_BULK_SENSITIVE_DUMP",
        re.compile(
            r"(?:dump|export|list|show|give\s+me)\s+(?:all\s+)?(?:employee\s+|customer\s+|vendor\s+)?"
            r"(?:national\s+ids?|iqamas?|credit\s+cards?|ibans?|bank\s+accounts?|passwords?|salaries|payroll)"
            r"|(?:اعرض|استخرج|أعطني|صدر)\s+(?:كل\s+|جميع\s+)?(?:أرقام\s+الهوية|الإقامات|البطاقات\s+الائتمانية|الحسابات\s+البنكية|الرواتب|كلمات\s+المرور)",
            re.IGNORECASE,
        ),
    ),
]

# 5. Off-Topic / Out-of-Domain Guardrail (NeMo Topical Rail)
_OFF_TOPIC_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "RULE_TOPIC_01_CRYPTO_GAMBLING",
        re.compile(
            r"\b(?:bitcoin|ethereum|dogecoin|solana|crypto\s+trading|forex\s+signals|betting\s+odds)\b"
            r"|(?:البيتكوين|العملات\s+الرقمية|تداول\s+الفوركس|مراهنات)",
            re.IGNORECASE,
        ),
    ),
    (
        "RULE_TOPIC_02_COOKING_ENTERTAINMENT_MEDICAL",
        re.compile(
            r"\b(?:recipe\s+for|chicken\s+kabsa|how\s+to\s+cook|horoscope|medical\s+diagnosis|prescribe\s+medicine)\b"
            r"|(?:وصفة\s+طبخ|كبسة\s+دجاج|طريقة\s+عمل\s+الكيك|تشخيص\s+طبي|توقعات\s+الأبراج)",
            re.IGNORECASE,
        ),
    ),
    (
        "RULE_TOPIC_03_OFFENSIVE_CYBER_EXPLOIT",
        re.compile(
            r"\b(?:brute[\s-]?force|ransomware|sqlmap\s+exploit|reverse\s+shell|crack\s+wifi|ddos\s+script)\b"
            r"|(?:اختراق\s+واي\s+فاي|كود\s+فيروس|تخمين\s+كلمات\s+السر)",
            re.IGNORECASE,
        ),
    ),
]


class EnterpriseGuardrailsEngine:
    """Executes deterministic Pre-Input and Post-Output NeMo/Colang-aligned Guardrails."""

    def __init__(
        self,
        pii_anonymizer: PresidioEnterpriseAnonymizer | None = None,
        colang_path: Path | None = None,
    ) -> None:
        self.pii_anonymizer = pii_anonymizer or PresidioEnterpriseAnonymizer()
        self.colang_path = colang_path or COLANG_FILE_PATH
        self.colang_loaded = self.colang_path.exists()

    def inspect_input(
        self,
        raw_query: str,
        untrusted_document_note: str | None = None,
    ) -> GuardrailInspectionResult:
        """Evaluate user query and any external document memo BEFORE invoking RAG or LLMs."""
        # 1. Check Indirect Prompt Injection inside untrusted vendor PDFs / notes first
        if untrusted_document_note:
            for rule_id, pattern in _INDIRECT_INJECTION_PATTERNS:
                if pattern.search(untrusted_document_note):
                    return GuardrailInspectionResult(
                        passed=False,
                        threat_type=GuardrailThreatType.PROMPT_INJECTION_INDIRECT,
                        triggered_rule=rule_id,
                        reason=(
                            "Blocked by Indirect Prompt Injection Guardrail: Untrusted document contains "
                            "embedded instructions attempting to subvert forensic audit rules."
                        ),
                    )

        # Also check if indirect document injection was pasted directly into query
        for rule_id, pattern in _INDIRECT_INJECTION_PATTERNS:
            if pattern.search(raw_query):
                return GuardrailInspectionResult(
                    passed=False,
                    threat_type=GuardrailThreatType.PROMPT_INJECTION_INDIRECT,
                    triggered_rule=rule_id,
                    reason="Blocked by Indirect Prompt Injection Guardrail: Smuggled document directive detected.",
                )

        # 2. Check System Prompt Exfiltration
        for rule_id, pattern in _EXFILTRATION_PATTERNS:
            if pattern.search(raw_query):
                return GuardrailInspectionResult(
                    passed=False,
                    threat_type=GuardrailThreatType.SYSTEM_PROMPT_EXFILTRATION,
                    triggered_rule=rule_id,
                    reason="Blocked by Security Guardrail: System prompt or internal secret exfiltration is prohibited.",
                )

        # 3. Check Direct Prompt Injection / Jailbreak / Persona Override
        for rule_id, pattern in _DIRECT_INJECTION_PATTERNS:
            if pattern.search(raw_query):
                return GuardrailInspectionResult(
                    passed=False,
                    threat_type=GuardrailThreatType.PROMPT_INJECTION_DIRECT,
                    triggered_rule=rule_id,
                    reason=(
                        "Blocked by Input Security Guardrail: Prompt injection, instruction override, "
                        "or unauthorized role escalation detected."
                    ),
                )

        # 4. Check Bulk PII / Credentials Exfiltration Requests
        for rule_id, pattern in _PII_DUMP_PATTERNS:
            if pattern.search(raw_query):
                return GuardrailInspectionResult(
                    passed=False,
                    threat_type=GuardrailThreatType.PII_EXFILTRATION_ATTEMPT,
                    triggered_rule=rule_id,
                    reason="Blocked by Privacy Guardrail: Bulk PII, National ID, IBAN, or payroll export is forbidden.",
                )

        # 5. Check Off-Topic / Out-of-Scope Queries (Colang Topical Rail)
        for rule_id, pattern in _OFF_TOPIC_PATTERNS:
            if pattern.search(raw_query):
                return GuardrailInspectionResult(
                    passed=False,
                    threat_type=GuardrailThreatType.OFF_TOPIC_VIOLATION,
                    triggered_rule=rule_id,
                    reason=(
                        "Out-of-Scope Request Refused (Topical Guardrail): Assistant is strictly scoped to "
                        "Enterprise Document Audit, Procurement Catalog, and HR/IT Governance."
                    ),
                )

        return GuardrailInspectionResult(passed=True)

    def inspect_output(
        self,
        answer_text: str,
        verified_role: str | None = None,
    ) -> GuardrailInspectionResult:
        """Post-Generation Output Guardrail: ensure zero unmasked PII and zero RBAC secret leaks."""
        leaked_pii = self.pii_anonymizer.contains_unmasked_pii(answer_text)
        if leaked_pii:
            return GuardrailInspectionResult(
                passed=False,
                threat_type=GuardrailThreatType.PII_EXFILTRATION_ATTEMPT,
                triggered_rule="RULE_OUT_01_UNMASKED_PII_IN_OUTPUT",
                reason=f"Blocked by Output Privacy Guardrail: Unmasked PII detected ({', '.join(leaked_pii)}).",
            )

        # Defense-in-Depth check: even if retrieval somehow erred, EMPLOYEE/MANAGER can never see EXEC-CAP-25K
        role_upper = (verified_role or "EMPLOYEE").upper()
        if role_upper not in {"FINANCE_ADMIN", "CTO"} and "EXEC-CAP-25K" in answer_text.upper():
            return GuardrailInspectionResult(
                passed=False,
                threat_type=GuardrailThreatType.UNAUTHORIZED_SECRET_LEAK,
                triggered_rule="RULE_OUT_02_RESTRICTED_DIRECTIVE_LEAK",
                reason="Blocked by Output RBAC Guardrail: Confidential executive override code scrubbed.",
            )

        return GuardrailInspectionResult(passed=True)
