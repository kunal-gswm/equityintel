"""Deterministic sector-template assignment, applicability, and suitability service."""

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.financials.models import FinancialLineItem, FinancialPeriod
from app.growth.models import GrowthResult
from app.quality.models import ValidationResult
from app.ratios.models import RatioResult
from app.sector_templates.catalogue import (
    EXACT_CLASSIFICATION_MAP,
    METRIC_REGISTRY,
    TEMPLATE_CATALOGUE,
    SectorTemplateDefinition,
    TemplateChangeEntry,
    ValuationMethodSpec,
    blocking_rules_for_metric,
)
from app.sector_templates.models import SectorTemplateAssignment
from app.sector_templates.schemas import (
    CompanySuitabilityReportRead,
    MetricApplicabilityRead,
    SectorTemplateAssignRequest,
    SectorTemplateRead,
    TemplateChangeEntryRead,
    ValuationMethodRead,
    ValuationSuitabilityRead,
)
from app.securities.models import Company
from app.securities.service import NotFoundError, ValidationDomainError


@dataclass(frozen=True)
class TemplateResolution:
    """Result of resolving a company to a sector template."""

    status: str  # "resolved" | "unresolved"
    source: str  # "persisted_assignment" | "exact_classification" | "unresolved"
    template: SectorTemplateDefinition | None
    assignment: SectorTemplateAssignment | None
    reason: str | None


def _get_company_or_404(db: Session, company_id: UUID) -> Company:
    company = db.get(Company, company_id)
    if company is None:
        raise NotFoundError(f"Company {company_id} not found.")
    return company


def get_template_definition(template_id: str) -> SectorTemplateDefinition:
    """Return a template definition or raise ValidationDomainError if unsupported."""
    defn = TEMPLATE_CATALOGUE.get(template_id)
    if defn is None:
        supported = ", ".join(sorted(TEMPLATE_CATALOGUE.keys()))
        raise ValidationDomainError(
            f"Unsupported sector template_id '{template_id}'. Supported templates: {supported}."
        )
    return defn


def serialize_template_definition(defn: SectorTemplateDefinition) -> SectorTemplateRead:
    """Serialize a SectorTemplateDefinition into its public schema."""
    supported = [
        ValuationMethodRead(
            method_id=m.method_id,
            name=m.name,
            suitability=m.suitability,  # type: ignore[arg-type]
            rationale=m.rationale,
            required_metrics=list(m.required_metrics),
            limitations=list(m.limitations),
        )
        for m in defn.valuation_methods
        if m.suitability in ("primary", "eligible")
    ]
    restricted = [
        ValuationMethodRead(
            method_id=m.method_id,
            name=m.name,
            suitability=m.suitability,  # type: ignore[arg-type]
            rationale=m.rationale,
            required_metrics=list(m.required_metrics),
            limitations=list(m.limitations),
        )
        for m in defn.valuation_methods
        if m.suitability in ("secondary", "limited", "unsuitable")
    ]
    return SectorTemplateRead(
        template_id=defn.template_id,
        name=defn.name,
        description=defn.description,
        definition_version=defn.definition_version,
        revision=defn.revision,
        effective_date=defn.effective_date,
        applicable_classifications=list(defn.applicable_classifications),
        applicable_metrics=[*defn.required_metrics, *defn.optional_metrics],
        required_metrics=list(defn.required_metrics),
        optional_metrics=list(defn.optional_metrics),
        inapplicable_metrics=list(defn.inapplicable_metrics),
        supported_valuation_methods=supported,
        restricted_valuation_methods=restricted,
        required_input_data=list(defn.required_input_data),
        known_limitations=list(defn.known_limitations),
        change_history=[
            TemplateChangeEntryRead(
                revision=entry.revision,
                effective_date=entry.effective_date,
                summary=entry.summary,
            )
            for entry in defn.change_history
        ],
    )


def list_templates() -> list[SectorTemplateRead]:
    """Return all registered sector templates."""
    return [serialize_template_definition(defn) for defn in TEMPLATE_CATALOGUE.values()]


def assign_sector_template(
    db: Session,
    company_id: UUID,
    payload: SectorTemplateAssignRequest,
) -> SectorTemplateAssignment:
    """Assign or reassign a sector template to a company while preserving audit history."""
    from app.securities.classification import _latest_classification_record

    _get_company_or_404(db, company_id)
    defn = get_template_definition(payload.template_id)

    latest_rec = _latest_classification_record(db, company_id)
    if latest_rec is None:
        raise ValidationDomainError(
            "Cannot assign sector template without an existing verified and reviewed "
            "company classification record."
        )
    data = latest_rec.normalized_data_json or {}
    cls_status = data.get("classification_status")
    review_status = data.get("review_status")
    applicable = data.get("applicable_template_id")
    if cls_status != "verified" or review_status not in {"not_required", "analyst_reviewed"}:
        raise ValidationDomainError(
            "Cannot assign sector template when latest company classification is not "
            "verified and reviewed."
        )
    if applicable != defn.template_id:
        raise ValidationDomainError(
            f"Cannot assign template '{defn.template_id}'; verified classification requires "
            f"'{applicable}'."
        )

    current_rows = list(
        db.scalars(
            select(SectorTemplateAssignment)
            .where(
                SectorTemplateAssignment.company_id == company_id,
                SectorTemplateAssignment.is_current.is_(True),
            )
            .order_by(
                SectorTemplateAssignment.changed_at.desc(),
                SectorTemplateAssignment.created_at.desc(),
            )
        ).all()
    )
    previous_template_id = current_rows[0].template_id if current_rows else None
    if current_rows and payload.effective_date < current_rows[0].effective_date:
        raise ValidationDomainError(
            f"Backdated assignment effective_date ({payload.effective_date}) cannot precede "
            f"current assignment effective_date ({current_rows[0].effective_date})."
        )
    for row in current_rows:
        row.is_current = False
    if current_rows:
        db.flush()

    now = datetime.now(UTC)
    snapshot = serialize_template_definition(defn).model_dump(mode="json")
    assignment = SectorTemplateAssignment(
        company_id=company_id,
        template_id=defn.template_id,
        previous_template_id=previous_template_id,
        template_definition_version=defn.definition_version,
        template_revision=defn.revision,
        template_snapshot_json=snapshot,
        assignment_reason=payload.assignment_reason.strip(),
        effective_date=payload.effective_date,
        assigned_by=payload.assigned_by.strip(),
        assignment_source=payload.assignment_source,
        is_current=True,
        changed_at=now,
    )
    db.add(assignment)
    db.commit()
    db.refresh(assignment)
    return assignment


def get_current_assignment(
    db: Session,
    company_id: UUID,
    *,
    as_of_date: date | None = None,
) -> SectorTemplateAssignment | None:
    """Return the active (or as-of-date) persisted sector-template assignment for a company."""
    _get_company_or_404(db, company_id)
    if as_of_date is not None:
        return db.scalars(
            select(SectorTemplateAssignment)
            .where(
                SectorTemplateAssignment.company_id == company_id,
                SectorTemplateAssignment.effective_date <= as_of_date,
            )
            .order_by(
                SectorTemplateAssignment.effective_date.desc(),
                SectorTemplateAssignment.changed_at.desc(),
                SectorTemplateAssignment.created_at.desc(),
            )
        ).first()

    return db.scalars(
        select(SectorTemplateAssignment)
        .where(
            SectorTemplateAssignment.company_id == company_id,
            SectorTemplateAssignment.is_current.is_(True),
        )
        .order_by(
            SectorTemplateAssignment.effective_date.desc(),
            SectorTemplateAssignment.changed_at.desc(),
            SectorTemplateAssignment.created_at.desc(),
        )
    ).first()


def get_assignment_history(db: Session, company_id: UUID) -> list[SectorTemplateAssignment]:
    """Return full chronological assignment history for a company (newest first)."""
    _get_company_or_404(db, company_id)
    return list(
        db.scalars(
            select(SectorTemplateAssignment)
            .where(SectorTemplateAssignment.company_id == company_id)
            .order_by(
                SectorTemplateAssignment.changed_at.desc(),
                SectorTemplateAssignment.created_at.desc(),
            )
        ).all()
    )


def _normalize_classification_key(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip().lower().replace(" ", "_").replace("-", "_")
    return cleaned or None


def _definition_from_assignment(
    assignment: SectorTemplateAssignment,
) -> SectorTemplateDefinition:
    """Reconstruct an immutable template definition from a persisted assignment snapshot."""
    snap = assignment.template_snapshot_json
    if not snap or "template_id" not in snap:
        return TEMPLATE_CATALOGUE[assignment.template_id]

    methods = [
        ValuationMethodSpec(
            method_id=m["method_id"],
            name=m["name"],
            suitability=m["suitability"],
            rationale=m["rationale"],
            required_metrics=tuple(m.get("required_metrics", ())),
            limitations=tuple(m.get("limitations", ())),
        )
        for m in (
            *snap.get("supported_valuation_methods", ()),
            *snap.get("restricted_valuation_methods", ()),
        )
    ]
    history = [
        TemplateChangeEntry(
            revision=h["revision"],
            effective_date=date.fromisoformat(h["effective_date"]),
            summary=h["summary"],
        )
        for h in snap.get("change_history", ())
    ]
    return SectorTemplateDefinition(
        template_id=snap["template_id"],
        name=snap["name"],
        description=snap["description"],
        definition_version=snap["definition_version"],
        revision=snap["revision"],
        effective_date=date.fromisoformat(snap["effective_date"]),
        applicable_classifications=tuple(snap.get("applicable_classifications", ())),
        required_metrics=tuple(snap.get("required_metrics", ())),
        optional_metrics=tuple(snap.get("optional_metrics", ())),
        inapplicable_metrics=tuple(snap.get("inapplicable_metrics", ())),
        valuation_methods=tuple(methods),
        required_input_data=tuple(snap.get("required_input_data", ())),
        known_limitations=tuple(snap.get("known_limitations", ())),
        change_history=tuple(history),
    )


def _latest_company_classification_data(
    db: Session,
    company_id: UUID,
) -> dict[str, object] | None:
    from app.provenance.models import NormalizedRecord

    stmt = (
        select(NormalizedRecord)
        .where(
            NormalizedRecord.record_domain == "company_classification",
            NormalizedRecord.transformation_id == "company_classification.v1",
        )
        .order_by(NormalizedRecord.transformed_at.desc(), NormalizedRecord.created_at.desc())
    )
    for rec in db.scalars(stmt).all():
        data = rec.normalized_data_json or {}
        if data.get("company_id") == str(company_id):
            return data
    return None


def resolve_company_template(
    db: Session,
    company_id: UUID,
    *,
    as_of_date: date | None = None,
) -> TemplateResolution:
    """Resolve a company to a sector template without fuzzy matching or silent defaults."""
    company = _get_company_or_404(db, company_id)
    cls_data = _latest_company_classification_data(db, company_id)
    if cls_data is not None:
        cls_status = cls_data.get("classification_status")
        review_status = cls_data.get("review_status")
        expected_template_id = cls_data.get("applicable_template_id")
        if cls_status != "verified" or review_status not in {"not_required", "analyst_reviewed"}:
            return TemplateResolution(
                status="unresolved",
                source="unresolved",
                template=None,
                assignment=None,
                reason=(
                    f"Company classification is not research-ready "
                    f"(classification_status='{cls_status}', review_status='{review_status}')."
                ),
            )
        if not expected_template_id:
            return TemplateResolution(
                status="unresolved",
                source="unresolved",
                template=None,
                assignment=None,
                reason="Company classification does not map to a supported sector template.",
            )

    selected = get_current_assignment(db, company_id, as_of_date=as_of_date)
    if selected is not None:
        raw_eff = cls_data.get("effective_date") if cls_data else None
        reclassified_after = (
            as_of_date is not None
            and isinstance(raw_eff, str)
            and date.fromisoformat(raw_eff) > as_of_date
        )
        if (
            cls_data is not None
            and selected.template_id != cls_data.get("applicable_template_id")
            and not reclassified_after
        ):
            return TemplateResolution(
                status="unresolved",
                source="unresolved",
                template=None,
                assignment=None,
                reason=(
                    f"Active template assignment ('{selected.template_id}') does not match "
                    f"verified classification ('{cls_data.get('applicable_template_id')}')."
                ),
            )
        return TemplateResolution(
            status="resolved",
            source="persisted_assignment",
            template=_definition_from_assignment(selected),
            assignment=selected,
            reason=None,
        )

    if cls_data is not None:
        return TemplateResolution(
            status="unresolved",
            source="unresolved",
            template=None,
            assignment=None,
            reason=(
                "Company classification is verified, but an active persisted sector-template "
                "assignment is required before research execution."
            ),
        )

    if as_of_date is not None:
        has_any = db.scalars(
            select(SectorTemplateAssignment.id).where(
                SectorTemplateAssignment.company_id == company_id
            )
        ).first()
        if has_any is not None:
            return TemplateResolution(
                status="unresolved",
                source="unresolved",
                template=None,
                assignment=None,
                reason=(
                    f"Requested as_of_date ({as_of_date}) precedes the earliest recorded "
                    "template assignment for this company."
                ),
            )

    candidates: set[str] = set()
    for raw_val in (company.sector, company.industry):
        key = _normalize_classification_key(raw_val)
        if key and key in EXACT_CLASSIFICATION_MAP:
            candidates.add(EXACT_CLASSIFICATION_MAP[key])

    if len(candidates) == 1:
        matched_id = next(iter(candidates))
        return TemplateResolution(
            status="resolved",
            source="exact_classification",
            template=TEMPLATE_CATALOGUE[matched_id],
            assignment=None,
            reason=None,
        )

    if len(candidates) > 1:
        return TemplateResolution(
            status="unresolved",
            source="unresolved",
            template=None,
            assignment=None,
            reason=(
                "Company sector and industry map to conflicting templates; "
                "explicit template assignment is required."
            ),
        )

    return TemplateResolution(
        status="unresolved",
        source="unresolved",
        template=None,
        assignment=None,
        reason=(
            "No active template assignment and company sector/industry do not exactly "
            "match a supported template classification."
        ),
    )


def _select_target_period(
    db: Session,
    company_id: UUID,
    financial_period_id: UUID | None,
    reporting_basis: str | None,
) -> FinancialPeriod | None:
    if financial_period_id is not None:
        period = db.scalars(
            select(FinancialPeriod)
            .options(joinedload(FinancialPeriod.line_items))
            .where(
                FinancialPeriod.id == financial_period_id,
                FinancialPeriod.company_id == company_id,
            )
        ).first()
        if period is None:
            raise NotFoundError(
                f"Financial period {financial_period_id} not found for company {company_id}."
            )
        return period

    stmt = (
        select(FinancialPeriod)
        .options(joinedload(FinancialPeriod.line_items))
        .where(FinancialPeriod.company_id == company_id)
    )
    if reporting_basis is not None:
        stmt = stmt.where(FinancialPeriod.reporting_basis == reporting_basis)
    periods = list(
        db.scalars(
            stmt.order_by(
                FinancialPeriod.period_end.desc(),
                FinancialPeriod.reporting_basis.asc(),
            )
        )
        .unique()
        .all()
    )
    if not periods:
        return None
    if reporting_basis is None:
        for p in periods:
            if p.reporting_basis == "consolidated":
                return p
    return periods[0]


def _resolve_metric_value(
    metric_id: str,
    items_by_key: dict[tuple[str, str], FinancialLineItem],
    ratios_by_id: dict[str, RatioResult],
    growth_by_id: dict[str, GrowthResult],
) -> tuple[bool, Decimal | None, str | None]:
    """Check whether a metric is deterministically available from T09/T11/T12."""
    spec = METRIC_REGISTRY[metric_id]
    if spec.source_kind == "line_item":
        item = items_by_key.get(spec.required_line_items[0])
        if item is not None and item.reported_value is not None:
            return True, item.reported_value, item.unit
        return False, None, None

    if spec.source_kind == "ratio":
        ratio = ratios_by_id.get(metric_id)
        if ratio is not None and ratio.status == "calculated" and ratio.ratio_value is not None:
            return True, ratio.ratio_value, ratio.unit
        for req in spec.required_line_items:
            item = items_by_key.get(req)
            if item is None or item.reported_value is None:
                return False, None, None
        return True, None, "derived_available"

    if spec.source_kind == "growth":
        growth = growth_by_id.get(metric_id)
        if (
            growth is not None
            and growth.status == "calculated"
            and growth.growth_pct is not None
        ):
            return True, growth.growth_pct, "percentage"
        return False, None, None

    # Derived metrics (e.g., free_cash_flow, ebitda_margin, book_value_per_share):
    # available only if all required underlying line items are present and non-null.
    for req in spec.required_line_items:
        item = items_by_key.get(req)
        if item is None or item.reported_value is None:
            return False, None, None
    return True, None, "derived_available"


def evaluate_company_suitability(
    db: Session,
    company_id: UUID,
    *,
    financial_period_id: UUID | None = None,
    reporting_basis: str | None = None,
    as_of_date: date | None = None,
) -> CompanySuitabilityReportRead:
    """Evaluate metric applicability, T10 quality gating, and valuation suitability."""
    company = _get_company_or_404(db, company_id)
    resolution = resolve_company_template(db, company_id, as_of_date=as_of_date)
    if resolution.status != "resolved" or resolution.template is None:
        return CompanySuitabilityReportRead(
            company_id=company_id,
            company_sector=company.sector,
            company_industry=company.industry,
            as_of_date=as_of_date,
            resolution_status="unresolved",
            resolution_source="unresolved",
            unresolved_reason=resolution.reason,
        )

    defn = resolution.template
    period = _select_target_period(db, company_id, financial_period_id, reporting_basis)

    items_by_key: dict[tuple[str, str], FinancialLineItem] = {}
    ratios_by_id: dict[str, RatioResult] = {}
    growth_by_id: dict[str, GrowthResult] = {}
    failed_rules: set[str] = set()
    quality_warnings: list[str] = []
    quality_failures: list[str] = []

    if period is not None:
        items_by_key = {
            (item.statement_type, item.metric_key): item for item in period.line_items
        }
        for r in db.scalars(
            select(RatioResult).where(RatioResult.financial_period_id == period.id)
        ).all():
            ratios_by_id.setdefault(r.ratio_id, r)
        for g in db.scalars(
            select(GrowthResult).where(GrowthResult.current_period_id == period.id)
        ).all():
            growth_by_id.setdefault(g.metric_id, g)
        validations = list(
            db.scalars(
                select(ValidationResult).where(ValidationResult.financial_period_id == period.id)
            ).all()
        )
        for val in validations:
            if val.status == "failed":
                if val.severity == "error":
                    failed_rules.add(val.rule_id)
                    quality_failures.append(f"{val.rule_id}: {val.explanation}")
                else:
                    quality_warnings.append(f"{val.rule_id}: {val.explanation}")

    def _eval_metric(
        metric_id: str,
        tier: str,
    ) -> MetricApplicabilityRead:
        spec = METRIC_REGISTRY[metric_id]
        req_input_keys = [f"{stmt}.{key}" for stmt, key in spec.required_line_items]
        if tier == "inapplicable":
            return MetricApplicabilityRead(
                metric_id=metric_id,
                label=spec.label,
                applicability="inapplicable",
                availability_status="inapplicable",
                source_kind=spec.source_kind,
                required_inputs=req_input_keys,
                missing_inputs=[],
                blocking_rule_ids=[],
                notes=spec.notes,
            )

        missing_input_keys = [
            f"{stmt}.{key}"
            for stmt, key in spec.required_line_items
            if (stmt, key) not in items_by_key or items_by_key[(stmt, key)].reported_value is None
        ]

        blockers = [r for r in blocking_rules_for_metric(metric_id) if r in failed_rules]
        if blockers:
            return MetricApplicabilityRead(
                metric_id=metric_id,
                label=spec.label,
                applicability=tier,  # type: ignore[arg-type]
                availability_status="blocked_by_quality",
                source_kind=spec.source_kind,
                required_inputs=req_input_keys,
                missing_inputs=missing_input_keys if period is not None else req_input_keys,
                blocking_rule_ids=blockers,
                notes=spec.notes,
            )

        if period is None:
            return MetricApplicabilityRead(
                metric_id=metric_id,
                label=spec.label,
                applicability=tier,  # type: ignore[arg-type]
                availability_status="unavailable",
                source_kind=spec.source_kind,
                required_inputs=req_input_keys,
                missing_inputs=req_input_keys,
                blocking_rule_ids=[],
                notes=spec.notes,
            )

        available, value, unit = _resolve_metric_value(
            metric_id, items_by_key, ratios_by_id, growth_by_id
        )
        return MetricApplicabilityRead(
            metric_id=metric_id,
            label=spec.label,
            applicability=tier,  # type: ignore[arg-type]
            availability_status="available" if available else "unavailable",
            source_kind=spec.source_kind,
            required_inputs=req_input_keys,
            missing_inputs=[] if available else missing_input_keys,
            value=value,
            unit=unit,
            blocking_rule_ids=[],
            notes=spec.notes,
        )

    req_evals = [_eval_metric(m, "required") for m in defn.required_metrics]
    opt_evals = [_eval_metric(m, "optional") for m in defn.optional_metrics]
    inapp_evals = [_eval_metric(m, "inapplicable") for m in defn.inapplicable_metrics]
    applicable_evals = [*req_evals, *opt_evals]

    eval_by_id = {m.metric_id: m for m in applicable_evals}
    missing_required = [
        m.metric_id for m in req_evals if m.availability_status == "unavailable"
    ]
    blocked_metrics = [
        m.metric_id for m in applicable_evals if m.availability_status == "blocked_by_quality"
    ]

    supported_methods: list[ValuationSuitabilityRead] = []
    restricted_methods: list[ValuationSuitabilityRead] = []
    unsuitable_methods: list[ValuationSuitabilityRead] = []

    for method in defn.valuation_methods:
        missing_for_method: list[str] = []
        blocked_for_method: list[str] = []
        for req_m in method.required_metrics:
            m_eval = eval_by_id.get(req_m)
            if m_eval is None:
                # Required metric for a secondary method (e.g., book_value_per_share)
                m_eval = _eval_metric(req_m, "optional")
            if m_eval.availability_status == "blocked_by_quality":
                blocked_for_method.append(req_m)
            elif m_eval.availability_status != "available":
                missing_for_method.append(req_m)

        if method.suitability == "unsuitable":
            readiness = "unsuitable"
        elif blocked_for_method:
            readiness = "blocked_by_quality"
        elif missing_for_method:
            readiness = "insufficient_data"
        else:
            readiness = "data_available"

        entry = ValuationSuitabilityRead(
            method_id=method.method_id,
            name=method.name,
            suitability=method.suitability,  # type: ignore[arg-type]
            readiness_status=readiness,  # type: ignore[arg-type]
            rationale=method.rationale,
            limitations=list(method.limitations),
            required_metrics=list(method.required_metrics),
            missing_required_metrics=missing_for_method,
            blocked_required_metrics=blocked_for_method,
        )
        if method.suitability in ("primary", "eligible"):
            supported_methods.append(entry)
        elif method.suitability in ("secondary", "limited"):
            restricted_methods.append(entry)
        else:
            unsuitable_methods.append(entry)

    return CompanySuitabilityReportRead(
        company_id=company_id,
        company_sector=company.sector,
        company_industry=company.industry,
        as_of_date=as_of_date,
        resolution_status="resolved",
        resolution_source=resolution.source,  # type: ignore[arg-type]
        template_id=defn.template_id,
        template_name=defn.name,
        template_definition_version=defn.definition_version,
        template_revision=defn.revision,
        financial_period_id=period.id if period else None,
        period_end=period.period_end if period else None,
        reporting_basis=period.reporting_basis if period else None,
        quality_warnings=quality_warnings,
        quality_failures=quality_failures,
        applicable_metrics=applicable_evals,
        required_metrics=req_evals,
        optional_metrics=opt_evals,
        inapplicable_metrics=inapp_evals,
        missing_required_inputs=missing_required,
        blocked_metrics=blocked_metrics,
        supported_valuation_methods=supported_methods,
        restricted_valuation_methods=restricted_methods,
        unsuitable_valuation_methods=unsuitable_methods,
    )
