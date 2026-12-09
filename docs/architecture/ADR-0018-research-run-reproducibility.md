# ADR-0018: Research Run Reproducibility

Status: Accepted  
Date: 2026-12-09  
Task: T21 — Research Run Reproducibility  
Prerequisites: T18 (`research_report.v1`), T19 (PDF export), T20 (Connected Research Dashboard)

---

## 1. Context

T18 established append-only persistence for structured non-AI research reports (`ResearchReportRun`, `ResearchReportSection`) with `input_snapshot_json` and `content_checksum`. However, `input_snapshot_json` omitted several upstream calculation identifiers (ratio, growth, and technical indicator catalogue versions), valuation/risk assumption snapshots, provenance IDs on financial periods and market observations, and scenario lineage. It also lacked a dedicated input/configuration identity separate from the generated output checksum.

T21 closes these gaps without introducing a parallel storage system or mutating existing historical runs.

---

## 2. Reproducibility Manifest Structure

Every newly generated `ResearchReportRun` persists `reproducibility_manifest_json` (`manifest_version = "repro_manifest.v1"`) containing four deterministic sections:

1. **`research_configuration`**: `company_id`, `requested_security_id`, `resolved_security_id`, `as_of_date`, `requested_financial_period_id`, `resolved_financial_period_id`, `requested_reporting_basis`, `resolved_reporting_basis`, `analyst_notes`, `parent_run_id`, and `scenario_label`.
2. **`upstream_sources`**: Exact upstream artifacts used by the report:
   - `financial_period` and `annual_periods` (IDs, `period_end`, `published_at`, `reporting_basis`, `data_source_id`, `retrieval_id`, `normalized_record_id`).
   - `latest_market_observation` (`id`, `security_id`, `trading_date`, `adjustment_policy`, `data_source_id`, `retrieval_id`, `normalized_record_id`).
   - `ratio_results`, `growth_results`, `technical_indicators` (IDs, metric/indicator keys, `catalogue_version`, `calculated_at`).
   - `sector_template_assignment` (`id`, `template_id`, `template_revision`, `effective_from`, `created_at`).
   - `valuation_runs` (per-method `id`, `valuation_date`, `price_date`, `period_end`, `published_at`, `adjustment_policy`, `formula_version`, `assumption_hash`, `status`, `calculated_at`).
   - `risk_assessment_run` (`id`, `security_id`, `financial_period_id`, `assessment_date`, `rule_set_id`, `assumption_hash`, `assessed_at`, `created_at`).
   - `framework_assessment_run` (`id`, `financial_period_id`, `assessment_date`, `catalogue_version`, `catalogue_revision`, `evaluated_at`, `created_at`).
3. **`calculation_identifiers`**: `report_catalogue_version`, `report_catalogue_revision`, `sector_template_catalogue_version`, `sector_template_id`, `sector_template_revision`, `quality_rule_set_id`, `ratio_catalogue_versions`, `growth_catalogue_versions`, `technical_catalogue_versions`, `valuation_formula_versions`, `risk_rule_set_id`, `framework_catalogue_version`, and `framework_catalogue_revision`.
4. **`assumption_snapshot`**:
   - `valuation_assumptions`: persisted `assumptions_json` and `assumption_hash` per valuation method.
   - `risk_assumptions`: persisted `assumptions_json` and `assumption_hash` for the selected risk run.
   - `user_overrides`: explicit `analyst_notes` and `scenario_label` supplied at report generation time.

Volatile audit timestamps (`ResearchReportRun.generated_at`) are excluded from the manifest so identical inputs and calculation definitions produce identical reproducibility identities.

---

## 3. Canonical Serialization Rules

`backend/app/reports/reproducibility.py` normalizes all values before hashing:

- **`Decimal`**: Serialized via `format(value, "f")` to exact decimal string form; non-finite values (`NaN`, `Infinity`) are rejected. Binary `float` conversion is never used.
- **`datetime`**: Normalized to UTC (`astimezone(UTC)` or `replace(tzinfo=UTC)` when naive) and formatted with `.isoformat()`.
- **`date` and `UUID`**: Serialized via `.isoformat()` and `str(...)`.
- **Mappings and sequences**: Dictionary keys are converted to strings and sorted lexicographically; JSON is emitted with `sort_keys=True`, `separators=(",", ":")`, and `ensure_ascii=True`.

---

## 4. Reproducibility Hash vs. Content Checksum

- **`reproducibility_hash`**: SHA-256 hex digest of the canonicalized `reproducibility_manifest_json`. Identifies the exact inputs, upstream artifacts, calculation versions, configuration, and assumptions.
- **`content_checksum`**: SHA-256 hex digest of the canonicalized generated report payload (`input_snapshot`, `data_coverage`, `missing_data`, `limitations`, `methodology`, and `sections`). Identifies the generated structured report output.

Keeping both hashes distinct enables `GET /api/v1/reports/{report_id}/reproducibility?compare_to={other_id}` to:
- Independently reconstruct the canonical report payload from the persisted `ResearchReportRun` and ordered `ResearchReportSection` records, recompute its SHA-256 checksum (`compute_report_content_checksum`), and fail with `content_integrity_failed` if any section summary, structured content, claims, or report metadata was modified without matching the stored `content_checksum`.
- Classify verified runs into `exact_match`, `output_mismatch_same_inputs`, `calculation_version_changed`, `upstream_changed`, and `assumptions_or_config_changed`.

---

## 5. Immutable Runs, Scenarios, and Legacy Handling

- `ResearchReportRun` and `ResearchReportSection` are strictly append-only; no update or delete endpoints exist, and SQLAlchemy `before_update` / `before_delete` ORM event listeners reject mutations or deletions through normal application persistence.
- Scenarios are created via `POST /api/v1/reports/companies/{company_id}/generate` with optional `parent_run_id` and `scenario_label`. `parent_run_id` is validated to exist and belong to the same `company_id`. The parent run is never mutated.
- Migration `0017_reproducibility_manifest` adds `parent_run_id`, `scenario_label`, `reproducibility_hash`, and `reproducibility_manifest_json` as nullable columns so pre-T21 historical runs remain readable without fabricating manifests. Verification of pre-T21 runs returns `legacy_unverified`.

---

## 6. Historical Calculation-Version and Revision Limitations

- `SUPPORTED_CALCULATION_VERSIONS` and `SUPPORTED_SECTOR_TEMPLATE_REVISIONS` validate every version and revision that materially affects report output: `report_catalogue_version` + `report_catalogue_revision`, `sector_template_catalogue_version` + `sector_template_revision` (per `sector_template_id`), `framework_catalogue_version` + `framework_catalogue_revision`, `quality_rule_set_id`, `ratio_catalogue_versions`, `growth_catalogue_versions`, `technical_catalogue_versions`, `valuation_formula_versions`, and `risk_rule_set_id`.
- Systems that do not define a separate revision field (`fin_quality.v1`, `ratios.v1`, `growth.v1`, `technicals.v1`, `valuation.v1`, `risk_register.v1`) are validated by their exact version/rule-set identifier without inventing synthetic revision strings.
- If a saved manifest references an unsupported version or revision, verification returns `calculation_implementation_unavailable` and lists the exact unsupported identifiers. The engine never silently substitutes a newer version or revision and claims an exact historical replay.
