# Clean-Clone Setup & Reproducibility Guide

This guide describes how to set up EQUITYINTEL from a fresh repository clone using local SQLite, run the backend and frontend, execute all test suites, and prepare the on-demand T22 pilot fixtures.

---

## 1. Prerequisites

- **Git**
- **Python 3.12+** and **[uv](https://docs.astral.sh/uv/)** (`requires-python = ">=3.12"` in [backend/pyproject.toml](../backend/pyproject.toml))
- **Node.js 20+** and **npm**

---

## 2. Environment Configuration

Default local settings work without a `.env` file. To customize settings, copy `.env.example` to `.env` at the repository root:

| Variable | Default | Notes |
| :--- | :--- | :--- |
| `EQUITYINTEL_ENV` | `development` | One of `development`, `test`, `production`. |
| `EQUITYINTEL_HOST` | `127.0.0.1` | API bind host. |
| `EQUITYINTEL_PORT` | `8000` | API bind port (`1–65535`). |
| `EQUITYINTEL_CORS_ORIGINS` | `http://localhost:3000` | Comma-separated origins. Wildcards (`*`) are rejected; `production` requires explicit `https://` origins. |
| `EQUITYINTEL_DATABASE_URL` | `sqlite:///./equityintel.db` | Local SQLite path; `production` rejects this default relative path. |
| `NEXT_PUBLIC_API_BASE_URL` | `http://127.0.0.1:8000` | Backend base URL used by the Next.js frontend. |

---

## 3. Backend Setup & Startup

```powershell
cd backend
uv sync --extra dev
uv run alembic upgrade head
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Verify startup:
- `GET http://127.0.0.1:8000/api/v1/health` returns `{"status": "ok", "service": "equityintel-api", "environment": "development"}`.
- `GET http://127.0.0.1:8000/api/v1/ready` verifies database connectivity (`SELECT 1`) and returns `{"status": "ready", "database": "ok"}`.

---

## 4. Frontend Setup & Startup

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:3000` in a browser.

---

## 5. Preparing T22 Actual-Data Pilot Fixtures

The `7` public SEC EDGAR and Government of India PIB filing files are tracked in Git under [backend/tests/fixtures/t22_actual_pilot/](../backend/tests/fixtures/t22_actual_pilot/SOURCES.md) with pinned SHA-256 digests in `SHA256SUMS.txt`.

The `17` raw HTTP pages from `tejhq/indian-markets` are **not** committed to Git because the upstream MIT license covers pipeline code only, not exchange-derived data. To fetch and SHA-256 verify them into the gitignored `backend/tests/fixtures/t22_actual_pilot/tejhq/` cache (requires outbound HTTPS access to `datasets-server.huggingface.co`):

```powershell
cd backend
uv run python -m scripts.prepare_t22_fixtures
```

Expected output:

```json
{
  "verified_tejhq_files": 17
}
```

If `prepare_t22_fixtures` has not been run, `tests/test_t22_pilot_validation.py` fails closed with an explicit message rather than falling back to synthetic data.

*(Optional)* To populate a local `backend/equityintel.db` with the pilot data for interactive UI exploration after running `alembic upgrade head` and `prepare_t22_fixtures`, copy the fixtures or run `uv run python -m scripts.acquire_pilot_data` against your local `backend/data/pilot_raw/` directory.

---

## 6. Running Tests, Linting, and Builds

### Backend

```powershell
cd backend
uv run ruff check .
uv run pytest -q
```

### Frontend

```powershell
cd frontend
npm run lint
npm run typecheck
npm test
npm run build
```
