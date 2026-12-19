from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.schemas import (
    ExtractionMetadata,
    InvoiceResponse,
    ValidatedInvoice,
    ValidatedLineItem,
)

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"


class InvoiceRepository:
    """PostgreSQL persistence layer using psycopg v3 connection pooling."""

    def __init__(self, database_url: str) -> None:
        self._pool = ConnectionPool(
            conninfo=database_url,
            min_size=1,
            max_size=10,
            open=False,
            kwargs={"row_factory": dict_row},
        )

    def open(self) -> None:
        self._pool.open(wait=True)

    def close(self) -> None:
        self._pool.close()

    def run_migrations(self) -> None:
        migration_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
        with self._pool.connection() as conn, conn.transaction():
            # Serialize DDL across concurrent workers/replicas starting at the same time.
            conn.execute("SELECT pg_advisory_xact_lock(84729103)")
            for sql_file in migration_files:
                sql = sql_file.read_text(encoding="utf-8")
                conn.execute(sql)

    def healthcheck(self) -> bool:
        try:
            with self._pool.connection() as conn:
                row = conn.execute("SELECT 1 AS ok").fetchone()
                return bool(row and row["ok"] == 1)
        except Exception:  # noqa: BLE001
            return False

    def save_invoice(
        self,
        *,
        raw_text: str,
        source_filename: str | None,
        validated: ValidatedInvoice,
        meta: ExtractionMetadata,
    ) -> InvoiceResponse:
        with self._pool.connection() as conn, conn.transaction():
            row = conn.execute(
                """
                    INSERT INTO invoices (
                        source_filename,
                        raw_text,
                        status,
                        rejection_reason,
                        supplier_name,
                        invoice_number,
                        invoice_date,
                        invoice_date_raw,
                        currency,
                        total,
                        tax_amount,
                        provider,
                        model_name,
                        input_tokens,
                        cached_tokens,
                        output_tokens,
                        thought_tokens,
                        cost_usd,
                        latency_ms
                    )
                    VALUES (
                        %(source_filename)s,
                        %(raw_text)s,
                        %(status)s,
                        %(rejection_reason)s,
                        %(supplier_name)s,
                        %(invoice_number)s,
                        %(invoice_date)s,
                        %(invoice_date_raw)s,
                        %(currency)s,
                        %(total)s,
                        %(tax_amount)s,
                        %(provider)s,
                        %(model_name)s,
                        %(input_tokens)s,
                        %(cached_tokens)s,
                        %(output_tokens)s,
                        %(thought_tokens)s,
                        %(cost_usd)s,
                        %(latency_ms)s
                    )
                    RETURNING id, created_at
                    """,
                {
                    "source_filename": source_filename,
                    "raw_text": raw_text,
                    "status": validated.status,
                    "rejection_reason": validated.rejection_reason,
                    "supplier_name": validated.supplier_name,
                    "invoice_number": validated.invoice_number,
                    "invoice_date": validated.invoice_date,
                    "invoice_date_raw": validated.invoice_date_raw,
                    "currency": validated.currency,
                    "total": validated.total,
                    "tax_amount": validated.tax_amount,
                    "provider": meta.provider,
                    "model_name": meta.model,
                    "input_tokens": meta.input_tokens,
                    "cached_tokens": meta.cached_tokens,
                    "output_tokens": meta.output_tokens,
                    "thought_tokens": meta.thought_tokens,
                    "cost_usd": meta.cost_usd,
                    "latency_ms": meta.latency_ms,
                },
            ).fetchone()
            assert row is not None
            invoice_id: UUID = row["id"]
            created_at = row["created_at"]

            if validated.line_items:
                with conn.cursor() as cur:
                    cur.executemany(
                        """
                            INSERT INTO invoice_line_items (
                                invoice_id,
                                line_index,
                                description,
                                quantity,
                                unit_price,
                                amount
                            )
                            VALUES (%s, %s, %s, %s, %s, %s)
                            """,
                        [
                            (
                                invoice_id,
                                idx,
                                item.description,
                                item.quantity,
                                item.unit_price,
                                item.amount,
                            )
                            for idx, item in enumerate(validated.line_items)
                        ],
                    )

        return InvoiceResponse(
            id=invoice_id,
            status=validated.status,
            rejection_reason=validated.rejection_reason,
            supplier_name=validated.supplier_name,
            invoice_number=validated.invoice_number,
            invoice_date=validated.invoice_date,
            currency=validated.currency,
            total=validated.total,
            tax_amount=validated.tax_amount,
            line_items=validated.line_items,
            meta=meta,
            created_at=created_at,
        )

    def get_invoice(self, invoice_id: UUID) -> InvoiceResponse | None:
        with self._pool.connection() as conn:
            invoice_row = conn.execute(
                "SELECT * FROM invoices WHERE id = %s",
                (invoice_id,),
            ).fetchone()
            if invoice_row is None:
                return None

            item_rows = conn.execute(
                """
                SELECT description, quantity, unit_price, amount
                FROM invoice_line_items
                WHERE invoice_id = %s
                ORDER BY line_index ASC
                """,
                (invoice_id,),
            ).fetchall()

        return self._row_to_response(invoice_row, item_rows)

    def list_invoices(
        self,
        *,
        status: str | None = None,
        limit: int = 50,
    ) -> list[InvoiceResponse]:
        with self._pool.connection() as conn:
            if status is not None:
                invoice_rows = conn.execute(
                    """
                    SELECT * FROM invoices
                    WHERE status = %s
                    ORDER BY created_at DESC
                    LIMIT %s
                    """,
                    (status, limit),
                ).fetchall()
            else:
                invoice_rows = conn.execute(
                    """
                    SELECT * FROM invoices
                    ORDER BY created_at DESC
                    LIMIT %s
                    """,
                    (limit,),
                ).fetchall()

            if not invoice_rows:
                return []

            invoice_ids = [row["id"] for row in invoice_rows]
            item_rows = conn.execute(
                """
                SELECT invoice_id, description, quantity, unit_price, amount
                FROM invoice_line_items
                WHERE invoice_id = ANY(%s)
                ORDER BY invoice_id, line_index ASC
                """,
                (invoice_ids,),
            ).fetchall()

        items_by_invoice: dict[UUID, list[dict[str, Any]]] = {}
        for item_row in item_rows:
            items_by_invoice.setdefault(item_row["invoice_id"], []).append(item_row)

        return [
            self._row_to_response(row, items_by_invoice.get(row["id"], []))
            for row in invoice_rows
        ]

    @staticmethod
    def _row_to_response(
        row: dict[str, Any],
        item_rows: list[dict[str, Any]],
    ) -> InvoiceResponse:
        line_items = [
            ValidatedLineItem(
                description=item["description"],
                quantity=Decimal(item["quantity"]),
                unit_price=Decimal(item["unit_price"]),
                amount=Decimal(item["amount"]),
            )
            for item in item_rows
        ]
        meta = ExtractionMetadata(
            provider=row["provider"],
            model=row["model_name"],
            input_tokens=row["input_tokens"],
            cached_tokens=row.get("cached_tokens", 0),
            output_tokens=row["output_tokens"],
            thought_tokens=row["thought_tokens"],
            cost_usd=Decimal(row["cost_usd"]),
            latency_ms=row["latency_ms"],
        )
        return InvoiceResponse(
            id=row["id"],
            status=row["status"],
            rejection_reason=row["rejection_reason"],
            supplier_name=row["supplier_name"],
            invoice_number=row["invoice_number"],
            invoice_date=row["invoice_date"],
            currency=row["currency"],
            total=Decimal(row["total"]) if row["total"] is not None else None,
            tax_amount=Decimal(row["tax_amount"]) if row["tax_amount"] is not None else None,
            line_items=line_items,
            meta=meta,
            created_at=row["created_at"],
        )
