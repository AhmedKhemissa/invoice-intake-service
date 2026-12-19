# Supplier Invoice Intake Service

A containerized HTTP service that extracts structured fields from supplier invoice text using a pluggable LLM provider (**Google Gemini** by default, or an **on-premise Ollama / vLLM** server), validates the extracted data deterministically with exact `Decimal` arithmetic, persists every result (`accepted` or `rejected`) in PostgreSQL, and evaluates accuracy and cost per document against the 10 sample invoices.

## Deliverables Included
- [SPEC.md](./SPEC.md) — Architecture, contracts, validation rules, and schema authored prior to implementation (root commit `c879a8e`).
- [PROMPTS.md](./PROMPTS.md) — Agent session and prompt history log across design, optimization, and hardening.
- [NOTES.md](./NOTES.md) — Half-page engineering reflection: what the agent got wrong, what was corrected, and a two-day production roadmap.
- [AGENTS.md](./AGENTS.md) — Concise repository map and invariants for fast agent-assisted changes.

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

Both providers were evaluated end-to-end against `POST /invoices` using the exact same extraction prompt, schema, targeted missing-header verification pass, and deterministic validator:

| Provider / Model | Field Accuracy | Accepted / Rejected | Avg Cost / Doc | Avg Latency | Notes |
|---|---:|---:|---:|---:|---|
| `gemini` / `gemini-3.5-flash-lite` | **80/80 (100.0%)** | 7 / 3 (exact) | **$0.000895** | 12.3 s | All 8 fields 10/10; exact rejection reasons |
| `local` / `qwen2.5:7b` (Ollama, Apple M4) | **80/80 (100.0%)** | 7 / 3 (exact) | **$0.000000** API | 13.8 s | 100% air-gapped; steady 9.0s–17.0s latency |
