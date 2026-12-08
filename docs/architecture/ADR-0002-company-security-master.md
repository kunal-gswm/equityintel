# ADR-0002: Company and Security Master Data Model

Status: Accepted  
Date: 2026-12-08  
Task: T05 — Company and security master

## Context

EQUITYINTEL covers Indian equities listed on NSE and BSE. A single corporate issuer frequently trades on both exchanges under the same ISIN, sometimes with different identifiers (NSE trading symbol and series vs. BSE 6-digit numeric security code and security ID) and occasional symbol changes over time.

## Authoritative Reference Sources

Security master records are designed to align with official exchange directories:

- **NSE**: *Securities available for Equity segment* (`EQUITY_L.csv`) for `symbol`, `series` (`EQ`, `BE`, `SM`, etc.), `name`, `date of listing`, and `ISIN`; *Changes in Symbols* and *Changes in Company Names* CSV reports for historical renames.
- **BSE**: *List of Securities* (`List_Scrips.aspx`) for 6-digit `Security Code`, `Security Id`, `Issuer Name`, `Status` (`Active`, `Suspended`, `Delisted`), `Group`, and `ISIN`.

(Automated ingestion from these sources belongs to later data-ingestion tasks; T05 establishes the canonical schema, constraints, and resolution API.)

## Data Model

1. **`companies`** (Issuer master)
   - `id` (UUID, PK), `legal_name`, `common_name`, `cin` (unique, nullable), `sector`, `industry`, `website`, `created_at`, `updated_at`.
   - Represents the legal corporate entity independently of exchange listings.

2. **`securities`** (Exchange-listed instruments)
   - `id` (UUID, PK), `company_id` (FK -> `companies.id`, `ON DELETE RESTRICT`), `isin` (12-char ISO 6166), `exchange` (`NSE` | `BSE`), `symbol`, `bse_security_code` (required when `exchange = 'BSE'`), `series` (non-null string, `""` when not applicable), `security_type` (`EQUITY` | `PREFERENCE` | `REIT` | `INVIT` | `ETF` | `OTHER`), `listing_status` (`ACTIVE` | `SUSPENDED` | `DELISTED`), `listing_date`, `delisting_date`, `currency` (default `INR`), `created_at`, `updated_at`.

3. **`security_symbol_history`** (Symbol change audit trail)
   - `id` (UUID, PK), `security_id` (FK -> `securities.id`, `ON DELETE CASCADE`), `old_symbol`, `new_symbol`, `effective_date`, `reason`, `created_at`.

## Database Constraints

- `uq_companies_cin`: unique Corporate Identity Number (`cin`) when present. When `cin` is absent, `create_company` rejects matching `legal_name` with `409 Conflict` unless `allow_duplicate_name=true` is explicitly supplied.
- `isin_issuers`: maps each `isin` (PK) to a single `company_id` (`FK -> companies.id`, `ON DELETE RESTRICT`), with `uq_isin_issuers_isin_company` on `(isin, company_id)`.
- `fk_securities_isin_company`: composite foreign key `(isin, company_id) -> isin_issuers(isin, company_id)` guaranteeing at the database level that NSE and BSE listings sharing an ISIN cannot point to different issuers.
- `uq_securities_exchange_symbol_series`: unique `(exchange, symbol, series)`.
- `uq_securities_exchange_isin`: unique `(exchange, isin)` — permits at most one listing per ISIN per exchange.
- `uq_securities_exchange_bse_code`: unique `(exchange, bse_security_code)`.
- `ck_securities_bse_code_required`: enforces non-empty `bse_security_code` for `BSE` listings.
- `ck_securities_nse_no_bse_code`: enforces `bse_security_code IS NULL` for `NSE` listings.
- `ck_securities_delisting_after_listing`: enforces `delisting_date >= listing_date` when both dates are present.
- `uq_symbol_history_security_effective_old`: unique `(security_id, effective_date, old_symbol)`.
- `ck_symbol_history_changed`: enforces `old_symbol != new_symbol`.

## Identity-Resolution Rules

1. **Cross-exchange issuer consistency**: If a security with a given `isin` already exists on one exchange, registering the same `isin` on the other exchange must reference the same `company_id`. Attempting to attach the same `isin` to a different `company_id` is rejected.
2. **Symbol changes**: Changing a security's symbol records an entry in `security_symbol_history` and updates `securities.symbol`. Search checks both current symbols and historical `old_symbol` values.
3. **Ambiguous search handling**:
   - Search matches `isin`, `bse_security_code`, current `symbol`, historical `old_symbol`, and company `common_name` / `legal_name`.
   - `resolution_status` is `"exact"` only when a single security matches, `"ambiguous"` when two or more securities match (including dual-listed NSE + BSE instruments of the same company), and `"not_found"` when zero match.
   - The API never silently chooses one exchange or issuer on an ambiguous query; all matching candidates are returned for explicit selection.

## Persistence Strategy

- SQLAlchemy 2.0 ORM models + Alembic migrations preserve PostgreSQL compatibility (`postgresql+psycopg://...`) via `EQUITYINTEL_DATABASE_URL`, while all local development and automated verification currently run against local SQLite (`sqlite:///...`) with `PRAGMA foreign_keys=ON`.
- Live PostgreSQL runtime verification is explicitly deferred.
