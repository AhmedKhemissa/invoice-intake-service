from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from app.schemas import RawInvoiceExtraction, ValidatedInvoice, ValidatedLineItem

MONEY_QUANT = Decimal("0.01")
QTY_QUANT = Decimal("0.0001")

ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
ISO_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")

YMD_RAW_RE = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$")
DMY_OR_MDY_RAW_RE = re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$")
DAY_MONTH_YEAR_RE = re.compile(r"^(\d{1,2})\s+([A-Za-zÀ-ÿ.]+)\s*,?\s*(\d{4})$")
MONTH_DAY_YEAR_RE = re.compile(r"^([A-Za-zÀ-ÿ.]+)\s+(\d{1,2})\s*,?\s*(\d{4})$")

CURRENCY_ALIASES: dict[str, str] = {
    "$": "USD",
    "US$": "USD",
    "USD": "USD",
    "€": "EUR",
    "EUR": "EUR",
    "£": "GBP",
    "GBP": "GBP",
    "SR": "SAR",
    "S.R.": "SAR",
    "SAR": "SAR",
    "RIYAL": "SAR",
    "RIYALS": "SAR",
    "DA": "DZD",
    "DZD": "DZD",
    "DINAR": "DZD",
    "DINARS": "DZD",
    "AED": "AED",
    "DHS": "AED",
}

MONTH_NAMES: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "janvier": 1,
    "feb": 2,
    "february": 2,
    "février": 2,
    "fevrier": 2,
    "mar": 3,
    "march": 3,
    "mars": 3,
    "apr": 4,
    "april": 4,
    "avril": 4,
    "may": 5,
    "mai": 5,
    "jun": 6,
    "june": 6,
    "juin": 6,
    "jul": 7,
    "july": 7,
    "juillet": 7,
    "aug": 8,
    "august": 8,
    "août": 8,
    "aout": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "septembre": 9,
    "oct": 10,
    "october": 10,
    "octobre": 10,
    "nov": 11,
    "november": 11,
    "novembre": 11,
    "dec": 12,
    "december": 12,
    "décembre": 12,
    "decembre": 12,
}


def _clean_str(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned or cleaned.lower() in {"null", "none"}:
        return None
    return cleaned


def _to_decimal(value: float | str | Decimal | None, quant: Decimal) -> Decimal | None:
    if value is None:
        return None
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return dec.quantize(quant, rounding=ROUND_HALF_UP)


def normalize_currency(value: str | None) -> str | None:
    cleaned = _clean_str(value)
    if cleaned is None:
        return None
    upper = cleaned.upper()
    return CURRENCY_ALIASES.get(upper, upper)


def _is_valid_calendar_date(year: int, month: int, day: int) -> bool:
    try:
        date(year, month, day)
        return True
    except ValueError:
        return False


def _is_raw_date_provably_invalid(raw: str) -> bool:
    """Detect impossible calendar dates in raw invoice text (e.g. '31/02/2026').

    Guards against an LLM silently coercing an invalid calendar date into a nearby valid date.
    """
    text = raw.strip()

    if match := YMD_RAW_RE.match(text):
        year, month, day = map(int, match.groups())
        return not _is_valid_calendar_date(year, month, day)

    if match := DMY_OR_MDY_RAW_RE.match(text):
        first, second, year = map(int, match.groups())
        valid_dmy = _is_valid_calendar_date(year, second, first)
        valid_mdy = _is_valid_calendar_date(year, first, second)
        return not (valid_dmy or valid_mdy)

    if match := DAY_MONTH_YEAR_RE.match(text):
        day_str, month_str, year_str = match.groups()
        month = MONTH_NAMES.get(month_str.rstrip(".").lower())
        if month is not None:
            return not _is_valid_calendar_date(int(year_str), month, int(day_str))

    if match := MONTH_DAY_YEAR_RE.match(text):
        month_str, day_str, year_str = match.groups()
        month = MONTH_NAMES.get(month_str.rstrip(".").lower())
        if month is not None:
            return not _is_valid_calendar_date(int(year_str), month, int(day_str))

    return False


def _validate_date(
    invoice_date_str: str | None,
    invoice_date_raw: str | None,
) -> tuple[date | None, bool]:
    """Return (parsed_date, is_invalid_date).

    is_invalid_date is True when a date was written on the invoice but is not a valid calendar date,
    allowing callers to distinguish an invalid date from a missing date.
    """
    if invoice_date_raw is not None and _is_raw_date_provably_invalid(invoice_date_raw):
        return None, True

    if invoice_date_str is not None:
        if not ISO_DATE_RE.match(invoice_date_str):
            return None, True
        try:
            return date.fromisoformat(invoice_date_str), False
        except ValueError:
            return None, True

    if invoice_date_raw is not None:
        return None, True

    return None, False


def validate_invoice(raw: RawInvoiceExtraction) -> ValidatedInvoice:
    """Deterministically normalize and validate an extracted invoice."""
    supplier_name = _clean_str(raw.supplier_name)
    invoice_number = _clean_str(raw.invoice_number)
    invoice_date_raw = _clean_str(raw.invoice_date_raw)
    invoice_date_str = _clean_str(raw.invoice_date)
    currency = normalize_currency(raw.currency)
    total = _to_decimal(raw.total, MONEY_QUANT)
    tax_amount = _to_decimal(raw.tax_amount, MONEY_QUANT)

    line_items: list[ValidatedLineItem] = []
    for item in raw.line_items:
        qty = _to_decimal(item.quantity, QTY_QUANT)
        unit_price = _to_decimal(item.unit_price, MONEY_QUANT)
        amount = _to_decimal(item.amount, MONEY_QUANT)
        if qty is None or unit_price is None or amount is None:
            continue
        line_items.append(
            ValidatedLineItem(
                description=item.description.strip(),
                quantity=qty,
                unit_price=unit_price,
                amount=amount,
            )
        )

    errors: list[str] = []

    # 1. Date validation
    parsed_date, date_invalid = _validate_date(invoice_date_str, invoice_date_raw)
    if date_invalid:
        errors.append("Invoice date is not a valid date.")

    # 2. Required fields validation
    required_checks: list[tuple[object, str]] = [
        (supplier_name, "supplier name"),
        (invoice_number, "invoice number"),
        (currency, "currency"),
        (total, "total"),
    ]
    if not date_invalid:
        required_checks.insert(2, (parsed_date, "invoice date"))

    for field_value, label in required_checks:
        if field_value is None:
            errors.append(f"Required field missing: {label}.")

    # 3. ISO 4217 currency format check
    if currency is not None and not ISO_CURRENCY_RE.match(currency):
        errors.append("Currency must be a valid 3-letter ISO 4217 code.")

    # 4. Exact Decimal arithmetic validation: sum(line_items.amount) + tax_amount == total
    if total is not None:
        items_sum = sum((item.amount for item in line_items), Decimal("0.00"))
        tax = tax_amount if tax_amount is not None else Decimal("0.00")
        computed_total = (items_sum + tax).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
        if computed_total != total:
            errors.append("Line items plus tax do not add up to the stated total.")
        elif not line_items:
            errors.append("Invoice has no line items.")

    status = "accepted" if not errors else "rejected"
    rejection_reason = " ".join(errors) if errors else None

    return ValidatedInvoice(
        status=status,
        rejection_reason=rejection_reason,
        supplier_name=supplier_name,
        invoice_number=invoice_number,
        invoice_date=parsed_date,
        invoice_date_raw=invoice_date_raw,
        currency=currency,
        total=total,
        tax_amount=tax_amount,
        line_items=line_items,
    )
