# ADR-0015: Structured Non-AI Research Report

Status: Accepted  
Date: 2026-12-09  
Task: T18 — Structured research report without AI  
Prerequisites: T05 (Securities), T06 (Provenance), T07 (Market Data), T09 (Financials), T10 (Quality), T11 (Ratios), T12 (Growth), T13 (Technicals), T14 (Sector Templates), T15 (Valuations), T16 (Risk Register), T17 (Investor Frameworks)

---

## 1. Context and Non-AI Principle

T18 generates deterministic, reproducible, structured equity research reports from persisted database artifacts (T05–T17) and optional analyst-written section notes without any LLM/AI integration.

Every report explicitly states that it is informational research, not personalized investment advice or a solicitation to buy or sell securities. No buy/sell recommendations or fabricated metrics are generated.

---

## 2. Claim Separation and Traceability

Every report section (`cover`, `executive_summary`, `financial_analysis`, `technical_analysis`, `valuation`, `investor_frameworks`, `risk_register`, `limitations_and_methodology`) separates content into explicit typed entries (`claim_type`):

1. `reported_fact`: Direct T09 financial line items or T07 market observations, always carrying `period_end` (or `trading_date`), `unit`, and provenance IDs (`data_source_id`, `retrieval_id`, `normalized_record_id`, `financial_period_id` / `market_observation_id`).
2. `calculated_result`: Persisted T11 ratios, T12 growth rates, T13 technical indicators, T15 valuation outputs, T16 risk entries, or T17 framework criterion results, carrying `period_end` / `trading_date`, `unit`, and `formula_version` / `catalogue_version` plus source run ID.
3. `analyst_assumption`: User/analyst-supplied valuation assumptions (`ValuationRun.assumptions_json`), T16 analyst-supplied macro/governance/stress inputs, or optional analyst-written section notes passed in the report request.
4. `interpretation`: Deterministic, plain-language template summaries derived solely from the verified statuses and figures above.

---

## 3. Temporal, Security, and Quality Integrity

- **Temporal boundary (`as_of_date`)**:
  - Financial periods: `published_at <= as_of_date` (or `period_end <= as_of_date` when `published_at` is unknown, recorded as a limitation).
  - Market & technical observations: `trading_date <= as_of_date`.
  - Valuation runs: `valuation_date <= as_of_date`, matching `security_id`, exact `financial_period_id == period.id` against the resolved report financial period (whether explicitly requested or automatically selected), AND `published_at` must be known and `<= as_of_date`. Runs with `financial_period_id IS NULL`, a mismatched `financial_period_id`, `published_at IS NULL`, or `published_at > as_of_date` are excluded and recorded in `limitations_json` and `missing_data_json`.
  - Risk assessment runs: `assessment_date <= as_of_date` AND `assessed_at <= as_of_date` AND `created_at <= as_of_date`. Security-specific runs must match the report's selected `security_id`; company-wide runs (`security_id IS NULL`) are eligible as secondary fallback when no matching security-specific run exists (or when no security is selected). Runs for another security are never selected.
  - Framework assessment runs: `assessment_date <= as_of_date` AND `evaluated_at <= as_of_date` AND `created_at <= as_of_date` (company-level model; `FrameworkAssessmentRun` has no `security_id`).
- **Security disambiguation**: If `security_id` is omitted and `_resolve_security()` cannot resolve a single active `EQUITY` listing, market, technical, and security-scoped valuation sections record `missing_data` (`security_id`) rather than falling back across multiple securities.
- **T10 Quality Visibility**: Scoped `fin_quality.v1` results for the selected `financial_period_id` are surfaced in `data_coverage_json` and `financial_analysis` (including failed error rules and warnings).
- **Missing Data**: Missing upstream runs or metrics remain explicitly listed in `missing_data_json` and `data_coverage_json`; missing values are never converted to zero.

---

## 4. Persistence and Reproducibility

- Reports are persisted append-only in `research_report_runs` (`ResearchReportRun`) and `research_report_sections` (`ResearchReportSection`) via migration `0016_research_reports`.
- Each run records `report_catalogue_version` (`research_report.v1`), `report_catalogue_revision` (`1.0.0`), `template_id`, `template_revision`, `input_snapshot_json` (exact upstream IDs and timestamps), and a deterministic SHA-256 `content_checksum` over the canonical structured report payload so any saved report can be audited and reproduced identically.

---

## 5. Known Limitations

- PDF export (T19) and frontend report dashboard rendering (T20) are deferred.
- Verified locally on SQLite (`PRAGMA foreign_keys=ON`); live PostgreSQL runtime verification remains deferred.
