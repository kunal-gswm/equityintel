"""Acquire permitted financial disclosures or import analyst-supplied local XBRL filings.

Automated NSE XBRL downloading is disabled by default because NSE source licensing_status
is ``restricted`` without documented authorization.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.db import get_db
from app.financials.acquisition import (
    acquire_nse_xbrl_for_symbol,
    acquire_sec_edgar_for_symbol,
    import_local_xbrl_filing,
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbols", nargs="+", default=["IRFC", "RVNL", "TCS", "HDFCBANK"])
    parser.add_argument("--max-filings", type=int, default=10)
    parser.add_argument(
        "--authorized-nse",
        action="store_true",
        help="Explicitly confirm documented authorization for automated NSE XBRL collection.",
    )
    parser.add_argument(
        "--import-local-xbrl",
        type=Path,
        default=None,
        help="Path to an analyst-supplied official XBRL XML file to import for --symbols[0].",
    )
    parser.add_argument(
        "--source-reference",
        type=str,
        default=None,
        help="Provenance URL/reference for --import-local-xbrl.",
    )
    parser.add_argument(
        "--sec-only",
        action="store_true",
        help="Acquire only permitted SEC EDGAR regulatory filings (skip NSE).",
    )
    args = parser.parse_args()

    db = next(get_db())
    try:
        if args.import_local_xbrl is not None:
            symbol = args.symbols[0]
            ref = args.source_reference or f"local://{args.import_local_xbrl.name}"
            res = import_local_xbrl_filing(
                db,
                symbol=symbol,
                file_path=args.import_local_xbrl,
                source_reference=ref,
            )
            print(json.dumps(res, indent=2))
            return

        results = []
        if not args.sec_only:
            if not args.authorized_nse:
                print(
                    "ERROR: Automated NSE XBRL acquisition is blocked because "
                    "licensing_status='restricted' without documented authorization. "
                    "Use --import-local-xbrl <path> for analyst-supplied filings or "
                    "--sec-only for permitted SEC EDGAR filings.",
                    file=sys.stderr,
                )
                raise SystemExit(1)
            for sym in args.symbols:
                results.append(
                    acquire_nse_xbrl_for_symbol(
                        db, sym, max_filings=args.max_filings, authorized=True
                    )
                )

        if "HDFCBANK" in args.symbols:
            results.append(
                acquire_sec_edgar_for_symbol(
                    db, "HDFCBANK", "0001144967", target_years={2024, 2025}
                )
            )
        print(json.dumps(results, indent=2))
    finally:
        db.close()


if __name__ == "__main__":
    main()
