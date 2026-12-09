"""API routes for T16 company risk assessment and persistent risk register."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.risks import service
from app.risks.schemas import (
    AssessmentStatus,
    RiskAssessmentRequest,
    RiskAssessmentRunDetailRead,
    RiskAssessmentRunRead,
    RiskCategory,
    RiskLevel,
    RiskRegisterEntryRead,
)
from app.securities.service import DomainError, NotFoundError, ValidationDomainError

router = APIRouter(prefix="/api/v1/risks", tags=["risks"])

DbSession = Annotated[Session, Depends(get_db)]


def _raise_http(exc: DomainError) -> None:
    if isinstance(exc, NotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, ValidationDomainError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post(
    "/companies/{company_id}/assess",
    response_model=RiskAssessmentRunDetailRead,
    status_code=status.HTTP_201_CREATED,
)
def assess_company_risks(
    company_id: UUID,
    payload: RiskAssessmentRequest,
    db: DbSession,
) -> RiskAssessmentRunDetailRead:
    """Run and persist a deterministic, sector-aware company risk assessment."""
    try:
        run = service.assess_company_risks(db, company_id, payload)
    except DomainError as exc:
        _raise_http(exc)
    return RiskAssessmentRunDetailRead.model_validate(run)


@router.get(
    "/companies/{company_id}/register",
    response_model=list[RiskRegisterEntryRead],
)
def get_company_risk_register(
    company_id: UUID,
    db: DbSession,
    assessment_run_id: Annotated[UUID | None, Query()] = None,
    category: Annotated[RiskCategory | None, Query()] = None,
    assessment_status: Annotated[AssessmentStatus | None, Query()] = None,
    likelihood: Annotated[RiskLevel | None, Query()] = None,
    impact: Annotated[RiskLevel | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[RiskRegisterEntryRead]:
    """Retrieve risk register entries for a company's latest or specified assessment run."""
    try:
        entries = service.get_company_risk_register(
            db,
            company_id,
            assessment_run_id=assessment_run_id,
            category=category,
            assessment_status=assessment_status,
            likelihood=likelihood,
            impact=impact,
            limit=limit,
            offset=offset,
        )
    except DomainError as exc:
        _raise_http(exc)
    return [RiskRegisterEntryRead.model_validate(e) for e in entries]


@router.get(
    "/companies/{company_id}/history",
    response_model=list[RiskAssessmentRunRead],
)
def get_company_risk_history(
    company_id: UUID,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[RiskAssessmentRunRead]:
    """Retrieve append-only historical risk assessment runs for a company."""
    try:
        runs = service.list_company_risk_history(db, company_id, limit=limit, offset=offset)
    except DomainError as exc:
        _raise_http(exc)
    return [RiskAssessmentRunRead.model_validate(r) for r in runs]


@router.get("/entries/{risk_id}", response_model=RiskRegisterEntryRead)
def get_risk_entry(risk_id: UUID, db: DbSession) -> RiskRegisterEntryRead:
    """Retrieve an individual risk register entry with full evidence and provenance."""
    try:
        entry = service.get_risk_entry(db, risk_id)
    except DomainError as exc:
        _raise_http(exc)
    return RiskRegisterEntryRead.model_validate(entry)
