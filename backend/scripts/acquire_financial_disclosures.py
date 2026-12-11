"""Acquire real NSE XBRL and SEC EDGAR XBRL financial disclosures into local SQLite."""

from __future__ import annotations

import argparse
import json

from app.db import get_db
from app.financials.acquisition import acquire_nse_xbrl_for_symbol, acquire_sec_edgar_for_symbol


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbols", nargs="+", default=["IRFC", "RVNL", "TCS", "HDFCBANK"])
    parser.add_argument("--max-filings", type=int, default=10)
    args = parser.parse_args()

    db = next(get_db())
    try:
        results = []
        for sym in args.symbols:
            results.append(acquire_nse_xbrl_for_symbol(db, sym, max_filings=args.max_filings))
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
