"""CLI for controlled, repeatable company-classification batch import and preview.

Workflow distinctions:
- Security-master ingestion (ingest_security_master.py): populates instruments/ISINs only.
- Classification batch import (this CLI): imports proposed classifications from controlled
  CSV/JSON files. Because live NSE/BSE bulk sector APIs are blocked (HTTP 403), external
  imports enter 'awaiting_review' and require analyst approval before 'verified' /
  'research_ready' status and template assignment.
- Analyst-reviewed classification: explicitly reviewed and approved before template assignment.
"""

import argparse
import json
import sys
from pathlib import Path

from app.config import get_settings
from app.db import create_db_engine, create_session_factory
from app.securities.enrichment import (
    get_classification_coverage,
    preview_enrichment_candidates,
    run_batch_enrichment,
)
from app.securities.schemas import BatchEnrichmentRequest, ExchangeCode


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run or preview controlled batch company-profile enrichment."
    )
    parser.add_argument("--exchange", choices=["NSE", "BSE"], default=None)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--file", type=Path, default=None, help="CSV or JSON enrichment file")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--require-review", action="store_true", default=True)
    parser.add_argument("--no-require-review", action="store_false", dest="require_review")
    parser.add_argument("--auto-assign", action="store_true", default=False)
    parser.add_argument("--yes", action="store_true", help="Confirm persistence without prompt")
    args = parser.parse_args()

    exchange: ExchangeCode | None = args.exchange
    settings = get_settings()
    engine = create_db_engine(settings.database_url)
    session_factory = create_session_factory(engine)

    with session_factory() as db:
        if args.file is None:
            preview = preview_enrichment_candidates(db, exchange=exchange, limit=args.limit)
            coverage = get_classification_coverage(db)
            print(
                json.dumps(
                    {
                        "preview": preview.model_dump(mode="json"),
                        "coverage": coverage.model_dump(mode="json"),
                    },
                    indent=2,
                )
            )
            return 0

        if not args.dry_run and not args.yes:
            confirm = input(
                f"Persist batch enrichment from {args.file} (limit={args.limit})? [y/N]: "
            ).strip()
            if confirm.lower() not in {"y", "yes"}:
                print("Aborted by user.", file=sys.stderr)
                return 1

        raw_text = args.file.read_text(encoding="utf-8")
        if args.file.suffix.lower() == ".json":
            payload_data = json.loads(raw_text)
            records = payload_data if isinstance(payload_data, list) else payload_data["records"]
            req = BatchEnrichmentRequest(
                exchange=exchange,
                limit=args.limit,
                dry_run=args.dry_run,
                require_review=args.require_review,
                auto_assign_template=args.auto_assign,
                source_reference=str(args.file),
                records=records,
            )
        else:
            req = BatchEnrichmentRequest(
                exchange=exchange,
                limit=args.limit,
                dry_run=args.dry_run,
                require_review=args.require_review,
                auto_assign_template=args.auto_assign,
                source_reference=str(args.file),
                csv_content=raw_text,
            )

        report = run_batch_enrichment(db, req)
        coverage = get_classification_coverage(db)

    print(
        json.dumps(
            {
                "batch_report": report.model_dump(mode="json"),
                "coverage": coverage.model_dump(mode="json"),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
