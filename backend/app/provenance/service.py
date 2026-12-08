"""Domain services for source registry, retrieval logging, and provenance tracing."""

import hashlib
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.provenance.models import DataSource, NormalizedRecord, RawPayload, SourceRetrieval
from app.provenance.schemas import (
    DataSourceCreate,
    FreshnessStatus,
    NormalizedRecordCreate,
    NormalizedRecordRead,
    ProvenanceTraceRead,
    RawPayloadRead,
    SourceRetrievalCreate,
    SourceRetrievalRead,
)
from app.securities.models import Security
from app.securities.service import ConflictError, NotFoundError, ValidationDomainError


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def compute_sha256(content: str) -> str:
    """Compute SHA-256 hex digest of UTF-8 text."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def evaluate_freshness(
    retrieval: SourceRetrieval,
    data_source: DataSource,
    as_of: datetime | None = None,
) -> tuple[bool, FreshnessStatus]:
    """Return (is_stale, freshness_status) from retrieval age vs. source freshness policy."""
    if retrieval.retrieval_status == "failed":
        return False, "failed"

    if data_source.expected_freshness_hours is None:
        return False, "unknown_schedule"

    reference_time = _as_utc(retrieval.retrieved_at)
    now_utc = _as_utc(as_of or datetime.now(UTC))
    max_age = timedelta(hours=data_source.expected_freshness_hours)
    if now_utc - reference_time > max_age:
        return True, "stale"
    return False, "fresh"


def to_retrieval_read(
    retrieval: SourceRetrieval,
    data_source: DataSource,
    as_of: datetime | None = None,
) -> SourceRetrievalRead:
    """Serialize a SourceRetrieval with computed freshness and publication-time flags."""
    is_stale, freshness_status = evaluate_freshness(retrieval, data_source, as_of=as_of)
    return SourceRetrievalRead(
        id=retrieval.id,
        data_source_id=retrieval.data_source_id,
        security_id=retrieval.security_id,
        retrieved_at=retrieval.retrieved_at,
        published_at=retrieval.published_at,
        retrieval_status=retrieval.retrieval_status,  # type: ignore[arg-type]
        source_reference=retrieval.source_reference,
        payload_checksum=retrieval.payload_checksum,
        error_detail=retrieval.error_detail,
        metadata_json=retrieval.metadata_json,
        created_at=retrieval.created_at,
        has_unknown_publication_time=retrieval.published_at is None,
        is_stale=is_stale,
        freshness_status=freshness_status,
        raw_payload_id=retrieval.raw_payload.id if retrieval.raw_payload else None,
    )


def create_data_source(db: Session, payload: DataSourceCreate) -> DataSource:
    """Register a data source/provider with explicit licensing metadata."""
    source = DataSource(
        provider_name=payload.provider_name,
        source_type=payload.source_type,
        reference_url=payload.reference_url,
        licensing_status=payload.licensing_status,
        terms_reference=payload.terms_reference,
        description=payload.description,
        expected_freshness_hours=payload.expected_freshness_hours,
        is_active=payload.is_active,
    )
    db.add(source)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(
            f"data source with provider_name '{payload.provider_name}' already exists"
        ) from exc
    db.refresh(source)
    return source


def list_data_sources(db: Session) -> list[DataSource]:
    """Return all registered data sources ordered by provider name."""
    return list(db.scalars(select(DataSource).order_by(DataSource.provider_name.asc())).all())


def get_data_source(db: Session, source_id: UUID) -> DataSource:
    """Return a single data source by ID."""
    source = db.get(DataSource, source_id)
    if source is None:
        raise NotFoundError(f"data source {source_id} not found")
    return source


def record_retrieval(
    db: Session,
    payload: SourceRetrievalCreate,
    commit: bool = True,
) -> SourceRetrievalRead:
    """Record a retrieval attempt and optional immutable raw payload."""
    source = db.get(DataSource, payload.data_source_id)
    if source is None:
        raise NotFoundError(f"data source {payload.data_source_id} not found")

    if source.licensing_status == "prohibited" and payload.retrieval_status != "failed":
        raise ValidationDomainError(
            f"cannot record '{payload.retrieval_status}' retrieval for prohibited source "
            f"'{source.provider_name}'"
        )

    if payload.security_id is not None and db.get(Security, payload.security_id) is None:
        raise NotFoundError(f"security {payload.security_id} not found")

    computed_checksum: str | None = None
    if payload.raw_payload is not None:
        computed_checksum = compute_sha256(payload.raw_payload.raw_content)
        if (
            payload.raw_payload.expected_checksum is not None
            and payload.raw_payload.expected_checksum != computed_checksum
        ):
            raise ValidationDomainError(
                "raw_payload expected_checksum does not match computed SHA-256 digest"
            )

    retrieval = SourceRetrieval(
        data_source_id=payload.data_source_id,
        security_id=payload.security_id,
        retrieved_at=payload.retrieved_at or datetime.now(UTC),
        published_at=payload.published_at,
        retrieval_status=payload.retrieval_status,
        source_reference=payload.source_reference,
        payload_checksum=computed_checksum,
        error_detail=payload.error_detail,
        metadata_json=payload.metadata_json,
    )
    db.add(retrieval)
    db.flush()

    raw: RawPayload | None = None
    if payload.raw_payload is not None and computed_checksum is not None:
        raw = RawPayload(
            retrieval_id=retrieval.id,
            content_type=payload.raw_payload.content_type,
            raw_content=payload.raw_payload.raw_content,
            payload_checksum=computed_checksum,
            byte_size=len(payload.raw_payload.raw_content.encode("utf-8")),
        )
        db.add(raw)
        db.flush()

    if commit:
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise ConflictError("retrieval violates database integrity constraints") from exc
        return get_retrieval_detail(db, retrieval.id)

    retrieval.raw_payload = raw
    return to_retrieval_read(retrieval, source)


def get_retrieval_detail(
    db: Session,
    retrieval_id: UUID,
    as_of: datetime | None = None,
) -> SourceRetrievalRead:
    """Return a retrieval record with freshness and raw payload metadata."""
    stmt = (
        select(SourceRetrieval)
        .options(
            joinedload(SourceRetrieval.data_source),
            joinedload(SourceRetrieval.raw_payload),
        )
        .where(SourceRetrieval.id == retrieval_id)
    )
    retrieval = db.scalars(stmt).unique().one_or_none()
    if retrieval is None:
        raise NotFoundError(f"retrieval {retrieval_id} not found")
    return to_retrieval_read(retrieval, retrieval.data_source, as_of=as_of)


def create_normalized_record(
    db: Session,
    payload: NormalizedRecordCreate,
    commit: bool = True,
) -> NormalizedRecord:
    """Create a normalized record after validating its provenance chain."""
    source = db.get(DataSource, payload.data_source_id)
    if source is None:
        raise NotFoundError(f"data source {payload.data_source_id} not found")

    retrieval = db.get(SourceRetrieval, payload.retrieval_id)
    if retrieval is None:
        raise NotFoundError(f"retrieval {payload.retrieval_id} not found")

    raw_payload = db.get(RawPayload, payload.raw_payload_id)
    if raw_payload is None:
        raise NotFoundError(f"raw payload {payload.raw_payload_id} not found")

    if retrieval.data_source_id != source.id:
        raise ValidationDomainError(
            "provenance mismatch: retrieval does not belong to the specified data_source_id"
        )
    if raw_payload.retrieval_id != retrieval.id:
        raise ValidationDomainError(
            "provenance mismatch: raw_payload does not belong to the specified retrieval_id"
        )
    if retrieval.retrieval_status == "failed" and payload.normalization_status == "normalized":
        raise ValidationDomainError(
            "cannot mark record as 'normalized' when underlying retrieval failed"
        )
    if payload.security_id is not None and db.get(Security, payload.security_id) is None:
        raise NotFoundError(f"security {payload.security_id} not found")

    record = NormalizedRecord(
        data_source_id=payload.data_source_id,
        retrieval_id=payload.retrieval_id,
        raw_payload_id=payload.raw_payload_id,
        security_id=payload.security_id,
        record_domain=payload.record_domain,
        transformation_id=payload.transformation_id,
        transformed_at=payload.transformed_at or datetime.now(UTC),
        normalization_status=payload.normalization_status,
        normalized_data_json=payload.normalized_data_json,
        notes=payload.notes,
    )
    db.add(record)
    db.flush()
    if commit:
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise ConflictError(
                "normalized record violates database integrity constraints"
            ) from exc
        db.refresh(record)
    return record


def get_provenance_trace(
    db: Session,
    record_id: UUID,
    as_of: datetime | None = None,
) -> ProvenanceTraceRead:
    """Return full provenance trace from normalized record back to source and raw payload."""
    stmt = (
        select(NormalizedRecord)
        .options(
            joinedload(NormalizedRecord.data_source),
            joinedload(NormalizedRecord.retrieval).joinedload(SourceRetrieval.raw_payload),
            joinedload(NormalizedRecord.raw_payload),
        )
        .where(NormalizedRecord.id == record_id)
    )
    record = db.scalars(stmt).unique().one_or_none()
    if record is None:
        raise NotFoundError(f"normalized record {record_id} not found")

    return ProvenanceTraceRead(
        record=NormalizedRecordRead.model_validate(record),
        data_source=record.data_source,  # type: ignore[arg-type]
        retrieval=to_retrieval_read(record.retrieval, record.data_source, as_of=as_of),
        raw_payload=RawPayloadRead.model_validate(record.raw_payload),
    )
