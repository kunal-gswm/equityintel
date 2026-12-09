"""API routes for T17 investor-principle assessment frameworks."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.frameworks import service
from app.frameworks.schemas import (
    FrameworkAssessmentRequest,
    FrameworkAssessmentRunDetailRead,
    FrameworkAssessmentRunRead,
    FrameworkDefinitionRead,
)
from app.securities.service import DomainError, NotFoundError, ValidationDomainError

router = APIRouter(prefix="/api/v1/frameworks", tags=["frameworks"])

DbSession = Annotated[Session, Depends(get_db)]


def _raise_http(exc: DomainError) -> None:
    if isinstance(exc, NotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, ValidationDomainError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("", response_model=list[FrameworkDefinitionRead])
def get_frameworks() -> list[FrameworkDefinitionRead]:
    """Retrieve available principle-inspired frameworks and their criteria."""
    return service.list_frameworks()


@router.post(
    "/companies/{company_id}/assess",
    response_model=FrameworkAssessmentRunDetailRead,
    status_code=status.HTTP_201_CREATED,
)
def assess_company_frameworks(
    company_id: UUID,
    payload: FrameworkAssessmentRequest,
    db: DbSession,
) -> FrameworkAssessmentRunDetailRead:
    """Run and persist an append-only principle-inspired checklist assessment."""
    try:
        run = service.assess_company_frameworks(db, company_id, payload)
    except DomainError as exc:
        _raise_http(exc)
    return FrameworkAssessmentRunDetailRead.model_validate(run)


@router.get(
    "/companies/{company_id}/latest",
    response_model=FrameworkAssessmentRunDetailRead,
)
def get_latest_assessment(
    company_id: UUID,
    db: DbSession,
) -> FrameworkAssessmentRunDetailRead:
    """Retrieve the latest framework assessment run for a company."""
    try:
        run = service.get_latest_framework_assessment(db, company_id)
    except DomainError as exc:
        _raise_http(exc)
    return FrameworkAssessmentRunDetailRead.model_validate(run)


@router.get(
    "/companies/{company_id}/history",
    response_model=list[FrameworkAssessmentRunRead],
)
def get_assessment_history(
    company_id: UUID,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[FrameworkAssessmentRunRead]:
    """Retrieve historical framework assessment runs for a company."""
    try:
        runs = service.list_framework_assessments(db, company_id, limit=limit, offset=offset)
    except DomainError as exc:
        _raise_http(exc)
    return [FrameworkAssessmentRunRead.model_validate(r) for r in runs]


@router.get("/{assessment_id}", response_model=FrameworkAssessmentRunDetailRead)
def get_assessment_by_id(
    assessment_id: UUID,
    db: DbSession,
) -> FrameworkAssessmentRunDetailRead:
    """Retrieve a specific framework assessment run and its criterion-level evidence."""
    try:
        run = service.get_framework_assessment_by_id(db, assessment_id)
    except DomainError as exc:
        _raise_http(exc)
    return FrameworkAssessmentRunDetailRead.model_validate(run)
