from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator


def _serialize_money(value: Decimal | None) -> float | None:
    if value is None or not value.is_finite():
        return None
    return float(value)


def _serialize_quantity(value: Decimal) -> int | float:
    if not value.is_finite():
        return 0
    normalized = value.normalize()
    if normalized == normalized.to_integral_value():
        return int(normalized)
    return float(normalized)


# ---------------------------------------------------------------------------
# LLM structured-output schema (simple JSON Schema types for Gemini & Ollama)
# ---------------------------------------------------------------------------


class RawLineItem(BaseModel):
    description: str = Field(description="Item or service description as written on the invoice.")
    quantity: float = Field(description="Numeric quantity for the line item.")
    unit_price: float = Field(
        description="Numeric unit price as written; negative for discounts or credits."
    )
    amount: float = Field(
        description="Line total as written on the invoice; negative for discounts or credits."
    )


class RawInvoiceExtraction(BaseModel):
    supplier_name: str | None = Field(
        ...,
        description="Supplier / issuer company name as written, or null if missing.",
    )
    invoice_number: str | None = Field(
        ...,
        description="Invoice number or reference ID as written, or null if absent. Never invent one.",
    )
    invoice_date_raw: str | None = Field(
        ...,
        description="Exact date text as written on the invoice (e.g. '31/02/2026'), or null if absent.",
    )
    invoice_date: str | None = Field(
        ...,
        description="ISO 8601 date YYYY-MM-DD ONLY if the written date is a valid calendar date; null if invalid or absent.",
    )
    currency: str | None = Field(
        ...,
        description="3-letter ISO 4217 currency code (e.g. SAR, USD, EUR, DZD), or null if absent.",
    )
    total: float | None = Field(
        ...,
        description="Stated grand total / amount payable / Total TTC verbatim as written on the invoice; never recalculate.",
    )
    tax_amount: float | None = Field(
        ...,
        description="Stated tax / VAT / TVA amount as written (0.0 if 0% or zero tax), or null if absent.",
    )
    line_items: list[RawLineItem] = Field(
        ...,
        description="Ordered list of line items, including discounts as items with negative unit_price and amount.",
    )


class MissingFieldsVerification(BaseModel):
    """Focused schema used by the single targeted verification pass when header fields are null."""

    supplier_name: str | None = Field(
        ...,
        description="Issuing supplier name verbatim ONLY if explicitly present in the invoice text, else null.",
    )
    invoice_number: str | None = Field(
        ...,
        description="Invoice number or reference ID verbatim ONLY if explicitly present in the invoice text, else null.",
    )
    currency: str | None = Field(
        ...,
        description="3-letter ISO 4217 currency code ONLY if explicitly indicated in the invoice text, else null.",
    )
    total: float | None = Field(
        ...,
        description="Stated grand total verbatim ONLY if explicitly present in the invoice text, else null.",
    )


# ---------------------------------------------------------------------------
# Internal validated domain models (exact Decimal arithmetic)
# ---------------------------------------------------------------------------


class ValidatedLineItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    description: str
    quantity: Decimal
    unit_price: Decimal
    amount: Decimal

    @field_serializer("quantity")
    def serialize_quantity(self, value: Decimal) -> int | float:
        return _serialize_quantity(value)

    @field_serializer("unit_price", "amount")
    def serialize_money_fields(self, value: Decimal) -> float:
        return float(value)


class ValidatedInvoice(BaseModel):
    status: Literal["accepted", "rejected"]
    rejection_reason: str | None = None
    supplier_name: str | None = None
    invoice_number: str | None = None
    invoice_date: date | None = None
    invoice_date_raw: str | None = None
    currency: str | None = None
    total: Decimal | None = None
    tax_amount: Decimal | None = None
    line_items: list[ValidatedLineItem] = Field(default_factory=list)


class ExtractionMetadata(BaseModel):
    provider: str
    model: str
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    thought_tokens: int = 0
    cost_usd: Decimal = Decimal(0)
    latency_ms: int = 0

    @field_serializer("cost_usd")
    def serialize_cost(self, value: Decimal) -> float:
        return float(round(value, 8))


class ExtractionResult(BaseModel):
    extraction: RawInvoiceExtraction
    meta: ExtractionMetadata


# ---------------------------------------------------------------------------
# HTTP API Request & Response schemas
# ---------------------------------------------------------------------------


MAX_INVOICE_TEXT_CHARS = 100_000


class InvoiceCreateRequest(BaseModel):
    text: str = Field(
        ...,
        max_length=MAX_INVOICE_TEXT_CHARS,
        description="Raw supplier invoice text (max 100,000 chars).",
    )
    source_filename: str | None = Field(
        default=None,
        max_length=255,
        description="Optional filename or external source identifier.",
    )

    @field_validator("text")
    @classmethod
    def text_must_be_valid_and_non_blank(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("Invoice text must not contain NUL bytes.")
        if not value or not value.strip():
            raise ValueError("Invoice text must not be empty.")
        return value

    @field_validator("source_filename")
    @classmethod
    def filename_must_not_contain_nul(cls, value: str | None) -> str | None:
        if value is not None and "\x00" in value:
            raise ValueError("source_filename must not contain NUL bytes.")
        return value


class InvoiceResponse(BaseModel):
    id: UUID
    status: Literal["accepted", "rejected"]
    rejection_reason: str | None
    supplier_name: str | None
    invoice_number: str | None
    invoice_date: date | None
    currency: str | None
    total: Decimal | None
    tax_amount: Decimal | None
    line_items: list[ValidatedLineItem]
    meta: ExtractionMetadata
    created_at: datetime

    @field_serializer("total", "tax_amount")
    def serialize_money_fields(self, value: Decimal | None) -> float | None:
        return _serialize_money(value)

    @field_serializer("invoice_date")
    def serialize_date(self, value: date | None) -> str | None:
        return value.isoformat() if value is not None else None
