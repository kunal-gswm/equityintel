# T22 — End-to-End Pilot Research Validation Report

**Baseline Commit:** `bfd981869ebcad1a8b8a9e69a6d32a7fb53e37d8`  
**Database:** Local SQLite (`backend/equityintel.db` copy + isolated `test_t22_pilot_validation.py` fixture DB)  
**Evaluation As-Of Date:** `2026-12-08` (historical cutoff test at `2025-04-16`)

---

## 1. Acceptance Criteria Summary

| Criterion | Status | Summary |
| :--- | :--- | :--- |
| Pilot subjects & real acquired records | **PASS** | IREDA (`INE202E01016`, `Financial Services` / `NBFC`, standalone) and Infosys (`INE009A01021`, `Information Technology` / `IT Services`, consolidated) validated from persisted records without fabricated inputs. |
| Data quality (T10) & missing-data preservation | **PASS** | IREDA FY24/FY25 each record 5 `passed` and 4 `insufficient_data` rules; Infosys FY24/FY25 each record 9 `passed` rules. Missing fields remain missing and are never converted to zero. |
| Sector suitability & gating (T14/T15) | **PASS** | IREDA resolves to `lender_nbfc` (`1.0.0`); Infosys resolves to `non_financial_operating_company` (`1.0.0`). Inapplicable metrics are separated from missing inputs; `fcff_dcf` is `unsuitable` for IREDA. |
| Valuation numerical completion (T15) | **BLOCKED** | Valuation gating works as designed (`PASS`), but intrinsic value outputs are blocked (`insufficient_data`) by missing upstream filing inputs (`closing_diluted_shares`, `weighted_average_diluted_shares`, `gross_npa`, `net_npa`, `capital_adequacy_ratio`, `total_debt`). |
| Independent calculation reconciliation | **PASS** | Representative ratios, growth rates, and technical indicators (`SMA_20`, `SMA_50`, `ROC_12`, `OBV`) match independent `Decimal` calculations to 6 decimal places (`0.000000` diff). |
| Temporal integrity | **PASS** | At `as_of_date=2025-04-16`, IREDA includes FY25 (published `2025-04-15`) while Infosys excludes FY25 (published `2025-04-17`) and falls back to FY24 (`2024-04-18`), with zero leakage from `2026-12-08` runs. |
| Research reports & PDF/API parity (T18/T19) | **PASS** | Both reports persist all 8 ordered sections, claim classifications (`[REPORTED FACT]`, `[CALCULATED RESULT]`, etc.), provenance, and matching PDF/JSON API outputs. |
| Reproducibility & immutability (T21) | **PASS** | Manifests validate (`manifest_valid=True`), same-config reruns return `exact_match` (`diffs=[]`), scenario runs record `assumptions_or_config_changed`, and original runs remain immutable. |

---

## 2. Pilot Subjects & Data Quality (T10 / T14)

### 2.1 IREDA (`Indian Renewable Energy Development Agency Limited`)
- **Security:** `NSE:IREDA` (`series=EQ`, `ISIN=INE202E01016`, `currency=INR`, `729` unadjusted EOD bars `2024-01-01` to `2026-12-08`).
- **Financial Periods (Standalone, Annual):**
  - `FY2023-24` (`2023-04-01` to `2024-03-31`, published `2024-04-20 15:24:00`): `profit_after_tax=1252.23`, `profit_before_tax=1685.24`, `total_equity=8559.43` (crores), `net_npa=0.99` (%).
  - `FY2024-25` (`2024-04-01` to `2025-03-31`, published `2025-04-15 19:53:00`): `revenue_from_operations=6742`, `profit_after_tax=1699`, `profit_before_tax=2104`, `total_equity=10266` (crores).
- **T10 Quality:** `5 passed`, `4 insufficient_data` (`FIN_IS_TOTAL_INCOME`, `FIN_IS_PROFIT_BEFORE_TAX`, `FIN_BS_ACCOUNTING_IDENTITY`, `FIN_CF_NET_CHANGE`) per period due to PIB press-release scope. Missing metrics are not zero-filled.
- **T14 Sector Resolution:** `lender_nbfc` (`rev=1.0.0`, `source=exact_classification`).
  - Supported methods: `pb`, `residual_income`
  - Restricted methods: `ddm`, `pe`
  - Unsuitable methods: `fcff_dcf`, `ev_ebitda`
  - Inapplicable metrics (`17`): `gross_profit`, `gross_profit_margin`, `ebitda`, `ebitda_margin`, `ebit`, `operating_profit_margin`, `capital_expenditure`, `free_cash_flow`, `free_cash_flow_growth`, `inventories`, `current_assets`, `current_liabilities`, `current_ratio`, `quick_ratio`, `inventory_turnover`, `receivables_turnover`, `roce`.
  - Missing required inputs: `net_interest_income`, `total_assets`, `roa`, `gross_npa`, `net_npa`, `capital_adequacy_ratio`, `eps`, `book_value_per_share`.

### 2.2 Infosys (`Infosys Limited`)
- **Security:** `NSE:INFY` (`series=EQ`, `ISIN=INE009A01021`, `currency=INR`, `729` unadjusted EOD bars `2024-01-01` to `2026-12-08`, `4` verified dividends).
- **Financial Periods (Consolidated, Annual):**
  - `FY2023-24` (`2023-04-01` to `2024-03-31`, published `2024-04-18 12:00:00`).
  - `FY2024-25` (`2024-04-01` to `2025-03-31`, published `2025-04-17 12:00:00`).
- **T10 Quality:** `9 passed` rules for both periods.
- **T14 Sector Resolution:** `non_financial_operating_company` (`rev=1.0.0`, `source=exact_classification`).
  - Supported methods: `fcff_dcf`, `ev_ebitda`, `pe`
  - Restricted methods: `pb`, `ddm`, `residual_income`
  - Unsuitable methods: `[]`
  - Inapplicable metrics (`10`): `net_interest_income`, `net_interest_margin`, `gross_npa`, `net_npa`, `provision_coverage_ratio`, `credit_cost`, `capital_adequacy_ratio`, `loan_book_growth`, `deposit_growth`, `cost_to_income_ratio`.
  - Missing required inputs: `total_debt`, `debt_to_equity`, `eps`. (`total_debt` is intentionally not inferred from lease liabilities; `closing_diluted_shares` is not fabricated.)

---

## 3. Independent Calculation Reconciliation (`Decimal`)

### 3.1 Fundamental Ratios (T11)

| Company | Period | Ratio ID | Formula & Inputs | Unit / Rounding | App Output | Independent `Decimal` | Diff |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| IREDA | FY24 | `roe` | `1252.23 / 8559.43` (single-period fallback) | `ratio` (`1e-6`) | `0.146298` | `0.146298` | `0.000000` |
| IREDA | FY25 | `roe` | `1699 / ((8559.43 + 10266) / 2)` | `ratio` (`1e-6`) | `0.180501` | `0.180501` | `0.000000` |
| IREDA | FY25 | `net_profit_margin` | `1699 / 6742` | `ratio` (`1e-6`) | `0.252002` | `0.252002` | `0.000000` |
| Infosys | FY25 | `net_profit_margin` | `26750 / 162990` | `ratio` (`1e-6`) | `0.164120` | `0.164120` | `0.000000` |
| Infosys | FY25 | `operating_profit_margin` | `34424 / 162990` | `ratio` (`1e-6`) | `0.211203` | `0.211203` | `0.000000` |
| Infosys | FY25 | `roe` | `26750 / ((88116 + 95818) / 2)` | `ratio` (`1e-6`) | `0.290865` | `0.290865` | `0.000000` |
| Infosys | FY25 | `roa` | `26750 / ((137814 + 148903) / 2)` | `ratio` (`1e-6`) | `0.186595` | `0.186595` | `0.000000` |
| Infosys | FY25 | `roce` | `34424 / (((137814 - 38794) + (148903 - 42850)) / 2)` | `ratio` (`1e-6`) | `0.335724` | `0.335724` | `0.000000` |
| Infosys | FY25 | `current_ratio` | `97099 / 42850` | `ratio` (`1e-6`) | `2.266021` | `2.266021` | `0.000000` |
| Infosys | FY25 | `cash_ratio` | `24455 / 42850` | `ratio` (`1e-6`) | `0.570712` | `0.570712` | `0.000000` |
| Infosys | FY25 | `asset_turnover` | `162990 / ((137814 + 148903) / 2)` | `multiple` (`1e-6`) | `1.136940` | `1.136940` | `0.000000` |

### 3.2 Growth Analytics (T12, `annual_yoy`)

| Company | Metric ID | Formula (`(curr - prev) / prev * 100`) | Rounding | App Output (%) | Independent `Decimal` (%) | Diff |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| IREDA | `net_profit_growth` | `(1699 - 1252.23) / 1252.23 * 100` | `1e-4` | `35.6780` | `35.6780` | `0.0000` |
| IREDA | `total_equity_growth` | `(10266 - 8559.43) / 8559.43 * 100` | `1e-4` | `19.9379` | `19.9379` | `0.0000` |
| Infosys | `revenue_growth` | `(162990 - 153670) / 153670 * 100` | `1e-4` | `6.0649` | `6.0649` | `0.0000` |
| Infosys | `operating_profit_growth` | `(34424 - 31747) / 31747 * 100` | `1e-4` | `8.4323` | `8.4323` | `0.0000` |
| Infosys | `net_profit_growth` | `(26750 - 26248) / 26248 * 100` | `1e-4` | `1.9125` | `1.9125` | `0.0000` |
| Infosys | `total_assets_growth` | `(148903 - 137814) / 137814 * 100` | `1e-4` | `8.0464` | `8.0464` | `0.0000` |
| Infosys | `total_equity_growth` | `(95818 - 88116) / 88116 * 100` | `1e-4` | `8.7408` | `8.7408` | `0.0000` |
| Infosys | `operating_cash_flow_growth` | `(35694 - 25210) / 25210 * 100` | `1e-4` | `41.5867` | `41.5867` | `0.0000` |
| Infosys | `free_cash_flow_growth` | `(33457 - 23009) / 23009 * 100` | `1e-4` | `45.4083` | `45.4083` | `0.0000` |

### 3.3 Technical Indicators (T13, `2026-12-08`, `unadjusted`, `729` bars)

| Security | Indicator | Formula / Convention | App Output | Independent `Decimal` | Diff |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `IREDA` | `sma:period=20` | Mean of last 20 closes | `123.550500` | `123.550500` | `0.000000` |
| `IREDA` | `sma:period=50` | Mean of last 50 closes | `113.282800` | `113.282800` | `0.000000` |
| `IREDA` | `roc:period=12` | `(C_t - C_{t-12}) / C_{t-12} * 100` | `-5.654854` | `-5.654854` | `0.000000` |
| `IREDA` | `obv:default` | Cumulative signed volume (`OBV_0 = V_0 = 49275011`) | `2677130840.000000` | `2677130840.000000` | `0.000000` |
| `INFY` | `sma:period=20` | Mean of last 20 closes | `1151.715000` | `1151.715000` | `0.000000` |
| `INFY` | `sma:period=50` | Mean of last 50 closes | `1118.349000` | `1118.349000` | `0.000000` |
| `INFY` | `roc:period=12` | `(C_t - C_{t-12}) / C_{t-12} * 100` | `12.546937` | `12.546937` | `0.000000` |
| `INFY` | `obv:default` | Cumulative signed volume (`OBV_0 = V_0 = 2808451`) | `-36211348.000000` | `-36211348.000000` | `0.000000` |

*Note on OBV:* `app/technicals` initializes `OBV_0 = volume_0` rather than `0`. When initialized to `0`, the independent calculation differed by exact `volume_0` (`49,275,011` for IREDA and `2,808,451` for INFY); using `OBV_0 = volume_0` reconciles to `0.000000` difference.

---

## 4. Valuation Availability, Risks (T16), and Frameworks (T17)

### 4.1 Valuation Gating (T15)
- **IREDA:**
  - `fcff_dcf`: `status=unsuitable`, `suitability_tier=unsuitable` (blocked by `lender_nbfc` template).
  - `pb`: `status=insufficient_data`, `suitability_tier=primary`, `missing=['balance_sheet.closing_diluted_shares', 'balance_sheet.gross_npa', 'balance_sheet.net_npa', 'balance_sheet.capital_adequacy_ratio']`.
  - `residual_income`: `status=insufficient_data`, `suitability_tier=eligible`, `missing=['balance_sheet.gross_npa', 'balance_sheet.net_npa', 'balance_sheet.capital_adequacy_ratio']`.
  - `pe`: `status=insufficient_data`, `suitability_tier=secondary`, `missing=['income_statement.weighted_average_diluted_shares']`.
- **Infosys:**
  - `fcff_dcf`: `status=insufficient_data`, `suitability_tier=eligible`, `missing=['balance_sheet.total_debt']`.
  - `pe`: `status=insufficient_data`, `suitability_tier=eligible`, `missing=['income_statement.weighted_average_diluted_shares']`.
  - `pb`: `status=insufficient_data`, `suitability_tier=secondary`, `missing=['balance_sheet.closing_diluted_shares']`.
  - `residual_income`: `status=insufficient_data`, `suitability_tier=secondary`, `missing=['assumptions.forecast_years', 'assumptions.forecast_roes', 'assumptions.payout_ratios', 'assumptions.terminal_persistence']`.

### 4.2 Risk Register (T16, 14 rules each)
- **IREDA:** `RISK_GOV_DISCLOSURE_AND_QUALITY` (`assessed`, `low/low`), `RISK_MKT_DRAWDOWN_AND_VOLATILITY` (`assessed`, `high/high`), `6` operating risks marked `not_applicable`, `6` lender/assumption risks marked `missing_evidence` (`gross_npa`, `net_npa`, `capital_adequacy_ratio`, `provision_coverage_ratio`, `ratio.roa`, `assumptions.*`).
- **Infosys:** `5` risks `assessed` (`RISK_BUS_MARGIN_COMPRESSION`, `RISK_BUS_REVENUE_AND_EARNINGS_DECLINE`, `RISK_FIN_CASH_FLOW_WEAKNESS`, `RISK_LIQ_WORKING_CAPITAL_PRESSURE`, `RISK_GOV_DISCLOSURE_AND_QUALITY` all `low/low`; `RISK_MKT_DRAWDOWN_AND_VOLATILITY` `high/high`), `4` lender risks `not_applicable`, `4` risks `missing_evidence` (`ratio.debt_to_equity`, `ratio.interest_coverage`, `assumptions.*`).

### 4.3 Investor Frameworks (T17)
- **IREDA (`13` criteria):** `3 pass` (`BUF_PROFITABILITY_CONSISTENCY`, `BUF_ROE_AND_CAPITAL_EFFICIENCY`, `GRH_EARNINGS_CONSISTENCY`), `10 insufficient`.
- **Infosys (`17` criteria):** `5 pass` (`BUF_OCF_AND_EARNINGS_QUALITY`, `BUF_PROFITABILITY_CONSISTENCY`, `BUF_ROE_AND_CAPITAL_EFFICIENCY`, `DIM_LIQUIDITY_AND_FUNDING`, `GRH_EARNINGS_CONSISTENCY`), `1 concern` (`BUF_RESILIENCE_AND_GROWTH`), `1 fail` (`LYN_REVENUE_AND_EARNINGS_GROWTH`), `10 insufficient`.

---

## 5. Temporal Integrity, Reports (T18/T19), and Reproducibility (T21)

- **Temporal Integrity (`as_of_date=2025-04-16`):**
  - IREDA selected FY2024-25 (`7e04543c-c610-4635-beca-2d815e994338`, published `2025-04-15 19:53:00`).
  - Infosys excluded FY2024-25 (published `2025-04-17 12:00:00`) and selected FY2023-24 (`066ed680-d487-4440-8483-6bc9cc40748b`, published `2024-04-18 12:00:00`), verified by `26248` appearing in claims and `26750` being absent.
  - Future `2026-12-08` valuation, risk, and framework runs were excluded (`valuation_run_ids={}`, `risk_assessment_run_id=None`, `framework_assessment_run_id=None`).
- **Reports & PDF/API Parity:** Both companies produced all `8` ordered sections (`cover`, `executive_summary`, `financial_analysis`, `technical_analysis`, `valuation`, `investor_frameworks`, `risk_register`, `limitations_and_methodology`) with preserved claim classifications (`[REPORTED FACT]`, `[CALCULATED RESULT]`) verified in both `GET /api/v1/reports/{id}` and `GET /api/v1/reports/{id}/pdf` (`application/pdf`, `%PDF`).
- **Reproducibility (T21):**
  - IREDA baseline `6f7f451b-...` (`checksum=c68f1f57702adcba...`, `hash=f9aab7c8fc473be1...`): rerun returned `exact_match` (`diffs=[]`); scenario run `7bad2a2f-...` (`parent_run_id=6f7f451b-...`, `scenario_label=conservative_notes`) returned `assumptions_or_config_changed` (`diffs=2`); original run remained immutable.
  - Infosys baseline `eb4d109c-...` (`checksum=bd8f58f31af862ca...`, `hash=0c292d760ac55cee...`): rerun returned `exact_match` (`diffs=[]`); scenario run `79f7dcc0-...` returned `assumptions_or_config_changed` (`diffs=2`); original run remained immutable.

---

## 6. Defects Found & Unresolved Limitations

- **Defects Found in T22 End-to-End Run:** None. Earlier data-acquisition defects (SEC/PIB provenance, exact page preservation, component-level dividend verification, duplicate same-`ex_date` feed handling) were resolved prior to `bfd981869ebcad1a8b8a9e69a6d32a7fb53e37d8`.
- **Unresolved Limitations:**
  1. **Missing Official Exchange Holiday Calendar:** Market-price freshness uses the observed-session proxy (`holiday_calendar_applied: false`), not an official NSE/BSE holiday calendar.
  2. **Blocked Intrinsic Valuations:** Full numerical valuation outputs remain `BLOCKED` (`insufficient_data`) for both companies until `closing_diluted_shares`, `weighted_average_diluted_shares`, `total_debt` (Infosys), and `gross_npa` / `net_npa` / `capital_adequacy_ratio` (IREDA) are ingested from full annual/quarterly filings.
  3. **Same-Ex-Date Dividend Uniqueness:** `corporate_actions` enforces unique `(security_id, ex_date, action_type)`, so Infosys's FY24 Special Dividend (`₹8.00` on `2024-05-31`) is recorded in `notes` rather than as a separate row.
