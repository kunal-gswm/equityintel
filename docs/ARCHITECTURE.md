# EQUITYINTEL Architecture Overview

EQUITYINTEL is a modular FastAPI + Next.js monorepo built around deterministic `Decimal` calculations, immutable append-only audit runs, and end-to-end source provenance.

---

## 1. High-Level Data Flow

```text
External Filings / Exchange CSVs / Datasets
   │
   ▼
[T06 Provenance]  DataSource ─▶ SourceRetrieval ─▶ RawPayload ─▶ NormalizedRecord
   │
   ├──▶ [T05 Security Master]  Company ─▶ Security (NSE/BSE, ISIN, SymbolHistory)
   ├──▶ [T07 Market Data]      MarketObservation (unadjusted OHLCV)
   │         └──▶ [T08 Corporate Actions]  CorporateAction ─▶ MarketObservationAdjustment
   │                   └──▶ [T13 Technicals]  TechnicalIndicatorResult (technicals.v1)
   └──▶ [T09 Financials]       FinancialPeriod ─▶ FinancialLineItem
             └──▶ [T10 Quality]  ValidationResult (fin_quality.v1)
                       ├──▶ [T11 Ratios]   RatioResult (ratios.v1)
                       └──▶ [T12 Growth]   GrowthResult (growth.v1)
                                 │
                                 ▼
                       [T14 Sector Templates]  SectorTemplateAssignment
                                 │
             ┌───────────────────┼───────────────────┐
             ▼                   ▼                   ▼
     [T15 Valuations]      [T16 Risks]      [T17 Frameworks]
      ValuationRun       RiskAssessmentRun  FrameworkAssessmentRun
             └───────────────────┼───────────────────┘
                                 ▼
                  [T18 Reports + T21 Reproducibility]
               ResearchReportRun + ResearchReportSection
                                 │
                   ┌─────────────┴─────────────┐
                   ▼                           ▼
         [T19 PDF Export]            [T20 Next.js Dashboard]
      ReportLab PDF bytes            Search, Viewer, History
```

---

## 2. Backend Module Responsibilities & ADRs

- **Core App (`backend/app/config.py`, `db.py`, `main.py`, `security.py`)** — [ADR-0001](architecture/ADR-0001-initial-foundation.md), [Security & Operations](SECURITY_AND_OPERATIONS.md):
  - Pydantic `Settings` with production fail-safe validation (HTTPS-only CORS origins, explicit non-default `DATABASE_URL`).
  - SQLite foreign-key enforcement (`PRAGMA foreign_keys=ON`), PostgreSQL-compatible SQLAlchemy models, Alembic migrations (`0001`–`0017`), `get_db()` rollback-on-error, `/api/v1/health`, `/api/v1/ready`, security response headers, and secret redaction.
- **Company & Security Master (`app/securities/`)** — [ADR-0002](architecture/ADR-0002-company-security-master.md):
  - `Company` (`legal_name`, `common_name`, `cin`, `sector`, `industry`) and `Security` (`isin`, `exchange`, `symbol`, `bse_security_code`, `series`, `listing_status`), plus `SecuritySymbolHistory`.
- **Source Registry & Provenance (`app/provenance/`)** — [ADR-0003](architecture/ADR-0003-source-registry-and-provenance.md):
  - `DataSource` (including `licensing_status`), `SourceRetrieval`, `RawPayload` (verbatim bytes/text + `payload_checksum`), and `NormalizedRecord`.
- **Historical Market Data (`app/market_data/`)** — [ADR-0004](architecture/ADR-0004-historical-market-data-ingestion.md):
  - `MarketObservation` stores unadjusted daily OHLCV bars. `NseBhavcopyAdapter.fetch_csv()` enforces HTTPS on port `443`, `ALLOWED_NSE_HOSTS`, controlled redirects (`follow_redirects=False`, max `3` hops), and pre-request public IP validation. Queries filter explicitly by `adjustment_policy` (default `unadjusted`) and optional `data_source_id`.
- **Corporate Actions & Adjusted Prices (`app/corporate_actions/`)** — [ADR-0005](architecture/ADR-0005-corporate-actions-and-adjusted-prices.md):
  - `CorporateAction` (`split`, `bonus`, `rights`, `dividend`) and `MarketObservationAdjustment` (`split_bonus_adjusted`, `total_return_adjusted`). Enforces currency consistency, out-of-the-money rights rejection, and same-day split/bonus + dividend basis validation.
- **Financial Statements & Quality (`app/financials/`, `app/quality/`)** — [ADR-0006](architecture/ADR-0006-financial-statements-data-model.md), [ADR-0007](architecture/ADR-0007-financial-data-quality-validation.md):
  - `FinancialPeriod` (`quarterly`, `half_yearly`, `annual`; `standalone` vs `consolidated`; `published_at`) and `FinancialLineItem` (`reported_value`, `unit`).
  - `fin_quality.v1` evaluates `9` deterministic structural and arithmetic rules (`ValidationResult`) without mutating reported values.
- **Fundamental Ratios & Growth (`app/ratios/`, `app/growth/`)** — [ADR-0008](architecture/ADR-0008-fundamental-financial-ratios.md), [ADR-0009](architecture/ADR-0009-growth-and-trend-analytics.md):
  - `ratios.v1` computes profitability, liquidity, leverage, efficiency, and EPS metrics using `Decimal`, average balance-sheet denominators where prior periods exist, and T10 quality gating.
  - `growth.v1` computes `annual_yoy`, `qoq`, `yoy`, and `hoh` growth percentages only across compatible bases, currencies, and units.
- **Technical Indicators (`app/technicals/`)** — [ADR-0010](architecture/ADR-0010-technical-indicators-engine.md):
  - `technicals.v1` computes `sma` (`20`, `50`), `ema` (`12`, `26`), `macd` (`12, 26, 9`), `rsi` (`14`), `roc` (`12`), `atr` (`14`), `bollinger_bands` (`20, 2`), `volume_sma` (`20`), and `obv` (`OBV_0 = volume_0`), marking bars prior to warmup as `insufficient_history`.
- **Sector Templates & Valuation (`app/sector_templates/`, `app/valuations/`)** — [ADR-0011](architecture/ADR-0011-sector-templates-and-valuation-suitability.md), [ADR-0012](architecture/ADR-0012-valuation-engine.md):
  - Immutable revisioned templates (`lender_nbfc` and `non_financial_operating_company`, `1.0.0`) separate `inapplicable` metrics from missing inputs and gate valuation methods (`supported`, `restricted`, `unsuitable`).
  - `valuation.v1` implements Stage-1 `pe`, `pb`, `fcff_dcf`, and `residual_income` with `closing_diluted_shares` alignment, lender asset-quality gates (`gross_npa`, `net_npa`, `capital_adequacy_ratio`), terminal `g = b * ROIC` validation, and sensitivity grids. (`ev_ebitda` and `ddm` remain deferred.)
- **Risk Register & Investor Frameworks (`app/risks/`, `app/frameworks/`)** — [ADR-0013](architecture/ADR-0013-risk-analysis-and-risk-register.md), [ADR-0014](architecture/ADR-0014-investor-principle-assessments.md):
  - `risk_register.v1` evaluates `14` deterministic risk rules across business, financial, credit, liquidity, market, governance, and macro categories.
  - `frameworks.v1` evaluates `18` criteria across Buffett-inspired, Graham-inspired, Lynch-inspired, and Dimon-inspired risk checklists (no composite score or AI judgment).
- **Research Reports, PDF Export & Reproducibility (`app/reports/`)** — [ADR-0015](architecture/ADR-0015-structured-non-ai-research-report.md), [ADR-0016](architecture/ADR-0016-deterministic-research-report-pdf-export.md), [ADR-0018](architecture/ADR-0018-research-run-reproducibility.md):
  - `ResearchReportRun` + `ResearchReportSection` persist `8` ordered sections with strict `as_of_date` temporal cutoffs, claim classifications, `content_checksum`, `reproducibility_manifest_json`, `reproducibility_hash`, and scenario lineage (`parent_run_id`, `scenario_label`).
  - `pdf.py` renders ReportLab PDFs exclusively from persisted report snapshots without recalculating metrics.

---

## 3. Frontend Architecture (`frontend/src/`)

See [ADR-0017](architecture/ADR-0017-connected-research-dashboard.md):
- `ResearchWorkspace.tsx` orchestrates security search (`SecuritySearchPanel`), report generation (`ReportGenerationForm`), company-scoped report history (`ReportHistoryList`), and 8-section report inspection + PDF download (`ReportViewer`), using `selectionCoordinator.ts` for synchronous request invalidation on security changes.
- `lib/api/client.ts` and `lib/api/research.ts` enforce `cache: "no-store"`, structured `ApiClientError` handling, and `Content-Disposition` filename sanitization.
