"""API routes for source registry, retrieval logging, and provenance tracing."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.provenance import service
from app.provenance.schemas import (
    DataSourceCreate,
    DataSourceRead,
    NormalizedRecordCreate,
    NormalizedRecordRead,
    ProvenanceTraceRead,
    SourceRetrievalCreate,
    SourceRetrievalRead,
)
from app.securities.service import ConflictError, DomainError, NotFoundError, ValidationDomainError

router = APIRouter(prefix="/api/v1/provenance", tags=["provenance"])

DbSession = Annotated[Session, Depends(get_db)]


def _raise_http(exc: DomainError) -> None:
    if isinstance(exc, NotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, ConflictError):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    if isinstance(exc, ValidationDomainError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/sources", response_model=DataSourceRead, status_code=status.HTTP_201_CREATED)
def create_data_source(payload: DataSourceCreate, db: DbSession) -> DataSourceRead:
    """Register a data source with explicit licensing status."""
    try:
        source = service.create_data_source(db, payload)
    except DomainError as exc:
        _raise_http(exc)
    return DataSourceRead.model_validate(source)


@router.get("/sources", response_model=list[DataSourceRead])
def list_data_sources(db: DbSession) -> list[DataSourceRead]:
    """List registered data sources."""
    return [DataSourceRead.model_validate(s) for s in service.list_data_sources(db)]


@router.get("/sources/{source_id}", response_model=DataSourceRead)
def get_data_source(source_id: UUID, db: DbSession) -> DataSourceRead:
    """Return a single registered data source."""
    try:
        source = service.get_data_source(db, source_id)
    except DomainError as exc:
        _raise_http(exc)
    return DataSourceRead.model_validate(source)


@router.post(
    "/retrievals",
    response_model=SourceRetrievalRead,
    status_code=status.HTTP_201_CREATED,
)
def record_retrieval(payload: SourceRetrievalCreate, db: DbSession) -> SourceRetrievalRead:
    """Record a source retrieval and optional immutable raw payload."""
    try:
        return service.record_retrieval(db, payload)
    except DomainError as exc:
        _raise_http(exc)


@router.get("/retrievals/{retrieval_id}", response_model=SourceRetrievalRead)
def get_retrieval(
    retrieval_id: UUID,
    db: DbSession,
    as_of: Annotated[datetime | None, Query()] = None,
) -> SourceRetrievalRead:
    """Return a retrieval record with freshness and unknown-timestamp flags."""
    try:
        return service.get_retrieval_detail(db, retrieval_id, as_of=as_of)
    except DomainError as exc:
        _raise_http(exc)


@router.post(
    "/records",
    response_model=NormalizedRecordRead,
    status_code=status.HTTP_201_CREATED,
)
def create_normalized_record(
    payload: NormalizedRecordCreate,
    db: DbSession,
) -> NormalizedRecordRead:
    """Create a normalized record linked to its source, retrieval, and raw payload."""
    try:
        record = service.create_normalized_record(db, payload)
    except DomainError as exc:
        _raise_http(exc)
    return NormalizedRecordRead.model_validate(record)


@router.get("/records/{record_id}", response_model=ProvenanceTraceRead)
def get_provenance_trace(
    record_id: UUID,
    db: DbSession,
    as_of: Annotated[datetime | None, Query()] = None,
) -> ProvenanceTraceRead:
    """Return the full provenance chain for a normalized record."""
    try:
        return service.get_provenance_trace(db, record_id, as_of=as_of)
    except DomainError as exc:
        _raise_http(exc)
