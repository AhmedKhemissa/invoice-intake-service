-- Hardening migration: prevent VARCHAR(10) truncation on malformed rejected currencies,
-- widen NUMERIC precision to avoid overflow on extreme values, and persist cached_tokens
-- so POST and GET responses stay identical.

ALTER TABLE invoices
    ALTER COLUMN currency TYPE TEXT,
    ALTER COLUMN total TYPE NUMERIC(20, 2),
    ALTER COLUMN tax_amount TYPE NUMERIC(20, 2),
    ADD COLUMN IF NOT EXISTS cached_tokens INTEGER NOT NULL DEFAULT 0;

ALTER TABLE invoice_line_items
    ALTER COLUMN quantity TYPE NUMERIC(20, 4),
    ALTER COLUMN unit_price TYPE NUMERIC(20, 2),
    ALTER COLUMN amount TYPE NUMERIC(20, 2);
