# EQUITYINTEL

EQUITYINTEL is an equity research platform for Indian securities listed on NSE and BSE.

## Current State

This repository contains the initial application foundation:

- **Backend (`backend/`)**: FastAPI application with validated environment configuration, `GET /api/v1/health`, SQLAlchemy + Alembic schema migrations, the NSE/BSE company and security master (`/api/v1/securities`), the source registry and provenance layer (`/api/v1/provenance`), historical daily unadjusted OHLCV ingestion and queries (`/api/v1/market-data`, reporting `unobserved_weekdays` with `holiday_calendar_applied: false`), corporate actions and backward-adjusted price/volume derivation (`/api/v1/corporate-actions`), the financial statements data model (`/api/v1/financials`), financial data quality validation (`/api/v1/quality`), deterministic fundamental ratios (`/api/v1/ratios`), financial growth and trend analytics (`/api/v1/growth`), the technical indicators engine (`/api/v1/technicals`), and sector templates and valuation suitability (`/api/v1/sector-templates`), and the Stage-1 valuation engine (`/api/v1/valuations`), the company risk assessment and persistent risk register (`/api/v1/risks`), the deterministic investor-principle assessment frameworks (`/api/v1/frameworks`), and the structured non-AI research report engine and deterministic PDF export (`/api/v1/reports`, `/api/v1/reports/{report_id}/pdf`).
- **Frontend (`frontend/`)**: Next.js TypeScript connected research dashboard with the grey and violet design-token system, NSE/BSE security search, T18 report generation, 8-section structured report viewer with claim classifications and provenance, report history, T19 PDF download, and live backend health status check.
- **Documentation (`docs/`)**: Architecture decision records ([ADR-0001](docs/architecture/ADR-0001-initial-foundation.md), [ADR-0002](docs/architecture/ADR-0002-company-security-master.md), [ADR-0003](docs/architecture/ADR-0003-source-registry-and-provenance.md), [ADR-0004](docs/architecture/ADR-0004-historical-market-data-ingestion.md), [ADR-0005](docs/architecture/ADR-0005-corporate-actions-and-adjusted-prices.md), [ADR-0006](docs/architecture/ADR-0006-financial-statements-data-model.md), [ADR-0007](docs/architecture/ADR-0007-financial-data-quality-validation.md), [ADR-0008](docs/architecture/ADR-0008-fundamental-financial-ratios.md), [ADR-0009](docs/architecture/ADR-0009-growth-and-trend-analytics.md), [ADR-0010](docs/architecture/ADR-0010-technical-indicators-engine.md), [ADR-0011](docs/architecture/ADR-0011-sector-templates-and-valuation-suitability.md), [ADR-0012](docs/architecture/ADR-0012-valuation-engine.md), [ADR-0013](docs/architecture/ADR-0013-risk-analysis-and-risk-register.md), [ADR-0014](docs/architecture/ADR-0014-investor-principle-assessments.md), [ADR-0015](docs/architecture/ADR-0015-structured-non-ai-research-report.md), [ADR-0016](docs/architecture/ADR-0016-deterministic-research-report-pdf-export.md), [ADR-0017](docs/architecture/ADR-0017-connected-research-dashboard.md)) and task index ([docs/tasks/INDEX.md](docs/tasks/INDEX.md)).

### Not Implemented

The following capabilities are scheduled in later tasks and are not present in this build:

- Valuation, risk, investor frameworks, report export, and dashboard integration
- Data-quality checks and normalization
- Fundamental, technical, valuation, risk, and investor-framework engines
- Deterministic report generation and PDF export
- AI/LLM narrative synthesis (explicitly deferred)

## Repository Structure

```text
equityintel/
├── backend/                 # FastAPI API and Python tests
│   ├── app/
│   │   ├── config.py        # Pydantic Settings configuration
│   │   └── main.py          # FastAPI app and /api/v1/health
│   ├── tests/
│   │   └── test_health.py   # Health and config validation tests
│   └── pyproject.toml
├── frontend/                # Next.js TypeScript workspace shell
│   ├── src/
│   │   ├── app/             # App Router layout, page, global styles
│   │   ├── components/      # System status component
│   │   └── styles/          # Grey/violet design tokens
│   ├── tests/
│   │   └── smoke.test.mjs   # Frontend smoke checks
│   └── package.json
├── docs/
│   ├── architecture/        # Architecture decision records
│   └── tasks/               # Task index
├── .env.example             # Environment variable placeholders
├── .gitignore
├── EQUITYINTEL_PRD_Technical_Spec_v1.0.docx
└── EQUITYINTEL_Project_Task_Breakdown.docx
```

## Setup and Running Locally

Copy `.env.example` to `.env` if you need custom local values. Default settings use local SQLite (`sqlite:///./equityintel.db`) and work without a `.env` file. PostgreSQL-compatible SQLAlchemy models and Alembic migrations are preserved, while live PostgreSQL runtime verification is deferred.

### Backend

Requires Python 3.12+ (tested on Python 3.14) and `uv` (or `pip`).

```powershell
cd backend
uv venv
uv pip install -e ".[dev]"
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Verify the health endpoint at `http://127.0.0.1:8000/api/v1/health`.

### Frontend

Requires Node.js 20+ (tested on Node.js 24) and `npm`.

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:3000` in a browser.

## Verification Checks

Run backend lint and unit tests:

```powershell
cd backend
uv run ruff check .
uv run pytest
```

Run frontend lint, typecheck, smoke tests, and production build:

```powershell
cd frontend
npm run lint
npm run typecheck
npm test
npm run build
```

## Reference Documents

- Product Requirements: [EQUITYINTEL_PRD_Technical_Spec_v1.0.docx](EQUITYINTEL_PRD_Technical_Spec_v1.0.docx)
- Task Breakdown: [EQUITYINTEL_Project_Task_Breakdown.docx](EQUITYINTEL_Project_Task_Breakdown.docx)
- Task Index: [docs/tasks/INDEX.md](docs/tasks/INDEX.md)
- Initial Architecture Decisions: [docs/architecture/ADR-0001-initial-foundation.md](docs/architecture/ADR-0001-initial-foundation.md)
