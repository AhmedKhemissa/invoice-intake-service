# Agent Session & Prompt Log

Summary of the spec-driven workflow and prompts used with the coding agent to design, build, test, and empirically optimize this service.

## Phase 1 — Requirements Analysis & Planning
- **Prompt 1:** Asked the agent to read the assignment brief (`Cognivra_AIX_Practical_Test_AI_Native_Engineer_v0.1.pdf`) and inspect all 10 sample invoices + `expected.json` + `README.txt` to surface traps and plan the approach before writing any code.
- **Key decisions made:**
  - Stack: Python 3.12, FastAPI, Pydantic v2, PostgreSQL 16 (`psycopg` v3), `uv`, Docker Compose.
  - Repo hygiene: isolated git repo in `invoice-intake-service/` so the confidential brief PDF stays outside version control.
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
  2. Reverting pass 1 to the lean prompt while keeping a single targeted `MissingFieldsVerification` retry (triggered only when a required header comes back `null`, summing token/cost/latency honestly across both passes, covered by new offline unit tests) achieved **80/80 (100.0%)** on `qwen2.5:7b` (14.3s avg, `$0.00` API cost) and **80/80 (100.0%)** on `gemini-3.5-flash-lite` (`$0.000887/doc`).
