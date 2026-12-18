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
