# Agent Session & Prompt Log

Summary of the spec-driven workflow and prompts used with the coding agent to design, build, test, and benchmark this service.

## Phase 1 — Requirements Analysis & Planning
- **Prompt 1:** Asked the agent to read the assignment brief (`Cognivra_AIX_Practical_Test_AI_Native_Engineer_v0.1.pdf`) and inspect all 10 sample invoices + `expected.json` + `README.txt` to identify edge cases and plan the approach before writing any code.
- **Key decisions made:**
  - Stack: Python 3.12, FastAPI, Pydantic v2, PostgreSQL 16 (`psycopg` v3), `uv`, Docker Compose.
  - Repo hygiene: isolated git repo in `invoice-intake-service/` so the confidential brief PDF stays outside version control.
  - Strict separation of concerns: LLM extracts verbatim; pure Python (`Decimal`) handles all validation and normalization.

## Phase 2 — On-Premise & Cloud Architecture Alignment
- **Prompt 2:** Shared the Cognivra AIX job description and asked whether a small local open-source model was better for on-premise deployment.
- **Decision:** Adopted a pluggable `Extractor` protocol supporting both Google Gemini (`google-genai` Interactions API, `store=False`) as the zero-friction default and an OpenAI-compatible `local` adapter (`httpx` → `/v1/chat/completions`) that works with both Ollama and vLLM, plus an optional `docker compose --profile onprem` Ollama service.
- **Artifact:** Authored and reviewed `SPEC.md`, then committed it as the root commit (`c879a8e`) before writing application code.

## Phase 3 — Implementation, Testing & Benchmarking
- **Prompt 3:** Instructed the agent to start building and install/benchmark Ollama on Apple M4 alongside Gemini.
- **Execution & corrections:**
  1. Implemented `app/` modules, SQL migration `migrations/001_init.sql`, 14 offline unit/API tests (`pytest`), `Dockerfile`, `docker-compose.yml`, and `Makefile`.
  2. Fixed 17 `ruff` lint findings (including `Annotated[..., Depends(...)]` in FastAPI routes) and verified 14/14 tests inside Docker.
  3. **Gemini live eval:** Hit HTTP 503 high-demand spikes on `gemini-4-hydrogen`; switched via env var to `gemini-3.5-flash-lite` and achieved **80/80 (100.0%)** at **$0.000863/doc**.
  4. **Ollama live eval (`qwen2.5:7b` on M4):** First run scored **42/80 (52.5%)** because `default=None` in `RawInvoiceExtraction` omitted fields from JSON Schema `"required"`. Fixed `app/schemas.py` to require all 8 keys (still nullable), rebuilt, and re-ran — accuracy jumped to **75/80 (93.8%)** at `$0.00` API cost.
