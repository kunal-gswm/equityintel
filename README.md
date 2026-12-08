# EQUITYINTEL

EQUITYINTEL is an equity research platform for Indian securities listed on NSE and BSE.

## Current State

This repository contains the initial application foundation:

- **Backend (`backend/`)**: FastAPI application with validated environment configuration and a `GET /api/v1/health` endpoint.
- **Frontend (`frontend/`)**: Next.js TypeScript workspace shell with a grey and violet design-token system and live backend health status check.
- **Documentation (`docs/`)**: Architecture decision record ([ADR-0001](docs/architecture/ADR-0001-initial-foundation.md)) and task index ([docs/tasks/INDEX.md](docs/tasks/INDEX.md)).

### Not Implemented

The following capabilities are scheduled in later tasks and are not present in this build:

- Company and security master (NSE/BSE/ISIN)
- PostgreSQL persistence and migrations
- Market-data and financial-statement ingestion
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

Copy `.env.example` to `.env` if you need custom local values. Default settings work for local development without a `.env` file.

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
