"""Domain services for company and security master management."""

from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.securities.models import Company, IsinIssuer, Security, SecuritySymbolHistory
from app.securities.schemas import (
    CompanyCreate,
    ResolutionStatus,
    SecurityCreate,
    SecuritySearchMatch,
    SecuritySearchResponse,
    SymbolChangeCreate,
)


class DomainError(Exception):
    """Base domain error mapped to HTTP status codes by the API layer."""


class NotFoundError(DomainError):
    """Raised when a requested company or security does not exist."""


class ConflictError(DomainError):
    """Raised when a write violates uniqueness or issuer identity invariants."""


class ValidationDomainError(DomainError):
    """Raised when a domain invariant is violated."""


def create_company(db: Session, payload: CompanyCreate) -> Company:
    """Create a corporate issuer record."""
    if payload.cin is None and not payload.allow_duplicate_name:
        existing_by_name = db.scalars(
            select(Company).where(func.lower(Company.legal_name) == payload.legal_name.lower())
        ).first()
        if existing_by_name is not None:
            raise ConflictError(
                f"company with legal_name '{existing_by_name.legal_name}' already exists "
                f"(id={existing_by_name.id}); pass allow_duplicate_name=true to create a "
                "separate issuer"
            )

    company = Company(
        legal_name=payload.legal_name,
        common_name=payload.common_name,
        cin=payload.cin,
        sector=payload.sector,
        industry=payload.industry,
        website=payload.website,
    )
    db.add(company)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("company with this CIN already exists") from exc
    db.refresh(company)
    return company


def create_security(db: Session, payload: SecurityCreate) -> Security:
    """Register an NSE or BSE security while preserving single-issuer ISIN identity."""
    company = db.get(Company, payload.company_id)
    if company is None:
        raise NotFoundError(f"company {payload.company_id} not found")

    isin_issuer = db.get(IsinIssuer, payload.isin)
    if isin_issuer is not None:
        if isin_issuer.company_id != payload.company_id:
            raise ConflictError(
                f"ISIN {payload.isin} is already linked to company {isin_issuer.company_id}"
            )
    else:
        db.add(IsinIssuer(isin=payload.isin, company_id=payload.company_id))

    security = Security(
        company_id=payload.company_id,
        isin=payload.isin,
        exchange=payload.exchange,
        symbol=payload.symbol,
        bse_security_code=payload.bse_security_code,
        series=payload.series,
        security_type=payload.security_type,
        listing_status=payload.listing_status,
        listing_date=payload.listing_date,
        delisting_date=payload.delisting_date,
        currency=payload.currency,
    )
    db.add(security)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(
            "security violates exchange symbol, ISIN, or BSE code uniqueness"
        ) from exc
    db.refresh(security)
    return security


def record_symbol_change(
    db: Session,
    security_id: UUID,
    payload: SymbolChangeCreate,
) -> Security:
    """Record a symbol change in history and update the security's active symbol."""
    security = db.get(Security, security_id)
    if security is None:
        raise NotFoundError(f"security {security_id} not found")

    if security.symbol == payload.new_symbol:
        raise ValidationDomainError("new_symbol must differ from current symbol")

    history_entry = SecuritySymbolHistory(
        security_id=security.id,
        old_symbol=security.symbol,
        new_symbol=payload.new_symbol,
        effective_date=payload.effective_date,
        reason=payload.reason,
    )
    security.symbol = payload.new_symbol
    db.add(history_entry)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("symbol change conflicts with existing security or history") from exc

    return get_security_detail(db, security.id)


def get_security_detail(db: Session, security_id: UUID) -> Security:
    """Return a security with its linked company and symbol change history."""
    stmt = (
        select(Security)
        .options(joinedload(Security.company), joinedload(Security.symbol_history))
        .where(Security.id == security_id)
    )
    security = db.scalars(stmt).unique().one_or_none()
    if security is None:
        raise NotFoundError(f"security {security_id} not found")
    return security


def _to_match(security: Security, match_reason: str) -> SecuritySearchMatch:
    return SecuritySearchMatch(
        security_id=security.id,
        company_id=security.company_id,
        company_common_name=security.company.common_name,
        company_legal_name=security.company.legal_name,
        exchange=security.exchange,  # type: ignore[arg-type]
        symbol=security.symbol,
        bse_security_code=security.bse_security_code,
        isin=security.isin,
        series=security.series,
        security_type=security.security_type,  # type: ignore[arg-type]
        listing_status=security.listing_status,  # type: ignore[arg-type]
        match_reason=match_reason,
    )


def search_securities(db: Session, query: str) -> SecuritySearchResponse:
    """Search securities by ISIN, BSE code, current/historical symbol, or company name."""
    cleaned = query.strip()
    if not cleaned:
        return SecuritySearchResponse(query="", resolution_status="not_found", matches=[])

    upper_q = cleaned.upper()
    escaped_lower = (
        cleaned.lower()
        .replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )
    lower_like = f"%{escaped_lower}%"

    stmt = (
        select(Security)
        .join(Company, Security.company_id == Company.id)
        .outerjoin(SecuritySymbolHistory, SecuritySymbolHistory.security_id == Security.id)
        .options(joinedload(Security.company), joinedload(Security.symbol_history))
        .where(
            or_(
                Security.isin == upper_q,
                Security.bse_security_code == upper_q,
                Security.symbol == upper_q,
                SecuritySymbolHistory.old_symbol == upper_q,
                func.lower(Security.symbol).like(lower_like, escape="\\"),
                func.lower(Company.common_name).like(lower_like, escape="\\"),
                func.lower(Company.legal_name).like(lower_like, escape="\\"),
            )
        )
        .order_by(Company.common_name.asc(), Security.exchange.asc(), Security.symbol.asc())
    )
    candidates = db.scalars(stmt).unique().all()

    matches: list[SecuritySearchMatch] = []
    for sec in candidates:
        if sec.isin == upper_q:
            reason = "isin_exact"
        elif sec.bse_security_code == upper_q:
            reason = "bse_code_exact"
        elif sec.symbol == upper_q:
            reason = "symbol_exact"
        elif any(h.old_symbol == upper_q for h in sec.symbol_history):
            reason = "historical_symbol"
        elif cleaned.lower() in sec.symbol.lower():
            reason = "symbol_partial"
        else:
            reason = "company_name"
        matches.append(_to_match(sec, reason))

    status: ResolutionStatus
    if len(matches) == 0:
        status = "not_found"
    elif len(matches) == 1:
        status = "exact"
    else:
        status = "ambiguous"

    return SecuritySearchResponse(query=cleaned, resolution_status=status, matches=matches)
