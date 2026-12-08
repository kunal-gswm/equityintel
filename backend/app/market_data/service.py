"""Domain services for historical daily OHLCV ingestion and queries."""

from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.market_data.adapter import NseBhavcopyAdapter, ProviderFetchError, ProviderParseError
from app.market_data.models import MarketObservation
from app.market_data.schemas import (
    AdjustmentPolicy,
    IngestionStatusItem,
    MarketBarRead,
    MarketDataIngestRequest,
    MarketDataIngestResponse,
    MarketOhlcvQueryResponse,
)
from app.provenance import service as provenance_service
from app.provenance.models import DataSource, SourceRetrieval
from app.provenance.schemas import NormalizedRecordCreate, RawPayloadCreate, SourceRetrievalCreate
from app.securities.models import Security
from app.securities.service import (
    ConflictError,
    DomainError,
    NotFoundError,
    ValidationDomainError,
)


class UpstreamProviderError(DomainError):
    """Raised when the upstream market-data provider fails."""


def _record_failed_retrieval(
    db: Session,
    payload: MarketDataIngestRequest,
    error_detail: str,
    raw_csv: str | None = None,
) -> None:
    raw_payload = (
        RawPayloadCreate(content_type="text/csv", raw_content=raw_csv)
        if raw_csv is not None
        else None
    )
    provenance_service.record_retrieval(
        db,
        SourceRetrievalCreate(
            data_source_id=payload.data_source_id,
            security_id=payload.security_id,
            published_at=payload.published_at,
            retrieval_status="failed",
            source_reference=payload.source_reference,
            error_detail=error_detail,
            raw_payload=raw_payload,
        ),
    )


def ingest_daily_ohlcv(
    db: Session,
    payload: MarketDataIngestRequest,
    adapter: NseBhavcopyAdapter | None = None,
) -> MarketDataIngestResponse:
    """Ingest unadjusted daily OHLCV bars for an NSE security with T06 provenance."""
    security = db.get(Security, payload.security_id)
    if security is None:
        raise NotFoundError(f"security {payload.security_id} not found")
    if security.exchange != "NSE":
        raise ValidationDomainError(
            "selected NSE Bhavcopy provider only supports exchange='NSE' securities"
        )

    source = provenance_service.get_data_source(db, payload.data_source_id)
    if source.licensing_status == "prohibited":
        raise ValidationDomainError(
            f"cannot ingest from prohibited data source '{source.provider_name}'"
        )

    resolved_adapter = adapter or NseBhavcopyAdapter()
    raw_csv = payload.raw_csv
    if raw_csv is None:
        assert payload.source_reference is not None
        try:
            raw_csv = resolved_adapter.fetch_csv(payload.source_reference)
        except ProviderFetchError as exc:
            _record_failed_retrieval(db, payload, str(exc))
            raise UpstreamProviderError(str(exc)) from exc

    try:
        parsed_bars, duplicate_rows, warnings = resolved_adapter.parse_csv(
            raw_csv=raw_csv,
            target_symbol=security.symbol,
            target_series=security.series or None,
        )
    except ProviderParseError as exc:
        _record_failed_retrieval(db, payload, str(exc), raw_csv=raw_csv)
        raise ValidationDomainError(str(exc)) from exc

    in_range_bars = [
        bar for bar in parsed_bars if payload.start_date <= bar.trading_date <= payload.end_date
    ]
    if not in_range_bars:
        warnings.append(
            f"no bars matched {security.symbol} in [{payload.start_date}, {payload.end_date}]"
        )

    retrieval_read = provenance_service.record_retrieval(
        db,
        SourceRetrievalCreate(
            data_source_id=payload.data_source_id,
            security_id=payload.security_id,
            retrieved_at=payload.retrieved_at,
            published_at=payload.published_at,
            retrieval_status="succeeded",
            source_reference=payload.source_reference,
            metadata_json={
                "start_date": payload.start_date.isoformat(),
                "end_date": payload.end_date.isoformat(),
                "matched_bars": len(in_range_bars),
                "duplicate_rows_in_payload": duplicate_rows,
            },
            raw_payload=RawPayloadCreate(content_type="text/csv", raw_content=raw_csv),
        ),
        commit=False,
    )
    assert retrieval_read.raw_payload_id is not None

    norm_status = "stale" if retrieval_read.is_stale else "normalized"
    if retrieval_read.is_stale:
        warnings.append("retrieval is stale relative to expected_freshness_hours")

    norm_record = provenance_service.create_normalized_record(
        db,
        NormalizedRecordCreate(
            data_source_id=payload.data_source_id,
            retrieval_id=retrieval_read.id,
            raw_payload_id=retrieval_read.raw_payload_id,
            security_id=payload.security_id,
            record_domain="market_price",
            transformation_id="nse_eod_ohlcv.v1",
            normalization_status=norm_status,
            normalized_data_json={
                "symbol": security.symbol,
                "currency": "INR",
                "price_unit": "INR_PER_SHARE",
                "adjustment_policy": "unadjusted",
                "bar_count": len(in_range_bars),
            },
            notes="; ".join(warnings) if warnings else None,
        ),
        commit=False,
    )

    existing_dates = set(
        db.scalars(
            select(MarketObservation.trading_date).where(
                MarketObservation.security_id == security.id,
                MarketObservation.data_source_id == source.id,
                MarketObservation.adjustment_policy == "unadjusted",
                MarketObservation.trading_date >= payload.start_date,
                MarketObservation.trading_date <= payload.end_date,
            )
        ).all()
    )

    inserted = 0
    skipped = 0
    for bar in in_range_bars:
        if bar.trading_date in existing_dates:
            skipped += 1
            continue
        db.add(
            MarketObservation(
                security_id=security.id,
                data_source_id=source.id,
                retrieval_id=retrieval_read.id,
                normalized_record_id=norm_record.id,
                trading_date=bar.trading_date,
                open=bar.open,
                high=bar.high,
                low=bar.low,
                close=bar.close,
                volume=bar.volume,
                currency="INR",
                price_unit="INR_PER_SHARE",
                adjustment_policy="unadjusted",
                retrieved_at=retrieval_read.retrieved_at,
            )
        )
        inserted += 1

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(
            "market observation persistence failed due to integrity conflict"
        ) from exc
    except Exception:
        db.rollback()
        raise

    return MarketDataIngestResponse(
        retrieval_id=retrieval_read.id,
        raw_payload_id=retrieval_read.raw_payload_id,
        normalized_record_id=norm_record.id,
        security_id=security.id,
        data_source_id=source.id,
        retrieval_status=retrieval_read.retrieval_status,
        freshness_status=retrieval_read.freshness_status,
        is_stale=retrieval_read.is_stale,
        inserted_bars=inserted,
        skipped_existing_bars=skipped,
        duplicate_rows_in_payload=duplicate_rows,
        warnings=warnings,
    )


def query_ohlcv(
    db: Session,
    security_id: UUID,
    start_date: date,
    end_date: date,
    adjustment_policy: AdjustmentPolicy = "unadjusted",
    data_source_id: UUID | None = None,
) -> MarketOhlcvQueryResponse:
    """Query daily OHLCV bars for a security and date range without fabricating gaps."""
    if end_date < start_date:
        raise ValidationDomainError("end_date cannot precede start_date")

    security = db.get(Security, security_id)
    if security is None:
        raise NotFoundError(f"security {security_id} not found")

    stmt = (
        select(MarketObservation)
        .where(
            MarketObservation.security_id == security_id,
            MarketObservation.trading_date >= start_date,
            MarketObservation.trading_date <= end_date,
            MarketObservation.adjustment_policy == adjustment_policy,
        )
        .order_by(MarketObservation.trading_date.asc(), MarketObservation.data_source_id.asc())
    )
    if data_source_id is not None:
        stmt = stmt.where(MarketObservation.data_source_id == data_source_id)

    rows = list(db.scalars(stmt).all())

    observed_dates = {row.trading_date for row in rows}
    unobserved_weekdays: list[date] = []
    cursor = start_date
    while cursor <= end_date:
        if cursor.weekday() < 5 and cursor not in observed_dates:
            unobserved_weekdays.append(cursor)
        cursor += timedelta(days=1)

    warnings: list[str] = []
    if unobserved_weekdays:
        warnings.append(
            f"{len(unobserved_weekdays)} weekday(s) have no stored observation "
            "(may include exchange holidays, suspensions, or missing data; "
            "holiday calendar not applied and values not interpolated)"
        )

    return MarketOhlcvQueryResponse(
        security_id=security_id,
        data_source_id=data_source_id,
        start_date=start_date,
        end_date=end_date,
        currency="INR",
        price_unit="INR_PER_SHARE",
        adjustment_policy=adjustment_policy,
        observed_sessions=len(observed_dates),
        holiday_calendar_applied=False,
        unobserved_weekdays=unobserved_weekdays,
        bars=[MarketBarRead.model_validate(r) for r in rows],
        warnings=warnings,
    )


def list_ingestion_status(
    db: Session,
    security_id: UUID | None = None,
    data_source_id: UUID | None = None,
    as_of: datetime | None = None,
) -> list[IngestionStatusItem]:
    """Inspect market-data ingestion retrievals, errors, and staleness."""
    stmt = (
        select(SourceRetrieval)
        .join(DataSource, SourceRetrieval.data_source_id == DataSource.id)
        .options(joinedload(SourceRetrieval.data_source))
        .where(DataSource.source_type == "MARKET_DATA")
        .order_by(SourceRetrieval.retrieved_at.desc())
    )
    if security_id is not None:
        stmt = stmt.where(SourceRetrieval.security_id == security_id)
    if data_source_id is not None:
        stmt = stmt.where(SourceRetrieval.data_source_id == data_source_id)

    retrievals = db.scalars(stmt).unique().all()
    now_ref = as_of or datetime.now(UTC)
    items: list[IngestionStatusItem] = []
    for ret in retrievals:
        meta = ret.metadata_json or {}
        if (
            meta.get("derived_operation")
            or meta.get("operation") == "corporate_action_registration"
        ):
            continue
        is_stale, freshness_status = provenance_service.evaluate_freshness(
            ret, ret.data_source, as_of=now_ref
        )
        items.append(
            IngestionStatusItem(
                retrieval_id=ret.id,
                data_source_id=ret.data_source_id,
                security_id=ret.security_id,
                retrieval_status=ret.retrieval_status,  # type: ignore[arg-type]
                freshness_status=freshness_status,
                is_stale=is_stale,
                has_unknown_publication_time=ret.published_at is None,
                source_reference=ret.source_reference,
                error_detail=ret.error_detail,
                retrieved_at=ret.retrieved_at,
                published_at=ret.published_at,
            )
        )
    return items
