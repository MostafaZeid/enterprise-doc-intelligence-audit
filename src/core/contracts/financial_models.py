"""Deterministic Financial & Line-Item Pydantic Contracts.

Used by:
- Agent #3 (Lead Qualification & Quote Estimation in Project 3)
- Agent #5 (Invoice & Purchase Order 3-Way Audit in Project 1)

Enforces strict business/accounting accuracy beyond syntactic JSON validity.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field, model_validator

MATH_TOLERANCE = 0.01

FX_TO_USD: dict[str, float] = {
    "USD": 1.0,
    "EUR": 1.08,
    "GBP": 1.27,
    "SAR": 1.0 / 3.75,
    "AED": 1.0 / 3.6725,
    "EGP": 1.0 / 50.0,
}


class SupportedCurrency(StrEnum):
    USD = "USD"
    EUR = "EUR"
    GBP = "GBP"
    SAR = "SAR"
    AED = "AED"
    EGP = "EGP"


def to_usd_equivalent(amount: float, currency: SupportedCurrency | str) -> float:
    """Convert a monetary amount into approximate USD equivalent for uniform BANT thresholds."""
    code = str(currency).upper()
    rate = FX_TO_USD.get(code)
    if rate is None:
        raise ValueError(f"Unsupported currency code for USD normalization: {currency}")
    return round(amount * rate, 2)


class MonetaryLineItem(BaseModel):
    """A single priced item with strict deterministic `quantity * unit_price == line_total` validation."""

    sku: str | None = Field(
        default=None,
        description="Optional catalog SKU code if mentioned (e.g., SKU-NET-48P).",
    )
    description: str = Field(
        min_length=2,
        description="Clear product or service description extracted from the document or message.",
    )
    quantity: float = Field(
        gt=0,
        description="Strictly positive quantity requested or billed.",
    )
    unit_price: float = Field(
        gt=0,
        description="Strictly positive unit price in the document currency.",
    )
    line_total: float = Field(
        gt=0,
        description="Total for this line item; MUST equal quantity * unit_price.",
    )

    @model_validator(mode="after")
    def verify_line_item_math(self) -> MonetaryLineItem:
        expected = round(self.quantity * self.unit_price, 2)
        if abs(self.line_total - expected) > MATH_TOLERANCE:
            raise ValueError(
                f"Line item math mismatch for '{self.description}': "
                f"quantity ({self.quantity}) * unit_price ({self.unit_price}) = {expected:.2f}, "
                f"but line_total reported {self.line_total:.2f}."
            )
        return self


class AuditedFinancialTotals(BaseModel):
    """Reusable invoice/quote financial header verified against line-item sums and VAT math."""

    currency: SupportedCurrency = Field(
        default=SupportedCurrency.SAR,
        description="ISO currency code of the financial document.",
    )
    items: list[MonetaryLineItem] = Field(
        min_length=1,
        description="Non-empty list of line items.",
    )
    subtotal: float = Field(
        gt=0,
        description="Sum of all line_total values before VAT and discounts.",
    )
    discount: float = Field(
        default=0.0,
        ge=0,
        description="Optional discount amount (>= 0).",
    )
    vat_rate: float = Field(
        default=0.15,
        ge=0.0,
        le=0.30,
        description="Applicable decimal VAT rate (e.g., 0.15 for KSA 15%, 0.05 for UAE 5%).",
    )
    vat_amount: float = Field(
        ge=0,
        description="Computed VAT amount on (subtotal - discount).",
    )
    total_amount: float = Field(
        gt=0,
        description="Grand total due; MUST equal (subtotal - discount) + vat_amount.",
    )

    @model_validator(mode="after")
    def verify_document_accounting_integrity(self) -> AuditedFinancialTotals:
        computed_subtotal = round(sum(item.line_total for item in self.items), 2)
        if abs(self.subtotal - computed_subtotal) > MATH_TOLERANCE:
            raise ValueError(
                f"Subtotal mismatch: sum of line items is {computed_subtotal:.2f}, "
                f"but subtotal field is {self.subtotal:.2f}."
            )

        taxable_base = round(self.subtotal - self.discount, 2)
        if taxable_base < 0:
            raise ValueError("Discount cannot exceed subtotal.")

        expected_vat = round(taxable_base * self.vat_rate, 2)
        if abs(self.vat_amount - expected_vat) > MATH_TOLERANCE:
            raise ValueError(
                f"VAT calculation error: taxable_base ({taxable_base:.2f}) * vat_rate ({self.vat_rate}) "
                f"= {expected_vat:.2f}, but vat_amount is {self.vat_amount:.2f}."
            )

        expected_grand_total = round(taxable_base + self.vat_amount, 2)
        if abs(self.total_amount - expected_grand_total) > MATH_TOLERANCE:
            raise ValueError(
                f"Grand total fraud/math error: taxable_base ({taxable_base:.2f}) + vat_amount "
                f"({self.vat_amount:.2f}) = {expected_grand_total:.2f}, "
                f"but claimed total_amount is {self.total_amount:.2f}."
            )
        return self
