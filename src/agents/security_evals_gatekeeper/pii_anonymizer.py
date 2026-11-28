"""Microsoft Presidio-Compatible Bilingual PII Analyzer & Reversible Vault (`pii_anonymizer.py`).

Re-exports shared core classes from `src.core.security_telemetry` so Project 1
and Project 2 share identical PII protection without cross-project package coupling.
"""

from src.core.security_telemetry import (
    PRESIDIO_INSTALLED,
    PresidioEnterpriseAnonymizer,
    ReversiblePIIVault,
    passes_luhn_checksum,
)

__all__ = [
    "PRESIDIO_INSTALLED",
    "PresidioEnterpriseAnonymizer",
    "ReversiblePIIVault",
    "passes_luhn_checksum",
]
