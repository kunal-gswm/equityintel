# EQUITYINTEL

EQUITYINTEL is a deterministic, provenance-backed equity research platform for Indian securities listed on NSE and BSE. It integrates company/security master data, source provenance, unadjusted and corporate-action-adjusted market observations, financial statement validation, fundamental ratios, growth analytics, technical indicators, sector-gated Stage-1 valuations, risk registers, investor-principle checklists, structured non-AI research reports, deterministic PDF export, reproducibility manifests, and a connected Next.js research dashboard.

---

## Implemented Capabilities

| Capability | Scope | API Prefix | Architecture Record |
| :--- | :--- | :--- | :--- |
| Foundation & Operations | FastAPI app, SQLite/PostgreSQL-compatible SQLAlchemy + Alembic, `/api/v1/health`, `/api/v1/ready`, security hardening | `/api/v1/health`, `/api/v1/ready` | [ADR-0001](docs/architecture/ADR-0001-initial-foundation.md), [Security & Ops](docs/SECURITY_AND_OPERATIONS.md) |
| Company & Security Master | Companies, NSE/BSE listings, ISINs, symbol history, search, permitted security-master ingestion, classification onboarding, batch import, & research-profile coverage | `/api/v1/securities` | [ADR-0002](docs/architecture/ADR-0002-company-security-master.md), [T28 Coverage](docs/validation/T28_COVERAGE_AND_VALIDATION.md) |
| Source Provenance | Data source registry, retrieval logs, raw payloads, normalized records | `/api/v1/provenance` | [ADR-0003](docs/architecture/ADR-0003-source-registry-and-provenance.md) |
| Market Data | Daily unadjusted OHLCV ingestion, atomic provenance persistence, query filters | `/api/v1/market-data` | [ADR-0004](docs/architecture/ADR-0004-historical-market-data-ingestion.md) |
| Corporate Actions | Splits, bonuses, rights, dividends, backward-adjusted price/volume series | `/api/v1/corporate-actions` | [ADR-0005](docs/architecture/ADR-0005-corporate-actions-and-adjusted-prices.md) |
| Financial Statements | Annual/half-yearly/quarterly statements, standalone & consolidated bases | `/api/v1/financials` | [ADR-0006](docs/architecture/ADR-0006-financial-statements-data-model.md) |
| Quality Validation | Deterministic structural and accounting checks (`fin_quality.v1`) | `/api/v1/quality` | [ADR-0007](docs/architecture/ADR-0007-financial-data-quality-validation.md) |
| Ratios & Growth | Quality-gated `Decimal` ratios (`ratios.v1`) and YoY/QoQ/HoH growth (`growth.v1`) | `/api/v1/ratios`, `/api/v1/growth` | [ADR-0008](docs/architecture/ADR-0008-fundamental-financial-ratios.md), [ADR-0009](docs/architecture/ADR-0009-growth-and-trend-analytics.md) |
| Technical Indicators | SMA, EMA, MACD, RSI, ROC, ATR, Bollinger Bands, Volume SMA, OBV (`technicals.v1`) | `/api/v1/technicals` | [ADR-0010](docs/architecture/ADR-0010-technical-indicators-engine.md) |
| Sector Templates & Valuation | `lender_nbfc` and `non_financial_operating_company` suitability; Stage-1 P/E, P/B, FCFF DCF, Residual Income | `/api/v1/sector-templates`, `/api/v1/valuations` | [ADR-0011](docs/architecture/ADR-0011-sector-templates-and-valuation-suitability.md), [ADR-0012](docs/architecture/ADR-0012-valuation-engine.md) |
| Risk & Frameworks | 14-rule risk register (`risk_register.v1`) and 4-framework investor checklists (`frameworks.v1`) | `/api/v1/risks`, `/api/v1/frameworks` | [ADR-0013](docs/architecture/ADR-0013-risk-analysis-and-risk-register.md), [ADR-0014](docs/architecture/ADR-0014-investor-principle-assessments.md) |
| Reports, PDF & Reproducibility | 8-section non-AI report (`research_report.v1`), ReportLab PDF export, manifest/checksum verification & scenarios | `/api/v1/reports` | [ADR-0015](docs/architecture/ADR-0015-structured-non-ai-research-report.md), [ADR-0016](docs/architecture/ADR-0016-deterministic-research-report-pdf-export.md), [ADR-0018](docs/architecture/ADR-0018-research-run-reproducibility.md) |
| Research Dashboard | Next.js 15 TypeScript UI: security search, report generation, 8-section viewer, history, PDF export | `/` | [ADR-0017](docs/architecture/ADR-0017-connected-research-dashboard.md) |

*Explicitly outside scope:* AI/LLM narrative synthesis, live broker execution, automated continuous scraping, and user authentication.

---

## Architecture & Technology Stack

- **Backend:** Python 3.12+, FastAPI, SQLAlchemy 2, Alembic, Pydantic Settings, `httpx`, ReportLab (`Decimal` arithmetic throughout financial engines).
- **Database:** Local SQLite for development and verification; PostgreSQL-compatible SQLAlchemy models and Alembic migrations preserved.
- **Frontend:** Next.js 15 (App Router), React 19, TypeScript, CSS design tokens (`frontend/src/styles/tokens.css`).

---

## Repository Structure

```text
equityintel/
├── backend/
│   ├── app/
│   │   ├── config.py                 # Pydantic Settings & production validation
│   │   ├── db.py                     # Engine, session factory, get_db rollback
│   │   ├── main.py                   # FastAPI app, CORS, security headers, health/ready
│   │   ├── security.py               # Secret redaction, filename sanitization, URL/IP checks
│   │   ├── securities/               # T05 Company & security master
│   │   ├── provenance/               # T06 Source registry & raw/normalized provenance
│   │   ├── market_data/              # T07 OHLCV ingestion & queries
│   │   ├── corporate_actions/        # T08 Corporate actions & adjusted prices
│   │   ├── financials/               # T09 Financial periods & line items
│   │   ├── quality/                  # T10 Financial data quality validation
│   │   ├── ratios/                   # T11 Fundamental ratios
│   │   ├── growth/                   # T12 Growth & trend analytics
│   │   ├── technicals/               # T13 Technical indicators
│   │   ├── sector_templates/         # T14 Sector templates & suitability
│   │   ├── valuations/               # T15 Stage-1 valuation engine
│   │   ├── risks/                    # T16 Risk assessment & risk register
│   │   ├── frameworks/               # T17 Investor-principle checklists
│   │   └── reports/                  # T18 Reports, T19 PDF export, T21 reproducibility
│   ├── migrations/                   # Alembic schema revisions (0001–0017)
│   ├── scripts/
│   │   ├── acquire_pilot_data.py     # T22 pilot data ingestion pipeline
│   │   └── prepare_t22_fixtures.py   # T22 on-demand TejHQ fetcher & SHA-256 verifier
│   ├── tests/
│   │   ├── fixtures/t22_actual_pilot/ # Tracked SEC/PIB filings & SHA-256 manifests
│   │   └── test_*.py                 # Backend unit, integration, pilot, and security tests
│   └── pyproject.toml
├── frontend/
│   ├── src/
│   │   ├── app/                      # Next.js App Router layout, page, global styles
│   │   ├── components/               # BackendHealthStatus
│   │   ├── features/
│   │   │   ├── research/             # Workspace, security search, report form, coordinator
│   │   │   └── reports/              # ReportViewer, ReportHistoryList, formatters
│   │   ├── lib/api/                  # Fetch client, sanitization, research API wrappers
│   │   ├── styles/                   # Grey/violet design tokens
│   │   └── types/                    # TypeScript API contracts
│   ├── tests/                        # Node test runner suites (*.test.mjs)
│   └── package.json
├── docs/
│   ├── ARCHITECTURE.md               # System architecture & module responsibilities
│   ├── DATA_DICTIONARY.md            # Entities, units, periods, statuses, & provenance
│   ├── SETUP_AND_REPRODUCIBILITY.md  # Clean-clone setup & T22 fixture preparation
│   ├── SECURITY_AND_OPERATIONS.md    # Security audit, controls, & limitations
│   ├── architecture/                 # ADR-0001 through ADR-0018
│   ├── tasks/INDEX.md                # Task completion index
│   └── validation/                   # T22 acquisition & end-to-end pilot reports
└── .env.example                      # Environment variable defaults
```

---

## Local Setup & Commands

Full clean-clone instructions are in [docs/SETUP_AND_REPRODUCIBILITY.md](docs/SETUP_AND_REPRODUCIBILITY.md). Summary commands:

### Backend

```powershell
cd backend
uv sync --extra dev
uv run alembic upgrade head
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Verify `GET http://127.0.0.1:8000/api/v1/health` and `GET http://127.0.0.1:8000/api/v1/ready`.

### Frontend

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:3000`.

### Lint, Tests, and Build

```powershell
# Backend
cd backend
uv run ruff check .
uv run pytest -q

# Frontend
cd frontend
npm run lint
npm run typecheck
npm test
npm run build
```

---

## Pilot Validation & Known Limitations

- **Pilot Subjects:** **IREDA** (`NSE:IREDA`, `INE202E01016`, `lender_nbfc`, standalone) and **Infosys** (`NSE:INFY`, `INE009A01021`, `non_financial_operating_company`, consolidated). See [T22 Data Acquisition](docs/validation/T22_DATA_ACQUISITION.md) and [T22 End-to-End Pilot](docs/validation/T22_END_TO_END_PILOT.md).
- **TejHQ Secondary Dataset Licensing:** `tejhq/indian-markets` JSON pages are not committed to Git because the upstream MIT license covers pipeline code only, not exchange-derived data. Run `cd backend && uv run python -m scripts.prepare_t22_fixtures` before running `tests/test_t22_pilot_validation.py` on a clean clone.
- **No Exchange Holiday Calendar:** Market-price freshness uses an observed-session proxy (`holiday_calendar_applied: false`).
- **Blocked Pilot Valuations:** Intrinsic valuation outputs for IREDA and Infosys return `insufficient_data` because upstream pilot filings lack `closing_diluted_shares`, `weighted_average_diluted_shares`, `total_debt` (Infosys), and `gross_npa` / `net_npa` / `capital_adequacy_ratio` (IREDA).
- **Same-Ex-Date Dividend Uniqueness:** `corporate_actions` enforces unique `(security_id, ex_date, action_type)`, keeping Infosys's FY24 Special Dividend (`₹8.00` on `2024-05-31`) in `notes`.
- **Security Scope:** No built-in authentication or rate limiting; see [docs/SECURITY_AND_OPERATIONS.md](docs/SECURITY_AND_OPERATIONS.md) for deployment controls and limitations.

---

## Documentation Index

- [Architecture Overview](docs/ARCHITECTURE.md)
- [Data Dictionary](docs/DATA_DICTIONARY.md)
- [Clean-Clone Setup & Reproducibility](docs/SETUP_AND_REPRODUCIBILITY.md)
- [Security & Operations](docs/SECURITY_AND_OPERATIONS.md)
- [Task Index](docs/tasks/INDEX.md)
- [T22 Data Acquisition](docs/validation/T22_DATA_ACQUISITION.md)
- [T22 End-to-End Pilot Report](docs/validation/T22_END_TO_END_PILOT.md)
- [T28 Universal Stock-to-Report Coverage](docs/validation/T28_COVERAGE_AND_VALIDATION.md)
- [Product Requirements](EQUITYINTEL_PRD_Technical_Spec_v1.0.docx) & [Task Breakdown](EQUITYINTEL_Project_Task_Breakdown.docx)
