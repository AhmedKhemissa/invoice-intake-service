# Agent Guide — Supplier Invoice Intake Service

Quick orientation for making fast, safe changes to this repository with a coding agent.

## Architecture Map
- `SPEC.md` — Source-of-truth specification written before implementation.
- `app/config.py` — Environment configuration (`Settings`) and model token pricing table (`MODEL_PRICING`).
- `app/schemas.py` — Pydantic v2 models:
  - `RawInvoiceExtraction` / `RawLineItem` (LLM structured output schema; uses JSON-schema-safe `float`)
  - `ValidatedInvoice` / `ValidatedLineItem` (exact `Decimal` domain models)
  - `InvoiceCreateRequest` / `InvoiceResponse` / `ExtractionMetadata` (API contracts)
- `app/extractor.py` — `Extractor` protocol + `GeminiExtractor` (`google-genai` Interactions API, `store=False`) + `OpenAICompatibleExtractor` (Ollama / vLLM `/v1/chat/completions`), plus single targeted `MissingFieldsVerification` retry when a required header is `null` (`ENABLE_MISSING_FIELD_VERIFICATION`).
- `app/validator.py` — Pure deterministic normalization & validation (exact `Decimal`, calendar date cross-checks, currency ISO 4217 normalization, required fields, total sum check).
- `app/db.py` — `psycopg` v3 connection pool, idempotent SQL migration runner (`migrations/*.sql`), transactional `InvoiceRepository`.
- `app/main.py` — FastAPI app, `lifespan`, routes (`/health`, `POST /invoices`, `GET /invoices/{id}`, `GET /invoices`).
- `app/eval.py` — End-to-end evaluation harness over `samples_v0.1/`.
- `migrations/001_init.sql`, `migrations/002_hardening.sql` — PostgreSQL schema (`invoices` + `invoice_line_items`) with widened `TEXT` currency, `NUMERIC(20, 2/4)` amounts, and `cached_tokens`.

## Engineering Invariants (Do Not Break)
1. **Never use binary `float` for money arithmetic.** Convert via `Decimal(str(val))` and quantize to `Decimal("0.01")` (`ROUND_HALF_UP`).
2. **Never let the LLM decide acceptance/rejection or "fix" broken numbers/dates.** All business rules belong in `app/validator.py`.
3. **Preserve negative line items.** Discounts are valid line items with negative `unit_price` and `amount`.
4. **Keep Gemini API modern.** Use `google-genai` Interactions API (`client.interactions.create`, `store=False`, `thinking_level`) — do not use deprecated `google-generativeai`, `generate_content`, `gemini-2.5-*`, or `temperature` on Gemini 4 / 3.5-flash-lite.
5. **Keep tests fast and offline.** Unit and API tests mock `Extractor` and `InvoiceRepository` via FastAPI dependency overrides.

## Common Commands
- Fast offline tests: `uv run pytest -v` (or `make test` inside Docker)
- Lint: `uv run ruff check app tests` (or `make lint`)
- Rebuild & run stack: `make up` (Gemini) or `make up-host-ollama` (local Ollama on macOS) or `make up-onprem` (containerized Ollama)
- 10-invoice eval: `make eval`
