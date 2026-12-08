"""Domain services for financial reporting periods and statement line items."""

from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.financials.models import FinancialLineItem, FinancialPeriod
from app.financials.schemas import (
    FinancialLineItemBatchCreate,
    FinancialLineItemQueryEntry,
    FinancialLineItemRead,
    FinancialPeriodCreate,
    FinancialPeriodDetailRead,
    FinancialPeriodRead,
    ReportingBasis,
    StatementType,
)
from app.provenance.models import DataSource, NormalizedRecord, SourceRetrieval
from app.securities.models import Company
from app.securities.service import ConflictError, NotFoundError, ValidationDomainError


def _validate_provenance_chain(
    db: Session,
    data_source_id: UUID,
    retrieval_id: UUID,
    normalized_record_id: UUID,
) -> None:
    source = db.get(DataSource, data_source_id)
    if source is None:
        raise NotFoundError(f"data source {data_source_id} not found")
    if source.licensing_status == "prohibited":
        raise ValidationDomainError(
            f"cannot link financial data to prohibited source '{source.provider_name}'"
        )

    retrieval = db.get(SourceRetrieval, retrieval_id)
    if retrieval is None:
        raise NotFoundError(f"retrieval {retrieval_id} not found")
    if retrieval.data_source_id != source.id:
        raise ValidationDomainError(
            "provenance mismatch: retrieval does not belong to the specified data_source_id"
        )
    if retrieval.retrieval_status == "failed":
        raise ValidationDomainError(
            "cannot link financial data to a failed source retrieval"
        )

    norm_record = db.get(NormalizedRecord, normalized_record_id)
    if norm_record is None:
        raise NotFoundError(f"normalized record {normalized_record_id} not found")
    if norm_record.retrieval_id != retrieval.id or norm_record.data_source_id != source.id:
        raise ValidationDomainError(
            "provenance mismatch: normalized_record does not match retrieval/data_source"
        )


def to_period_read(period: FinancialPeriod) -> FinancialPeriodRead:
    """Serialize FinancialPeriod with explicit unknown-publication flag."""
    return FinancialPeriodRead(
        id=period.id,
        company_id=period.company_id,
        period_start=period.period_start,
        period_end=period.period_end,
        fiscal_year=period.fiscal_year,
        reporting_frequency=period.reporting_frequency,  # type: ignore[arg-type]
        reporting_basis=period.reporting_basis,  # type: ignore[arg-type]
        published_at=period.published_at,
        has_unknown_publication_time=period.published_at is None,
        currency=period.currency,
        filing_reference=period.filing_reference,
        data_source_id=period.data_source_id,
        retrieval_id=period.retrieval_id,
        normalized_record_id=period.normalized_record_id,
        created_at=period.created_at,
        updated_at=period.updated_at,
    )


def create_financial_period(
    db: Session,
    payload: FinancialPeriodCreate,
) -> FinancialPeriod:
    """Create a financial reporting period after validating company and T06 provenance."""
    if db.get(Company, payload.company_id) is None:
        raise NotFoundError(f"company {payload.company_id} not found")

    _validate_provenance_chain(
        db,
        data_source_id=payload.data_source_id,
        retrieval_id=payload.retrieval_id,
        normalized_record_id=payload.normalized_record_id,
    )

    period = FinancialPeriod(
        company_id=payload.company_id,
        period_start=payload.period_start,
        period_end=payload.period_end,
        fiscal_year=payload.fiscal_year,
        reporting_frequency=payload.reporting_frequency,
        reporting_basis=payload.reporting_basis,
        published_at=payload.published_at,
        currency=payload.currency,
        filing_reference=payload.filing_reference,
        data_source_id=payload.data_source_id,
        retrieval_id=payload.retrieval_id,
        normalized_record_id=payload.normalized_record_id,
    )
    db.add(period)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(
            "financial period already exists for company, period_end, "
            "reporting_frequency, and reporting_basis"
        ) from exc
    db.refresh(period)
    return period


def list_financial_periods(db: Session, company_id: UUID) -> list[FinancialPeriod]:
    """List reporting periods for a company ordered by period_end descending."""
    if db.get(Company, company_id) is None:
        raise NotFoundError(f"company {company_id} not found")
    stmt = (
        select(FinancialPeriod)
        .where(FinancialPeriod.company_id == company_id)
        .order_by(FinancialPeriod.period_end.desc(), FinancialPeriod.reporting_basis.asc())
    )
    return list(db.scalars(stmt).all())


def get_financial_period_detail(
    db: Session,
    period_id: UUID,
) -> FinancialPeriodDetailRead:
    """Return a reporting period with all attached statement line items."""
    stmt = (
        select(FinancialPeriod)
        .options(joinedload(FinancialPeriod.line_items))
        .where(FinancialPeriod.id == period_id)
    )
    period = db.scalars(stmt).unique().one_or_none()
    if period is None:
        raise NotFoundError(f"financial period {period_id} not found")

    base = to_period_read(period)
    return FinancialPeriodDetailRead(
        **base.model_dump(),
        line_items=[FinancialLineItemRead.model_validate(item) for item in period.line_items],
    )


def add_line_items(
    db: Session,
    period_id: UUID,
    payload: FinancialLineItemBatchCreate,
) -> list[FinancialLineItem]:
    """Atomically attach statement line items to a reporting period."""
    period = db.get(FinancialPeriod, period_id)
    if period is None:
        raise NotFoundError(f"financial period {period_id} not found")

    created: list[FinancialLineItem] = []
    for item in payload.items:
        ds_id = item.data_source_id or period.data_source_id
        ret_id = item.retrieval_id or period.retrieval_id
        norm_id = item.normalized_record_id or period.normalized_record_id

        if item.data_source_id is not None:
            _validate_provenance_chain(db, ds_id, ret_id, norm_id)

        line = FinancialLineItem(
            financial_period_id=period.id,
            statement_type=item.statement_type,
            metric_key=item.metric_key,
            original_label=item.original_label,
            reported_value=item.reported_value,
            unit=item.unit,
            original_value_text=item.original_value_text,
            original_unit=item.original_unit,
            data_source_id=ds_id,
            retrieval_id=ret_id,
            normalized_record_id=norm_id,
            notes=item.notes,
        )
        db.add(line)
        created.append(line)

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(
            "duplicate metric_key within the same financial period and statement_type"
        ) from exc

    for line in created:
        db.refresh(line)
    return created


def query_line_items(
    db: Session,
    company_id: UUID,
    start_date: date | None = None,
    end_date: date | None = None,
    statement_type: StatementType | None = None,
    reporting_basis: ReportingBasis | None = None,
    metric_key: str | None = None,
) -> list[FinancialLineItemQueryEntry]:
    """Query statement line items for a company with optional date, statement, and basis filters."""
    if start_date and end_date and end_date < start_date:
        raise ValidationDomainError("end_date cannot precede start_date")
    if db.get(Company, company_id) is None:
        raise NotFoundError(f"company {company_id} not found")

    stmt = (
        select(FinancialLineItem, FinancialPeriod)
        .join(FinancialPeriod, FinancialLineItem.financial_period_id == FinancialPeriod.id)
        .where(FinancialPeriod.company_id == company_id)
        .order_by(
            FinancialPeriod.period_end.asc(),
            FinancialPeriod.reporting_basis.asc(),
            FinancialLineItem.statement_type.asc(),
            FinancialLineItem.metric_key.asc(),
        )
    )
    if start_date is not None:
        stmt = stmt.where(FinancialPeriod.period_end >= start_date)
    if end_date is not None:
        stmt = stmt.where(FinancialPeriod.period_end <= end_date)
    if statement_type is not None:
        stmt = stmt.where(FinancialLineItem.statement_type == statement_type)
    if reporting_basis is not None:
        stmt = stmt.where(FinancialPeriod.reporting_basis == reporting_basis)
    if metric_key is not None:
        stmt = stmt.where(FinancialLineItem.metric_key == metric_key)

    rows = db.execute(stmt).all()
    return [
        FinancialLineItemQueryEntry(
            period_id=period.id,
            company_id=period.company_id,
            period_start=period.period_start,
            period_end=period.period_end,
            fiscal_year=period.fiscal_year,
            reporting_frequency=period.reporting_frequency,  # type: ignore[arg-type]
            reporting_basis=period.reporting_basis,  # type: ignore[arg-type]
            published_at=period.published_at,
            currency=period.currency,
            line_item=FinancialLineItemRead.model_validate(item),
        )
        for item, period in rows
    ]
