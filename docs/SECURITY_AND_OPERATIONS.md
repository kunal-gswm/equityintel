# EQUITYINTEL — Security and Operations Hardening

**Baseline Commit:** `10c047522a9e5c4051ba28332320138cbfdd4899`  
**Scope:** Full backend (`backend/app/`) and frontend (`frontend/src/`) security and operational reliability review.

> **Disclaimer:** This document records a defensive engineering audit and hardening pass. It does **not** certify that EQUITYINTEL is penetration-tested, production-certified, or immune to all vulnerabilities.

---

## 1. Confirmed Audit Findings & Fixes Implemented

| ID | Severity | Finding | Affected File(s) | Remediation Implemented |
| :--- | :--- | :--- | :--- | :--- |
| **SEC-01** | **High** | Production settings lacked fail-safe guards: `EQUITYINTEL_ENV=production` silently fell back to `cors_origins="http://localhost:3000"` and `database_url="sqlite:///./equityintel.db"`, and wildcard `*` CORS origins were not rejected. | `backend/app/config.py` | Rejected `*`, credentials, query strings, fragments, and non-HTTP(S) CORS origins in all environments; added `@model_validator` requiring explicit **HTTPS-only** `EQUITYINTEL_CORS_ORIGINS` and explicit non-default `EQUITYINTEL_DATABASE_URL` when `env="production"`. |
| **SEC-02** | **Medium** | `CORSMiddleware` allowed `allow_headers=["*"]` and Swagger/OpenAPI docs (`/api/docs`, `/api/openapi.json`) remained enabled in production. | `backend/app/main.py` | Restricted `allow_headers` to `["Content-Type", "Accept"]`, disabled `/api/docs`, `/api/redoc`, and `/api/openapi.json` when `env="production"`, and added security response headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` on `/api/`). |
| **SEC-03** | **Medium** | PDF export `500` handler included raw `{exc}` in HTTP response `detail`, and the application lacked a global unhandled exception handler. | `backend/app/reports/router.py`, `backend/app/main.py` | Sanitized `500` error responses (`"Failed to render PDF for the requested report."` and `"Internal server error."`) and logged redacted exception details server-side. |
| **SEC-04** | **Medium** | No secret-redaction helper or logging filter existed for database DSN credentials, Bearer tokens, or key/password strings. | `backend/app/security.py`, `backend/app/config.py`, `backend/app/market_data/adapter.py` | Added `redact_secrets()`, `SecretRedactingFilter`, `Settings.redacted_database_url()`, and redacted `httpx.HTTPError` messages in `NseBhavcopyAdapter.fetch_csv()`. |
| **SEC-05** | **Medium** | Provider URL input in `NseBhavcopyAdapter.fetch_csv()` did not validate destination hosts/ports/IPs or control redirects (`follow_redirects=True`), and `Content-Disposition` filename extraction in the frontend did not strip path traversal characters. | `backend/app/security.py`, `backend/app/market_data/adapter.py`, `backend/app/reports/router.py`, `frontend/src/lib/api/client.ts` | Required HTTPS on standard port `443` and `ALLOWED_NSE_HOSTS` for all provider requests (initial and redirected), replaced automatic redirect following with controlled hop-by-hop validation (`follow_redirects=False`, max `3` redirects, loop detection, and `socket.getaddrinfo()` check rejecting loopback/private/link-local/reserved IPs), and added `sanitize_download_filename()`. |
| **SEC-06** | **Medium** | `get_db()` closed sessions without explicit `rollback()` on exception, and there was no DB readiness endpoint. | `backend/app/db.py`, `backend/app/main.py` | Added `db.rollback()` on exception in `get_db()` and added `/api/v1/ready` executing `SELECT 1` (`200` ready / `503` unavailable without leaking DSNs). |

---

## 2. Controls That Already Existed

- **Parameterized Database Queries:** All SQLAlchemy queries use bound ORM expressions (`select(...)`, `.where(...)`); the only `text(...)` expressions are static partial-index predicates (`is_current = 1`, `is_current IS TRUE`) and `PRAGMA foreign_keys=ON`.
- **No Raw HTML / XSS Sinks:** React JSX escaping is used throughout `frontend/src/`; no `dangerouslySetInnerHTML`, `innerHTML`, or `eval()` calls exist.
- **No Committed Secrets:** `.gitignore` excludes `.env`, `*.db`, `backend/data/`, and `backend/tests/fixtures/t22_actual_pilot/tejhq/`; `.env.example` contains only non-sensitive local defaults.
- **CORS Credentials Disabled:** `allow_credentials=False` and `allow_methods=["GET", "POST"]`.
- **PDF Rendering:** ReportLab renders persisted T18 snapshots without executing external scripts, HTML, or recalculations.

---

## 3. Checks Not Applicable

- **Authentication, Session Cookies, CSRF, and Multi-Tenant RBAC:** Not applicable; EQUITYINTEL has no user authentication or multi-tenant authorization system by architectural scope (`allow_credentials=False`, local research workspace).

---

## 4. Development vs. Production Configuration

| Setting | Development (`EQUITYINTEL_ENV=development`) | Production (`EQUITYINTEL_ENV=production`) |
| :--- | :--- | :--- |
| `EQUITYINTEL_CORS_ORIGINS` | Defaults to `http://localhost:3000` (`http://` allowed) | **Must be explicitly set** with `https://` origins only (no `*`, no `http://`, no credentials/query/fragment) |
| `EQUITYINTEL_DATABASE_URL` | Defaults to `sqlite:///./equityintel.db` | **Must be explicitly set** (default relative SQLite path rejected) |
| OpenAPI / Swagger Docs | Enabled at `/api/docs`, `/api/openapi.json` | Disabled (`404`) |
| `NEXT_PUBLIC_API_BASE_URL` | Defaults to `http://127.0.0.1:8000` | Set to the deployed HTTPS API origin |

---

## 5. Remaining Limitations & Risks

1. **No Authentication / Rate Limiting:** Any caller able to reach the API network interface can invoke endpoints; deploy behind a reverse proxy/VPN with authentication and rate limiting if exposed beyond localhost.
2. **Provider Redirect & DNS Rebinding Limitation:** `NseBhavcopyAdapter.fetch_csv()` requires HTTPS on standard port `443` and restricts requests (both initial and redirected) to `ALLOWED_NSE_HOSTS`, disables automatic redirects (`follow_redirects=False`, max `3` hops), and resolves `socket.getaddrinfo()` to reject non-public IPs before each request. However, standard `httpx` performs its own DNS resolution at connection time, leaving a theoretical TOCTOU DNS-rebinding window; this is not a complete transport-layer IP-pinning guarantee.
3. **Offline Dependency Audit:** Dependency vulnerability scanning (`pip-audit` / `npm audit`) was not executed in this offline task.

---

## 6. Practical Deployment Security Checklist

1. Set `EQUITYINTEL_ENV=production`.
2. Set `EQUITYINTEL_CORS_ORIGINS` to the exact HTTPS frontend origin(s).
3. Set `EQUITYINTEL_DATABASE_URL` to an explicit absolute database path or managed PostgreSQL DSN (never commit credentials).
4. Place the backend and Next.js frontend behind an HTTPS-terminating reverse proxy with access control and rate limiting.
5. Verify `GET /api/v1/health` returns `200` and `GET /api/v1/ready` returns `200` (`{"status": "ready", "database": "ok"}`).
6. Confirm `/api/docs` and `/api/openapi.json` return `404` in production.
