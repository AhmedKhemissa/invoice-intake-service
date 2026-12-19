# Engineering Notes

## What the Agent Got Wrong & What I Corrected

1. **Optional JSON Schema fields silently broke local structured outputs (`52.5% → 93.8%`):**
   The initial `RawInvoiceExtraction` model set `default=None` on nullable fields, omitting them from JSON Schema `"required"`. Gemini masked this (`80/80`), but benchmarking `qwen2.5:7b` via Ollama exposed it immediately (`42/80 = 52.5%`). Marking all 8 keys required-but-nullable (`Field(...)` with `T | None`) lifted local accuracy to **75/80 (93.8%)**.

2. **Prompt bloat regressed a 7B model (`93.8% → 91.2% → 100.0%`):**
   Expanding the pass-1 prompt (+180 tokens) fixed the 3 missed headers (`invoice_02`, `04`, `10`) but diluted 7B attention on dates and line items (`73/80`). Reverting pass 1 to a lean prompt + adding a single targeted `MissingFieldsVerification` retry (triggered only when a required header returns `null`, summing token/cost honestly) and wrapping untrusted text in `<invoice_document>` delimiters achieved **80/80 (100.0%)** on `qwen2.5:7b` while keeping `invoice_09`'s missing `invoice_number` as `null`.

3. **Adversarial red-teaming caught real production `500` crashes & leap-year bugs:**
   Auditing and stress-testing the stack uncovered and fixed:
   - `currency VARCHAR(10)` truncating malformed rejected currencies and `NUMERIC(14,2)` overflowing on `NaN`/`Infinity`/`1e25` (fixed via `migrations/002_hardening.sql` + finite/range guards in `app/validator.py`).
   - NUL bytes (`\x00`) crashing Postgres `TEXT` inserts and unbounded input length risking LLM cost DoS (fixed with `422` validation + 100k char cap).
   - Retrying non-retryable `4xx` errors (`401`/`404`) and dropping `cached_tokens` on `GET /invoices/{id}`.
   - `qwen2.5:7b` forgetting 2024 is a leap year on `29/02/2024` (fixed with deterministic unambiguous raw-date recovery in `app/validator.py`, while still rejecting non-leap `29/02/2026` and hyphenated `31-Feb-2026`).
   - Live prompt injection tricked the 7B model into returning `total=0.01`, and our deterministic total-sum gate caught and rejected it — confirming why validation must stay in code.
   - Clean-slate non-root Docker testing caught a root-owned `/tmp/uv-cache` permission error for `appuser`; fixed image ownership, serialized startup migrations with `pg_advisory_xact_lock`, pooled the local `httpx.Client`, and set `gemini-3.5-flash-lite` as the default cloud model.

## Cloud vs. On-Premise Benchmark (`samples_v0.1`)

- **`gemini-3.5-flash-lite`:** `80/80 (100.0%)`, `$0.000895/doc` (`$0.008950` total), 12.3s avg.
- **`qwen2.5:7b` (local Ollama, Apple M4):** `80/80 (100.0%)`, `$0.00` external API cost, 13.8s avg, 100% air-gapped.
- Offline test suite: **51 passing tests** (`test_validator.py`, `test_api.py`, `test_edge_cases.py`), plus verified Arabic/bilingual invoice extraction and 5x concurrent write stress tests.

## What I Would Do With Two More Days

- **Reliability, scale & DB ops:** Automatic provider/model failover (`gemini-3.5-flash-lite` → `gemini-4-hydrogen` → multi-worker on-prem vLLM) on `503`/SLO breaches, idempotency keys (`(supplier_name, invoice_number)` / content hash) to prevent duplicate ingestion, async batch queue (`202 Accepted` + DLQ), and Alembic versioned migrations.
- **Ingestion, accounting & ERP integration:** PDF/image OCR and structured e-invoice XML (e.g., ZATCA/UBL), per-line `quantity * unit_price == amount` with configurable rounding tolerance, multi-VAT / *timbre fiscal* rules, raw LLM JSONB audit storage for replayability, and ERP webhooks + human review queue for rejected invoices.
- **Security & cost governance:** API auth + multi-tenant isolation (PostgreSQL RLS), per-client rate limits and spend caps, PII/tax-ID redaction (IBAN, NIF/NIS, VAT), and substring grounding checks verifying extracted IDs against `raw_text`.
- **Observability & continuous evals:** OpenTelemetry traces (`X-Request-ID`), latency/rejection/cost dashboards, prompt/schema version tracking per DB row, an expanded 100+ multilingual invoice regression set (Arabic/French/English, credit notes, VAT-inclusive totals), and CI gating (`app.eval --fail-under 0.98`).
