# EQUITYINTEL Data Dictionary

Definitions below are derived directly from the SQLAlchemy models, Pydantic schemas, and calculation modules in `backend/app/`.

---

## 1. Core Entities & Provenance Relationships

| Entity / Table | Key Identifiers & Fields | Provenance / Relationships |
| :--- | :--- | :--- |
| `Company` (`companies`) | `id` (UUID), `legal_name`, `common_name`, `cin`, `sector`, `industry` | Parent of `Security`, `FinancialPeriod`, `SectorTemplateAssignment`, `ValuationRun`, `RiskAssessmentRun`, `FrameworkAssessmentRun`, `ResearchReportRun`. |
| `Security` (`securities`) | `id` (UUID), `company_id`, `isin`, `exchange` (`NSE`/`BSE`), `symbol`, `bse_security_code`, `series`, `listing_status`, `currency` | Unique per `(exchange, symbol, series)` / BSE code; linked to `MarketObservation`, `CorporateAction`, `TechnicalIndicatorResult`. |
| `DataSource` (`data_sources`) | `id`, `name`, `source_type`, `licensing_status` (`permitted`, `restricted`, `prohibited`, `unknown`) | Registered upstream source feeding `SourceRetrieval`. |
| `SourceRetrieval` (`source_retrievals`) | `id`, `data_source_id`, `security_id`, `retrieved_at`, `published_at`, `retrieval_status`, `source_reference`, `payload_checksum` | Records every fetch attempt (including failed retrievals). |
| `RawPayload` (`raw_payloads`) | `id`, `retrieval_id`, `content_type`, `raw_content`, `payload_checksum` (SHA-256), `byte_size` | Preserves raw source bytes/text verbatim. |
| `NormalizedRecord` (`normalized_records`) | `id`, `data_source_id`, `retrieval_id`, `raw_payload_id`, `record_domain`, `normalization_status`, `normalized_data_json` | Links parsed records back to `RawPayload` and `SourceRetrieval`. |
| `MarketObservation` (`market_observations`) | `security_id`, `data_source_id`, `trading_date`, `open`, `high`, `low`, `close`, `volume`, `adjustment_policy`, `currency` | Always stores `unadjusted` source OHLCV observations. |
| `CorporateAction` (`corporate_actions`) | `security_id`, `ex_date`, `record_date`, `action_type` (`split`, `bonus`, `rights`, `dividend`), `ratio_numerator`, `ratio_denominator`, `cash_amount`, `offer_price`, `verification_status` | Unique on `(security_id, ex_date, action_type)`. |
| `MarketObservationAdjustment` (`market_observation_adjustments`) | `market_observation_id`, `adjustment_policy`, `adjusted_open/high/low/close`, `adjusted_volume`, `cumulative_price_factor` | Derived separately from unadjusted bars; never overwrites `MarketObservation`. |
| `FinancialPeriod` (`financial_periods`) | `company_id`, `period_start`, `period_end`, `fiscal_year`, `reporting_frequency` (`annual`, `half_yearly`, `quarterly`), `reporting_basis` (`standalone`, `consolidated`), `published_at`, `currency`, `filing_reference` | Temporal eligibility in T17/T18 uses `published_at <= as_of_date` (end of day). |
| `FinancialLineItem` (`financial_line_items`) | `financial_period_id`, `statement_type` (`income_statement`, `balance_sheet`, `cash_flow`), `metric_key`, `original_label`, `reported_value`, `unit`, `original_unit` | Never mutated by T10–T18 calculations. |
| `ValidationResult` (`validation_results`) | `rule_set_id` (`fin_quality.v1`), `entity_type`, `entity_id`, `financial_period_id`, `rule_id`, `severity`, `status` | Gates T11 ratios, T15 valuations, and T16 financial/governance risks. |
| `ResearchReportRun` (`research_report_runs`) | `id`, `company_id`, `security_id`, `as_of_date`, `template_id`, `template_revision`, `content_checksum`, `reproducibility_hash`, `reproducibility_manifest_json`, `parent_run_id`, `scenario_label` | Append-only; owns `8` ordered `ResearchReportSection` rows (`cover`, `executive_summary`, `financial_analysis`, `technical_analysis`, `valuation`, `investor_frameworks`, `risk_register`, `limitations_and_methodology`). |

---

## 2. Units, Period Conventions & Adjustment Policies

- **Financial Units:**
  - `crores`: INR Crores (`10^7` INR) for Indian financial statement line items.
  - `ratio`: Decimal ratio (e.g. `0.290865` for `29.0865%` ROE; rounded to `1e-6` in `ratios.v1`).
  - `multiple`: Multiple (e.g. `asset_turnover`, `pe`, `pb`; `1e-6` in ratios).
  - `percentage`: Percentage points (e.g. `net_npa = 0.99`, `growth_pct = 35.6780` rounded to `1e-4` in `growth.v1`).
  - `per_share`: Per-share currency value (`INR`, e.g. `basic_eps`, `diluted_eps`, `intrinsic_value_per_share`).
- **Period Conventions:**
  - `reporting_basis`: `standalone` and `consolidated` are never mixed within a ratio denominator, growth comparison, or valuation run.
  - `published_at`: Publication timestamp of the filing; when comparative prior-year figures are extracted from a later filing (e.g. Infosys FY24 comparative figures in the `2025-04-17` FY25 SEC filing), `published_at` reflects the filing date (`2025-04-17 12:00:00 UTC`, where `12:00 UTC` is a normalized date-only convention).
- **Market Adjustment Policies:**
  - `unadjusted`: Raw exchange-reported OHLCV.
  - `split_bonus_adjusted`: Backward price/volume adjustment for verified splits, bonuses, and in-the-money rights.
  - `total_return_adjusted`: Backward adjustment including gross pre-tax verified dividends (requires matching currency and unambiguous same-day share basis).

---

## 3. Status Semantics (Never Conflated)

| Concept | System Representation | Meaning |
| :--- | :--- | :--- |
| **Missing Data** | `None` / `missing_inputs_json` / `missing_data_json` | Input was not reported in the source document; never silently converted to `0`. |
| **Insufficient Data** | `insufficient_data` (T10/T12/T15), `insufficient` (T17), `insufficient_history` (T13), `missing_evidence` (T16) | A calculation or check is applicable in principle, but required inputs or warmup observations are unavailable. |
| **Inapplicable Metrics** | `inapplicable` (T14), `not_applicable` (T16), `unsuitable` (T14/T15) | Metric or method is structurally inappropriate for the company's sector template (e.g. `fcff_dcf` or `ebitda` for `lender_nbfc`, or `gross_npa` for `non_financial_operating_company`). |
| **Stale Data** | `stale` / `stale_market_data` / observed-session proxy (`0–2`, `3–5`, `>5` sessions) | Retrieval or latest market observation lags the requested `as_of_date`; measured via observed market dates (`holiday_calendar_applied: false`). |

---

## 4. Research Report Claim Classifications

Every claim persisted in `ResearchReportSection.claims_json` (and preserved in T19 PDF exports) carries one of four classifications:

1. **`reported_fact` (`[REPORTED FACT]`)**: Directly reported source values (financial line items, unadjusted prices, dividends) linked to a `financial_period_id` or provenance `source_ref`.
2. **`calculated_result` (`[CALCULATED RESULT]`)**: Deterministic outputs from T11–T15 engines linked to their persisted result ID (`ratio_result_id`, `growth_result_id`, `indicator_result_id`, `valuation_run_id`).
3. **`analyst_assumption` (`[ANALYST ASSUMPTION]`)**: Explicit user-supplied inputs (DCF growth/margin/WACC/terminal ROIC, risk stress inputs, `analyst_notes`).
4. **`interpretation` (`[INTERPRETATION]`)**: Deterministic summary or framework/risk interpretation derived strictly from persisted evidence without AI/LLM synthesis.
