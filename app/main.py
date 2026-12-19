from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Literal
from uuid import UUID

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.db import InvoiceRepository
from app.extractor import ExtractionError, Extractor, build_extractor
from app.schemas import InvoiceCreateRequest, InvoiceResponse
from app.validator import validate_invoice

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    repo = InvoiceRepository(settings.database_url)
    repo.open()
    repo.run_migrations()
    extractor = build_extractor(settings)

    app.state.settings = settings
    app.state.repo = repo
    app.state.extractor = extractor
    logger.info(
        "Service ready (provider=%s, model=%s)",
        settings.llm_provider,
        settings.gemini_model if settings.llm_provider == "gemini" else settings.local_llm_model,
    )
    try:
        yield
    finally:
        extractor.close()
        repo.close()


app = FastAPI(
    title="Supplier Invoice Intake Service",
    version="0.1.0",
    lifespan=lifespan,
)


@app.exception_handler(psycopg.Error)
def handle_database_error(_request: Request, exc: psycopg.Error) -> JSONResponse:
    logger.exception("PostgreSQL error during request", exc_info=exc)
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": "Database temporarily unavailable."},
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
    return repo.save_invoice(
        raw_text=payload.text,
        source_filename=payload.source_filename,
        validated=validated,
        meta=extraction_result.meta,
    )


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
