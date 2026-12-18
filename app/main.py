from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Literal
from uuid import UUID

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request, status

from app.config import get_settings
from app.db import InvoiceRepository
from app.extractor import ExtractionError, Extractor, build_extractor
from app.schemas import InvoiceCreateRequest, InvoiceResponse
from app.validator import validate_invoice

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    repo = InvoiceRepository(settings.database_url)
    repo.open()
    repo.run_migrations()

    app.state.settings = settings
    app.state.repo = repo
    app.state.extractor = build_extractor(settings)
    try:
        yield
    finally:
        repo.close()


app = FastAPI(
    title="Supplier Invoice Intake Service",
    version="0.1.0",
    lifespan=lifespan,
)


def get_repository(request: Request) -> InvoiceRepository:
    return request.app.state.repo


def get_extractor(request: Request) -> Extractor:
    return request.app.state.extractor


@app.get("/health")
def health(
    repo: Annotated[InvoiceRepository, Depends(get_repository)],
) -> dict[str, str]:
    if not repo.healthcheck():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database connection failed.",
        )
    return {"status": "ok", "database": "ok"}


@app.post("/invoices", response_model=InvoiceResponse, status_code=status.HTTP_201_CREATED)
def create_invoice(
    payload: InvoiceCreateRequest,
    repo: Annotated[InvoiceRepository, Depends(get_repository)],
    extractor: Annotated[Extractor, Depends(get_extractor)],
) -> InvoiceResponse:
    try:
        extraction_result = extractor.extract(payload.text)
    except ExtractionError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    validated = validate_invoice(extraction_result.extraction)
    try:
        return repo.save_invoice(
            raw_text=payload.text,
            source_filename=payload.source_filename,
            validated=validated,
            meta=extraction_result.meta,
        )
    except psycopg.Error as exc:
        logger.exception("Failed to persist invoice in PostgreSQL")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Failed to persist invoice record.",
        ) from exc


@app.get("/invoices/{invoice_id}", response_model=InvoiceResponse)
def get_invoice(
    invoice_id: UUID,
    repo: Annotated[InvoiceRepository, Depends(get_repository)],
) -> InvoiceResponse:
    record = repo.get_invoice(invoice_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invoice not found.",
        )
    return record


@app.get("/invoices", response_model=list[InvoiceResponse])
def list_invoices(
    repo: Annotated[InvoiceRepository, Depends(get_repository)],
    invoice_status: Annotated[
        Literal["accepted", "rejected"] | None, Query(alias="status")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[InvoiceResponse]:
    return repo.list_invoices(status=invoice_status, limit=limit)
