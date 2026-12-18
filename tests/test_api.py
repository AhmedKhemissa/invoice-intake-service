from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from app.config import Settings
from app.extractor import ExtractionError, GeminiExtractor, OpenAICompatibleExtractor
from app.main import app, get_extractor, get_repository
from app.schemas import (
    ExtractionMetadata,
    ExtractionResult,
    InvoiceResponse,
    RawInvoiceExtraction,
    RawLineItem,
    ValidatedInvoice,
)


class FakeRepo:
    def __init__(self, healthy: bool = True) -> None:
        self.healthy = healthy
        self.store: dict[UUID, InvoiceResponse] = {}

    def healthcheck(self) -> bool:
        return self.healthy

    def save_invoice(
        self,
        *,
        raw_text: str,
        source_filename: str | None,
        validated: ValidatedInvoice,
        meta: ExtractionMetadata,
    ) -> InvoiceResponse:
        record = InvoiceResponse(
            id=uuid4(),
            status=validated.status,
            rejection_reason=validated.rejection_reason,
            supplier_name=validated.supplier_name,
            invoice_number=validated.invoice_number,
            invoice_date=validated.invoice_date,
            currency=validated.currency,
            total=validated.total,
            tax_amount=validated.tax_amount,
            line_items=validated.line_items,
            meta=meta,
            created_at=datetime.now(UTC),
        )
        self.store[record.id] = record
        return record

    def get_invoice(self, invoice_id: UUID) -> InvoiceResponse | None:
        return self.store.get(invoice_id)

    def list_invoices(self, *, status: str | None = None, limit: int = 50) -> list[InvoiceResponse]:
        items = list(self.store.values())
        if status is not None:
            items = [item for item in items if item.status == status]
        return items[:limit]


class FakeExtractor:
    def __init__(self, result: ExtractionResult | None = None, error: Exception | None = None) -> None:
        self._result = result
        self._error = error

    def extract(self, invoice_text: str) -> ExtractionResult:
        if self._error is not None:
            raise self._error
        assert self._result is not None
        return self._result


def _make_client(repo: FakeRepo, extractor: FakeExtractor) -> TestClient:
    app.dependency_overrides[get_repository] = lambda: repo
    app.dependency_overrides[get_extractor] = lambda: extractor
    return TestClient(app)


def test_health_ok_and_unhealthy() -> None:
    try:
        client = _make_client(FakeRepo(healthy=True), FakeExtractor())
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok", "database": "ok"}

        client_down = _make_client(FakeRepo(healthy=False), FakeExtractor())
        resp_down = client_down.get("/health")
        assert resp_down.status_code == 503
    finally:
        app.dependency_overrides.clear()


def test_create_get_and_list_accepted_and_rejected_invoices() -> None:
    repo = FakeRepo()
    accepted_result = ExtractionResult(
        extraction=RawInvoiceExtraction(
            supplier_name="Example Stationery Co.",
            invoice_number="INV-1",
            invoice_date_raw="2026-10-05",
            invoice_date="2026-10-05",
            currency="SAR",
            total=115.0,
            tax_amount=15.0,
            line_items=[RawLineItem(description="Paper", quantity=2, unit_price=50.0, amount=100.0)],
        ),
        meta=ExtractionMetadata(
            provider="gemini",
            model="gemini-4-hydrogen",
            input_tokens=200,
            output_tokens=100,
            thought_tokens=50,
            cost_usd=Decimal("0.001425"),
            latency_ms=420,
        ),
    )
    rejected_result = ExtractionResult(
        extraction=RawInvoiceExtraction(
            supplier_name="Bad Math Co.",
            invoice_number="INV-2",
            invoice_date_raw="2026-10-06",
            invoice_date="2026-10-06",
            currency="USD",
            total=999.0,
            tax_amount=10.0,
            line_items=[RawLineItem(description="Widget", quantity=1, unit_price=100.0, amount=100.0)],
        ),
        meta=ExtractionMetadata(
            provider="local",
            model="qwen2.5:7b",
            input_tokens=200,
            output_tokens=100,
            cost_usd=Decimal(0),
            latency_ms=800,
        ),
    )

    try:
        client = _make_client(repo, FakeExtractor(result=accepted_result))
        r1 = client.post("/invoices", json={"text": "Invoice 1 text", "source_filename": "inv1.txt"})
        assert r1.status_code == 201
        body1 = r1.json()
        assert body1["status"] == "accepted"
        assert body1["total"] == 115.0
        assert body1["line_items"][0]["quantity"] == 2
        assert body1["meta"]["provider"] == "gemini"

        r1_get = client.get(f"/invoices/{body1['id']}")
        assert r1_get.status_code == 200
        assert r1_get.json()["invoice_number"] == "INV-1"

        client2 = _make_client(repo, FakeExtractor(result=rejected_result))
        r2 = client2.post("/invoices", json={"text": "Invoice 2 text"})
        assert r2.status_code == 201
        body2 = r2.json()
        assert body2["status"] == "rejected"
        assert body2["total"] == 999.0
        assert "add up" in body2["rejection_reason"]

        listed_rejected = client2.get("/invoices", params={"status": "rejected"})
        assert listed_rejected.status_code == 200
        assert len(listed_rejected.json()) == 1
        assert listed_rejected.json()[0]["id"] == body2["id"]
    finally:
        app.dependency_overrides.clear()


def test_blank_text_returns_422_and_extraction_error_returns_502() -> None:
    repo = FakeRepo()
    try:
        client = _make_client(repo, FakeExtractor(error=ExtractionError("upstream timeout")))
        assert client.post("/invoices", json={"text": "   "}).status_code == 422
        resp = client.post("/invoices", json={"text": "Some invoice text"})
        assert resp.status_code == 502
        assert client.get(f"/invoices/{uuid4()}").status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_gemini_and_local_cost_calculation() -> None:
    settings = Settings(
        llm_provider="gemini",
        gemini_api_key="test-key",
        gemini_model="gemini-4-hydrogen",
    )
    gemini = GeminiExtractor(settings)
    # 1000 input (200 cached, 800 uncached), 200 output + 100 thought = 300 billable output
    # (800 * 1.50 + 200 * 0.075 + 300 * 7.50) / 1_000_000 = (1200 + 15 + 2250) / 1e6 = 0.003465
    cost = gemini._compute_cost(
        input_tokens=1000,
        cached_tokens=200,
        output_tokens=200,
        thought_tokens=100,
    )
    assert cost == Decimal("0.00346500")

    local_zero = OpenAICompatibleExtractor(Settings(llm_provider="local", local_gpu_hourly_cost_usd=0.0))
    assert local_zero._compute_local_cost(latency_ms=3600) == Decimal(0)

    local_gpu = OpenAICompatibleExtractor(Settings(llm_provider="local", local_gpu_hourly_cost_usd=1.0))
    assert local_gpu._compute_local_cost(latency_ms=3600) == Decimal("0.00100000")
