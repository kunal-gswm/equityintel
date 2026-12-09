# ADR-0017: Connected Research Dashboard (Frontend Integration)

Status: Accepted  
Date: 2026-12-09  
Task: T20 — Connected Research Dashboard  
Prerequisites: T05–T19 (Backend APIs, T18 Structured Research Report, T19 PDF Export)

---

## 1. Context

T20 replaces the placeholder `frontend/` home page with a connected research workspace integrating the existing FastAPI backend endpoints without duplicating calculations, fabricating financial data, or altering T18/T19 backend semantics.

---

## 2. Component Structure and API Integration

- **Typed Models (`frontend/src/types/research.ts`)**: Mirrors exact Pydantic response/request schemas from `securities/schemas.py` and `reports/schemas.py` (`SecuritySearchResponse`, `SecurityDetailRead`, `ResearchReportGenerateRequest`, `ResearchReportSummaryRead`, `ResearchReportDetailRead`, `ResearchReportSectionRead`) with zero `any`.
- **Centralized API Layer (`frontend/src/lib/api/client.ts`, `frontend/src/lib/api/research.ts`)**:
  - Configures base URL solely via `NEXT_PUBLIC_API_BASE_URL` (default `http://127.0.0.1:8000`).
  - Normalizes FastAPI error payloads (`detail` string or Pydantic 422 validation arrays) into a typed `ApiClientError`.
  - Supports `AbortSignal` for debounced security search and stale-request cancellation.
  - Downloads PDFs from `GET /api/v1/reports/{report_id}/pdf` as `Blob`, extracts filename from `Content-Disposition` when exposed (with deterministic fallback), and revokes temporary object URLs immediately after triggering browser download.
- **UI Features**:
  - `ResearchWorkspace` (`features/research/ResearchWorkspace.tsx`): Manages coherent `{ companyId, securityId }` selection and request-sequence guards so stale responses never overwrite newer selections.
  - `SecuritySearchPanel` (`features/research/SecuritySearchPanel.tsx`): Debounced search over `GET /api/v1/securities/search`, explicitly distinguishing NSE/BSE listings and never silently selecting an arbitrary listing.
  - `ReportGenerationForm` (`features/research/ReportGenerationForm.tsx`): Requires explicit `as_of_date`, uses selected `security_id`, exposes optional `reporting_basis` and optional `analyst_notes` mapped to the 8 T18 `section_key`s, prevents duplicate submissions, and surfaces 422/404/network errors.
  - `ReportHistoryList` (`features/reports/ReportHistoryList.tsx`): Preserves complete company history (including NSE, BSE, and `Company-wide` reports with `security_id = null`), displays each report's persisted `security_id` or `Company-wide` badge, and loads exact detail (`GET /api/v1/reports/{report_id}`) on selection.
  - `ReportViewer` (`features/reports/ReportViewer.tsx`): Displays the report's persisted `security_id` (or `Company-wide (null)`), shows an explicit neutral notice whenever a historical report's `security_id` differs from the currently selected listing, renders all 8 sections in persisted `section_order`, displays coverage badges (`complete`, `partial`, `missing`, `blocked_by_quality`), renders `Unavailable` for missing values (never `0`), preserves all claim classifications (`Reported Fact`, `Calculated Result`, `Analyst Assumption`, `Interpretation`, plus neutral fallback for unknown types), wraps long provenance references, and triggers T19 PDF export using the report's own symbol (or company/report ID fallback when unavailable, never the currently selected listing's symbol for a mismatched or company-wide report).

---

## 3. UI States and Error Handling

Every network-driven panel explicitly handles:
- Initial / idle state
- Loading / pending state
- Empty state
- Success state
- HTTP 422 validation error, HTTP 404 not-found error, and network/server failure

---

## 4. Known Limitations

- `BackendHealthStatus` remains on the home page as a secondary `System Status` card.
- No global state library (Redux/Zustand/React Query) is introduced; React component state with `AbortController` and monotonic request tokens is sufficient for the single-workspace flow.
- In cross-origin browser requests (`localhost:3000` to `127.0.0.1:8000`), `Content-Disposition` is only readable if exposed by CORS; the frontend falls back to `<symbol>_<as_of_date>_<short_id>.pdf` when the header is not exposed.
