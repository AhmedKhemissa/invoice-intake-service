from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from app.schemas import RawInvoiceExtraction, ValidatedInvoice, ValidatedLineItem

MONEY_QUANT = Decimal("0.01")
QTY_QUANT = Decimal("0.0001")
# Fits comfortably inside PostgreSQL NUMERIC(20, 2) / NUMERIC(20, 4)
MAX_ABS_MONEY = Decimal("9999999999999999.99")
MAX_ABS_QTY = Decimal("999999999999999.9999")

ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
ISO_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")

YMD_RAW_RE = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$")
DMY_OR_MDY_RAW_RE = re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{2}|\d{4})$")
DAY_MONTH_YEAR_RE = re.compile(
    r"^(\d{1,2})(?:st|nd|rd|th)?[\s,/-]+([A-Za-zÀ-ÿ.]+)[\s,/-]+(\d{2}|\d{4})$",
    re.IGNORECASE,
)
MONTH_DAY_YEAR_RE = re.compile(
    r"^([A-Za-zÀ-ÿ.]+)[\s,/-]+(\d{1,2})(?:st|nd|rd|th)?[\s,/-]+(\d{2}|\d{4})$",
    re.IGNORECASE,
)

CURRENCY_ALIASES: dict[str, str] = {
    "$": "USD",
    "US$": "USD",
    "US $": "USD",
    "$US": "USD",
    "USD$": "USD",
    "USD": "USD",
    "US DOLLAR": "USD",
    "US DOLLARS": "USD",
    "€": "EUR",
    "EUR": "EUR",
    "EURO": "EUR",
    "EUROS": "EUR",
    "£": "GBP",
    "GBP": "GBP",
    "SR": "SAR",
    "SR.": "SAR",
    "S.R.": "SAR",
    "S.R": "SAR",
    "SAR": "SAR",
    "RIYAL": "SAR",
    "RIYALS": "SAR",
    "SAUDI RIYAL": "SAR",
    "SAUDI RIYALS": "SAR",
    "ر.س": "SAR",
    "ريال": "SAR",
    "DA": "DZD",
    "D.A": "DZD",
    "D.A.": "DZD",
    "DZD": "DZD",
    "DINAR": "DZD",
    "DINARS": "DZD",
    "ALGERIAN DINAR": "DZD",
    "ALGERIAN DINARS": "DZD",
    "د.ج": "DZD",
    "AED": "AED",
    "DHS": "AED",
    "MAD": "MAD",
    "TND": "TND",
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
    cleaned = value.replace("\x00", "").strip()
    if not cleaned or cleaned.lower() in {"null", "none", "n/a"}:
        return None
    return cleaned


def _to_decimal(
    value: float | str | Decimal | None,
    quant: Decimal,
    *,
    max_abs: Decimal,
) -> Decimal | None:
    if value is None:
        return None
    try:
        dec = Decimal(str(value))
        if not dec.is_finite():
            return None
        quantized = dec.quantize(quant, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return None
    if abs(quantized) > max_abs:
        return None
    return quantized


def normalize_currency(value: str | None) -> str | None:
    cleaned = _clean_str(value)
    if cleaned is None:
        return None
    upper = cleaned.upper()
    return CURRENCY_ALIASES.get(upper, CURRENCY_ALIASES.get(cleaned, upper))


def _expand_year(year_str: str) -> int:
    year = int(year_str)
    if len(year_str) == 2:
        return 2000 + year
    return year


def _is_valid_calendar_date(year: int, month: int, day: int) -> bool:
    try:
        date(year, month, day)
        return True
    except ValueError:
        return False


def _is_raw_date_provably_invalid(raw: str) -> bool:
    """Detect impossible calendar dates in raw invoice text (e.g. '31/02/2026', '31-Feb-2026').

    Guards against an LLM silently coercing an invalid calendar date into a nearby valid date.
    """
    text = raw.strip()

    if match := YMD_RAW_RE.match(text):
        year, month, day = map(int, match.groups())
        return not _is_valid_calendar_date(year, month, day)

    if match := DMY_OR_MDY_RAW_RE.match(text):
        first_str, second_str, year_str = match.groups()
        first, second = int(first_str), int(second_str)
        year = _expand_year(year_str)
        valid_dmy = _is_valid_calendar_date(year, second, first)
        valid_mdy = _is_valid_calendar_date(year, first, second)
        return not (valid_dmy or valid_mdy)

    if match := DAY_MONTH_YEAR_RE.match(text):
        day_str, month_str, year_str = match.groups()
        month = MONTH_NAMES.get(month_str.rstrip(".").lower())
        if month is not None:
            return not _is_valid_calendar_date(_expand_year(year_str), month, int(day_str))

    if match := MONTH_DAY_YEAR_RE.match(text):
        month_str, day_str, year_str = match.groups()
        month = MONTH_NAMES.get(month_str.rstrip(".").lower())
        if month is not None:
            return not _is_valid_calendar_date(_expand_year(year_str), month, int(day_str))

    return False


def _try_parse_unambiguous_raw_date(raw: str) -> date | None:
    """Deterministically parse unambiguous raw dates (e.g. leap day '29/02/2024', ISO, named months).

    Recovers valid calendar dates if a small LLM mistakenly returns null (for example, failing
    leap-year rules on 29/02/2024). Returns None for ambiguous DMY/MDY dates (both <= 12) or
    invalid calendar dates.
    """
    text = raw.strip()

    if match := YMD_RAW_RE.match(text):
        year, month, day = map(int, match.groups())
        try:
            return date(year, month, day)
        except ValueError:
            return None

    if match := DMY_OR_MDY_RAW_RE.match(text):
        first_str, second_str, year_str = match.groups()
        first, second = int(first_str), int(second_str)
        year = _expand_year(year_str)
        if first > 12 and second <= 12:
            try:
                return date(year, second, first)
            except ValueError:
                return None
        if second > 12 and first <= 12:
            try:
                return date(year, first, second)
            except ValueError:
                return None
        return None

    if match := DAY_MONTH_YEAR_RE.match(text):
        day_str, month_str, year_str = match.groups()
        month = MONTH_NAMES.get(month_str.rstrip(".").lower())
        if month is not None:
            try:
                return date(_expand_year(year_str), month, int(day_str))
            except ValueError:
                return None

    if match := MONTH_DAY_YEAR_RE.match(text):
        month_str, day_str, year_str = match.groups()
        month = MONTH_NAMES.get(month_str.rstrip(".").lower())
        if month is not None:
            try:
                return date(_expand_year(year_str), month, int(day_str))
            except ValueError:
                return None

    return None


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
        recovered = _try_parse_unambiguous_raw_date(invoice_date_raw)
        if recovered is not None:
            return recovered, False
        return None, True

    return None, False


def validate_invoice(raw: RawInvoiceExtraction) -> ValidatedInvoice:
    """Deterministically normalize and validate an extracted invoice."""
    supplier_name = _clean_str(raw.supplier_name)
    invoice_number = _clean_str(raw.invoice_number)
    invoice_date_raw = _clean_str(raw.invoice_date_raw)
    invoice_date_str = _clean_str(raw.invoice_date)
    currency = normalize_currency(raw.currency)

    total = _to_decimal(raw.total, MONEY_QUANT, max_abs=MAX_ABS_MONEY)
    tax_amount = _to_decimal(raw.tax_amount, MONEY_QUANT, max_abs=MAX_ABS_MONEY)
    total_invalid_number = raw.total is not None and total is None
    tax_invalid_number = raw.tax_amount is not None and tax_amount is None

    line_items: list[ValidatedLineItem] = []
    invalid_line_items = False
    for item in raw.line_items:
        qty = _to_decimal(item.quantity, QTY_QUANT, max_abs=MAX_ABS_QTY)
        unit_price = _to_decimal(item.unit_price, MONEY_QUANT, max_abs=MAX_ABS_MONEY)
        amount = _to_decimal(item.amount, MONEY_QUANT, max_abs=MAX_ABS_MONEY)
        if qty is None or unit_price is None or amount is None:
            invalid_line_items = True
            continue
        line_items.append(
            ValidatedLineItem(
                description=item.description.replace("\x00", "").strip(),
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

    # 2. Numeric sanity validation (guards against NaN, Infinity, or DB-overflowing values)
    if total_invalid_number:
        errors.append("Total is not a valid finite amount.")
    if tax_invalid_number:
        errors.append("Tax amount is not a valid finite amount.")
    if invalid_line_items:
        errors.append("One or more line items contain invalid numeric values.")

    # 3. Required fields validation
    required_checks: list[tuple[object, str]] = [
        (supplier_name, "supplier name"),
        (invoice_number, "invoice number"),
        (currency, "currency"),
    ]
    if not date_invalid:
        required_checks.insert(2, (parsed_date, "invoice date"))
    if not total_invalid_number:
        required_checks.append((total, "total"))

    for field_value, label in required_checks:
        if field_value is None:
            errors.append(f"Required field missing: {label}.")

    # 4. ISO 4217 currency format check
    if currency is not None and not ISO_CURRENCY_RE.match(currency):
        errors.append("Currency must be a valid 3-letter ISO 4217 code.")

    # 5. Exact Decimal arithmetic validation: sum(line_items.amount) + tax_amount == total
    if total is not None and not invalid_line_items and not tax_invalid_number:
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
