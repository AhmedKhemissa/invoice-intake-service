# Engineering Notes

## What the Agent Got Wrong & What I Corrected

1. **Optional JSON Schema fields silently broke local structured outputs:**
   The initial `RawInvoiceExtraction` Pydantic model set `default=None` on every nullable field, so `model_json_schema()` omitted them from `"required"`. Cloud Gemini still populated every key (`80/80`), completely masking the bug. Benchmarking an on-premise model (`qwen2.5:7b` via Ollama) exposed it immediately: Ollama's JSON Schema grammar skipped optional keys, causing `supplier_name`, `total`, and `tax_amount` to come back `None` on all 10 invoices (`52.5%` overall). Changing those fields to required-but-nullable (`Field(...)` with `T | None`) lifted local `qwen2.5:7b` accuracy from **52.5% to 93.8% (75/80)** with **10/10** on `invoice_date`, `currency`, `total`, `tax_amount`, and `line_items`.

2. **Cloud model availability vs. cost control:**
   The initial default `gemini-4-hydrogen` hit transient HTTP 503 high-demand spikes during evaluation. Switching via environment config to `gemini-3.5-flash-lite` achieved **80/80 (100.0%)** accuracy and exact rejection reasons at **$0.000863/document** (~5x cheaper), while also illustrating cloud latency variance (1s–101s under load) compared to steady ~12.7s air-gapped inference on an Apple M4.

3. **Linting & defensive date validation:**
   Ruff flagged `B008` (`Depends(...)` in FastAPI parameter defaults) and verbose `Decimal("0")` constructors; I refactored routes to `Annotated[..., Depends(...)]` and cleaned up all 17 lint items. I also kept a deterministic raw-date calendar cross-check in `app/validator.py` so even if an LLM attempts to coerce `31/02/2026` to `2026-02-28`, backend validation still rejects it with `invoice_date = null`.

## Cloud vs. On-Premise Benchmark (`samples_v0.1`)

- **`gemini-3.5-flash-lite`:** `80/80 (100.0%)`, `$0.000863/doc` (`$0.008631` total).
- **`qwen2.5:7b` (local Ollama, Apple M4):** `75/80 (93.8%)`, `$0.00` external API cost, 100% air-gapped. The 3 remaining field misses were small-model label quirks (`Reference:` as `invoice_number` on `invoice_02`, and unlabelled top-line supplier headers on `invoice_04`/`invoice_10`).

## What I Would Do With Two More Days

- **Reliability & routing:** Add automatic provider/model fallback (`gemini-3.5-flash-lite` → `gemini-4-hydrogen` → on-prem vLLM) on 503/timeouts, plus idempotency keys (`(supplier_name, invoice_number)` or content hash) to prevent duplicate ingestion.
- **Ingestion & ERP integration:** Add PDF/image OCR preprocessing, per-line `quantity * unit_price == amount` checks with configurable rounding tolerance, an async queue for batch uploads, and a review queue / ERP webhook for accepted vs. rejected invoices.
- **Observability & evals:** Version prompts and schemas per database row, expand the evaluation suite to 100+ invoices (Arabic/French/English, multi-page tables, credit notes, VAT-inclusive totals), and gate CI with `app.eval --fail-under 0.98`.
