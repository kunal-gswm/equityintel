# ADR-0001: Initial Project Foundation

Status: Accepted  
Date: 2026-12-08

## Context

EQUITYINTEL is an equity research platform for Indian listed securities (NSE and BSE). The repository starts with two source documents:

- `EQUITYINTEL_PRD_Technical_Spec_v1.0.docx`
- `EQUITYINTEL_Project_Task_Breakdown.docx`

The initialization scope (tasks T00 through T04) requires the smallest runnable foundation without market-data ingestion, persistence, financial calculations, valuation, PDF generation, or AI features.

## Decisions

1. **Application Stack**
   - **Backend**: Python (3.14) with FastAPI and Pydantic Settings.
   - **Frontend**: Next.js (App Router) with TypeScript.

2. **Repository Structure**
   - `backend/`: FastAPI application (`app/`) and automated tests (`tests/`).
   - `frontend/`: Next.js TypeScript application (`src/`) and smoke checks (`tests/`).
   - `docs/architecture/`: Architecture decision records.
   - `docs/tasks/`: Task index referencing `EQUITYINTEL_Project_Task_Breakdown.docx`.
   - Placeholder package directories (`packages/ai`, `packages/analytics`, etc.) are not created until their respective tasks begin.

3. **Deferred Infrastructure**
   - PostgreSQL, Docker Compose, Redis/Celery, object storage, Pandas/NumPy, PDF rendering libraries, and AI/LLM SDKs are deferred to later tasks when first required.

4. **PRD vs. Initialization Scope Conflicts**
   - **Infrastructure timing**: The PRD architecture section lists Docker Compose, PostgreSQL, Redis, Celery, MinIO, and AI adapters. Initialization follows the task breakdown (T00–T04) and defers those components until required by data and analysis tasks.
   - **Project versioning**: The PRD uses release-style labels (`v1.0`). Per project rules, no project release numbers or milestones are used; work is tracked by task IDs (`T00`–`T24`) and Git commits. Internal formula or schema identifiers will be added only when deterministic calculations are implemented.
   - **AI scope**: PRD Section 4 specifies LLM narrative synthesis. All AI/LLM code, prompts, SDKs, and UI elements are deferred until the deterministic platform is complete.

## Consequences

- Both applications can be installed, tested, and started locally with minimal dependencies.
- Domain modules (`securities`, `market_data`, `analytics`, `valuation`, `reporting`) will be added directly under `backend/app/` as needed in subsequent tasks.
