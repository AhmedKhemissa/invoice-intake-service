# Specification: Supplier Invoice Intake Service

## 1. Objective

Build a containerized HTTP service that accepts a supplier invoice as plain text, extracts its structured fields using a pluggable language model provider (Google Gemini by default, or an on-premise Ollama/vLLM server via an OpenAI-compatible adapter), validates the extracted data deterministically, stores every result (accepted or rejected) in PostgreSQL, and includes a one-command evaluation harness over the 10 provided sample invoices.

### Out of Scope (3-Hour Timebox)
- PDF/image OCR or file upload parsing (input is plain text).
- Authentication/authorization, rate limiting, and multi-tenant isolation.
- Async background queues / retries via message brokers.
- Duplicate invoice detection across submissions.
- Frontend UI.

---

## 2. Architecture & Repository Structure

The service separates **probabilistic extraction** (LLM) from **deterministic validation** (pure Python with `Decimal`) and **persistence** (PostgreSQL) so that every layer can be tested and modified independently.

```text
invoice-intake-service/
├── SPEC.md                 # This specification (authored prior to implementation)
├── README.md               # Setup, one-command startup, eval, and API usage
├── NOTES.md                # Half-page reflection (agent mistakes, fixes, +2 days roadmap)
├── AGENTS.md               # Concise codebase map & conventions for agent-assisted edits
├── Dockerfile              # Python 3.12 + uv container
├── docker-compose.yml      # Single-command startup: PostgreSQL 16 + FastAPI (+ optional --profile onprem Ollama)
├── Makefile                # Convenience wrappers: up, up-onprem, down, eval, test
├── pyproject.toml          # Dependencies & pytest configuration (managed with uv)
├── .env.example            # Required environment variables (Gemini + optional local Ollama/vLLM)
├── migrations/
│   └── 001_init.sql        # Relational PostgreSQL schema
├── samples_v0.1/           # Provided 10 sample invoices + expected.json
├── app/
│   ├── __init__.py
│   ├── config.py           # Settings & model token pricing table
│   ├── schemas.py          # Pydantic v2 models (API contracts & LLM extraction schema)
│   ├── extractor.py        # Extractor protocol + GeminiExtractor + OpenAICompatibleExtractor (Ollama/vLLM)
│   ├── validator.py        # Pure deterministic validation & normalization
│   ├── db.py               # psycopg v3 connection pool, migration runner, repository
│   ├── main.py             # FastAPI routes & lifecycle hooks
│   └── eval.py             # One-command evaluation script over samples_v0.1
└── tests/
    ├── test_validator.py   # Deterministic unit tests covering all rules & sample edge cases
    └── test_api.py         # FastAPI endpoint tests with mocked extractor
```

---

## 3. Tech Stack & Model Selection

- **Language & Web Framework:** Python 3.12, FastAPI, Pydantic v2, `uv` for dependency management.
- **Database:** PostgreSQL 16 via `psycopg` v3 (`psycopg[binary]`, `psycopg_pool`) and explicit SQL migrations (no opaque ORM magic).
- **LLM Extraction (Pluggable `Extractor` Protocol):** Controlled via `LLM_PROVIDER`:
  - **`gemini` (default):** Official `google-genai` (>= 3.8.0) using the stable **Interactions API** (`client.interactions.create(...)`) with `store=False` so supplier invoice text is not retained server-side.
    - Default model: `gemini-4-hydrogen` (current Gemini 4 balanced model; replaces deprecated `gemini-2.5-flash`), using `generation_config={"thinking_level": "low"}` (legacy `temperature`/`top_p`/`top_k` are omitted).
    - Optional low-cost model: `gemini-3.5-flash-lite` via `GEMINI_MODEL=gemini-3.5-flash-lite`.
  - **`local` (on-premise / air-gapped):** Lightweight `httpx`-based `OpenAICompatibleExtractor` targeting `/v1/chat/completions` with JSON Schema `response_format` (`temperature=0`). Works out of the box with **Ollama** (`/v1`) and **vLLM** (`/v1`) so sensitive invoice text never leaves the client's infrastructure. Configurable via `LOCAL_LLM_BASE_URL` and `LOCAL_LLM_MODEL` (e.g., `qwen2.5:7b`).

---

## 4. API Specification

### 4.1 `GET /health`
Verifies application and PostgreSQL readiness.
- **200 OK:** `{"status": "ok", "database": "ok"}`
- **503 Service Unavailable:** if the database ping fails.

### 4.2 `POST /invoices`
Processes a single supplier invoice text end-to-end: extract -> validate -> store -> return.

**Request Body (`application/json`):**
```json
{
  "text": "Example Stationery Co.\nTAX INVOICE\n...",
  "source_filename": "invoice_01.txt"
}
```
- `text`: required non-empty string (whitespace-only input returns `422 Unprocessable Entity`).
- `source_filename`: optional string stored for auditability.

**Response (`201 Created`):**
Returned for **both** `accepted` and `rejected` invoices, because the intake service successfully processed and persisted the record; `status` and `rejection_reason` convey business validation results. Upstream LLM outages return `502 Bad Gateway`.

```json
{
  "id": "550e8400-e293-41d4-a716-446655440000",
  "status": "accepted",
  "rejection_reason": null,
  "supplier_name": "Example Stationery Co.",
  "invoice_number": "INV-2026-0142",
  "invoice_date": "2026-10-05",
  "currency": "SAR",
  "total": 1842.3,
  "tax_amount": 240.3,
  "line_items": [
    {
      "description": "A4 copy paper, box of 5 reams",
      "quantity": 12,
      "unit_price": 89.0,
      "amount": 1068.0
    }
  ],
  "meta": {
    "provider": "gemini",
    "model": "gemini-4-hydrogen",
    "input_tokens": 412,
    "output_tokens": 185,
    "thought_tokens": 64,
    "cost_usd": 0.002486,
    "latency_ms": 920
  },
  "created_at": "2026-12-18T14:00:00Z"
}
```
- All monetary values are computed with `Decimal` internally, stored as `NUMERIC(14, 2)` in PostgreSQL, and serialized as JSON numbers rounded to 2 decimal places (`quantity` preserves integer formatting when whole, decimal otherwise).

### 4.3 `GET /invoices/{invoice_id}` & `GET /invoices`
- `GET /invoices/{invoice_id}` returns the stored invoice and its ordered line items (`404` if not found).
- `GET /invoices?status=accepted|rejected&limit=50` lists recent stored invoices for inspection and debugging.

---

## 5. LLM Extraction Contract (`app/extractor.py`)

Both providers share the exact same `Extractor` protocol, system instruction, and `RawInvoiceExtraction` Pydantic schema:
- **`GeminiExtractor`:** uses `client.interactions.create(..., store=False, response_format={"type": "text", "mime_type": "application/json", "schema": RawInvoiceExtraction.model_json_schema()})`.
- **`OpenAICompatibleExtractor` (Ollama / vLLM):** sends `POST {LOCAL_LLM_BASE_URL}/chat/completions` with `response_format={"type": "json_schema", "json_schema": {"name": "invoice_extraction", "strict": True, "schema": RawInvoiceExtraction.model_json_schema()}}` and `temperature=0`.

### Extraction Rules (System Instruction)
1. **Extract values strictly as written on the invoice.** Never recalculate, fix, or reconcile arithmetic discrepancies (e.g., if line items + tax do not equal the printed total, return the printed total verbatim).
2. **Never invent missing fields.** If `invoice_number`, `supplier_name`, `invoice_date`, `currency`, or `total` is absent, return `null`.
3. **Dates — dual capture:**
   - `invoice_date_raw`: exact date string as written on the invoice (`null` if absent).
   - `invoice_date`: ISO `YYYY-MM-DD` **only** if the written date is a real calendar date; otherwise `null`. Never silently coerce impossible dates (e.g., `31/02/2026` must return `invoice_date_raw="31/02/2026"` and `invoice_date=null`).
   - Respect document locale/format conventions: `DD/MM/YYYY` for French/European/MENA invoices (e.g., `03/11/2026` -> `2026-11-03`), `DD.MM.YYYY` for dot-separated dates (e.g., `12.11.2026` -> `2026-11-12`), and unambiguous named-month dates (`14 October 2026`, `Oct 28, 2026`, `18 November 2026`).
4. **Currency normalization:** Return the 3-letter ISO 4217 code (`SAR`, `USD`, `EUR`, `DZD`, etc.) regardless of symbol (`SR` -> `SAR`, `DA` -> `DZD`, `$` / `US$` -> `USD`, `€` -> `EUR`).
5. **Numbers & formats:** Parse European/French formatting (spaces as thousands separators, commas as decimal separators, e.g., `14 500,00` -> `14500.00`) as well as English formatting (`1,450.00` -> `1450.00`).
6. **Discounts:** Represent discounts as line items with negative `unit_price` and negative `amount` (e.g., `Loyalty discount`, qty `1`, unit price `-50.0`, amount `-50.0`).
7. **Tax:** If tax is explicitly `0%` / `0.00`, return `0.0`.

### Token & Cost Accounting
- **Gemini provider:** Reads usage from `interaction.usage` (`total_input_tokens`, `total_cached_tokens`, `total_output_tokens`, `total_thought_tokens`, where thought tokens are billed at the output rate).
- **Local / on-premise provider (Ollama / vLLM):** Reads `usage.prompt_tokens` and `usage.completion_tokens` from the OpenAI-compatible response. External API cost is `$0.00`; if `LOCAL_GPU_HOURLY_COST_USD` is set (e.g., `0.80` for an L4 GPU), amortized compute cost is estimated as `(latency_ms / 3_600_000) * LOCAL_GPU_HOURLY_COST_USD`.

Default Gemini pricing table (USD per 1M tokens, overridable via environment variables):

| Model | Input ($/1M) | Cached Input ($/1M) | Output + Thought ($/1M) |
|---|---:|---:|---:|
| `gemini-4-hydrogen` | `1.50` | `0.075` | `7.50` |
| `gemini-3.5-flash-lite` | `0.30` | `0.030` | `2.50` |

Formula (cloud API):
```text
cost_usd = ((input - cached) * rate_in + cached * rate_cached + (output + thought) * rate_out) / 1_000_000
```

Transient API/network errors (HTTP 429 / 5xx / timeouts) retry up to 2 times with exponential backoff.

---

## 6. Deterministic Validation Rules (`app/validator.py`)

Validation never relies on the LLM's judgment. All arithmetic uses Python `Decimal` quantized to `0.01`.

1. **Normalization safeguards:**
   - Trim whitespace on string fields; treat empty strings as `None`.
   - Normalize residual currency symbols (`SR` -> `SAR`, `DA` -> `DZD`, `$` / `US$` -> `USD`, `€` -> `EUR`, `£` -> `GBP`) and uppercase.
   - Quantize monetary numbers (`total`, `tax_amount`, `unit_price`, `amount`) to 2 decimal places (`Decimal("0.01")`).
2. **Date validity check:**
   - Independently inspect `invoice_date_raw` for impossible calendar dates (e.g., `31/02/2026` in `DD/MM/YYYY`, `DD.MM.YYYY`, or `YYYY-MM-DD`) so even an LLM attempt to "fix" an invalid date is caught.
   - Validate `invoice_date` strictly against `^\d{4}-\d{2}-\d{2}$` and `datetime.date.fromisoformat(...)`.
   - If a date was written on the invoice (`invoice_date_raw` is non-empty) but is invalid or unparseable: force `invoice_date = None` and record `"Invoice date is not a valid date."` (and do not emit a redundant "missing invoice date" error).
3. **Required fields check:**
   - Required fields: `supplier_name`, `invoice_number`, `invoice_date`, `currency`, `total`.
   - If `currency` is present but not a 3-letter uppercase alphabetic code (`^[A-Z]{3}$`), record `"Invalid currency code."`.
   - For each missing required field, record `"Required field missing: <field label>."` (e.g., `"Required field missing: invoice number."`).
4. **Total arithmetic check:**
   - When `total` is present: compute `items_sum = sum(item.amount for item in line_items)` and `tax = tax_amount if tax_amount is not None else Decimal("0.00")`.
   - Require exact `Decimal` equality: `items_sum + tax == total`.
   - If unequal, record `"Line items plus tax do not add up to the stated total."`.
5. **Outcome:**
   - No errors -> `status = "accepted"`, `rejection_reason = None`.
   - One or more errors -> `status = "rejected"`, `rejection_reason = " ".join(errors)`.
   - All extracted fields are retained as written on the invoice (with `invoice_date = None` when invalid).

---

## 7. PostgreSQL Schema (`migrations/001_init.sql`)

```sql
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS invoices (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_filename TEXT,
    raw_text TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('accepted', 'rejected')),
    rejection_reason TEXT,
    supplier_name TEXT,
    invoice_number TEXT,
    invoice_date DATE,
    invoice_date_raw TEXT,
    currency VARCHAR(10),
    total NUMERIC(14, 2),
    tax_amount NUMERIC(14, 2),
    provider TEXT NOT NULL DEFAULT 'gemini',
    model_name TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    thought_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd NUMERIC(12, 8) NOT NULL DEFAULT 0,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS invoice_line_items (
    id BIGSERIAL PRIMARY KEY,
    invoice_id UUID NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
    line_index INTEGER NOT NULL,
    description TEXT NOT NULL,
    quantity NUMERIC(14, 4) NOT NULL,
    unit_price NUMERIC(14, 2) NOT NULL,
    amount NUMERIC(14, 2) NOT NULL,
    UNIQUE (invoice_id, line_index)
);

CREATE INDEX IF NOT EXISTS idx_invoices_status_created_at
    ON invoices (status, created_at DESC);
```

Migrations run automatically and idempotently on FastAPI startup. Each invoice and its line items are inserted atomically in a single transaction.

---

## 8. Evaluation Harness (`app/eval.py`)

One command runs all 10 sample invoices in `samples_v0.1/` against the live API (`POST /invoices`) and compares the returned fields to `samples_v0.1/expected.json`:

- **Command:** `docker compose exec api uv run python -m app.eval` (or `make eval`).
- **Scored fields (per `samples_v0.1/README.txt`):**
  1. `supplier_name`
  2. `invoice_number`
  3. `invoice_date`
  4. `currency`
  5. `total` (exact `Decimal` match)
  6. `tax_amount` (exact `Decimal` match)
  7. `line_items` (exact count + every line's `description`, `quantity`, `unit_price`, `amount` match)
  8. `status` (also displays expected vs actual `rejection_reason` for rejected invoices)
- **Output:**
  - Per-invoice status, mismatches (with expected vs actual diff), latency, tokens, and USD cost.
  - Per-field accuracy table across all 10 invoices (`X/10`, percentage).
  - Cost summary: cost per document (min, average, max) and total cost across the 10 documents.

---

## 9. Containerized Operations & Verification

- **Start full stack — default Gemini mode (one command):** `docker compose up --build` (PostgreSQL with `pg_isready` healthcheck; API waits until DB is healthy and exposes `:8000`).
- **Start full stack — air-gapped on-premise mode (Ollama container):** `LLM_PROVIDER=local LOCAL_LLM_BASE_URL=http://ollama:11434/v1 docker compose --profile onprem up --build` (or point `LOCAL_LLM_BASE_URL=http://host.docker.internal:11434/v1` at host Ollama / an external vLLM server for GPU acceleration).
- **Run 10-sample evaluation (one command):** `make eval` (wraps `docker compose exec api uv run python -m app.eval`).
- **Run fast unit & API tests (no LLM calls):** `make test` (wraps `docker compose exec api uv run pytest`).

---

## 10. Explicit Design Assumptions

1. **HTTP status for rejected invoices:** `201 Created` with `"status": "rejected"` (business rejection is a valid, persisted intake result; `422` is reserved for malformed HTTP requests).
2. **Exact decimal math:** `sum(line_items.amount) + tax_amount == total` is checked with exact `Decimal` equality (`0.00` tolerance), matching all 10 samples cleanly without masking cent-level errors. Per-line `quantity * unit_price == amount` is intentionally not enforced as a rejection rule since the brief specifies the invoice-level total rule.
3. **Model substitution & on-premise portability:** `gemini-4-hydrogen` is the default cloud model (`gemini-2.5-flash` is deprecated and auto-routes to `gemini-3.5-flash-lite`). An OpenAI-compatible `local` adapter targets Ollama or vLLM with zero external network calls, and `LOCAL_GPU_HOURLY_COST_USD` defaults to `0.0` (pure API spend `$0.00`) unless an operator configures an amortized GPU hourly rate.
