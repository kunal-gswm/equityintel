# ADR-0003: Source Registry and Provenance

Status: Accepted  
Date: 2026-12-08  
Task: T06 — Source registry and provenance

## Context

EQUITYINTEL requires every imported market bar, corporate action, financial fact, and reference record to be traceable to its originating provider, retrieval event, raw payload, and normalization transformation. Provider licensing status must be explicit (including `unknown`), and failed or stale retrievals must remain visible rather than being silently treated as valid.

## Data Model

1. **`data_sources`** (Provider registry)
   - `id` (UUID, PK), `provider_name` (unique), `source_type` (`EXCHANGE_FILING`, `MARKET_DATA`, `CORPORATE_ACTION`, `REFERENCE_MASTER`, `MACRO_OFFICIAL`, `NEWS`, `OTHER`), `reference_url`, `licensing_status` (`permitted`, `restricted`, `prohibited`, `unknown`, default `unknown`), `terms_reference`, `description`, `expected_freshness_hours` (nullable positive integer), `is_active`, `created_at`, `updated_at`.

2. **`source_retrievals`** (Retrieval log)
   - `id` (UUID, PK), `data_source_id` (FK -> `data_sources.id`, `ON DELETE RESTRICT`), `security_id` (nullable FK -> `securities.id`, `ON DELETE RESTRICT`), `retrieved_at` (UTC), `published_at` (nullable UTC; `NULL` indicates unknown publication time), `retrieval_status` (`succeeded`, `failed`, `partial`), `source_reference`, `payload_checksum` (SHA-256 hex), `error_detail` (required when `retrieval_status = 'failed'`), `metadata_json`, `created_at`.

3. **`raw_payloads`** (Immutable raw content)
   - `id` (UUID, PK), `retrieval_id` (FK -> `source_retrievals.id`, `ON DELETE RESTRICT`, unique), `content_type`, `raw_content`, `payload_checksum` (SHA-256 hex), `byte_size`, `created_at`.
   - Raw payloads are append-only and never overwritten by normalization.

4. **`normalized_records`** (Normalized records linked to provenance)
   - `id` (UUID, PK), `data_source_id` (FK -> `data_sources.id`, `ON DELETE RESTRICT`), `retrieval_id` (FK -> `source_retrievals.id`, `ON DELETE RESTRICT`), `raw_payload_id` (FK -> `raw_payloads.id`, `ON DELETE RESTRICT`), `security_id` (nullable FK -> `securities.id`, `ON DELETE RESTRICT`), `record_domain`, `transformation_id`, `transformed_at`, `normalization_status` (`normalized`, `partial`, `failed`, `stale`), `normalized_data_json`, `notes`, `created_at`.

## Provenance and Integrity Rules

- **Licensing enforcement**: `licensing_status` defaults to `unknown`. Successful or partial retrievals against a `prohibited` source are rejected.
- **Checksum verification**: SHA-256 checksums are computed from UTF-8 encoded `raw_content` and verified against any caller-supplied checksum.
- **Provenance chain validation**: A `normalized_records` entry must reference a consistent `(data_source_id, retrieval_id, raw_payload_id)` chain and cannot be marked `normalized` if the underlying retrieval `failed`.
- **Staleness and unknown timestamps**: Retrievals expose `has_unknown_publication_time` (`published_at IS NULL`) and `freshness_status` (`fresh`, `stale`, `unknown_schedule`, `failed`). Retrieval freshness is computed from `now_utc - retrieved_at > expected_freshness_hours` so historical backfills with past `published_at` timestamps are not falsely marked stale when newly retrieved.

## Persistence Note

All models and Alembic migrations preserve PostgreSQL compatibility while running and verifying locally against SQLite (`PRAGMA foreign_keys=ON`). Live PostgreSQL runtime verification remains deferred.
