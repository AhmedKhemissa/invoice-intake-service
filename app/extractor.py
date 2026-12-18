from __future__ import annotations

import logging
import re
import time
from decimal import Decimal
from typing import Protocol

import httpx
from google import genai
from pydantic import ValidationError

from app.config import Settings
from app.schemas import ExtractionMetadata, ExtractionResult, RawInvoiceExtraction

logger = logging.getLogger(__name__)

ONE_MILLION = Decimal(1000000)
MS_PER_HOUR = Decimal(3600000)
CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)

EXTRACTION_SYSTEM_PROMPT = """\
You are a precise financial document data-extraction engine.
Extract structured fields from the supplier invoice text and return JSON matching the provided schema.

Strict rules:
1. Extract values VERBATIM as written on the invoice. NEVER recalculate, reconcile, or fix arithmetic errors in totals, tax amounts, or line items.
2. NEVER invent or guess missing fields. If a field (such as invoice_number / reference ID) is not present on the invoice, return null.
3. Dates:
   - Put the exact date text as written on the invoice into `invoice_date_raw` (or null if no date appears).
   - Put the normalized ISO date `YYYY-MM-DD` into `invoice_date` ONLY if the written date is a valid calendar date.
   - If the written date is impossible (e.g. February 31st such as `31/02/2026`), keep `invoice_date_raw` as written and set `invoice_date` to null. NEVER adjust it to another valid day.
   - Respect document locale conventions for numeric dates: use DD/MM/YYYY for French, European, and MENA invoices (e.g. `03/11/2026` -> `2026-11-03`), DD.MM.YYYY for dot-separated dates (e.g. `12.11.2026` -> `2026-11-12`), and parse named months unambiguously.
4. Currency: normalize any currency symbol or abbreviation to its 3-letter ISO 4217 code (`SR` -> `SAR`, `DA` -> `DZD`, `$` or `US$` -> `USD`, `€` -> `EUR`, `£` -> `GBP`).
5. Numbers: parse both English (`1,450.00`) and European/French (`14 500,00`) number formats into plain JSON numbers.
6. Discounts: include discounts as line items with negative `unit_price` and negative `amount`.
7. Tax: if tax/VAT/TVA is explicitly 0% or 0.00, set `tax_amount` to 0.0.
8. Line item descriptions: keep the exact item description text without leading list numbers (e.g. `1. `) or inline quantity/price syntax (e.g. `40 x ` or `@ 32.00 = ...`).
"""


class ExtractionError(RuntimeError):
    """Raised when the upstream LLM provider fails or returns invalid structured output."""


class Extractor(Protocol):
    def extract(self, invoice_text: str) -> ExtractionResult: ...


def _strip_code_fences(raw_text: str) -> str:
    return CODE_FENCE_RE.sub("", raw_text.strip()).strip()


def _parse_extraction_json(raw_text: str) -> RawInvoiceExtraction:
    cleaned = _strip_code_fences(raw_text)
    try:
        return RawInvoiceExtraction.model_validate_json(cleaned)
    except ValidationError as exc:
        raise ExtractionError(f"LLM returned JSON failing schema validation: {exc}") from exc


def _extract_interaction_text(interaction: object) -> str:
    output_text = getattr(interaction, "output_text", None)
    if output_text:
        return str(output_text)

    steps = getattr(interaction, "steps", None) or []
    parts: list[str] = []
    for step in reversed(steps):
        if getattr(step, "type", None) == "model_output":
            for item in getattr(step, "content", None) or []:
                text = getattr(item, "text", None)
                if text:
                    parts.append(str(text))
            if parts:
                break
    return "".join(parts)


class GeminiExtractor:
    """Google Gemini extractor using the google-genai Interactions API (`store=False`)."""

    def __init__(self, settings: Settings) -> None:
        if not settings.gemini_api_key:
            raise ValueError("GEMINI_API_KEY is required when LLM_PROVIDER=gemini.")
        self._settings = settings
        self._model = settings.gemini_model
        self._thinking_level = settings.gemini_thinking_level
        self._max_retries = settings.llm_max_retries
        self._schema = RawInvoiceExtraction.model_json_schema()
        self._client = genai.Client(
            api_key=settings.gemini_api_key,
            http_options={"timeout": int(settings.llm_timeout_seconds * 1000)},
        )

    def _compute_cost(
        self,
        input_tokens: int,
        cached_tokens: int,
        output_tokens: int,
        thought_tokens: int,
    ) -> Decimal:
        pricing = self._settings.get_model_pricing(self._model)
        non_cached_input = max(input_tokens - cached_tokens, 0)
        billable_output = output_tokens + thought_tokens
        cost = (
            Decimal(non_cached_input) * pricing.input_per_1m
            + Decimal(cached_tokens) * pricing.cached_input_per_1m
            + Decimal(billable_output) * pricing.output_per_1m
        ) / ONE_MILLION
        return cost.quantize(Decimal("0.00000001"))

    def extract(self, invoice_text: str) -> ExtractionResult:
        last_error: Exception | None = None
        for attempt in range(self._max_retries + 1):
            started = time.perf_counter()
            try:
                interaction = self._client.interactions.create(
                    model=self._model,
                    input=invoice_text,
                    system_instruction=EXTRACTION_SYSTEM_PROMPT,
                    store=False,
                    generation_config={"thinking_level": self._thinking_level},
                    response_format={
                        "type": "text",
                        "mime_type": "application/json",
                        "schema": self._schema,
                    },
                )
                latency_ms = int((time.perf_counter() - started) * 1000)
                raw_json = _extract_interaction_text(interaction)
                if not raw_json:
                    raise ExtractionError("Gemini returned an empty response.")

                parsed = _parse_extraction_json(raw_json)
                usage = getattr(interaction, "usage", None)
                input_tokens = int(getattr(usage, "total_input_tokens", 0) or 0)
                cached_tokens = int(
                    getattr(usage, "total_cached_tokens", None)
                    or getattr(usage, "cached_input_tokens", 0)
                    or 0
                )
                output_tokens = int(getattr(usage, "total_output_tokens", 0) or 0)
                thought_tokens = int(getattr(usage, "total_thought_tokens", 0) or 0)
                cost_usd = self._compute_cost(
                    input_tokens=input_tokens,
                    cached_tokens=cached_tokens,
                    output_tokens=output_tokens,
                    thought_tokens=thought_tokens,
                )

                return ExtractionResult(
                    extraction=parsed,
                    meta=ExtractionMetadata(
                        provider="gemini",
                        model=self._model,
                        input_tokens=input_tokens,
                        cached_tokens=cached_tokens,
                        output_tokens=output_tokens,
                        thought_tokens=thought_tokens,
                        cost_usd=cost_usd,
                        latency_ms=latency_ms,
                    ),
                )
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if attempt < self._max_retries:
                    delay = 0.5 * (2**attempt)
                    logger.warning(
                        "Gemini extraction attempt %s failed (%s); retrying in %.1fs",
                        attempt + 1,
                        exc,
                        delay,
                    )
                    time.sleep(delay)
                    continue
                break

        raise ExtractionError(f"Gemini extraction failed after retries: {last_error}") from last_error


class OpenAICompatibleExtractor:
    """On-premise extractor for Ollama and vLLM via /v1/chat/completions."""

    def __init__(self, settings: Settings) -> None:
        self._base_url = settings.local_llm_base_url.rstrip("/")
        self._model = settings.local_llm_model
        self._api_key = settings.local_llm_api_key
        self._gpu_hourly_cost = Decimal(str(settings.local_gpu_hourly_cost_usd))
        self._timeout = settings.llm_timeout_seconds
        self._max_retries = settings.llm_max_retries
        self._schema = RawInvoiceExtraction.model_json_schema()

    def _compute_local_cost(self, latency_ms: int) -> Decimal:
        if self._gpu_hourly_cost <= 0:
            return Decimal(0)
        return ((Decimal(latency_ms) / MS_PER_HOUR) * self._gpu_hourly_cost).quantize(
            Decimal("0.00000001")
        )

    def extract(self, invoice_text: str) -> ExtractionResult:
        url = f"{self._base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self._model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": EXTRACTION_SYSTEM_PROMPT},
                {"role": "user", "content": invoice_text},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "invoice_extraction",
                    "strict": True,
                    "schema": self._schema,
                },
            },
        }

        last_error: Exception | None = None
        for attempt in range(self._max_retries + 1):
            started = time.perf_counter()
            try:
                with httpx.Client(timeout=self._timeout) as client:
                    response = client.post(url, headers=headers, json=payload)
                    response.raise_for_status()
                    body = response.json()

                latency_ms = int((time.perf_counter() - started) * 1000)
                choices = body.get("choices") or []
                if not choices:
                    raise ExtractionError("Local LLM returned no choices.")
                raw_json = choices[0].get("message", {}).get("content", "")
                if not raw_json:
                    raise ExtractionError("Local LLM returned empty message content.")

                parsed = _parse_extraction_json(raw_json)
                usage = body.get("usage") or {}
                input_tokens = int(usage.get("prompt_tokens") or 0)
                output_tokens = int(usage.get("completion_tokens") or 0)
                cost_usd = self._compute_local_cost(latency_ms)

                return ExtractionResult(
                    extraction=parsed,
                    meta=ExtractionMetadata(
                        provider="local",
                        model=self._model,
                        input_tokens=input_tokens,
                        cached_tokens=0,
                        output_tokens=output_tokens,
                        thought_tokens=0,
                        cost_usd=cost_usd,
                        latency_ms=latency_ms,
                    ),
                )
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if attempt < self._max_retries:
                    delay = 0.5 * (2**attempt)
                    logger.warning(
                        "Local LLM extraction attempt %s failed (%s); retrying in %.1fs",
                        attempt + 1,
                        exc,
                        delay,
                    )
                    time.sleep(delay)
                    continue
                break

        raise ExtractionError(
            f"Local LLM extraction failed after retries: {last_error}"
        ) from last_error


def build_extractor(settings: Settings) -> Extractor:
    if settings.llm_provider == "gemini":
        return GeminiExtractor(settings)
    if settings.llm_provider == "local":
        return OpenAICompatibleExtractor(settings)
    raise ValueError(f"Unsupported LLM_PROVIDER: {settings.llm_provider}")
