# Agent Session & Prompt Log

Summary of the spec-driven workflow and prompts used with the coding agent to design, build, test, and empirically optimize this service.

## Phase 1 — Requirements Analysis & Planning
- **Prompt 1:** Asked the agent to read the assignment brief (`Cognivra_AIX_Practical_Test_AI_Native_Engineer_v0.1.pdf`) and inspect all 10 sample invoices + `expected.json` + `README.txt` to surface traps and plan the approach before writing any code.
- **Key decisions made:**
  - Stack: Python 3.12, FastAPI, Pydantic v2, PostgreSQL 16 (`psycopg` v3), `uv`, Docker Compose.
  - Strict separation of concerns: LLM extracts verbatim; pure Python (`Decimal`) handles all validation and normalization.

## Phase 2 — On-Premise & Cloud Architecture Alignment
- **Prompt 2:** Shared the Cognivra AIX job description and asked whether a small local open-source model was better suited for on-premise deployment.
- **Decision:** Adopted a pluggable `Extractor` protocol supporting both Google Gemini (`google-genai` Interactions API, `store=False`) and an OpenAI-compatible `local` adapter (`httpx` → `/v1/chat/completions`) compatible with both Ollama and vLLM, plus an optional `docker compose --profile onprem` Ollama service.
- **Artifact:** Authored and reviewed `SPEC.md`, then committed it as the root commit (`c879a8e`) before writing application code.

## Phase 3 — Implementation, Testing & Initial Benchmarks
- **Prompt 3:** Instructed the agent to start building and install/benchmark Ollama on Apple M4 alongside Gemini.
- **Execution & findings:**
  1. Implemented `app/` modules, SQL migration `migrations/001_init.sql`, offline unit/API tests (`pytest`), `Dockerfile`, `docker-compose.yml`, and `Makefile`.
  2. Resolved 17 `ruff` lint warnings (including `Annotated[..., Depends(...)]`) and verified container health, PostgreSQL migrations, and containerized tests.
  3. **Gemini eval:** Hit HTTP 503 high-demand spikes on `gemini-4-hydrogen`; switched via env var to `gemini-3.5-flash-lite` and achieved **80/80 (100.0%)** at `$0.000863/doc`.
  4. **Ollama eval (`qwen2.5:7b` on M4):** Run 1 scored **42/80 (52.5%)** because `default=None` in `RawInvoiceExtraction` omitted keys from JSON Schema `"required"`. Making all 8 keys required-but-nullable jumped accuracy to **75/80 (93.8%)**.

## Phase 4 — Optimizing Local 7B Extraction to 100%
- **Prompt 4:** Pushed back on stopping at 93.8% for the local model and asked how to improve it, then approved adding a targeted verification retry.
- **Iteration & empirical findings:**
  1. Expanding the pass-1 prompt + schema descriptions (+180 tokens) fixed the 3 missed headers (`invoice_02`, `04`, `10`) but diluted 7B attention on dates and line items (**73/80 = 91.2%**).
  2. Reverting pass 1 to the lean prompt while keeping a single targeted `MissingFieldsVerification` retry (triggered only when a required header comes back `null`, summing token/cost/latency honestly across both passes, covered by new offline unit tests) achieved **80/80 (100.0%)** on `qwen2.5:7b` and **80/80 (100.0%)** on `gemini-3.5-flash-lite`.

## Phase 5 — Red-Team Hardening & Adversarial Stress Testing
- **Prompt 5:** Asked the agent to try to break the service across edge cases and production failure modes.
- **Bugs found & fixed:**
  1. Hardened DB types (`migrations/002_hardening.sql`: `currency TEXT`, `NUMERIC(20, 2/4)`, persisted `cached_tokens`), `NaN`/`Infinity`/overflow guards, NUL-byte & 100k-char payload guards (`422`), `psycopg.Error` → `503` handling, `<invoice_document>` prompt-injection delimiters, and fail-fast retry policy for non-retryable `4xx` responses.
  2. Added `tests/test_edge_cases.py` (expanding offline tests from 16 → **51 passing tests**) and ran a live 12-scenario adversarial + 5x concurrency stress test in Docker (including SQL injection, prompt injection, Arabic/bilingual invoice, leap-year dates, penny mismatch, gibberish text, and 26-char unknown currency).
  3. Caught `qwen2.5:7b` failing leap-year validation on `29/02/2024`; added deterministic unambiguous raw-date recovery in `app/validator.py`, verified `29/02/2024` passes live, and re-verified **80/80 (100.0%)** on both `qwen2.5:7b` (13.8s avg) and `gemini-3.5-flash-lite` (`$0.000895/doc`, 12.3s avg).

## Phase 6 — Final Production & Clean-Slate Audit
- **Prompt 6:** Requested one final production-readiness audit before submission.
- **Fixes verified on a fresh empty-volume boot (`docker compose down -v`):**
  1. Switched `Dockerfile` to non-root `appuser` (catching and fixing a root-owned `/tmp/uv-cache` permission error during clean-slate container testing) and added `restart: unless-stopped` in `docker-compose.yml`.
  2. Added `pg_advisory_xact_lock` around startup migrations, a global `psycopg.Error` → HTTP `503` handler, structured `app.*` logging, a persistent pooled `httpx.Client` for Ollama/vLLM, and aligned the default `GEMINI_MODEL` to `gemini-3.5-flash-lite`.
