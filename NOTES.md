# Engineering Notes

## What the Agent Got Wrong & What I Corrected

1. **Optional JSON Schema fields silently broke local structured outputs (`52.5% → 93.8%`):**
   The initial `RawInvoiceExtraction` model set `default=None` on nullable fields, omitting them from JSON Schema `"required"`. Gemini masked this (`80/80`), but benchmarking `qwen2.5:7b` via Ollama exposed it immediately: Ollama's JSON Schema grammar skipped optional keys, returning `None` for `supplier_name`, `total`, and `tax_amount` on all 10 invoices (`42/80 = 52.5%`). Marking all 8 fields required-but-nullable (`Field(...)` with `T | None`) jumped local accuracy to **75/80 (93.8%)**, with 10/10 on dates, currency, totals, tax, and line items.

2. **Prompt bloat regressed a 7B model (`93.8% → 91.2% → 100.0%`):**
   To fix the remaining 3 header misses on `qwen2.5:7b` (`Reference:` on `invoice_02`, letterhead issuers without legal suffixes on `invoice_04`/`invoice_10`), I first expanded the pass-1 system prompt and schema descriptions (+180 tokens). That fixed those headers **but** diluted 7B attention on dates and line items (`73/80 = 91.2%`). Reverting pass 1 to the lean prompt while adding a single **targeted verification pass** (`MissingFieldsVerification`, triggered only when a required header returns `null`, with strict anti-hallucination rules and summed token/cost accounting) reached **80/80 (100.0%)** on `qwen2.5:7b` — including keeping `invoice_09`'s missing `invoice_number` as `null`.

3. **Cloud availability, latency variance & code quality:**
   `gemini-4-hydrogen` hit transient HTTP 503 high-demand spikes during testing; switching via env config to `gemini-3.5-flash-lite` achieved **80/80 (100.0%)** at **$0.000887/doc**, while revealing cloud tail-latency variance (0.9s–134s) vs. steady 8.5s–17.2s local inference on Apple M4. I also fixed 17 Ruff lint items (including `Annotated[..., Depends(...)]` in FastAPI) and kept deterministic raw-date calendar validation in `app/validator.py` so even an LLM attempting to coerce `31/02/2026` to `2026-02-28` is still rejected.

## Cloud vs. On-Premise Benchmark (`samples_v0.1`)

- **`gemini-3.5-flash-lite`:** `80/80 (100.0%)`, `$0.000887/doc` (`$0.008868` total), 18.5s avg.
- **`qwen2.5:7b` (local Ollama, Apple M4):** `80/80 (100.0%)`, `$0.00` external API cost, 14.3s avg, 100% air-gapped.

## What I Would Do With Two More Days

- **Reliability & routing:** Add automatic provider/model fallback (`gemini-3.5-flash-lite` → `gemini-4-hydrogen` → on-prem vLLM) on 503/timeouts, plus idempotency keys (`(supplier_name, invoice_number)` or content hash) to prevent duplicate ingestion.
- **Ingestion & ERP integration:** Add PDF/image OCR preprocessing, per-line `quantity * unit_price == amount` validation with configurable rounding tolerance, an async queue for batch uploads, and an ERP export / human review queue for rejected invoices.
- **Observability & evals:** Version prompts and schemas per database row, expand the eval suite to 100+ invoices (Arabic/French/English, multi-page tables, credit notes, VAT-inclusive totals), and gate CI with `app.eval --fail-under 0.98`.
