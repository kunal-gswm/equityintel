# EQUITYINTEL Data Dictionary

All `25` persisted SQLAlchemy entity definitions (`Base.registry.mappers`), table names, columns, and foreign-key relationships below are derived directly from the models and calculation code in `backend/app/`.

---

## 1. Security Master

| Model (`table`) | Key Persisted Fields | Foreign Keys & Audit Behavior |
| :--- | :--- | :--- |
| `Company` (`companies`) | `id` (UUID), `legal_name`, `common_name`, `cin`, `sector`, `industry`, `website`, `created_at`, `updated_at` | Root issuer record; referenced by `IsinIssuer`, `Security`, `FinancialPeriod`, `SectorTemplateAssignment`, and downstream runs. |
| `IsinIssuer` (`isin_issuers`) | `isin` (primary key), `company_id` | `company_id -> companies.id`; composite `(isin, company_id)` issuer mapping ensuring an ISIN maps to a single `Company`. |
| `Security` (`securities`) | `id` (UUID), `company_id`, `isin`, `exchange` (`NSE`/`BSE`), `symbol`, `bse_security_code`, `series`, `security_type`, `listing_status`, `listing_date`, `delisting_date`, `currency`, `created_at`, `updated_at` | Composite foreign key `(isin, company_id) -> (isin_issuers.isin, isin_issuers.company_id)` plus `company_id -> companies.id`; unique listing identity per exchange/symbol/series or BSE code. |
| `SecuritySymbolHistory` (`security_symbol_history`) | `id` (UUID), `security_id`, `old_symbol`, `new_symbol`, `effective_date`, `reason`, `created_at` | `security_id -> securities.id`; append-only symbol change audit log. |

---

## 2. Source Registry & Provenance

| Model (`table`) | Key Persisted Fields | Foreign Keys & Audit Behavior |
| :--- | :--- | :--- |
| `DataSource` (`data_sources`) | `id` (UUID), `provider_name`, `source_type`, `reference_url`, `licensing_status` (`permitted`, `restricted`, `prohibited`, `unknown`), `terms_reference`, `description`, `expected_freshness_hours`, `is_active`, `created_at`, `updated_at` | Registry of external providers and filings. |
| `SourceRetrieval` (`source_retrievals`) | `id` (UUID), `data_source_id`, `security_id`, `retrieved_at`, `published_at`, `retrieval_status`, `source_reference`, `payload_checksum`, `error_detail`, `metadata_json`, `created_at` | `data_source_id -> data_sources.id`, `security_id -> securities.id` (nullable); logs every retrieval attempt including failures (`error_detail`). |
| `RawPayload` (`raw_payloads`) | `id` (UUID), `retrieval_id`, `content_type`, `raw_content`, `payload_checksum` (SHA-256), `byte_size`, `created_at` | `retrieval_id -> source_retrievals.id`; preserves raw source bytes/text verbatim. |
| `NormalizedRecord` (`normalized_records`) | `id` (UUID), `data_source_id`, `retrieval_id`, `raw_payload_id`, `security_id`, `record_domain`, `transformation_id`, `transformed_at`, `normalization_status`, `normalized_data_json`, `notes`, `created_at` | `data_source_id -> data_sources.id`, `retrieval_id -> source_retrievals.id`, `raw_payload_id -> raw_payloads.id`, `security_id -> securities.id` (nullable); bridges raw payloads to domain tables. |

---

## 3. Market Data & Corporate Actions

| Model (`table`) | Key Persisted Fields | Foreign Keys & Audit Behavior |
| :--- | :--- | :--- |
| `MarketObservation` (`market_observations`) | `id` (UUID), `security_id`, `data_source_id`, `retrieval_id`, `normalized_record_id`, `trading_date`, `open`, `high`, `low`, `close`, `volume`, `currency`, `price_unit`, `adjustment_policy`, `retrieved_at`, `created_at` | `security_id -> securities.id`, `data_source_id -> data_sources.id`, `retrieval_id -> source_retrievals.id`, `normalized_record_id -> normalized_records.id`. Stores unadjusted bars (`adjustment_policy="unadjusted"`) and separately derived adjusted bars (`split_bonus_adjusted`, `total_return_adjusted`) without overwriting source bars. |
| `CorporateAction` (`corporate_actions`) | `id` (UUID), `security_id`, `exchange`, `action_type` (`SPLIT`, `BONUS`, `DIVIDEND`, `RIGHTS`, `OTHER`), `announcement_date`, `ex_date`, `record_date`, `ratio_numerator`, `ratio_denominator`, `cash_amount`, `offer_price`, `currency`, `unit`, `verification_status`, `data_source_id`, `retrieval_id`, `normalized_record_id`, `notes`, `created_at` | `security_id -> securities.id`, `data_source_id -> data_sources.id`, `retrieval_id -> source_retrievals.id`, `normalized_record_id -> normalized_records.id`. Unique on `(security_id, ex_date, action_type)`. |
| `MarketObservationAdjustment` (`market_observation_adjustments`) | `id` (UUID), `adjusted_observation_id`, `source_observation_id`, `corporate_action_id` (nullable), `price_factor`, `volume_factor`, `created_at` | `adjusted_observation_id -> market_observations.id`, `source_observation_id -> market_observations.id`, `corporate_action_id -> corporate_actions.id` (nullable: adjustment lineage can reference a corporate action when one applies, without requiring one for every adjustment record). |

---

## 4. Financial Statements & Quality Validation

| Model (`table`) | Key Persisted Fields | Foreign Keys & Audit Behavior |
| :--- | :--- | :--- |
| `FinancialPeriod` (`financial_periods`) | `id` (UUID), `company_id`, `period_start`, `period_end`, `fiscal_year`, `reporting_frequency` (`annual`, `half_yearly`, `quarterly`), `reporting_basis` (`standalone`, `consolidated`), `published_at`, `currency`, `filing_reference`, `data_source_id`, `retrieval_id`, `normalized_record_id`, `created_at`, `updated_at` | `company_id -> companies.id`, provenance FKs (`data_source_id`, `retrieval_id`, `normalized_record_id`). `published_at` governs temporal eligibility (`published_at <= as_of_date`). |
| `FinancialLineItem` (`financial_line_items`) | `id` (UUID), `financial_period_id`, `statement_type` (`income_statement`, `balance_sheet`, `cash_flow`), `metric_key`, `original_label`, `reported_value`, `unit`, `original_value_text`, `original_unit`, `data_source_id`, `retrieval_id`, `normalized_record_id`, `notes`, `created_at` | `financial_period_id -> financial_periods.id`, provenance FKs. Reported values are immutable with respect to downstream T10–T18 calculations. |
| `ValidationResult` (`validation_results`) | `id` (UUID), `entity_type`, `entity_id`, `company_id`, `financial_period_id`, `financial_line_item_id`, `rule_id`, `rule_set_id` (`fin_quality.v1`), `severity`, `status`, `explanation`, `observed_json`, `expected_json`, `validated_at`, `created_at` | `company_id -> companies.id`, `financial_period_id -> financial_periods.id`, `financial_line_item_id -> financial_line_items.id`. Gates T11 ratios, T15 valuations, and T16 financial/governance risks. |

---

## 5. Fundamental & Technical Analytics

| Model (`table`) | Key Persisted Fields | Foreign Keys & Audit Behavior |
| :--- | :--- | :--- |
| `RatioResult` (`ratio_results`) | `id` (UUID), `company_id`, `financial_period_id`, `ratio_id`, `category`, `ratio_value`, `status`, `calculation_method`, `period_frequency`, `reporting_basis`, `currency`, `unit`, `inputs_json`, `validation_refs_json`, `catalogue_version`, `explanation`, `calculated_at`, `created_at` | `company_id -> companies.id`, `financial_period_id -> financial_periods.id`. Persists `Decimal` values rounded to `1e-6` (`ratios.v1`). |
| `GrowthResult` (`growth_results`) | `id` (UUID), `company_id`, `current_period_id`, `comparison_period_id`, `metric_id`, `growth_type` (`annual_yoy`, `qoq`, `yoy`, `hoh`), `reporting_basis`, `current_value`, `previous_value`, `growth_pct`, `status`, `currency`, `unit`, `inputs_json`, `validation_refs_json`, `catalogue_version`, `explanation`, `calculated_at`, `created_at` | `company_id -> companies.id`, `current_period_id -> financial_periods.id`, `comparison_period_id -> financial_periods.id`. Compares only compatible bases, currencies, and units; `growth_pct` rounded to `1e-4` (`growth.v1`). |
| `TechnicalIndicatorResult` (`technical_indicator_results`) | `id` (UUID), `security_id`, `data_source_id`, `trading_date`, `indicator_id`, `parameter_key`, `parameters_json`, `adjustment_policy`, `value`, `components_json`, `status`, `unit`, `input_start_date`, `input_end_date`, `observation_count`, `retrieval_refs_json`, `catalogue_version`, `explanation`, `calculated_at`, `created_at` | `security_id -> securities.id`, `data_source_id -> data_sources.id`. Persists `Decimal` indicator values (`1e-6`) and component dicts (`macd`, `bollinger_bands`) under `technicals.v1`. |

---

## 6. Sector Templates, Valuation, Risk & Frameworks

| Model (`table`) | Key Persisted Fields | Foreign Keys & Audit Behavior |
| :--- | :--- | :--- |
| `SectorTemplateAssignment` (`sector_template_assignments`) | `id` (UUID), `company_id`, `template_id`, `previous_template_id`, `template_definition_version`, `template_revision`, `template_snapshot_json`, `assignment_reason`, `effective_date`, `assigned_by`, `assignment_source`, `is_current`, `changed_at`, `created_at` | `company_id -> companies.id`. Stores immutable `template_snapshot_json` per assignment; partial unique index enforces at most one `is_current` row per company. |
| `ValuationRun` (`valuation_runs`) | `id` (UUID), `company_id`, `security_id`, `financial_period_id`, `template_assignment_id`, `template_id`, `template_revision`, `suitability_tier`, `method_id`, `formula_version`, `valuation_date`, `price_date`, `period_end`, `published_at`, `adjustment_policy`, `currency`, `status`, `enterprise_value`, `equity_value`, `intrinsic_value_per_share`, `multiple_value`, `reported_inputs_json`, `derived_metrics_json`, `assumptions_json`, `assumption_hash`, `outputs_json`, `sensitivity_json`, `missing_inputs_json`, `warnings_json`, `limitations_json`, `validation_refs_json`, `explanation`, `created_by`, `calculated_at`, `created_at` | `company_id -> companies.id`, `security_id -> securities.id`, `financial_period_id -> financial_periods.id`, `template_assignment_id -> sector_template_assignments.id`. Append-only run record (`valuation.v1`); never overwrites historical runs. |
| `RiskAssessmentRun` (`risk_assessment_runs`) & `RiskRegisterEntry` (`risk_register_entries`) | Run: `id`, `company_id`, `security_id`, `financial_period_id`, `template_assignment_id`, `template_id`, `template_revision`, `assessment_date`, `rule_set_id`, `assumptions_json`, `assumption_hash`, `stress_results_json`, `validation_refs_json`, `summary_json`, `limitations_json`, `created_by`, `assessed_at`, `created_at`. Entry: `id`, `assessment_run_id`, `company_id`, `rule_id`, `category`, `title`, `description`, `sector_applicability`, `assessment_status`, `likelihood`, `impact`, `evidence_json`, `evidence_period_end`, `evidence_price_date`, `provenance_refs_json`, `monitoring_indicators_json`, `trigger_conditions`, `stress_assumptions_json`, `missing_evidence_json`, `rule_set_id`, `explanation`, `assessed_at`, `created_at` | `RiskAssessmentRun` links to `companies.id`, `securities.id`, `financial_periods.id`, `sector_template_assignments.id`. `RiskRegisterEntry.assessment_run_id -> risk_assessment_runs.id`. Append-only (`risk_register.v1`). |
| `FrameworkAssessmentRun` (`framework_assessment_runs`) & `FrameworkCriterionResult` (`framework_criterion_results`) | Run: `id`, `company_id`, `financial_period_id`, `template_assignment_id`, `template_id`, `template_revision`, `assessment_date`, `catalogue_version`, `catalogue_revision`, `catalogue_snapshot_json`, `not_applicable_criteria_json`, `summary_json`, `limitations_json`, `created_by`, `evaluated_at`, `created_at`. Result: `id`, `assessment_run_id`, `company_id`, `framework_id`, `criterion_id`, `criterion_name`, `status`, `explanation`, `evidence_json`, `metric_values_json`, `period_end`, `unit`, `validation_refs_json`, `provenance_refs_json`, `missing_evidence_json`, `catalogue_revision`, `evaluated_at`, `created_at` | `FrameworkAssessmentRun` links to `companies.id`, `financial_periods.id`, `sector_template_assignments.id`; `FrameworkCriterionResult.assessment_run_id -> framework_assessment_runs.id`. Persists immutable `catalogue_snapshot_json` (`frameworks.v1`). |

---

## 7. Research Reports & Reproducibility

| Model (`table`) | Key Persisted Fields | Foreign Keys & Audit Behavior |
| :--- | :--- | :--- |
| `ResearchReportRun` (`research_report_runs`) | `id` (UUID), `company_id`, `security_id`, `financial_period_id`, `template_assignment_id`, `template_id`, `template_revision`, `as_of_date`, `reporting_basis`, `report_catalogue_version`, `report_catalogue_revision`, `input_snapshot_json`, `data_coverage_json`, `missing_data_json`, `limitations_json`, `methodology_json`, `disclaimer`, `content_checksum` (SHA-256), `parent_run_id`, `scenario_label`, `reproducibility_hash` (SHA-256), `reproducibility_manifest_json`, `created_by`, `generated_at` | `company_id -> companies.id`, `security_id -> securities.id`, `financial_period_id -> financial_periods.id`, `template_assignment_id -> sector_template_assignments.id`, `parent_run_id -> research_report_runs.id`. Append-only; verified by recomputing `content_checksum` and `reproducibility_hash` from persisted records. |
| `ResearchReportSection` (`research_report_sections`) | `id` (UUID), `report_run_id`, `section_key`, `section_title`, `section_order`, `coverage_status`, `summary_text`, `structured_content_json`, `claims_json`, `missing_data_json`, `limitations_json`, `generated_at` | `report_run_id -> research_report_runs.id`. Persists the `8` ordered sections (`cover`, `executive_summary`, `financial_analysis`, `technical_analysis`, `valuation`, `investor_frameworks`, `risk_register`, `limitations_and_methodology`). |

---

## 8. Units, Precision & Period Conventions

- **Units:** `crores` (INR Crores for statement line items and EV/Equity outputs), `ratio` (decimal ratio rounded to `1e-6` in `ratios.v1`), `multiple` (e.g. `asset_turnover`, `pe`, `pb`), `percentage` (e.g. `net_npa`, `growth_pct` rounded to `1e-4` in `growth.v1`), `per_share` (`INR`, e.g. `basic_eps`, `diluted_eps`, `intrinsic_value_per_share`), and `INR` (`MarketObservation.currency`, `CorporateAction.currency`). Technical indicators round to `1e-6` (`ROUND_HALF_UP`).
- **Period Conventions:** `standalone` and `consolidated` reporting bases are never mixed within a ratio denominator, growth comparison, or valuation run. When comparative prior-year figures are extracted from a later filing (e.g. Infosys FY24 comparative figures in the `2025-04-17` FY25 SEC filing), `published_at` reflects that filing date (`2025-04-17 12:00:00 UTC`, where `12:00 UTC` is a normalized date-only convention).
- **Adjustment Policies:** `unadjusted` (raw exchange OHLCV), `split_bonus_adjusted` (splits, bonuses, in-the-money rights), and `total_return_adjusted` (gross pre-tax verified dividends with matching currency and unambiguous same-day share basis).

---

## 9. Status Semantics (Never Conflated)

| Concept | System Status / Representation | Meaning |
| :--- | :--- | :--- |
| **Missing Data** | `None` / `missing_inputs_json` / `missing_data_json` | Input was absent from the source document; never silently converted to `0`. |
| **Insufficient Data** | `insufficient_data` (T10/T11/T12/T15), `insufficient` (T17), `insufficient_history` (T13), `missing_evidence` (T16) | Metric or method is applicable in principle, but required inputs or warmup bars are unavailable. |
| **Inapplicable** | `inapplicable` (T14), `not_applicable` (T16/T17), `unsuitable` (T14/T15) | Metric or method is structurally inappropriate for the company's sector template (e.g. `fcff_dcf` for `lender_nbfc` or `gross_npa` for `non_financial_operating_company`). |
| **Stale Data** | `stale` / `stale_market_data` / observed-session proxy (`0–2`, `3–5`, `>5` sessions) | Retrieval or latest market observation lags `as_of_date`; measured via observed market dates (`holiday_calendar_applied: false`). |
| **Not Calculable / Blocked** | `not_calculable` (T15), `blocked_by_quality` (T11/T15), `unable_to_assess` (T16) | Inputs exist or were supplied, but mathematical/consistency constraints fail (e.g. `terminal_roic <= 0` or `g != b * ROIC`) or T10 quality gates fail. |

---

## 10. Research Report Claim Classifications

Every claim in `ResearchReportSection.claims_json` (and preserved in T19 PDF exports) carries one of four `claim_type` values:
1. **`reported_fact` (`[REPORTED FACT]`)**: Directly reported source values linked to `financial_period_id` or provenance `source_ref`.
2. **`calculated_result` (`[CALCULATED RESULT]`)**: Deterministic outputs from T11–T15 linked to their persisted result ID.
3. **`analyst_assumption` (`[ANALYST ASSUMPTION]`)**: Explicit user-supplied inputs (DCF assumptions, risk stress inputs, `analyst_notes`).
4. **`interpretation` (`[INTERPRETATION]`)**: Deterministic summary or framework/risk interpretation derived strictly from persisted evidence without AI/LLM synthesis.
