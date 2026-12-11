# T30 — End-to-End Research Workflow Completion & Validation

## 1. Stage 1 & 2 — Workflow Blockers Identified and Fixed

1. **Legacy Pilot Onboarding Blocker (`CompanyOnboardingPanel.tsx`, `ClassificationReviewQueue.tsx`):**
   - **Defect:** Under T29-R1, `assign_sector_template()` requires a persisted reviewed `company_classification.v1` record (`422` if missing). However, `CompanyOnboardingPanel` only rendered a direct `Assign <template_id>` button (`assignment_source="exact_classification"`) for `template_assignment_pending` companies, and `ClassificationReviewQueue` also exposed `Assign <template_id>` for legacy companies (`IREDA`, `INFY`) that lacked a `NormalizedRecord`.
   - **Fix:** Updated `CompanyOnboardingPanel` to render the pre-filled Analyst-Reviewed Classification Onboarding form when `onboarding_state === "template_assignment_pending"` and `normalized_record_id` is null (saving via `upsertCompanyClassification` with `classification_source="analyst_reviewed"` and `auto_assign_template=true`), and changed direct assignment to `assignment_source="manual"`. Updated `ClassificationReviewQueue` to hide the direct `Assign` button when `legacy_classification_unreviewed` is present so operators use `Approve & Assign Template`.
2. **Stale Profile Summary After Onboarding (`ResearchWorkspace.tsx`):**
   - **Defect:** `onClassificationUpdated` updated `classification` state without re-fetching `/research-profile`, leaving `dataCoverage`, `expectedOutcome`, and `readinessNotes` stale after onboarding.
   - **Fix:** `ResearchWorkspace` now refreshes `getCompanyResearchProfile(companyId, securityId)` on classification updates.

## 2. Stage 3 — Permitted Data Acquisition (`acquire_tejhq_market_data.py`)

- Added `backend/scripts/acquire_tejhq_market_data.py` to fetch paginated NSE daily OHLCV bars (`year >= 2024`) from the registered `TejHQ Indian Markets (NSE Bhavcopy Parquet)` (`permitted`) source, record `SourceRetrieval` / `RawPayload` / `NormalizedRecord` provenance (including `failed` retrievals on HTTP/pagination errors), persist `MarketObservation`s (`unadjusted`, `INR`), and calculate `technicals.v1` indicators.
- Executed for onboarded `research_ready` companies `IRFC` and `RVNL`:
  - `IRFC`: `731` NSE bars (`latest_trading_date: 2026-12-10`), `8,041` `technicals.v1` indicators.
  - `RVNL`: `731` NSE bars (`latest_trading_date: 2026-12-10`), `8,041` `technicals.v1` indicators.
- No unauthorized scraping, HTTP 403 bypasses, fabricated statements, or silent company classifications were performed.

## 3. Stage 4 — Six-Company Live SQLite Validation (`2026-12-11`, `as_of_date=2026-12-10`)

| Company | Onboarding State | Readiness Outcome | Financials / Market Bars / Technicals | Report & PDF |
| :--- | :--- | :--- | :--- | :--- |
| `IREDA` | `template_assignment_pending` | `blocked` | `2` / `729` / `8,019` | Blocked in UI until explicitly reviewed/assigned |
| `INFY` | `template_assignment_pending` | `blocked` | `2` / `729` / `8,019` | Blocked in UI until explicitly reviewed/assigned |
| `IRFC` | `research_ready` | `partial_eligible` | `0` / `731` / `8,041` | `8` sections, `4` missing-data disclosures, valid `%PDF-` (`15,196` bytes) |
| `RVNL` | `research_ready` | `partial_eligible` | `0` / `731` / `8,041` | `8` sections, `4` missing-data disclosures, valid `%PDF-` (`15,139` bytes) |
| `TCS` | `classification_pending` | `blocked` | `0` / `0` / `0` | Blocked `422` |
| `HDFCBANK` | `classification_pending` | `blocked` | `0` / `0` / `0` | Blocked `422` |

- **Live Coverage (`backend/equityintel.db`):** `2,641` companies, `2,644` securities, `2` with financials, `4` with market data (`INFY`, `IREDA`, `IRFC`, `RVNL`), `0` complete-report-eligible, `2` partial-report-eligible (`IRFC`, `RVNL`), `2,639` legitimately blocked.
- **Unresolved Blockers:** Live NSE quote and BSE scrip-list APIs return `HTTP 403`; `IRFC` and `RVNL` lack ingested audited financial statements; `TCS` and `HDFCBANK` await analyst classification review.
