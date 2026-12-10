# T29 — Evidence-Backed Classification Review Workflow

## 1. Queue Behavior

- **Endpoint:** `GET /api/v1/securities/classification-review-queue`
- **Query parameters:** `q` (search by symbol, BSE code, ISIN, legal/common name), `filter` (`needs_attention`, `pending`, `awaiting_review`, `ambiguous`, `unsupported`, `assignment_gap`, `all`), `limit` (`1..100`, default `20`), `offset` (`>= 0`).
- **Attention detection:** Flags companies with `pending` / `rejected` classification, `awaiting_review` / `pending_review`, `ambiguous`, `unsupported`, `missing_active_assignment` (including legacy pilot companies `INFY` and `IREDA` that lack a persisted `SectorTemplateAssignment`), `multiple_active_assignments`, or `inconsistent_assignment`.
- **Frontend:** `ClassificationReviewQueue` (`frontend/src/features/research/ClassificationReviewQueue.tsx`) fetches paginated pages of `20` items without loading all `2,641` companies at once.

## 2. Classification Review Lifecycle & Evidence Requirements

1. **Submission (`POST /api/v1/securities/companies/{company_id}/classification`):** External disclosures or filings may be submitted with `require_review=true`. Batch CSV/JSON imports (`POST /api/v1/securities/enrichment/batches`) always enter `awaiting_review` / `pending_review` regardless of caller-supplied `classification_source`, `require_review`, or `auto_assign_template`.
2. **Approval (`POST /api/v1/securities/companies/{company_id}/classification/review`, `decision="approve"`):**
   - Rejects empty or ambiguous `(sector, industry)` pairs (`422`).
   - Rejects `prohibited` or `unknown` licensed `DataSource`s (`422`).
   - Rejects approvals without supporting evidence (`review_notes`, `source_reference`, or a verified prior `SourceRetrieval` with non-prohibited/non-unknown provenance).
   - Persists an immutable `NormalizedRecord` (`company_classification.v1`) retaining `submitted_record`, `reviewed_classification`, `prior_normalized_record_id`, `reviewed_by`, `reviewed_at`, `source_reference`, `SourceRetrieval`, and `RawPayload`.
   - Optionally creates or updates the matching active `SectorTemplateAssignment` (`assign_template=true`).
3. **Rejection (`decision="reject"`):** Clears `company.sector` and `company.industry`, sets `classification_status="pending"` and `review_status="rejected"`, deactivates any current `SectorTemplateAssignment`, and preserves the full audit record.

## 3. Assignment Integrity Rules

- `POST /api/v1/sector-templates/companies/{company_id}/assign` rejects assignment when a company's latest `company_classification.v1` record is not `verified` / reviewed or when `template_id` does not match `applicable_template_id` (`422`).
- Reclassifying a company invalidates any incompatible current `SectorTemplateAssignment` (`is_current = False`).
- T28 `_evaluate_company_readiness()` remains unchanged: requires exactly one active `SectorTemplateAssignment` matching `template_id`.

## 4. Known Limitations & Live SQLite Coverage (`2026-12-10`)

- **Live Database (`backend/equityintel.db`, `as_of_date=2026-12-10`):**
  - `2,641` companies, `2,644` securities
  - `0` complete-report-eligible, `2` partial-report-eligible (`IRFC`, `RVNL`), `2,639` blocked (`2,637` `classification_pending` + `2` legacy pilot companies `INFY` and `IREDA` awaiting explicit `SectorTemplateAssignment` onboarding)
- **Source Restrictions:** Live NSE quote and BSE scrip-list APIs return `HTTP 403`; restricted NSE index CSVs are never used for automatic classification. No unauthorized scraping or unlicensed data ingestion is used.

## 5. T29-R1 — Database-Level Queue Pagination & Legacy Assignment Gate

1. **Database-Level Pagination & Filtering (`list_classification_review_queue`):**
   - Uses SQL window functions (`ROW_NUMBER() OVER (PARTITION BY company_id ...)`), `SectorTemplateAssignment` aggregation, and SQL `CASE` expressions to compute effective classification, assignment gaps, priority ordering, total count (`COUNT`), and `LIMIT`/`OFFSET` directly in the database.
   - Search (`q` across `legal_name`, `common_name`, `symbol`, `bse_security_code`, `isin`) and all queue filters (`needs_attention`, `pending`, `awaiting_review`, `ambiguous`, `unsupported`, `assignment_gap`, `all`) execute in SQL before pagination.
   - Evidence (`NormalizedRecord`, `DataSource`, `SourceRetrieval`, `RawPayload`) and `Security` listings are fetched only for the companies on the requested page, keeping query count constant (`O(1)`) regardless of total universe size (verified via SQLAlchemy `before_cursor_execute` instrumentation in `test_t29_r1_sql_pagination_legacy_gate_and_assignment_consistency`).
2. **Mandatory Reviewed Classification Before Assignment (`assign_sector_template`):**
   - Requires an existing latest `company_classification.v1` record (`422` if missing), `classification_status == "verified"`, reviewed status in `{"analyst_reviewed", "not_required"}`, and `applicable_template_id == template_id`. Legacy companies with `sector`/`industry` populated but no persisted classification record cannot receive a template assignment until reviewed.
3. **Consistent Legacy & Assignment Readiness (`_build_classification_read` and Queue):**
   - Companies without a persisted classification record, without exactly one current matching assignment, with multiple active assignments (`assignment_status="unresolved"`), or with a mismatched assignment are never reported as `research_ready`; both `/classification` and `/classification-review-queue` report `template_assignment_pending` consistently.
