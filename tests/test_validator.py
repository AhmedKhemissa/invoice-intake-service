import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from app.schemas import RawInvoiceExtraction, RawLineItem
from app.validator import validate_invoice


def test_valid_invoice_accepted() -> None:
    raw = RawInvoiceExtraction(
        supplier_name="Example Stationery Co.",
        invoice_number="INV-2026-0142",
        invoice_date_raw="2026-10-05",
        invoice_date="2026-10-05",
        currency="SAR",
        total=1842.30,
        tax_amount=240.30,
        line_items=[
            RawLineItem(description="Paper", quantity=12, unit_price=89.0, amount=1068.0),
            RawLineItem(description="Pens", quantity=4, unit_price=37.5, amount=150.0),
            RawLineItem(description="Organiser", quantity=6, unit_price=64.0, amount=384.0),
        ],
    )
    res = validate_invoice(raw)
    assert res.status == "accepted"
    assert res.rejection_reason is None
    assert res.invoice_date == date(2026, 10, 5)
    assert res.total == Decimal("1842.30")
    assert res.tax_amount == Decimal("240.30")


def test_decimal_precision_and_zero_tax() -> None:
    # 480.0 + 16.1 + 49.0 exercises binary float rounding pitfalls
    raw = RawInvoiceExtraction(
        supplier_name="Sample Cloud Hosting LLC",
        invoice_number="SCH-88213",
        invoice_date_raw="14 October 2026",
        invoice_date="2026-10-14",
        currency="$",
        total=545.1,
        tax_amount=0.0,
        line_items=[
            RawLineItem(description="VM", quantity=3, unit_price=160.0, amount=480.0),
            RawLineItem(description="Storage", quantity=7, unit_price=2.3, amount=16.1),
            RawLineItem(description="Support", quantity=1, unit_price=49.0, amount=49.0),
        ],
    )
    res = validate_invoice(raw)
    assert res.status == "accepted"
    assert res.currency == "USD"
    assert res.total == Decimal("545.10")
    assert res.tax_amount == Decimal("0.00")


def test_negative_discount_line_item_accepted() -> None:
    raw = RawInvoiceExtraction(
        supplier_name="Example Freight Services",
        invoice_number="EFS/26/1190",
        invoice_date_raw="Oct 28, 2026",
        invoice_date="2026-10-28",
        currency="€",
        total=740.4,
        tax_amount=123.4,
        line_items=[
            RawLineItem(description="Pallet transport", quantity=5, unit_price=118.4, amount=592.0),
            RawLineItem(description="Customs", quantity=1, unit_price=75.0, amount=75.0),
            RawLineItem(description="Loyalty discount", quantity=1, unit_price=-50.0, amount=-50.0),
        ],
    )
    res = validate_invoice(raw)
    assert res.status == "accepted"
    assert res.currency == "EUR"
    assert res.line_items[2].amount == Decimal("-50.00")


def test_math_mismatch_rejected_preserves_stated_total() -> None:
    raw = RawInvoiceExtraction(
        supplier_name="Sample Print Works",
        invoice_number="PW-00731",
        invoice_date_raw="2026-10-21",
        invoice_date="2026-10-21",
        currency="SR",
        total=4539.0,  # items (3860) + tax (579) = 4439 != 4539
        tax_amount=579.0,
        line_items=[
            RawLineItem(description="Brochures", quantity=2, unit_price=1450.0, amount=2900.0),
            RawLineItem(description="Banners", quantity=3, unit_price=320.0, amount=960.0),
        ],
    )
    res = validate_invoice(raw)
    assert res.status == "rejected"
    assert res.rejection_reason == "Line items plus tax do not add up to the stated total."
    assert res.currency == "SAR"
    assert res.total == Decimal("4539.00")


def test_invalid_date_rejected_when_llm_returns_null_iso() -> None:
    raw = RawInvoiceExtraction(
        supplier_name="Sample IT Parts Trading",
        invoice_number="SIP-2026-309",
        invoice_date_raw="31/02/2026",
        invoice_date=None,
        currency="USD",
        total=2041.2,
        tax_amount=97.2,
        line_items=[
            RawLineItem(description="Dock", quantity=10, unit_price=84.9, amount=849.0),
            RawLineItem(description="Monitor", quantity=5, unit_price=219.0, amount=1095.0),
        ],
    )
    res = validate_invoice(raw)
    assert res.status == "rejected"
    assert res.invoice_date is None
    assert res.rejection_reason == "Invoice date is not a valid date."


def test_invalid_raw_date_overrides_llm_coercion() -> None:
    # Even if an LLM silently coerces 31/02/2026 -> 2026-02-28, validator must reject it.
    raw = RawInvoiceExtraction(
        supplier_name="Sample IT Parts Trading",
        invoice_number="SIP-2026-309",
        invoice_date_raw="31/02/2026",
        invoice_date="2026-02-28",
        currency="USD",
        total=2041.2,
        tax_amount=97.2,
        line_items=[
            RawLineItem(description="Dock", quantity=10, unit_price=84.9, amount=849.0),
            RawLineItem(description="Monitor", quantity=5, unit_price=219.0, amount=1095.0),
        ],
    )
    res = validate_invoice(raw)
    assert res.status == "rejected"
    assert res.invoice_date is None
    assert res.rejection_reason == "Invoice date is not a valid date."


def test_invalid_iso_date_string_rejected() -> None:
    raw = RawInvoiceExtraction(
        supplier_name="Sample IT Parts Trading",
        invoice_number="SIP-2026-309",
        invoice_date_raw="31/02/2026",
        invoice_date="2026-02-31",
        currency="USD",
        total=2041.2,
        tax_amount=97.2,
        line_items=[
            RawLineItem(description="Dock", quantity=10, unit_price=84.9, amount=849.0),
            RawLineItem(description="Monitor", quantity=5, unit_price=219.0, amount=1095.0),
        ],
    )
    res = validate_invoice(raw)
    assert res.status == "rejected"
    assert res.invoice_date is None
    assert res.rejection_reason == "Invoice date is not a valid date."


def test_missing_invoice_number_rejected() -> None:
    raw = RawInvoiceExtraction(
        supplier_name="Demo Maintenance Co.",
        invoice_number=None,
        invoice_date_raw="2026-11-16",
        invoice_date="2026-11-16",
        currency="SAR",
        total=2070.0,
        tax_amount=270.0,
        line_items=[
            RawLineItem(description="AC visit", quantity=6, unit_price=210.0, amount=1260.0),
            RawLineItem(description="Filters", quantity=12, unit_price=45.0, amount=540.0),
        ],
    )
    res = validate_invoice(raw)
    assert res.status == "rejected"
    assert res.invoice_number is None
    assert res.rejection_reason == "Required field missing: invoice number."


def test_currency_normalization_aliases_and_invalid_currency() -> None:
    raw_da = RawInvoiceExtraction(
        supplier_name="Demo Fournitures SARL",
        invoice_number="F-2026/0457",
        invoice_date_raw="03/11/2026",
        invoice_date="2026-11-03",
        currency="DA",
        total=119.0,
        tax_amount=19.0,
        line_items=[RawLineItem(description="Item", quantity=1, unit_price=100.0, amount=100.0)],
    )
    assert validate_invoice(raw_da).currency == "DZD"
    assert validate_invoice(raw_da).status == "accepted"

    raw_bad_curr = raw_da.model_copy(update={"currency": "XYZ12"})
    res_bad = validate_invoice(raw_bad_curr)
    assert res_bad.status == "rejected"
    assert "ISO 4217" in (res_bad.rejection_reason or "")


def test_validator_matches_all_10_expected_sample_statuses() -> None:
    expected_path = Path(__file__).resolve().parent.parent / "samples_v0.1" / "expected.json"
    expected_records = json.loads(expected_path.read_text(encoding="utf-8"))
    for record in expected_records:
        raw = RawInvoiceExtraction(
            supplier_name=record["supplier_name"],
            invoice_number=record["invoice_number"],
            invoice_date_raw="31/02/2026" if record["file"] == "invoice_07.txt" else record["invoice_date"],
            invoice_date=record["invoice_date"],
            currency=record["currency"],
            total=record["total"],
            tax_amount=record["tax_amount"],
            line_items=[RawLineItem(**item) for item in record["line_items"]],
        )
        res = validate_invoice(raw)
        assert res.status == record["status"], f"Mismatch on {record['file']}"
