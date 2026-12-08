# ADR-0012: Valuation Engine Methodology and Architecture Proposal

Status: Revised Proposal (Pending Review & Approval)  
Date: 2026-12-08  
Task: T15 — Valuation Engine  
Prerequisites: T06 (Provenance), T08 (Corporate Actions), T09 (Financials + `closing_diluted_shares` prerequisite), T10 (Quality), T11 (Ratios), T12 (Growth), T14 (Sector Templates & Suitability)

---

## 1. Status and Decision Context

T14 established deterministic sector-template classification (`non_financial_operating_company`, `lender_nbfc`) and valuation method suitability (`primary`, `eligible`, `secondary`, `limited`, `unsuitable`), without performing valuation calculations. T15 introduces the deterministic, auditable valuation engine.

This revision incorporates mandatory financial-methodology review decisions covering point-in-time share-count alignment (`closing_diluted_shares`), strict lender asset-quality gating, temporal/corporate-action alignment, market-price staleness, consistent DCF mid-year terminal-value discounting, negative cash-flow and reinvestment-rate rules, and exact T10 quality-rule mapping.

---

## 2. Scope and Non-Goals

### In Scope
- Deterministic valuation calculations for methods permitted by a company's resolved T14 sector template.
- Strict separation of reported inputs, derived historical metrics, user-supplied assumptions, and valuation outputs.
- Immutable assumption, input, and template snapshots for full historical reproducibility.
- T10 quality-gate enforcement and T14 suitability enforcement.
- Stage 1 (initial implementation): **P/E**, **P/B**, **FCFF DCF**, and **Residual Income**.

### Explicit Non-Goals
- **No AI/LLM** assumption generation, narrative synthesis, or classification inference.
- **No silent defaults** for WACC, cost of equity, terminal growth rate, tax rate, margins, reinvestment rates, or forecasts.
- **No forward consensus/analyst estimates** or fabricated financial data.
- **No silent substitution** of `weighted_average_diluted_shares` for point-in-time `closing_diluted_shares`.
- **No automated trading signals**, buy/sell recommendations, or portfolio optimization.
- **No live/intraday price feeds** (uses T07/T08 daily `MarketObservation` closes).
- **Stage 2 deferred methods**: **DDM** and **EV/EBITDA**.

---

## 3. T14 Suitability Integration

Every valuation request resolves the company's T14 `SectorTemplateAssignment` (or exact classification) as of `valuation_date`:

| Method ID | Non-Financial Operating Company | Lender / NBFC | Stage |
| :--- | :--- | :--- | :--- |
| `fcff_dcf` | `eligible` | `unsuitable` (blocked) | Stage 1 |
| `pe` | `eligible` | `secondary` (caveated) | Stage 1 |
| `pb` | `secondary` (caveated) | `primary` | Stage 1 |
| `residual_income` | `secondary` (caveated) | `eligible` | Stage 1 |
| `ddm` | `limited` | `limited` | Stage 2 (Deferred) |
| `ev_ebitda` | `eligible` | `unsuitable` (blocked) | Stage 2 (Deferred) |

**Enforcement rules:**
1. An `unresolved` T14 classification rejects valuation with HTTP `422` (`unresolved_classification`).
2. A method marked `unsuitable` **must not be calculated**; the engine persists/returns `status = "unsuitable"` with the T14 rationale.
3. `secondary` and `limited` methods execute only when explicitly requested and carry their `suitability_tier` and `limitations` into `ValuationRun`.
4. T14 `suitability` and input/quality `readiness` remain independent.

---

## 4. Financial Input Catalogue & T09 Prerequisites

### Available Canonical Inputs in Repository (T07–T14)
- **Market Data (`market_observations`)**: `close` (`Numeric(18, 4)`), `trading_date`, `currency`, `price_unit`, `adjustment_policy` (`unadjusted`, `split_bonus_adjusted`, `total_return_adjusted`).
- **Corporate Actions (`corporate_actions`)**: `action_type` (`SPLIT`, `BONUS`, `DIVIDEND`, `RIGHTS`), `ex_date`, `ratio_numerator`, `ratio_denominator`, `cash_amount`, `currency`, `verification_status`.
- **Income Statement (`financial_line_items`)**: `revenue_from_operations`, `other_income`, `total_income`, `total_expenses`, `cost_of_goods_sold`, `gross_profit`, `ebit`, `finance_costs`, `profit_before_tax`, `profit_after_tax`, `weighted_average_diluted_shares`.
- **Balance Sheet (`financial_line_items`)**: `total_assets`, `total_equity`, `total_equity_and_liabilities`, `total_debt`, `current_assets`, `current_liabilities`, `inventories`, `trade_receivables`, `cash_and_equivalents`.
- **Cash Flow (`financial_line_items`)**: `operating_cash_flow`, `investing_cash_flow`, `financing_cash_flow`, `fx_effect_on_cash`, `net_change_in_cash`, `capital_expenditure`.
- **Ratios (`ratio_results`)**: `eps`, `roe`, `roa`, `roce`, `debt_to_equity`, `interest_coverage`.

### Mandatory T09 Prerequisite Before Stage 1 Implementation
- **`balance_sheet.closing_diluted_shares`** (unit matching share-count scaling, e.g. `crores` or `units`): Point-in-time diluted share count aligned with `period_end`.
  - `weighted_average_diluted_shares` is permitted **only** for annual diluted EPS in `pe`.
  - `pb` strictly requires `closing_diluted_shares`; if unavailable, `pb` returns `insufficient_data` (never substitutes `weighted_average_diluted_shares`).
  - `fcff_dcf` and `residual_income` require `closing_diluted_shares` for `intrinsic_value_per_share`. If `closing_diluted_shares` is unavailable, **total `enterprise_value` (DCF) and total `equity_value` (DCF/RI) are still calculated and stored**, while `intrinsic_value_per_share` is stored as `NULL` with `missing_inputs = ["balance_sheet.closing_diluted_shares"]` and an explicit warning.

### Missing / Deferred Canonical Inputs
- `income_statement.ebitda`, `income_statement.depreciation_and_amortization`, `balance_sheet.minority_interest`, `balance_sheet.preferred_equity`, `balance_sheet.lease_liabilities` (Ind AS 116) — deferred to Stage 2 (`ev_ebitda`).
- `cash_flow.dividends_paid` / annualized split-adjusted `dividend_per_share` — deferred to Stage 2 (`ddm`).
- Lender asset-quality/regulatory keys (`gross_npa`, `net_npa`, `capital_adequacy_ratio`, `net_interest_income`, `provision_coverage_ratio`) — defined in T14 `METRIC_REGISTRY`, required for Lender P/B strict gating, remain `insufficient_data` until ingested in T09.

---

## 5. Temporal Integrity, Market-Price Staleness & Share-Basis Alignment

### A. Temporal Integrity (Anti-Look-Ahead)
- `price_date <= valuation_date` (strictly enforced).
- `FinancialPeriod.published_at <= valuation_date` whenever `published_at IS NOT NULL`. Periods published after `valuation_date` are excluded to prevent look-ahead bias.
- If `published_at IS NULL`, `PRV_PUBLICATION_DATE` warning is carried; automatic period selection requires `period_end <= valuation_date` and records `unknown_publication_date` in `warnings_json`.
- Selected `MarketObservation` must belong to the target `security_id` (specific exchange and share class), and `price_date`, `period_end`, and `published_at` are persisted on `ValuationRun`.

### B. Market-Price Freshness, Same-Day EOD Semantics & Observed-Session Proxy
T15a uses **completed end-of-day (EOD)** `market_observations` only; `valuation_date` is a calendar date (not an intraday timestamp), and incomplete, intraday, or live market observations are never used (intraday valuation is outside T15a scope). Select the latest completed EOD observation on or before `valuation_date` (`price_date <= valuation_date`). Measure the staleness gap over the half-open interval `(price_date, valuation_date]` using the following deterministic **observed-session proxy** algorithm:
1. Count each calendar date $d \in (\text{price\_date}, \text{valuation\_date}]$ at most once, regardless of how many securities have observations on that exchange and date.
2. For each date $d$ strictly before `valuation_date` (`price_date < d < valuation_date`):
   - If any security on the same exchange (`NSE` or `BSE`) has a completed EOD `market_observations` record on date $d$, count $d$ as an observed active session.
   - Else if $d$ is a weekday (Monday–Friday), count $d$ via the weekday fallback (do **not** silently assume it was an exchange holiday).
   - Else ($d$ is Saturday or Sunday), exclude $d$ from the weekday fallback.
3. For `valuation_date` itself (when `price_date < valuation_date`):
   - Include `valuation_date` **only** if completed EOD `market_observations` records from other securities on the same exchange establish `valuation_date` as an active completed session.
   - If no completed EOD observation exists on `valuation_date`, do **not** count `valuation_date` merely because it is a weekday.
4. Preserve `holiday_calendar_applied: false` (per T07 ADR-0004): missing market data and exchange holidays cannot be reliably distinguished without an official exchange holiday calendar, so `observed_session_proxy_gap` remains an approximation, **not** an authoritative exchange-session count.

Thresholds on `observed_session_proxy_gap`:
- **0–2**: acceptable; freshness metadata recorded.
- **3–5**: allowed with `stale_market_price` warning in `warnings_json`.
- **> 5**: returns `status = "insufficient_data"` (stale market price).

### C. Corporate-Action Share-Basis Alignment (Reusing T08)
When using `unadjusted` market close $P_{\text{close}}$ on `price_date` alongside a financial statement at `period_end` (`period_end < price_date`):
- Query T08 `CorporateAction` records for `security_id` where `action_type IN ('SPLIT', 'BONUS')` and `period_end < ex_date <= price_date`.
- If any matching `SPLIT` or `BONUS` has `verification_status != 'verified'`, block calculation (`blocked_by_quality` / `insufficient_data`) to avoid mixing pre-split and post-split bases.
- For verified actions, compute cumulative T08 price factor $\text{cum\_factor} = \prod (\text{ratio\_denominator} / \text{ratio\_numerator})$:
  - $\text{EPS}_{\text{aligned}} = \text{EPS}_{\text{period}} \times \text{cum\_factor}$
  - $\text{Shares}_{\text{aligned}} = \text{closing\_diluted\_shares}_{\text{period}} / \text{cum\_factor}$
  - $\text{BVPS}_{\text{aligned}} = \frac{\text{Total Equity}_{\text{period}}}{\text{Shares}_{\text{aligned}}}$

---

## 6. Detailed Methodology for Each Valuation Method

### A. FCFF Discounted Cash Flow (`fcff_dcf`) — Stage 1
- **Templates**: `non_financial_operating_company` (`eligible`); `lender_nbfc` (`unsuitable`).
- **Required inputs**: `revenue_from_operations`, `ebit`, `total_debt`, `cash_and_equivalents` (all matching currency/unit); `closing_diluted_shares` required for per-share output only.
- **User assumptions (no defaults)**:
  - `forecast_years` $N \in [3, 10]$
  - `revenue_growth_rates`: $[g_1, \dots, g_N]$ with $g_t > -1$ for all $t = 1, \dots, N$ (rates $\le -1$ yield zero/negative projected revenue and return `not_calculable`)
  - `ebit_margins`: $[m_1, \dots, m_N]$
  - `tax_rate` $\tau \in [0, 0.60]$
  - `reinvestment_rates`: explicit forecast-year reinvestment rates $[b_1, \dots, b_{N-1}]$ for years $1$ through $N - 1$, plus optional terminal-year rate `reinvestment_rates[N-1]` ($b_N$)
  - `terminal_roic`: optional explicit terminal ROIC assumption ($\text{ROIC}_\infty > 0$)
  - `wacc` ($r_{\text{wacc}} > 0$ supplied directly) **or** explicit WACC components (`equity_weight`, `debt_weight`, `cost_of_equity`, `pre_tax_cost_of_debt`, `tax_rate`)
  - `terminal_growth_rate` $g_\infty$ satisfying $-1 < g_\infty < r_{\text{wacc}}$ (if $g_\infty \le -1$, next-period terminal cash flow $\text{FCFF}_N(1 + g_\infty) \le 0$; if $g_\infty \ge r_{\text{wacc}}$, Gordon Growth denominator $\le 0$; either violation returns `not_calculable`)
  - `discounting_convention`: `"end_of_year"` (default) or `"mid_year"`
- **WACC Construction & Exclusive Input Rule**:
  - Exactly **one** WACC construction method must be supplied:
    1. **Direct WACC**: supply `wacc` ($r_{\text{wacc}} > 0$) only, with no component WACC fields (`equity_weight`, `debt_weight`, `cost_of_equity`, `pre_tax_cost_of_debt`).
    2. **Component-derived WACC**: supply `equity_weight` ($w_e \ge 0$), `debt_weight` ($w_d \ge 0$), `cost_of_equity` ($K_e > 0$), `pre_tax_cost_of_debt` ($K_d > 0$), and explicit `tax_rate` ($\tau \in [0, 0.60]$), with $|(w_e + w_d) - 1| \le 0.0001$ and $\text{WACC} = w_e K_e + w_d K_d (1 - \tau)$.
  - If **both** direct `wacc` and any component-derived WACC field are supplied, return `status = "not_calculable"` (never silently prefer one method).
  - If **neither** method is supplied (or required component inputs are missing), return `status = "insufficient_data"` (never infer capital structure weights or missing components).
  - Invalid weights or rates return `not_calculable`. All supplied inputs are retained verbatim in `assumptions_json` (`assumption_hash`), and derived `wacc` is recorded in `derived_metrics_json`.
- **Formulas**:
  - For $t = 1, \dots, N$:
    - $R_t = R_{t-1} (1 + g_t)$, $\quad \text{EBIT}_t = R_t \cdot m_t$
    - **Loss-period tax rule**: If $\text{EBIT}_t > 0$, $\text{NOPAT}_t = \text{EBIT}_t (1 - \tau)$; if $\text{EBIT}_t \le 0$, $\text{Tax}_t = 0$ and $\text{NOPAT}_t = \text{EBIT}_t$ (no automatic tax refund assumed without an NOL model).
    - **Reinvestment-rate rule**: Defined strictly for $\text{NOPAT}_t > 0$ as $\text{FCFF}_t = \text{NOPAT}_t (1 - b_t)$. If $\text{NOPAT}_t \le 0$, proportional `reinvestment_rate` is invalid and returns `not_calculable`.
  - **Discounting & Terminal Value timing**:
    - End-of-year: $\text{PV}(\text{FCFF}_t) = \frac{\text{FCFF}_t}{(1 + r_{\text{wacc}})^t}$; $\text{TV}_N = \frac{\text{FCFF}_N (1 + g_\infty)}{r_{\text{wacc}} - g_\infty}$ (at $t = N.0$); $\text{PV}(\text{TV}_N) = \frac{\text{TV}_N}{(1 + r_{\text{wacc}})^N}$.
    - Consistent mid-year (both explicit and terminal perpetuity cash flows occur mid-year): $\text{PV}(\text{FCFF}_t) = \frac{\text{FCFF}_t}{(1 + r_{\text{wacc}})^{t - 0.5}}$; $\text{PV}(\text{TV}_N) = \frac{\text{TV}_N}{(1 + r_{\text{wacc}})^{N - 0.5}}$.
  - **Bridge**: $\text{EV} = \sum \text{PV}(\text{FCFF}_t) + \text{PV}(\text{TV}_N)$; $\text{Net Debt} = \text{Total Debt} - \text{Cash}$; $\text{Equity Value} = \text{EV} - \text{Net Debt}$; $\text{Per-Share Value} = \text{Equity Value} / \text{Shares}_{\text{aligned}}$.
- **Terminal ROIC, Reinvestment, and Numerical Tolerance Rules**:
  - **Growth–Reinvestment–ROIC identity**: Sustainable terminal growth is governed by $\text{terminal\_growth} = \text{terminal\_reinvestment\_rate} \times \text{terminal\_roic}$, using an **absolute tolerance** of `0.001` in decimal-rate units ($\left|\text{terminal\_growth} - \text{terminal\_reinvestment\_rate} \times \text{terminal\_roic}\right| \le 0.001$, **not** a relative percentage tolerance).
  - **Zero or negative `terminal_roic`**: If `terminal_roic` is supplied and `terminal_roic <= 0`, return `status = "not_calculable"`, even when `terminal_growth_rate = 0` (never silently bypass ROIC validation when terminal growth is zero).
  - **Permitted terminal reinvestment-rate range** (identical for supplied and implied positive `terminal_roic > 0`):
    - Positive terminal growth ($g_\infty > 0$): requires $0 < b_{\text{terminal}} < 1$ (positive reinvestment yielding positive $\text{FCFF}_N$).
    - Zero terminal growth ($g_\infty = 0$): requires $b_{\text{terminal}} = 0$ ($\text{FCFF}_N = \text{NOPAT}_N > 0$).
    - Negative terminal growth ($g_\infty < 0$, subject to $g_\infty < r_{\text{wacc}}$): requires $b_{\text{terminal}} < 0$ ($\text{FCFF}_N = \text{NOPAT}_N(1 - b_{\text{terminal}}) > 0$).
    - Any terminal reinvestment rate $b_{\text{terminal}} \ge 1.0$ (producing $\text{FCFF}_N \le 0$) is rejected as `not_calculable`.
  - **Deterministic Year-$N$ (Transition-to-Terminal) Reinvestment Precedence**:
    Year $N$ is the **transition-to-terminal year**, so its reinvestment rate $b_N$ must be identical across base-case $\text{FCFF}_N$, Terminal Value $\text{TV}_N$, and base-case valuation:
    - *Both `terminal_roic` and `reinvestment_rates[N-1]` supplied*: if $|g_\infty - b_N \cdot \text{ROIC}_\infty| \le 0.001$ and the sign/range rules above hold, use the explicitly supplied `reinvestment_rates[N-1]` for both $\text{FCFF}_N$ and $\text{TV}_N$; otherwise return `not_calculable`.
    - *Only `terminal_roic` supplied (`reinvestment_rates[N-1]` omitted)*: derive $b_N = g_\infty / \text{ROIC}_\infty$ (validating range rules) and use this exact derived $b_N$ for **both** $\text{FCFF}_N$ and $\text{TV}_N$.
    - *Only `reinvestment_rates[N-1]` supplied (`terminal_roic` omitted)*: use the supplied $b_N$ for **both** $\text{FCFF}_N$ and $\text{TV}_N$, and emit `unverified_terminal_reinvestment` in `warnings_json`:
      - If $b_N = 0$ and $g_\infty = 0$: valid, `implied_terminal_roic` is `"undefined"` (`NULL`) in `outputs_json`.
      - If $b_N = 0$ and $g_\infty \neq 0$: return `not_calculable` (non-zero growth with zero reinvestment).
      - If $b_N \ge 1.0$: return `not_calculable` ($\text{FCFF}_N \le 0$).
      - If $b_N \neq 0$: compute $\text{implied\_terminal\_roic} = g_\infty / b_N$ and **require $\text{implied\_terminal\_roic} > 0$** (matching supplied `terminal_roic > 0`). Any combination implying zero or negative terminal ROIC (e.g., $g_\infty > 0$ with $b_N < 0$, $g_\infty < 0$ with $b_N > 0$, or $g_\infty = 0$ with $b_N \neq 0$) is rejected as `not_calculable`.
    - *Neither `terminal_roic` nor `reinvestment_rates[N-1]` supplied*: return `status = "insufficient_data"` (missing terminal assumption; never invent a default).
  - **Explicit-year ($t < N$) reinvestment and negative values**: Explicit forecast-year reinvestment rates $[b_1, \dots, b_{N-1}]$ apply to years $1$ through $N-1$. Negative $b_t < 0$ and $b_t > 1.0$ are allowed in explicit years $t < N$ (with `negative_reinvestment_warning` when $b_t < 0$). Negative `enterprise_value` or negative `equity_value` is **never floored to zero**; exact values are preserved with `negative_enterprise_value` / `negative_equity_value` warnings.
- **Sensitivity ($5 \times 5$ Grid Preserving Terminal Consistency)**:
  - Varies `wacc` ($\pm 1.0\%, \pm 0.5\%, 0$) and `terminal_growth_rate` ($\pm 1.0\%, \pm 0.5\%, 0$). Explicit forecast-year reinvestment rates for years $1$ through $N-1$ ($b_1, \dots, b_{N-1}$) remain **unchanged** across all scenarios. Each of the 25 scenarios `(wacc_s, g_s)` is stored individually in `sensitivity_json` (with `wacc`, `terminal_growth_rate`, `scenario_terminal_reinvestment_rate`, `scenario_implied_terminal_roic`, `status`, `enterprise_value`, `equity_value`, `intrinsic_value_per_share`, `warnings`, `reason`).
  - Any scenario violating `-1 < g_s < wacc_s` or `wacc_s <= 0` is marked `status = "not_calculable"` (`null` values).
  - *When `terminal_roic` is supplied*: derive $b_{N,s} = g_s / \text{terminal\_roic}$, validate $b_{N,s} < 1.0$ and sign consistency with $g_s$, and apply $b_{N,s}$ consistently to **both** scenario $\text{FCFF}_{N,s}$ and scenario $\text{TV}_{N,s}$; invalid scenarios are marked `not_calculable`.
  - *When `terminal_roic` is omitted*: keep `reinvestment_rates[N-1]` ($b_N$) for both scenario $\text{FCFF}_{N,s}$ and $\text{TV}_{N,s}$, recompute `implied_terminal_roic_s = g_s / b_N` (or `NULL` if $g_s = b_N = 0$), reject scenarios implying zero or negative terminal ROIC as `not_calculable`, and retain `unverified_terminal_reinvestment` on valid scenarios. No scenario may silently violate $g_s = b_{N,s} \times \text{ROIC}_{\infty,s}$.

### B. Price-to-Earnings (`pe`) — Stage 1
- **Templates**: `non_financial_operating_company` (`eligible`), `lender_nbfc` (`secondary`).
- **Inputs**: `MarketObservation.close` (`unadjusted`), `annual` `FinancialPeriod` (`quarterly` EPS is not used or annualized), `profit_after_tax`, `weighted_average_diluted_shares` (diluted EPS only), plus T08 `cum_factor` if splits/bonuses occurred in `(period_end, price_date]`.
- **Formula**: $\text{EPS}_{\text{aligned}} = \frac{\text{PAT}}{\text{Weighted Avg Diluted Shares}} \times \text{cum\_factor}$; $\text{P/E} = \frac{P_{\text{close}}}{\text{EPS}_{\text{aligned}}}$.
- **Failure**: $\text{EPS}_{\text{aligned}} \le 0 \Rightarrow$ `not_calculable`. Forward EPS is never manufactured; peer multiples are deferred.

### C. Price-to-Book (`pb`) — Stage 1
- **Templates**: `lender_nbfc` (`primary`), `non_financial_operating_company` (`secondary`).
- **Inputs**: `MarketObservation.close`, `balance_sheet.total_equity`, `balance_sheet.closing_diluted_shares`, plus T08 `cum_factor`.
- **Strict Lender Asset-Quality Gate**: For `lender_nbfc`, `gross_npa`, `net_npa`, and `capital_adequacy_ratio` must all be present and non-null. If any is absent, return `status = "insufficient_data"` listing the missing keys (distinct from `blocked_by_quality`).
- **Formula**: $\text{BVPS}_{\text{aligned}} = \frac{\text{Total Equity}}{\text{closing\_diluted\_shares} / \text{cum\_factor}}$; $\text{P/B} = \frac{P_{\text{close}}}{\text{BVPS}_{\text{aligned}}}$.
- **Failure**: $\text{Total Equity} \le 0$ or $\text{BVPS}_{\text{aligned}} \le 0 \Rightarrow$ `not_calculable`; $0 < \text{BVPS}_{\text{aligned}} < 1.00$ adds `near_zero_book_value` warning.

### D. Residual Income (`residual_income`) — Stage 1
- **Templates**: `lender_nbfc` (`eligible`), `non_financial_operating_company` (`secondary`).
- **Inputs**: $B_0 = \text{balance\_sheet.total\_equity}$; `closing_diluted_shares` for per-share output only (total `equity_value` still computed if shares are absent).
- **Strict Lender Asset-Quality & Capital Gate**: For `lender_nbfc`, `gross_npa`, `net_npa`, and `capital_adequacy_ratio` are **mandatory inputs** (matching Lender P/B), even though they do not appear in the Residual Income formula itself. A metric being mathematically unnecessary for the formula does not override the lender-specific gate:
  - Missing metric or `reported_value IS NULL` $\rightarrow$ `status = "insufficient_data"` listing the missing keys.
  - T10 failed rule with `severity = "error"` on `PRV_RETRIEVAL_STATUS`, `PRV_LICENSING_STATUS`, or `FIN_BS_ACCOUNTING_IDENTITY` $\rightarrow$ `status = "blocked_by_quality"` (no NPA/CRAR rules are invented beyond `fin_quality.v1`).
  - T14 suitability tier `eligible` and valuation readiness remain separate classifications.
- **Assumptions**: `cost_of_equity` ($r_e > 0$), `forecast_years` ($N \in [3, 10]$), `forecast_roes`, `payout_ratios` ($p_t \in [0, 1]$), `terminal_persistence` ($\omega \in [0, 1)$).
- **Formulas**:
  - $\text{NI}_t = B_{t-1} \cdot \text{ROE}_t$; $\text{RI}_t = B_{t-1} (\text{ROE}_t - r_e)$; $B_t = B_{t-1} + \text{NI}_t (1 - p_t)$.
  - $\text{TV}_N = \frac{\text{RI}_N \cdot \omega}{1 + r_e - \omega}$; $\text{Equity Value} = B_0 + \sum_{t=1}^{N} \frac{\text{RI}_t}{(1 + r_e)^t} + \frac{\text{TV}_N}{(1 + r_e)^N}$.
- **Failure**: $B_0 \le 0 \Rightarrow$ `not_calculable`; $1 + r_e - \omega \le 0 \Rightarrow$ `not_calculable`.

### E. EV/EBITDA (`ev_ebitda`) — Stage 2 First Candidate (`T15b`) & F. DDM (`ddm`) — Stage 2 Deferred (`T15c`)
- **`ev_ebitda` (First Stage 2 candidate)**: Deferred until T09/T10 adds canonical `depreciation_and_amortization`, `minority_interest`, `preferred_equity`, and `lease_liabilities` (`lender_nbfc` remains `unsuitable`).
- **`ddm` (Deferred after `ev_ebitda`)**: Deferred until dividend history, T08 split-adjusted annual regular DPS aggregation, and regular vs. special dividend separation are supported.

---

## 7. T10 Quality-Gate Matrix (Exact Repository Rule IDs)

Rule IDs verified from `backend/app/quality/rules.py`:

| Method | Required Inputs | Statement Domain | Blocking T10 Rules (`status='failed'`, `severity='error'` $\rightarrow$ `blocked_by_quality`) | Non-Blocking Warnings | Missing Inputs ($\rightarrow$ `insufficient_data`) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `pe` | `close`, `profit_after_tax`, `weighted_average_diluted_shares` | `income_statement`, provenance | `PRV_RETRIEVAL_STATUS`, `PRV_LICENSING_STATUS`, `FIN_IS_TOTAL_INCOME`, `FIN_IS_PROFIT_BEFORE_TAX` | `PRV_PUBLICATION_DATE`, `STR_PERIOD_DURATION`, `XPR_PERIOD_GAP`, `XPR_LARGE_CHANGE` | Any required input `None`/absent, or $>5$ missing price sessions |
| `pb` (Operating) | `close`, `total_equity`, `closing_diluted_shares` | `balance_sheet`, provenance | `PRV_RETRIEVAL_STATUS`, `PRV_LICENSING_STATUS`, `FIN_BS_ACCOUNTING_IDENTITY` | Same as above | Any required input `None`/absent, or $>5$ missing price sessions |
| `pb` (Lender) | `close`, `total_equity`, `closing_diluted_shares`, `gross_npa`, `net_npa`, `capital_adequacy_ratio` | `balance_sheet`, provenance | `PRV_RETRIEVAL_STATUS`, `PRV_LICENSING_STATUS`, `FIN_BS_ACCOUNTING_IDENTITY` | Same as above | Any required input (including NPA/CRAR) `None`/absent, or $>5$ missing price sessions |
| `fcff_dcf` | `revenue_from_operations`, `ebit`, `total_debt`, `cash_and_equivalents` (+ `closing_diluted_shares` for per-share) | `income_statement`, `balance_sheet`, provenance | `PRV_RETRIEVAL_STATUS`, `PRV_LICENSING_STATUS`, `FIN_IS_TOTAL_INCOME`, `FIN_IS_PROFIT_BEFORE_TAX`, `FIN_BS_ACCOUNTING_IDENTITY` | Same as above (`FIN_CF_NET_CHANGE` does not block unless CF items used) | Missing core IS/BS inputs (missing `closing_diluted_shares` omits per-share only) |
| `residual_income` (Operating) | `total_equity` (+ `closing_diluted_shares` for per-share) | `balance_sheet`, provenance | `PRV_RETRIEVAL_STATUS`, `PRV_LICENSING_STATUS`, `FIN_BS_ACCOUNTING_IDENTITY` | Same as above | Missing `total_equity` (missing `closing_diluted_shares` omits per-share only) |
| `residual_income` (Lender) | `total_equity`, `gross_npa`, `net_npa`, `capital_adequacy_ratio` (+ `closing_diluted_shares` for per-share) | `balance_sheet`, provenance | `PRV_RETRIEVAL_STATUS`, `PRV_LICENSING_STATUS`, `FIN_BS_ACCOUNTING_IDENTITY` | Same as above | Missing `total_equity` or NPA/CRAR (missing `closing_diluted_shares` omits per-share only) |

---

## 8. Calculation Statuses, Precision, and Storage (`ValuationRun`)

- **Statuses**: `calculated`, `insufficient_data`, `blocked_by_quality`, `not_calculable`, `unsuitable`.
- **Precision**: Python `Decimal` throughout; `Numeric(20, 4)` (`ROUND_HALF_UP`) for `enterprise_value`, `equity_value`, and `intrinsic_value_per_share`; `Numeric(20, 6)` for `multiple_value`.
- **Append-only `valuation_runs` table**:
  - Identity & links: `id`, `company_id`, `security_id` (nullable), `financial_period_id` (nullable), `template_assignment_id` (nullable), `template_id`, `template_revision`, `suitability_tier`, `method_id`, `formula_version` (`"valuation.v1"`).
  - Dates & policy: `valuation_date`, `price_date`, `period_end`, `published_at`, `adjustment_policy`, `currency`, `status`.
  - Distinct numeric outputs (never floored): `enterprise_value`, `equity_value`, `intrinsic_value_per_share`, `multiple_value`.
  - Audit snapshots: `reported_inputs_json`, `derived_metrics_json`, `assumptions_json`, `assumption_hash`, `sensitivity_json`, `missing_inputs_json`, `warnings_json`, `limitations_json`, `validation_refs_json`, `explanation`, `created_by`, `calculated_at`, `created_at`.

---

## 9. API Proposal

Prefix: `/api/v1/valuations`
- `GET /api/v1/valuations/methods`: List methods, stage status, and `formula_version`.
- `POST /api/v1/valuations/companies/{company_id}/calculate`: Run a valuation with explicit `method_id`, `valuation_date`, optional `security_id` / `price_date` / `financial_period_id`, and `assumptions`.
- `GET /api/v1/valuations/companies/{company_id}/history`: Retrieve append-only historical valuation runs.
- `GET /api/v1/valuations/{valuation_id}`: Retrieve a single `ValuationRun` with full snapshots.

---

## 10. Hand-Calculated Verification Examples

### Example 1: P/E with Post-Period 1:2 Stock Split
- `period_end = 2026-03-31`: `PAT = 1,200.00 cr`, `weighted_average_diluted_shares = 24.00 cr` ($\text{EPS}_{\text{period}} = \text{INR } 50.00$).
- Verified T08 `SPLIT` on `ex_date = 2026-05-10` (2-for-1: `ratio_numerator = 2`, `ratio_denominator = 1`, `cum_factor = 0.50`).
- `price_date = 2026-06-01`: `unadjusted` $P_{\text{close}} = \text{INR } 625.00$.
- $\text{EPS}_{\text{aligned}} = 50.00 \times 0.50 = \text{INR } 25.00$; $\text{P/E} = \frac{625.00}{25.00} = \mathbf{25.000000\times}$.

### Example 2: Lender P/B (Strict Gate Satisfied)
- `total_equity = 16,000.00 cr`, `closing_diluted_shares = 100.00 cr`, `gross_npa = 1.8%`, `net_npa = 0.4%`, `capital_adequacy_ratio = 17.2%`.
- $P_{\text{close}} = \text{INR } 480.00$; $\text{BVPS} = 16,000 / 100 = \text{INR } 160.00$; $\text{P/B} = \frac{480.00}{160.00} = \mathbf{3.000000\times}$.

### Example 3: FCFF DCF (Positive Growth, Zero Growth, Negative Growth, and Invalid Terminal ROIC)
Base inputs: $R_0 = 1000.00\text{ cr}$, $g_{1..3} = 10\%$, $m_{1..3} = 20\%$, $\tau = 25\%$, `reinvestment_rates[0:2]` ($b_{1,2}$) $= 30\%$, $r_{\text{wacc}} = 12\%$ (or $w_e = 0.80, w_d = 0.20, K_e = 13.125\%, K_d = 10.0\%, \tau = 25\% \Rightarrow 0.80 \times 13.125\% + 0.20 \times 10.0\% \times 0.75 = 12.00\%$), $\text{Net Debt} = 150.00\text{ cr}$, `closing_diluted_shares = 10.00 cr`.
- **3a. Positive Terminal Growth ($g_\infty = 4\%$, $b_3 = 30\%$, $\text{ROIC}_\infty = 13.33\%$)**:
  - Absolute tolerance check: $|0.04 - 0.30 \times 0.1333| = 0.00001 \le 0.001$ (valid; uses explicit $b_3 = 0.30$).
  - Explicit FCFFs: $\text{FCFF}_1 = 115.50$, $\text{FCFF}_2 = 127.05$, $\text{FCFF}_3 = 139.755$; $\text{TV}_3 = \frac{139.755 \times 1.04}{0.12 - 0.04} = 1,816.8150\text{ cr}$.
  - **End-of-Year**: $\sum \text{PV}(\text{FCFF}) = 303.8833\text{ cr}$; $\text{PV}(\text{TV}_3) = 1,293.1730\text{ cr}$; $\text{EV} = \mathbf{1,597.0564\text{ cr}}$; $\text{Equity Value} = \mathbf{1,447.0564\text{ cr}}$; **Per Share = INR 144.7056**.
  - **Consistent Mid-Year** ($(1.12)^{0.5} = 1.0583005244$): $\sum \text{PV}(\text{FCFF}) = 321.5999\text{ cr}$; $\text{PV}(\text{TV}_3) = 1,368.5657\text{ cr}$; $\text{EV} = \mathbf{1,690.1656\text{ cr}}$; $\text{Equity Value} = \mathbf{1,540.1656\text{ cr}}$; **Per Share = INR 154.0166**.
- **3b. Zero Terminal Growth ($g_\infty = 0\%$, $b_3 = 0\%$, $\text{ROIC}_\infty = 12\%$, End-of-Year)**:
  - $|0 - 0 \times 0.12| = 0 \le 0.001$ (valid). $\text{FCFF}_3 = \text{NOPAT}_3 \times (1 - 0) = 199.65\text{ cr}$; $\text{TV}_3 = \frac{199.65}{0.12} = 1,663.7500\text{ cr}$.
  - $\text{PV}(\text{FCFF}_{1,2}) = 103.1250 + 101.2835 = 204.4085\text{ cr}$; $\text{PV}(\text{FCFF}_3) = \frac{199.65}{1.12^3} = 142.1069\text{ cr}$; $\text{PV}(\text{TV}_3) = \frac{1,663.75}{1.12^3} = 1,184.2244\text{ cr}$.
  - $\text{EV} = \mathbf{1,530.7398\text{ cr}}$; $\text{Equity Value} = \mathbf{1,380.7398\text{ cr}}$; **Per Share = INR 138.0740**.
- **3c. Invalid Terminal ROIC ($g_\infty = 0\%$, $\text{ROIC}_\infty = 0\%$ or $-5\%$; or $g_\infty < 0$ with $b_3 > 0$ when $\text{ROIC}_\infty$ omitted)**:
  - Returns `status = "not_calculable"` immediately (`terminal_roic <= 0` and implied $\text{ROIC}_\infty \le 0$ are both rejected).
- **3d. Negative Terminal Growth ($g_\infty = -2\%$, $b_3 = -10\%$, $\text{ROIC}_\infty$ omitted)**:
  - $\text{implied\_terminal\_roic} = \frac{-0.02}{-0.10} = +20.00\% > 0$ (valid; emits `unverified_terminal_reinvestment` warning). $\text{FCFF}_3 = 199.65 \times (1 - (-0.10)) = 219.615\text{ cr}$; $\text{TV}_3 = \frac{219.615 \times 0.98}{0.12 - (-0.02)} = 1,537.3050\text{ cr}$.

### Example 4: Residual Income (Lender / NBFC, 3-Year Horizon)
- $B_0 = 1000.00\text{ cr}$, `closing_diluted_shares = 10.00 cr`, `gross_npa = 1.8%`, `net_npa = 0.4%`, `capital_adequacy_ratio = 17.2%`, $r_e = 14\%$, $\text{ROE}_{1..3} = 18\%$, $p_{1..3} = 25\%$, $\omega = 0.50$.
- $t=1$: $\text{RI}_1 = 40.00$, $\text{PV} = 35.0877$, $B_1 = 1135.00$; $t=2$: $\text{RI}_2 = 45.40$, $\text{PV} = 34.9338$, $B_2 = 1288.225$; $t=3$: $\text{RI}_3 = 51.5290$, $\text{PV} = 34.7806$.
- $\text{TV}_3 = \frac{51.5290 \times 0.50}{1 + 0.14 - 0.50} = 40.2570$, $\text{PV}(\text{TV}_3) = 27.1723$.
- $\text{Equity Value} = \mathbf{1,131.9745\text{ cr}}$; **Per Share = INR 113.1975**.

### Example 5: Observed-Session Proxy with Missing Exchange Observations
- Target security `price_date = 2026-06-05` (Friday), `valuation_date = 2026-06-11` (Thursday).
- Interval `(2026-06-05, 2026-06-11]`:
  - `2026-06-06` (Sat), `2026-06-07` (Sun): excluded.
  - `2026-06-08` (Mon): other NSE securities have `market_observations` $\rightarrow$ +1.
  - `2026-06-09` (Tue): no NSE security has `market_observations` $\rightarrow$ +1 via weekday fallback (not silently assumed to be a holiday).
  - `2026-06-10` (Wed): other NSE securities have `market_observations` $\rightarrow$ +1.
  - `2026-06-11` (`valuation_date`, Thu): no NSE security has `market_observations` yet $\rightarrow$ +0 (excluded because `valuation_date` is not counted merely for being a weekday).
- Result: `observed_session_proxy_gap = 3` $\rightarrow$ allowed with `stale_market_price` warning and `holiday_calendar_applied: false`.

---

## 11. Proposed Implementation Sequence

1. **T09 Prerequisite Patch (minimal)**: Document and validate `closing_diluted_shares` in T09/T14 canonical metric checks.
2. **T15a (Stage 1)**: Implement `ValuationRun` + Alembic migration `0013`, `pe`, `pb`, `fcff_dcf` (end-of-year + consistent mid-year + $5 \times 5$ sensitivity), `residual_income`, `/api/v1/valuations` endpoints, and hand-calculated tests.
3. **T15b (Stage 2 — First Candidate: `ev_ebitda`)**: Extend T09/T10 with `depreciation_and_amortization`, `minority_interest`, `preferred_equity`, and `lease_liabilities`; enable `ev_ebitda`.
4. **T15c (Stage 2 — Deferred: `ddm`)**: Add split-adjusted annual regular DPS aggregation and regular vs. special dividend classification; enable `ddm`.

---

## 12. Scope Boundary & Deferred Data Dependencies

- **Exchange holiday calendar**: T15a retains the observed-session proxy (`holiday_calendar_applied: false`) and preserves that limitation in `limitations_json`; an official NSE/BSE holiday calendar is deferred to a separate data task.

---

## Post-Implementation Correctness Remediation

1. **Corporate-Action Share Alignment for DCF & Residual Income**: Reused T08 verified `SPLIT`/`BONUS` alignment (`_resolve_t08_split_bonus_factor` via `_resolve_aligned_closing_shares`) for `fcff_dcf` and `residual_income`, adjusting only the per-share denominator while preserving total `enterprise_value` and `equity_value` and recording `cum_split_bonus_factor`, `original_closing_diluted_shares`, and `closing_diluted_shares_aligned` in `derived_metrics_json`. Unverified actions block per-share valuation (`blocked_by_quality`).
2. **T10 Validation Completeness**: `_evaluate_t10_gates` now verifies that every required method-specific T10 rule (`PRV_RETRIEVAL_STATUS`, `PRV_LICENSING_STATUS`, and statement-domain `FIN_*` rules) has an evaluated `ValidationResult` row for the selected `FinancialPeriod`, returning `insufficient_data` with `missing_inputs_json` when validation coverage is missing or partial, while preserving `blocked_by_quality` for failed blocking rules and `warnings_json` for non-blocking warnings.
3. **P/E Diluted Share Validation**: `pe` now rejects `weighted_average_diluted_shares <= 0` (both zero and negative) as `not_calculable`, while missing shares return `insufficient_data`.
4. **T10 Validation Scope Correction**: `_evaluate_t10_gates` now filters `ValidationResult` strictly by `rule_set_id == "fin_quality.v1"`, `entity_type == "financial_period"`, `entity_id == period.id`, `financial_period_id == period.id`, and `company_id == period.company_id`, preventing unrelated rule sets, company-level rows, or cross-company rows from satisfying T10 completeness.
