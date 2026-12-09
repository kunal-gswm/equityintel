"""Permitted security-master reference ingestion, normalization, and coverage reporting."""

import csv
import io
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from urllib.parse import urljoin
from uuid import UUID

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.provenance.models import DataSource, NormalizedRecord, RawPayload, SourceRetrieval
from app.provenance.service import compute_sha256
from app.securities.models import Company, IsinIssuer, Security, SecuritySymbolHistory
from app.securities.schemas import (
    ExchangeCode,
    SecurityMasterCoverageRead,
    SecurityMasterIngestionError,
    SecurityMasterIngestionReport,
    SecurityMasterIngestRequest,
)
from app.securities.service import NotFoundError, ValidationDomainError
from app.security import validate_public_destination

NSE_EQUITY_LIST_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
DEFAULT_NSE_SOURCE_NAME = "NSE Public Equity Reference List (EQUITY_L.csv)"
DEFAULT_BSE_SOURCE_NAME = "BSE Public Security Reference List"

PERMITTED_REFERENCE_HOSTS: frozenset[str] = frozenset(
    {
        "www.nseindia.com",
        "nseindia.com",
        "archives.nseindia.com",
        "nsearchives.nseindia.com",
        "www.bseindia.com",
        "api.bseindia.com",
    }
)

_ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
_BSE_CODE_RE = re.compile(r"^\d{6}$")
_VALID_STATUSES = frozenset({"ACTIVE", "SUSPENDED", "DELISTED"})
_VALID_TYPES = frozenset({"EQUITY", "PREFERENCE", "REIT", "INVIT", "ETF", "OTHER"})


@dataclass(frozen=True)
class ParsedReferenceRow:
    """Normalized candidate row from a permitted NSE or BSE security reference CSV."""

    row_number: int
    exchange: ExchangeCode
    symbol: str
    company_name: str
    isin: str
    series: str
    bse_security_code: str | None
    security_type: str
    listing_status: str
    listing_date: date | None
    delisting_date: date | None
    currency: str = "INR"


def fetch_reference_csv(
    url: str,
    *,
    client: httpx.Client | None = None,
    max_redirects: int = 3,
    timeout_seconds: float = 20.0,
) -> str:
    """Fetch a permitted NSE/BSE reference CSV over HTTPS/443 with redirect validation."""
    current_url = url
    visited: set[str] = set()
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "text/csv,text/plain,*/*",
    }

    owns_client = client is None
    http_client = client or httpx.Client(timeout=timeout_seconds, follow_redirects=False)
    try:
        for _ in range(max_redirects + 1):
            validate_public_destination(
                current_url,
                allowed_hosts=PERMITTED_REFERENCE_HOSTS,
                require_https=True,
                allowed_ports={443},
            )
            if current_url in visited:
                raise ValidationDomainError("redirect loop detected fetching reference dataset")
            visited.add(current_url)

            response = http_client.get(current_url, headers=headers)
            if response.status_code in {301, 302, 303, 307, 308}:
                location = response.headers.get("location")
                if not location:
                    raise ValidationDomainError("redirect response missing Location header")
                current_url = urljoin(current_url, location)
                continue
            response.raise_for_status()
            return response.text
        raise ValidationDomainError(f"maximum redirects ({max_redirects}) exceeded")
    except ValueError as exc:
        raise ValidationDomainError(str(exc)) from exc
    except httpx.HTTPError as exc:
        raise ValidationDomainError(f"failed to fetch reference dataset: {exc}") from exc
    finally:
        if owns_client:
            http_client.close()


def _clean_text(value: str | None) -> str:
    if not value:
        return ""
    return " ".join(value.strip().split())


def _parse_date(raw: str | None) -> date | None:
    cleaned = _clean_text(raw)
    if not cleaned or cleaned in {"-", "NA", "N/A"}:
        return None
    for fmt in ("%d-%b-%Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"unrecognized date format '{cleaned}'")


def _normalize_listing_status(raw: str | None) -> str:
    cleaned = _clean_text(raw).upper()
    if not cleaned or cleaned in {"ACTIVE", "LISTED"}:
        return "ACTIVE"
    if cleaned in {"SUSPENDED", "SUSPEND"}:
        return "SUSPENDED"
    if cleaned in {"DELISTED", "DELIST"}:
        return "DELISTED"
    return cleaned


def _normalize_security_type(raw: str | None) -> str:
    cleaned = _clean_text(raw).upper()
    if not cleaned or cleaned in {"EQUITY", "EQ", "SHARES"}:
        return "EQUITY"
    return cleaned


def _pick(row: dict[str, str], *keys: str) -> str:
    for key in keys:
        if key in row and row[key] is not None:
            return row[key]
    return ""


def parse_reference_csv(
    csv_content: str,
    exchange: ExchangeCode,
) -> tuple[int, list[ParsedReferenceRow], list[SecurityMasterIngestionError]]:
    """Parse and validate NSE or BSE reference CSV rows without modifying database state."""
    stripped = csv_content.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(stripped))
    if reader.fieldnames is None:
        raise ValidationDomainError("reference CSV is empty or missing header row")

    normalized_fields = [h.strip().upper() for h in reader.fieldnames if h is not None]
    if not normalized_fields:
        raise ValidationDomainError("reference CSV header row is empty")

    valid_rows: list[ParsedReferenceRow] = []
    errors: list[SecurityMasterIngestionError] = []
    total_rows = 0

    for idx, raw_row in enumerate(reader, start=2):
        total_rows += 1
        row = {
            (k.strip().upper() if k is not None else ""): (v.strip() if v is not None else "")
            for k, v in raw_row.items()
        }

        if exchange == "NSE":
            symbol = _clean_text(_pick(row, "SYMBOL")).upper()
            company_name = _clean_text(_pick(row, "NAME OF COMPANY", "COMPANY NAME", "ISSUER NAME"))
            series = _clean_text(_pick(row, "SERIES")).upper()
            isin = _clean_text(_pick(row, "ISIN NUMBER", "ISIN", "ISIN NO")).upper()
            bse_code: str | None = None
            raw_list_date = _pick(row, "DATE OF LISTING", "LISTING DATE")
            raw_delist_date = _pick(row, "DELISTING DATE")
            status = _normalize_listing_status(_pick(row, "STATUS", "LISTING STATUS"))
            sec_type = _normalize_security_type(_pick(row, "SECURITY TYPE"))
        else:
            symbol = _clean_text(_pick(row, "SECURITY ID", "SYMBOL", "SCRIP ID")).upper()
            company_name = _clean_text(
                _pick(row, "ISSUER NAME", "SECURITY NAME", "NAME OF COMPANY")
            )
            series = _clean_text(_pick(row, "GROUP", "SERIES")).upper()
            isin = _clean_text(_pick(row, "ISIN NO", "ISIN", "ISIN NUMBER")).upper()
            raw_bse = _clean_text(
                _pick(row, "SECURITY CODE", "BSE CODE", "BSE_SECURITY_CODE", "SCRIP CODE")
            )
            bse_code = raw_bse or None
            raw_list_date = _pick(row, "LISTING DATE", "DATE OF LISTING")
            raw_delist_date = _pick(row, "DELISTING DATE")
            status = _normalize_listing_status(_pick(row, "STATUS", "LISTING STATUS"))
            sec_type = _normalize_security_type(_pick(row, "INSTRUMENT", "SECURITY TYPE"))

        if not symbol:
            errors.append(
                SecurityMasterIngestionError(
                    row_number=idx, symbol=None, isin=isin or None, reason="missing symbol"
                )
            )
            continue
        if not company_name:
            errors.append(
                SecurityMasterIngestionError(
                    row_number=idx, symbol=symbol, isin=isin or None, reason="missing company name"
                )
            )
            continue
        if not _ISIN_RE.match(isin):
            errors.append(
                SecurityMasterIngestionError(
                    row_number=idx,
                    symbol=symbol,
                    isin=isin or None,
                    reason=f"invalid ISIN '{isin}'",
                )
            )
            continue
        if exchange == "BSE" and (not bse_code or not _BSE_CODE_RE.match(bse_code)):
            errors.append(
                SecurityMasterIngestionError(
                    row_number=idx,
                    symbol=symbol,
                    isin=isin,
                    reason=(
                        "BSE listing requires 6-digit numeric bse_security_code "
                        f"(got '{bse_code}')"
                    ),
                )
            )
            continue
        if status not in _VALID_STATUSES:
            errors.append(
                SecurityMasterIngestionError(
                    row_number=idx,
                    symbol=symbol,
                    isin=isin,
                    reason=f"invalid listing_status '{status}'",
                )
            )
            continue
        if sec_type not in _VALID_TYPES:
            errors.append(
                SecurityMasterIngestionError(
                    row_number=idx,
                    symbol=symbol,
                    isin=isin,
                    reason=f"invalid security_type '{sec_type}'",
                )
            )
            continue

        try:
            listing_date = _parse_date(raw_list_date)
            delisting_date = _parse_date(raw_delist_date)
        except ValueError as exc:
            errors.append(
                SecurityMasterIngestionError(
                    row_number=idx, symbol=symbol, isin=isin, reason=str(exc)
                )
            )
            continue

        if listing_date and delisting_date and delisting_date < listing_date:
            errors.append(
                SecurityMasterIngestionError(
                    row_number=idx,
                    symbol=symbol,
                    isin=isin,
                    reason="delisting_date cannot precede listing_date",
                )
            )
            continue

        valid_rows.append(
            ParsedReferenceRow(
                row_number=idx,
                exchange=exchange,
                symbol=symbol,
                company_name=company_name,
                isin=isin,
                series=series,
                bse_security_code=bse_code,
                security_type=sec_type,
                listing_status=status,
                listing_date=listing_date,
                delisting_date=delisting_date,
            )
        )

    return total_rows, valid_rows, errors


def _validate_source_licensing(source: DataSource) -> None:
    if source.licensing_status == "prohibited":
        raise ValidationDomainError(
            f"cannot ingest security master from prohibited source '{source.provider_name}' "
            "(licensing_status='prohibited')"
        )
    if source.licensing_status == "unknown":
        raise ValidationDomainError(
            f"cannot ingest security master from unreviewed source '{source.provider_name}' "
            "(licensing_status='unknown'); review and classify source licensing before ingestion"
        )


def _get_or_create_reference_source(
    db: Session, exchange: ExchangeCode, data_source_id: UUID | None
) -> DataSource:
    if data_source_id is not None:
        source = db.get(DataSource, data_source_id)
        if source is None:
            raise NotFoundError(f"data_source {data_source_id} not found")
        _validate_source_licensing(source)
        return source

    provider_name = DEFAULT_NSE_SOURCE_NAME if exchange == "NSE" else DEFAULT_BSE_SOURCE_NAME
    existing = db.scalars(
        select(DataSource).where(DataSource.provider_name == provider_name)
    ).first()
    if existing is not None:
        _validate_source_licensing(existing)
        return existing

    source = DataSource(
        provider_name=provider_name,
        source_type="REFERENCE_MASTER",
        reference_url=NSE_EQUITY_LIST_URL if exchange == "NSE" else None,
        licensing_status="restricted",
        terms_reference="Exchange public reference list; verify commercial redistribution terms.",
        description=f"Official {exchange} listed equity reference dataset.",
        expected_freshness_hours=24,
        is_active=True,
    )
    db.add(source)
    db.commit()
    db.refresh(source)
    return source


def _record_failed_retrieval(
    db: Session,
    *,
    source_id: UUID,
    source_reference: str,
    error_detail: str,
) -> None:
    db.rollback()
    failed = SourceRetrieval(
        data_source_id=source_id,
        retrieved_at=datetime.now(UTC),
        retrieval_status="failed",
        source_reference=source_reference,
        error_detail=error_detail[:2000],
        metadata_json={"workflow": "security_master_ingestion"},
    )
    db.add(failed)
    db.commit()


def ingest_security_master(
    db: Session,
    payload: SecurityMasterIngestRequest,
    *,
    http_client: httpx.Client | None = None,
) -> SecurityMasterIngestionReport:
    """Ingest a permitted NSE/BSE reference CSV idempotently with full provenance."""
    source = _get_or_create_reference_source(db, payload.exchange, payload.data_source_id)
    source_ref = payload.source_reference or payload.source_url or f"inline:{payload.exchange}"

    try:
        raw_text = (
            payload.csv_content
            if payload.csv_content is not None
            else fetch_reference_csv(payload.source_url or "", client=http_client)
        )
        total_rows, valid_rows, errors = parse_reference_csv(raw_text, payload.exchange)
    except ValidationDomainError as exc:
        _record_failed_retrieval(
            db,
            source_id=source.id,
            source_reference=source_ref,
            error_detail=str(exc),
        )
        raise

    if payload.fail_on_invalid and errors:
        _record_failed_retrieval(
            db,
            source_id=source.id,
            source_reference=source_ref,
            error_detail=f"{len(errors)} invalid row(s) rejected with fail_on_invalid=true",
        )
        raise ValidationDomainError(
            f"security-master ingestion rejected {len(errors)} invalid row(s): {errors[0].reason}"
        )

    checksum = compute_sha256(raw_text)
    now_utc = datetime.now(UTC)

    retrieval = SourceRetrieval(
        data_source_id=source.id,
        retrieved_at=now_utc,
        published_at=None,
        retrieval_status="succeeded" if not errors else "partial",
        source_reference=source_ref,
        payload_checksum=checksum,
        metadata_json={
            "workflow": "security_master_ingestion",
            "exchange": payload.exchange,
            "total_rows": total_rows,
            "valid_rows": len(valid_rows),
            "invalid_rows": len(errors),
        },
    )
    db.add(retrieval)
    db.flush()

    raw_payload = RawPayload(
        retrieval_id=retrieval.id,
        content_type="text/csv",
        raw_content=raw_text,
        payload_checksum=checksum,
        byte_size=len(raw_text.encode("utf-8")),
    )
    db.add(raw_payload)
    db.flush()

    normalized_record = NormalizedRecord(
        data_source_id=source.id,
        retrieval_id=retrieval.id,
        raw_payload_id=raw_payload.id,
        security_id=None,
        record_domain="security_master",
        transformation_id="security_master.v1",
        transformed_at=now_utc,
        normalization_status="normalized" if not errors else "partial",
        normalized_data_json={
            "exchange": payload.exchange,
            "total_rows": total_rows,
            "valid_rows": len(valid_rows),
            "invalid_rows": len(errors),
        },
        notes=f"{payload.exchange} reference ingestion ({len(valid_rows)} valid rows)",
    )
    db.add(normalized_record)
    db.flush()

    created_companies = 0
    created_securities = 0
    updated_securities = 0
    unchanged_securities = 0
    symbol_changes_recorded = 0
    effective_date = payload.as_of_date or now_utc.date()

    for row in valid_rows:
        existing_by_isin = db.scalars(
            select(Security).where(
                Security.exchange == row.exchange,
                Security.isin == row.isin,
            )
        ).first()

        if existing_by_isin is None:
            conflict = db.scalars(
                select(Security).where(
                    Security.exchange == row.exchange,
                    Security.symbol == row.symbol,
                    Security.series == row.series,
                )
            ).first()
            if conflict is not None:
                errors.append(
                    SecurityMasterIngestionError(
                        row_number=row.row_number,
                        symbol=row.symbol,
                        isin=row.isin,
                        reason=(
                            f"{row.exchange}:{row.symbol} (series='{row.series}') already "
                            f"registered to ISIN {conflict.isin}"
                        ),
                    )
                )
                continue

            if row.bse_security_code is not None:
                bse_conflict = db.scalars(
                    select(Security).where(
                        Security.exchange == row.exchange,
                        Security.bse_security_code == row.bse_security_code,
                    )
                ).first()
                if bse_conflict is not None:
                    errors.append(
                        SecurityMasterIngestionError(
                            row_number=row.row_number,
                            symbol=row.symbol,
                            isin=row.isin,
                            reason=(
                                f"BSE code {row.bse_security_code} already registered "
                                f"to ISIN {bse_conflict.isin}"
                            ),
                        )
                    )
                    continue

            isin_issuer = db.get(IsinIssuer, row.isin)
            if isin_issuer is not None:
                company_id = isin_issuer.company_id
            else:
                existing_company = db.scalars(
                    select(Company).where(
                        func.lower(Company.legal_name) == row.company_name.lower()
                    )
                ).first()
                if existing_company is not None:
                    company_id = existing_company.id
                else:
                    new_company = Company(
                        legal_name=row.company_name,
                        common_name=row.company_name,
                    )
                    db.add(new_company)
                    db.flush()
                    company_id = new_company.id
                    created_companies += 1

                db.add(IsinIssuer(isin=row.isin, company_id=company_id))
                db.flush()

            db.add(
                Security(
                    company_id=company_id,
                    isin=row.isin,
                    exchange=row.exchange,
                    symbol=row.symbol,
                    bse_security_code=row.bse_security_code,
                    series=row.series,
                    security_type=row.security_type,
                    listing_status=row.listing_status,
                    listing_date=row.listing_date,
                    delisting_date=row.delisting_date,
                    currency=row.currency,
                )
            )
            db.flush()
            created_securities += 1
            continue

        changed = False
        if existing_by_isin.symbol != row.symbol:
            sym_conflict = db.scalars(
                select(Security).where(
                    Security.exchange == row.exchange,
                    Security.symbol == row.symbol,
                    Security.series == row.series,
                    Security.id != existing_by_isin.id,
                )
            ).first()
            if sym_conflict is not None:
                errors.append(
                    SecurityMasterIngestionError(
                        row_number=row.row_number,
                        symbol=row.symbol,
                        isin=row.isin,
                        reason=(
                            f"cannot rename {existing_by_isin.symbol} to {row.symbol}: "
                            f"already used by ISIN {sym_conflict.isin}"
                        ),
                    )
                )
                continue
            db.add(
                SecuritySymbolHistory(
                    security_id=existing_by_isin.id,
                    old_symbol=existing_by_isin.symbol,
                    new_symbol=row.symbol,
                    effective_date=effective_date,
                    reason=f"Updated from {source.provider_name}",
                )
            )
            existing_by_isin.symbol = row.symbol
            symbol_changes_recorded += 1
            changed = True

        for attr, new_val in (
            ("series", row.series),
            ("security_type", row.security_type),
            ("listing_status", row.listing_status),
            ("listing_date", row.listing_date),
            ("delisting_date", row.delisting_date),
        ):
            if new_val is not None and getattr(existing_by_isin, attr) != new_val:
                setattr(existing_by_isin, attr, new_val)
                changed = True

        if changed:
            updated_securities += 1
        else:
            unchanged_securities += 1

    if payload.fail_on_invalid and errors:
        _record_failed_retrieval(
            db,
            source_id=source.id,
            source_reference=source_ref,
            error_detail=f"{len(errors)} invalid row(s) rejected with fail_on_invalid=true",
        )
        raise ValidationDomainError(
            f"security-master ingestion rejected {len(errors)} invalid row(s): {errors[0].reason}"
        )

    accepted_rows = created_securities + updated_securities + unchanged_securities
    rejected_rows = len(errors)
    final_meta = {
        "workflow": "security_master_ingestion",
        "exchange": payload.exchange,
        "total_rows": total_rows,
        "accepted_rows": accepted_rows,
        "rejected_rows": rejected_rows,
    }
    retrieval.retrieval_status = "succeeded" if rejected_rows == 0 else "partial"
    retrieval.metadata_json = final_meta
    normalized_record.normalization_status = "normalized" if rejected_rows == 0 else "partial"
    normalized_record.normalized_data_json = {
        "exchange": payload.exchange,
        "total_rows": total_rows,
        "accepted_rows": accepted_rows,
        "rejected_rows": rejected_rows,
    }
    normalized_record.notes = (
        f"{payload.exchange} reference ingestion "
        f"({accepted_rows} accepted, {rejected_rows} rejected)"
    )

    db.commit()

    return SecurityMasterIngestionReport(
        data_source_id=source.id,
        retrieval_id=retrieval.id,
        raw_payload_id=raw_payload.id,
        payload_checksum=checksum,
        exchange=payload.exchange,
        total_rows=total_rows,
        valid_rows=accepted_rows,
        invalid_rows=rejected_rows,
        created_companies=created_companies,
        created_securities=created_securities,
        updated_securities=updated_securities,
        unchanged_securities=unchanged_securities,
        symbol_changes_recorded=symbol_changes_recorded,
        errors=errors,
    )


def get_security_master_coverage(db: Session) -> SecurityMasterCoverageRead:
    """Return aggregate counts for the persisted company and security master."""
    total_companies = db.scalar(select(func.count(Company.id))) or 0
    total_securities = db.scalar(select(func.count(Security.id))) or 0
    nse_securities = (
        db.scalar(select(func.count(Security.id)).where(Security.exchange == "NSE")) or 0
    )
    bse_securities = (
        db.scalar(select(func.count(Security.id)).where(Security.exchange == "BSE")) or 0
    )
    distinct_isins = db.scalar(select(func.count(func.distinct(Security.isin)))) or 0
    active_securities = (
        db.scalar(select(func.count(Security.id)).where(Security.listing_status == "ACTIVE")) or 0
    )
    suspended_securities = (
        db.scalar(select(func.count(Security.id)).where(Security.listing_status == "SUSPENDED"))
        or 0
    )
    delisted_securities = (
        db.scalar(select(func.count(Security.id)).where(Security.listing_status == "DELISTED"))
        or 0
    )

    type_rows = db.execute(
        select(Security.security_type, func.count(Security.id)).group_by(Security.security_type)
    ).all()
    by_security_type = {sec_type: count for sec_type, count in type_rows}

    return SecurityMasterCoverageRead(
        total_companies=total_companies,
        total_securities=total_securities,
        nse_securities=nse_securities,
        bse_securities=bse_securities,
        distinct_isins=distinct_isins,
        active_securities=active_securities,
        suspended_securities=suspended_securities,
        delisted_securities=delisted_securities,
        by_security_type=by_security_type,
    )
