"""CLI to ingest permitted NSE/BSE security-master reference datasets into SQLite."""

import argparse
import json
from pathlib import Path

from app.config import get_settings
from app.db import create_db_engine, create_session_factory
from app.securities.ingestion import (
    NSE_EQUITY_LIST_URL,
    get_security_master_coverage,
    ingest_security_master,
)
from app.securities.schemas import ExchangeCode, SecurityMasterIngestRequest


def main() -> int:
    parser = argparse.ArgumentParser(description="Ingest NSE/BSE security master reference CSV.")
    parser.add_argument("--exchange", choices=["NSE", "BSE"], default="NSE")
    parser.add_argument("--file", type=Path, default=None, help="Optional local CSV path")
    parser.add_argument("--url", type=str, default=None, help="Permitted HTTPS reference CSV URL")
    parser.add_argument("--fail-on-invalid", action="store_true")
    args = parser.parse_args()

    exchange: ExchangeCode = args.exchange
    if args.file is not None:
        csv_text = args.file.read_text(encoding="utf-8")
        payload = SecurityMasterIngestRequest(
            exchange=exchange,
            csv_content=csv_text,
            source_reference=str(args.file),
            fail_on_invalid=args.fail_on_invalid,
        )
    else:
        target_url = args.url or (NSE_EQUITY_LIST_URL if exchange == "NSE" else None)
        if not target_url:
            parser.error("--url or --file is required for BSE ingestion")
        payload = SecurityMasterIngestRequest(
            exchange=exchange,
            source_url=target_url,
            source_reference=target_url,
            fail_on_invalid=args.fail_on_invalid,
        )

    settings = get_settings()
    engine = create_db_engine(settings.database_url)
    session_factory = create_session_factory(engine)

    with session_factory() as db:
        report = ingest_security_master(db, payload)
        coverage = get_security_master_coverage(db)

    print(
        json.dumps(
            {
                "ingestion_report": report.model_dump(mode="json"),
                "coverage": coverage.model_dump(mode="json"),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
