# Supplier Invoice Intake Service

A containerized HTTP service that extracts structured fields from supplier invoice text using a pluggable LLM provider (**Google Gemini** by default, or an **on-premise Ollama / vLLM** server), validates the extracted data deterministically with exact `Decimal` arithmetic, persists every result (`accepted` or `rejected`) in PostgreSQL, and evaluates accuracy and cost per document against the 10 sample invoices.

## Deliverables Included
- [SPEC.md](./SPEC.md) — Architecture, contracts, validation rules, and schema authored prior to implementation (root commit `c879a8e`).
- [PROMPTS.md](./PROMPTS.md) — Agent session and prompt history log across design, optimization, and hardening.
- [NOTES.md](./NOTES.md) — Half-page engineering reflection: what the agent got wrong, what was corrected, and a two-day production roadmap.
- [AGENTS.md](./AGENTS.md) — Concise repository map and invariants for fast agent-assisted changes.

---

## System Architecture

![Supplier Invoice Intake Service — System Architecture](./docs/images/system-architecture.jpg)

### Processing & Validation Pipeline

![Invoice Processing & Validation Pipeline](./docs/images/validation-pipeline.jpg)

<details>
<summary><strong>Interactive Mermaid Diagrams (Module Dependencies, Request Sequence & Database Schema)</strong></summary>

#### Module Dependency Graph
```mermaid
flowchart LR
    eval["app/eval.py (CLI HTTP Client)"]
    main["app/main.py (FastAPI Routes & Lifespan)"]
    config["app/config.py (Settings & Pricing)"]
    schemas["app/schemas.py (Pydantic v2 Models)"]
    extractor["app/extractor.py (Gemini & Ollama/vLLM)"]
    validator["app/validator.py (Deterministic Rules)"]
    db["app/db.py (psycopg Pool & CRUD)"]
    mig["migrations/001_init.sql & 002_hardening.sql"]

    eval -- "HTTP POST /invoices & GET /health" --> main
    main --> config
    main --> schemas
    main --> extractor
    main --> validator
    main --> db
    extractor --> config
    extractor --> schemas
    validator --> schemas
    db --> schemas
    db -- "advisory-locked startup DDL" --> mig
```

#### End-to-End Request Sequence (`POST /invoices`)
```mermaid
sequenceDiagram
    autonumber
    participant C as Client / app/eval.py
    participant API as FastAPI (app/main.py)
    participant EXT as Extractor (app/extractor.py)
    participant LLM as Gemini or Ollama/vLLM
    participant VAL as Validator (app/validator.py)
    participant DB as PostgreSQL (app/db.py)

    C->>API: POST /invoices {"text", "source_filename"}
    Note over API: Pydantic validates non-blank, no NUL bytes, <= 100k chars (else HTTP 422)
    API->>EXT: extract(payload.text)
    EXT->>LLM: Pass 1: <invoice_document> + RawInvoiceExtraction JSON Schema
    LLM-->>EXT: Raw JSON + token usage
    opt Any required header (supplier, invoice_no, currency, total) is null
        EXT->>LLM: Pass 2: MissingFieldsVerification (missing fields only)
        LLM-->>EXT: Verified fields + usage (merged & summed)
    end
    EXT-->>API: ExtractionResult (raw fields + summed meta/cost)
    API->>VAL: validate_invoice(raw)
    Note over VAL: Exact Decimal, date/leap-day checks, ISO 4217 currency, required fields, sum(items)+tax==total
    VAL-->>API: ValidatedInvoice (accepted or rejected + reason)
    API->>DB: save_invoice(...) in 1 atomic transaction
    DB-->>API: InvoiceResponse (UUID + created_at)
    API-->>C: HTTP 201 Created (JSON)
```

#### PostgreSQL Entity-Relationship Schema
```mermaid
erDiagram
    INVOICES ||--o{ INVOICE_LINE_ITEMS : "has (ON DELETE CASCADE)"
    INVOICES {
        uuid id PK "gen_random_uuid()"
        text source_filename
        text raw_text "NOT NULL"
        text status "CHECK accepted | rejected"
        text rejection_reason
        text supplier_name
        text invoice_number
        date invoice_date
        text invoice_date_raw
        text currency "TEXT"
        numeric_20_2 total
        numeric_20_2 tax_amount
        text provider "gemini | local"
        text model_name
        int input_tokens
        int cached_tokens
        int output_tokens
        int thought_tokens
        numeric_12_8 cost_usd
        int latency_ms
        timestamptz created_at
    }
    INVOICE_LINE_ITEMS {
        bigserial id PK
        uuid invoice_id FK
        int line_index "UNIQUE(invoice_id, line_index)"
        text description
        numeric_20_4 quantity
        numeric_20_2 unit_price
        numeric_20_2 amount
    }
```

</details>

---

## Quick Start (One Command)

### 1. Configure Environment
```bash
cp .env.example .env
# Edit .env and set GEMINI_API_KEY (or set LLM_PROVIDER=local for air-gapped on-premise mode)
```

### 2. Start the Service (PostgreSQL + FastAPI)
```bash
docker compose up -d --build
```
- API listens on `http://localhost:8000` (Swagger UI at `http://localhost:8000/docs`).
- Health check: `curl http://localhost:8000/health` → `{"status":"ok","database":"ok"}`.
- Database migrations (`migrations/001_init.sql`, `migrations/002_hardening.sql`) are applied automatically and idempotently under a PostgreSQL advisory lock on startup.

### 3. Run the 10-Sample Evaluation (One Command)
```bash
make eval
# Equivalent: docker compose exec -T api python -m app.eval
```
This sends all 10 invoices in `samples_v0.1/invoices/` through the live `POST /invoices` endpoint, compares all 8 required fields against `samples_v0.1/expected.json`, and prints per-field accuracy and per-document cost.

### 4. Run Offline Unit, API & Edge-Case Tests (51 tests)
```bash
make test
# Equivalent: docker compose exec -T api pytest -v
```

---

## On-Premise / Air-Gapped Mode (Ollama or vLLM)

Because both **Ollama** and **vLLM** expose an OpenAI-compatible `/v1/chat/completions` endpoint with JSON Schema structured outputs, switching to an on-premise model requires zero code changes:

- **Containerized Ollama (Linux / GPU hosts):**
  ```bash
  make up-onprem
  docker compose exec ollama ollama pull qwen2.5:7b
  make eval
  ```
- **Host Ollama (recommended on Apple Silicon Macs for Metal GPU acceleration) or external vLLM server:**
  ```bash
  OLLAMA_HOST=0.0.0.0:11434 ollama serve
  ollama pull qwen2.5:7b
  make up-host-ollama
  make eval
  ```
- Set `LOCAL_GPU_HOURLY_COST_USD` (e.g., `0.80` for an L4 GPU) to report amortized self-hosted compute cost per document; defaults to `0.0` (`$0.00` external API spend).

---

## API Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | Verifies API and PostgreSQL connectivity |
| `POST` | `/invoices` | Extracts, validates, stores, and returns an invoice (`201 Created` for both `accepted` and `rejected`) |
| `GET` | `/invoices/{id}` | Retrieves a stored invoice and its ordered line items |
| `GET` | `/invoices?status=accepted\|rejected&limit=50` | Lists recent stored invoices |

Example request:
```bash
curl -s -X POST http://localhost:8000/invoices \
  -H "Content-Type: application/json" \
  -d '{"text": "Example Stationery Co.\nInvoice No: INV-1\nDate: 2026-10-05\nCurrency: SAR\nPaper 2 x 50.00 = 100.00\nVAT 15.00\nTotal 115.00"}' | jq
```

---

## Benchmark Results (`samples_v0.1`)

![Empirical Optimization & Cloud vs. On-Premise Benchmark](./docs/images/benchmark-results.jpg)

Both providers were evaluated end-to-end against `POST /invoices` using the exact same extraction prompt, schema, targeted missing-header verification pass, and deterministic validator:

| Provider / Model | Field Accuracy | Accepted / Rejected | Avg Cost / Doc | Avg Latency | Notes |
|---|---:|---:|---:|---:|---|
| `gemini` / `gemini-3.5-flash-lite` | **80/80 (100.0%)** | 7 / 3 (exact) | **$0.000895** | 12.3 s | All 8 fields 10/10; exact rejection reasons |
| `local` / `qwen2.5:7b` (Ollama, Apple M4) | **80/80 (100.0%)** | 7 / 3 (exact) | **$0.000000** API | 13.8 s | 100% air-gapped; steady 9.0s–17.0s latency |
