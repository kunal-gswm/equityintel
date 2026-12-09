"""Deterministic reproducibility manifest, canonical hashing, and verification (T21)."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from uuid import UUID

from app.frameworks import catalogue as frameworks_catalogue
from app.growth import catalogue as growth_catalogue
from app.quality import rules as quality_rules
from app.ratios import catalogue as ratios_catalogue
from app.risks import catalogue as risks_catalogue
from app.sector_templates import catalogue as sector_template_catalogue
from app.securities.service import ValidationDomainError
from app.technicals import catalogue as technicals_catalogue
from app.valuations import catalogue as valuations_catalogue

if TYPE_CHECKING:
    from app.financials.models import FinancialPeriod
    from app.frameworks.models import FrameworkAssessmentRun
    from app.growth.models import GrowthResult
    from app.market_data.models import MarketObservation
    from app.ratios.models import RatioResult
    from app.reports.models import ResearchReportRun
    from app.reports.schemas import ResearchReportGenerateRequest
    from app.risks.models import RiskAssessmentRun
    from app.sector_templates.catalogue import SectorTemplateDefinition
    from app.sector_templates.models import SectorTemplateAssignment
    from app.securities.models import Security
    from app.technicals.models import TechnicalIndicatorResult
    from app.valuations.models import ValuationRun

MANIFEST_VERSION = "repro_manifest.v1"
REPORT_CATALOGUE_VERSION = "research_report.v1"
REPORT_CATALOGUE_REVISION = "1.0.0"

SUPPORTED_CALCULATION_VERSIONS: dict[str, set[str]] = {
    "report_catalogue_version": {REPORT_CATALOGUE_VERSION},
    "report_catalogue_revision": {REPORT_CATALOGUE_REVISION},
    "quality_rule_set_id": {quality_rules.RULE_SET_ID},
    "sector_template_catalogue_version": {sector_template_catalogue.CATALOGUE_VERSION},
    "ratio_catalogue_version": {ratios_catalogue.CATALOGUE_VERSION},
    "growth_catalogue_version": {growth_catalogue.CATALOGUE_VERSION},
    "technical_catalogue_version": {technicals_catalogue.CATALOGUE_VERSION},
    "valuation_formula_version": {valuations_catalogue.FORMULA_VERSION},
    "risk_rule_set_id": {risks_catalogue.RULE_SET_ID},
    "framework_catalogue_version": {frameworks_catalogue.CATALOGUE_VERSION},
    "framework_catalogue_revision": {frameworks_catalogue.CATALOGUE_REVISION},
}

SUPPORTED_SECTOR_TEMPLATE_REVISIONS: dict[str, set[str]] = {
    tid: {tmpl.revision}
    for tid, tmpl in sector_template_catalogue.TEMPLATE_CATALOGUE.items()
}


def canonicalize_value(value: Any) -> Any:
    """Normalize Python/SQLAlchemy values into deterministic JSON-compatible primitives.

    - Decimal values are serialized as exact decimal strings without float conversion.
    - Datetimes are normalized to UTC ISO-8601 strings.
    - Dates and UUIDs are serialized to ISO/string form.
    - Mapping keys are sorted lexicographically.
    """
    if isinstance(value, Decimal):
        if value.is_nan() or value.is_infinite():
            raise ValidationDomainError(f"Non-finite Decimal cannot be canonicalized: {value!r}")
        return format(value, "f")
    if isinstance(value, datetime):
        dt = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
        return dt.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, dict):
        return {
            str(k): canonicalize_value(v)
            for k, v in sorted(value.items(), key=lambda item: str(item[0]))
        }
    if isinstance(value, (list, tuple)):
        return [canonicalize_value(item) for item in value]
    return value


def canonical_json(data: Any) -> str:
    """Serialize data deterministically with sorted keys and compact separators."""
    return json.dumps(
        canonicalize_value(data),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )


def compute_reproducibility_hash(manifest: dict[str, Any]) -> str:
    """Compute SHA-256 hex digest of a canonicalized reproducibility manifest."""
    return hashlib.sha256(canonical_json(manifest).encode("utf-8")).hexdigest()


def compute_report_content_checksum(run: ResearchReportRun) -> str:
    """Reconstruct canonical report payload from persisted run + sections and hash it."""
    ordered_sections = sorted(run.sections, key=lambda s: s.section_order)
    sections_spec = [
        {
            "section_key": s.section_key,
            "section_title": s.section_title,
            "section_order": s.section_order,
            "coverage_status": s.coverage_status,
            "summary_text": s.summary_text,
            "structured_content_json": s.structured_content_json,
            "claims_json": s.claims_json,
            "missing_data_json": s.missing_data_json,
            "limitations_json": s.limitations_json,
        }
        for s in ordered_sections
    ]
    canonical_payload = {
        "input_snapshot": run.input_snapshot_json,
        "data_coverage": run.data_coverage_json,
        "missing_data": run.missing_data_json,
        "limitations": run.limitations_json,
        "methodology": run.methodology_json,
        "sections": sections_spec,
    }
    return hashlib.sha256(canonical_json(canonical_payload).encode("utf-8")).hexdigest()


def build_reproducibility_manifest(
    *,
    company_id: UUID,
    payload: ResearchReportGenerateRequest,
    security: Security | None,
    period: FinancialPeriod | None,
    annuals: list[FinancialPeriod],
    selected_basis: str | None,
    defn: SectorTemplateDefinition,
    assignment: SectorTemplateAssignment | None,
    ratios: list[RatioResult],
    growths: list[GrowthResult],
    latest_obs: MarketObservation | None,
    technicals: list[TechnicalIndicatorResult],
    valuations: dict[str, ValuationRun],
    risk_run: RiskAssessmentRun | None,
    framework_run: FrameworkAssessmentRun | None,
) -> dict[str, Any]:
    """Construct the complete T21 reproducibility manifest without volatile audit timestamps."""
    cleaned_notes = {
        k: v.strip()
        for k, v in sorted(payload.analyst_notes.items())
        if isinstance(v, str) and v.strip()
    }
    scenario_label = payload.scenario_label.strip() if payload.scenario_label else None

    research_configuration = {
        "company_id": str(company_id),
        "requested_security_id": str(payload.security_id) if payload.security_id else None,
        "resolved_security_id": str(security.id) if security else None,
        "as_of_date": payload.as_of_date.isoformat(),
        "requested_financial_period_id": (
            str(payload.financial_period_id) if payload.financial_period_id else None
        ),
        "resolved_financial_period_id": str(period.id) if period else None,
        "requested_reporting_basis": payload.reporting_basis,
        "resolved_reporting_basis": selected_basis,
        "analyst_notes": cleaned_notes,
        "parent_run_id": str(payload.parent_run_id) if payload.parent_run_id else None,
        "scenario_label": scenario_label,
    }

    upstream_sources = {
        "financial_period": (
            {
                "id": str(period.id),
                "company_id": str(period.company_id),
                "period_start": period.period_start.isoformat(),
                "period_end": period.period_end.isoformat(),
                "fiscal_year": period.fiscal_year,
                "reporting_frequency": period.reporting_frequency,
                "reporting_basis": period.reporting_basis,
                "published_at": canonicalize_value(period.published_at),
                "currency": period.currency,
                "data_source_id": str(period.data_source_id),
                "retrieval_id": str(period.retrieval_id),
                "normalized_record_id": str(period.normalized_record_id),
            }
            if period is not None
            else None
        ),
        "annual_periods": [
            {
                "id": str(p.id),
                "period_end": p.period_end.isoformat(),
                "published_at": canonicalize_value(p.published_at),
                "reporting_basis": p.reporting_basis,
                "data_source_id": str(p.data_source_id),
                "retrieval_id": str(p.retrieval_id),
                "normalized_record_id": str(p.normalized_record_id),
            }
            for p in sorted(annuals, key=lambda x: (x.period_end.isoformat(), str(x.id)))
        ],
        "latest_market_observation": (
            {
                "id": str(latest_obs.id),
                "security_id": str(latest_obs.security_id),
                "trading_date": latest_obs.trading_date.isoformat(),
                "adjustment_policy": latest_obs.adjustment_policy,
                "data_source_id": str(latest_obs.data_source_id),
                "retrieval_id": str(latest_obs.retrieval_id),
                "normalized_record_id": str(latest_obs.normalized_record_id),
            }
            if latest_obs is not None
            else None
        ),
        "ratio_results": [
            {
                "id": str(r.id),
                "ratio_id": r.ratio_id,
                "status": r.status,
                "calculation_method": r.calculation_method,
                "catalogue_version": r.catalogue_version,
                "calculated_at": canonicalize_value(r.calculated_at),
            }
            for r in sorted(ratios, key=lambda x: (x.ratio_id, str(x.id)))
        ],
        "growth_results": [
            {
                "id": str(g.id),
                "metric_id": g.metric_id,
                "growth_type": g.growth_type,
                "status": g.status,
                "catalogue_version": g.catalogue_version,
                "calculated_at": canonicalize_value(g.calculated_at),
            }
            for g in sorted(growths, key=lambda x: (x.metric_id, x.growth_type, str(x.id)))
        ],
        "technical_indicators": [
            {
                "id": str(t.id),
                "security_id": str(t.security_id),
                "trading_date": t.trading_date.isoformat(),
                "indicator_id": t.indicator_id,
                "parameter_key": t.parameter_key,
                "adjustment_policy": t.adjustment_policy,
                "data_source_id": str(t.data_source_id),
                "catalogue_version": t.catalogue_version,
                "calculated_at": canonicalize_value(t.calculated_at),
            }
            for t in sorted(
                technicals, key=lambda x: (x.indicator_id, x.parameter_key, str(x.id))
            )
        ],
        "sector_template_assignment": (
            {
                "id": str(assignment.id),
                "company_id": str(assignment.company_id),
                "template_id": assignment.template_id,
                "template_revision": assignment.template_revision,
                "effective_from": assignment.effective_from.isoformat(),
                "created_at": canonicalize_value(assignment.created_at),
            }
            if assignment is not None
            else None
        ),
        "valuation_runs": {
            k: {
                "id": str(v.id),
                "company_id": str(v.company_id),
                "security_id": str(v.security_id) if v.security_id else None,
                "financial_period_id": (
                    str(v.financial_period_id) if v.financial_period_id else None
                ),
                "valuation_date": v.valuation_date.isoformat(),
                "price_date": v.price_date.isoformat() if v.price_date else None,
                "period_end": v.period_end.isoformat() if v.period_end else None,
                "published_at": canonicalize_value(v.published_at),
                "adjustment_policy": v.adjustment_policy,
                "formula_version": v.formula_version,
                "assumption_hash": v.assumption_hash,
                "status": v.status,
                "calculated_at": canonicalize_value(v.calculated_at),
            }
            for k, v in sorted(valuations.items())
        },
        "risk_assessment_run": (
            {
                "id": str(risk_run.id),
                "company_id": str(risk_run.company_id),
                "security_id": str(risk_run.security_id) if risk_run.security_id else None,
                "financial_period_id": (
                    str(risk_run.financial_period_id)
                    if risk_run.financial_period_id
                    else None
                ),
                "assessment_date": risk_run.assessment_date.isoformat(),
                "rule_set_id": risk_run.rule_set_id,
                "assumption_hash": risk_run.assumption_hash,
                "assessed_at": canonicalize_value(risk_run.assessed_at),
                "created_at": canonicalize_value(risk_run.created_at),
            }
            if risk_run is not None
            else None
        ),
        "framework_assessment_run": (
            {
                "id": str(framework_run.id),
                "company_id": str(framework_run.company_id),
                "financial_period_id": (
                    str(framework_run.financial_period_id)
                    if framework_run.financial_period_id
                    else None
                ),
                "assessment_date": framework_run.assessment_date.isoformat(),
                "catalogue_version": framework_run.catalogue_version,
                "catalogue_revision": framework_run.catalogue_revision,
                "evaluated_at": canonicalize_value(framework_run.evaluated_at),
                "created_at": canonicalize_value(framework_run.created_at),
            }
            if framework_run is not None
            else None
        ),
    }

    calculation_identifiers = {
        "report_catalogue_version": REPORT_CATALOGUE_VERSION,
        "report_catalogue_revision": REPORT_CATALOGUE_REVISION,
        "sector_template_catalogue_version": sector_template_catalogue.CATALOGUE_VERSION,
        "sector_template_id": defn.template_id,
        "sector_template_revision": defn.revision,
        "quality_rule_set_id": quality_rules.RULE_SET_ID,
        "ratio_catalogue_versions": sorted({r.catalogue_version for r in ratios}),
        "growth_catalogue_versions": sorted({g.catalogue_version for g in growths}),
        "technical_catalogue_versions": sorted({t.catalogue_version for t in technicals}),
        "valuation_formula_versions": {
            k: v.formula_version for k, v in sorted(valuations.items())
        },
        "risk_rule_set_id": risk_run.rule_set_id if risk_run else None,
        "framework_catalogue_version": (
            framework_run.catalogue_version if framework_run else None
        ),
        "framework_catalogue_revision": (
            framework_run.catalogue_revision if framework_run else None
        ),
    }

    assumption_snapshot = {
        "valuation_assumptions": {
            k: {
                "assumption_hash": v.assumption_hash,
                "persisted_assumptions": canonicalize_value(v.assumptions_json),
            }
            for k, v in sorted(valuations.items())
        },
        "risk_assumptions": (
            {
                "assumption_hash": risk_run.assumption_hash,
                "persisted_assumptions": canonicalize_value(risk_run.assumptions_json),
            }
            if risk_run is not None
            else None
        ),
        "user_overrides": {
            "analyst_notes": cleaned_notes,
            "scenario_label": scenario_label,
        },
    }

    return canonicalize_value(
        {
            "manifest_version": MANIFEST_VERSION,
            "research_configuration": research_configuration,
            "upstream_sources": upstream_sources,
            "calculation_identifiers": calculation_identifiers,
            "assumption_snapshot": assumption_snapshot,
        }
    )


def _find_unavailable_versions(calc_ids: dict[str, Any]) -> list[str]:
    unavailable: list[str] = []
    single_checks = [
        ("report_catalogue_version", calc_ids.get("report_catalogue_version")),
        ("report_catalogue_revision", calc_ids.get("report_catalogue_revision")),
        ("quality_rule_set_id", calc_ids.get("quality_rule_set_id")),
        ("sector_template_catalogue_version", calc_ids.get("sector_template_catalogue_version")),
        ("risk_rule_set_id", calc_ids.get("risk_rule_set_id")),
        ("framework_catalogue_version", calc_ids.get("framework_catalogue_version")),
        ("framework_catalogue_revision", calc_ids.get("framework_catalogue_revision")),
    ]
    for key, val in single_checks:
        if val is not None and val not in SUPPORTED_CALCULATION_VERSIONS[key]:
            unavailable.append(f"{key}:{val}")

    tmpl_id = calc_ids.get("sector_template_id")
    tmpl_rev = calc_ids.get("sector_template_revision")
    if tmpl_id is not None:
        supported_revs = SUPPORTED_SECTOR_TEMPLATE_REVISIONS.get(tmpl_id, set())
        if tmpl_rev not in supported_revs:
            unavailable.append(f"sector_template_revision:{tmpl_id}:{tmpl_rev}")

    list_checks = [
        ("ratio_catalogue_version", calc_ids.get("ratio_catalogue_versions") or []),
        ("growth_catalogue_version", calc_ids.get("growth_catalogue_versions") or []),
        ("technical_catalogue_version", calc_ids.get("technical_catalogue_versions") or []),
    ]
    for key, vals in list_checks:
        for val in vals:
            if val not in SUPPORTED_CALCULATION_VERSIONS[key]:
                unavailable.append(f"{key}:{val}")

    val_versions = calc_ids.get("valuation_formula_versions") or {}
    for method_id, ver in sorted(val_versions.items()):
        if ver not in SUPPORTED_CALCULATION_VERSIONS["valuation_formula_version"]:
            unavailable.append(f"valuation_formula_version:{method_id}:{ver}")

    return unavailable


def _validate_single_manifest(run: ResearchReportRun) -> tuple[bool, list[str], list[str]]:
    """Verify hash, structure, identity consistency, and supported calculation versions."""
    if run.reproducibility_manifest_json is None or run.reproducibility_hash is None:
        return (
            False,
            ["Legacy research report run has no reproducibility manifest or hash."],
            [],
        )

    manifest = run.reproducibility_manifest_json
    required_keys = {
        "manifest_version",
        "research_configuration",
        "upstream_sources",
        "calculation_identifiers",
        "assumption_snapshot",
    }
    missing_keys = sorted(required_keys - set(manifest.keys()))
    if missing_keys:
        return (
            False,
            [f"Reproducibility manifest missing required section(s): {', '.join(missing_keys)}."],
            [],
        )

    expected_hash = compute_reproducibility_hash(manifest)
    if expected_hash != run.reproducibility_hash:
        return (
            False,
            [
                "Reproducibility hash mismatch: stored hash does not match canonicalized "
                "manifest."
            ],
            [],
        )

    cfg = manifest.get("research_configuration") or {}
    if cfg.get("company_id") != str(run.company_id):
        return (False, ["Manifest company_id does not match ResearchReportRun.company_id."], [])
    expected_sec = str(run.security_id) if run.security_id else None
    if cfg.get("resolved_security_id") != expected_sec:
        return (False, ["Manifest security_id does not match ResearchReportRun.security_id."], [])
    expected_period = str(run.financial_period_id) if run.financial_period_id else None
    if cfg.get("resolved_financial_period_id") != expected_period:
        return (
            False,
            ["Manifest financial_period_id does not match ResearchReportRun.financial_period_id."],
            [],
        )

    unavailable = _find_unavailable_versions(manifest.get("calculation_identifiers") or {})
    return (True, [], unavailable)


def verify_report_reproducibility(
    baseline: ResearchReportRun,
    candidate: ResearchReportRun | None = None,
) -> dict[str, Any]:
    """Verify manifest integrity of a run and optionally compare it against another run."""
    base_valid, base_errors, base_unavailable = _validate_single_manifest(baseline)

    if baseline.reproducibility_manifest_json is None or baseline.reproducibility_hash is None:
        return {
            "report_id": baseline.id,
            "compared_report_id": candidate.id if candidate else None,
            "status": "legacy_unverified",
            "manifest_valid": False,
            "reproducibility_hash": baseline.reproducibility_hash,
            "compared_reproducibility_hash": candidate.reproducibility_hash if candidate else None,
            "content_checksum": baseline.content_checksum,
            "compared_content_checksum": candidate.content_checksum if candidate else None,
            "differences": base_errors,
            "unavailable_calculation_versions": [],
            "limitations": [
                "Historical pre-T21 report run lacks a persisted reproducibility manifest; "
                "legacy metadata is not fabricated."
            ],
        }

    if not base_valid:
        return {
            "report_id": baseline.id,
            "compared_report_id": candidate.id if candidate else None,
            "status": "manifest_integrity_failed",
            "manifest_valid": False,
            "reproducibility_hash": baseline.reproducibility_hash,
            "compared_reproducibility_hash": candidate.reproducibility_hash if candidate else None,
            "content_checksum": baseline.content_checksum,
            "compared_content_checksum": candidate.content_checksum if candidate else None,
            "differences": base_errors,
            "unavailable_calculation_versions": base_unavailable,
            "limitations": ["Manifest integrity validation failed."],
        }

    if base_unavailable:
        return {
            "report_id": baseline.id,
            "compared_report_id": candidate.id if candidate else None,
            "status": "calculation_implementation_unavailable",
            "manifest_valid": True,
            "reproducibility_hash": baseline.reproducibility_hash,
            "compared_reproducibility_hash": candidate.reproducibility_hash if candidate else None,
            "content_checksum": baseline.content_checksum,
            "compared_content_checksum": candidate.content_checksum if candidate else None,
            "differences": [],
            "unavailable_calculation_versions": base_unavailable,
            "limitations": [
                "Exact historical recalculation cannot be guaranteed because one or more "
                "calculation implementations referenced by the manifest are unavailable in the "
                "current runtime. Newer versions are not silently substituted."
            ],
        }

    if compute_report_content_checksum(baseline) != baseline.content_checksum:
        return {
            "report_id": baseline.id,
            "compared_report_id": candidate.id if candidate else None,
            "status": "content_integrity_failed",
            "manifest_valid": True,
            "reproducibility_hash": baseline.reproducibility_hash,
            "compared_reproducibility_hash": candidate.reproducibility_hash if candidate else None,
            "content_checksum": baseline.content_checksum,
            "compared_content_checksum": candidate.content_checksum if candidate else None,
            "differences": [
                "Persisted baseline report content_checksum does not match recomputed checksum "
                "from stored run metadata and sections."
            ],
            "unavailable_calculation_versions": [],
            "limitations": ["Baseline report output integrity validation failed."],
        }

    if candidate is None:
        return {
            "report_id": baseline.id,
            "compared_report_id": None,
            "status": "verified_manifest",
            "manifest_valid": True,
            "reproducibility_hash": baseline.reproducibility_hash,
            "compared_reproducibility_hash": None,
            "content_checksum": baseline.content_checksum,
            "compared_content_checksum": None,
            "differences": [],
            "unavailable_calculation_versions": [],
            "limitations": [],
        }

    cand_valid, cand_errors, cand_unavailable = _validate_single_manifest(candidate)
    if candidate.reproducibility_manifest_json is None or candidate.reproducibility_hash is None:
        return {
            "report_id": baseline.id,
            "compared_report_id": candidate.id,
            "status": "legacy_unverified",
            "manifest_valid": False,
            "reproducibility_hash": baseline.reproducibility_hash,
            "compared_reproducibility_hash": candidate.reproducibility_hash,
            "content_checksum": baseline.content_checksum,
            "compared_content_checksum": candidate.content_checksum,
            "differences": cand_errors,
            "unavailable_calculation_versions": [],
            "limitations": ["Compared run is a legacy pre-T21 record without a manifest."],
        }
    if not cand_valid:
        return {
            "report_id": baseline.id,
            "compared_report_id": candidate.id,
            "status": "manifest_integrity_failed",
            "manifest_valid": False,
            "reproducibility_hash": baseline.reproducibility_hash,
            "compared_reproducibility_hash": candidate.reproducibility_hash,
            "content_checksum": baseline.content_checksum,
            "compared_content_checksum": candidate.content_checksum,
            "differences": cand_errors,
            "unavailable_calculation_versions": cand_unavailable,
            "limitations": ["Compared run failed manifest integrity validation."],
        }
    if cand_unavailable:
        return {
            "report_id": baseline.id,
            "compared_report_id": candidate.id,
            "status": "calculation_implementation_unavailable",
            "manifest_valid": True,
            "reproducibility_hash": baseline.reproducibility_hash,
            "compared_reproducibility_hash": candidate.reproducibility_hash,
            "content_checksum": baseline.content_checksum,
            "compared_content_checksum": candidate.content_checksum,
            "differences": [],
            "unavailable_calculation_versions": cand_unavailable,
            "limitations": [
                "Compared run references unavailable calculation implementation version(s)."
            ],
        }

    if compute_report_content_checksum(candidate) != candidate.content_checksum:
        return {
            "report_id": baseline.id,
            "compared_report_id": candidate.id,
            "status": "content_integrity_failed",
            "manifest_valid": True,
            "reproducibility_hash": baseline.reproducibility_hash,
            "compared_reproducibility_hash": candidate.reproducibility_hash,
            "content_checksum": baseline.content_checksum,
            "compared_content_checksum": candidate.content_checksum,
            "differences": [
                "Persisted compared report content_checksum does not match recomputed checksum "
                "from stored run metadata and sections."
            ],
            "unavailable_calculation_versions": [],
            "limitations": ["Compared report output integrity validation failed."],
        }

    m1 = baseline.reproducibility_manifest_json
    m2 = candidate.reproducibility_manifest_json
    differences: list[str] = []

    calc_changed = m1["calculation_identifiers"] != m2["calculation_identifiers"]
    if calc_changed:
        differences.append("calculation_identifiers changed between runs.")

    upstream_changed = m1["upstream_sources"] != m2["upstream_sources"]
    if upstream_changed:
        differences.append("upstream_sources changed between runs.")

    config_changed = m1["research_configuration"] != m2["research_configuration"]
    if config_changed:
        differences.append("research_configuration changed between runs.")

    assumptions_changed = m1["assumption_snapshot"] != m2["assumption_snapshot"]
    if assumptions_changed:
        differences.append("assumption_snapshot changed between runs.")

    if baseline.reproducibility_hash == candidate.reproducibility_hash:
        if baseline.content_checksum == candidate.content_checksum:
            status_val = "exact_match"
        else:
            status_val = "output_mismatch_same_inputs"
            differences.append(
                "content_checksum differs despite identical reproducibility_hash."
            )
    elif calc_changed:
        status_val = "calculation_version_changed"
    elif upstream_changed:
        status_val = "upstream_changed"
    else:
        status_val = "assumptions_or_config_changed"

    return {
        "report_id": baseline.id,
        "compared_report_id": candidate.id,
        "status": status_val,
        "manifest_valid": True,
        "reproducibility_hash": baseline.reproducibility_hash,
        "compared_reproducibility_hash": candidate.reproducibility_hash,
        "content_checksum": baseline.content_checksum,
        "compared_content_checksum": candidate.content_checksum,
        "differences": differences,
        "unavailable_calculation_versions": [],
        "limitations": [],
    }
