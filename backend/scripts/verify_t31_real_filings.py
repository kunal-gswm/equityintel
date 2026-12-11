"""Reproducible live-source verification for T31-R1 real NSE XBRL, SEC EDGAR, and IR PDF parsers.

Run from ``backend/``:
    uv run python -m scripts.verify_t31_real_filings
"""

from __future__ import annotations

import hashlib
from datetime import date

import httpx

from app.financials.acquisition import (
    extract_metrics_from_pdf_bytes,
    parse_nse_xbrl_document,
    parse_sec_edgar_companyfacts,
)


def main() -> None:
    """Download public NSE XBRL, SEC EDGAR, and IRFC PDF filings and print reconciled metrics."""
    with httpx.Client(
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=30,
        follow_redirects=True,
    ) as client:
        for symbol in ("IRFC", "RVNL", "TCS", "HDFCBANK"):
            idx = client.get(
                f"https://www.nseindia.com/api/integrated-filing-results?index=equities&symbol={symbol}"
            )
            idx.raise_for_status()
            rows = [
                r
                for r in idx.json().get("data", [])
                if r.get("xbrl") and "GOVERNANCE" not in str(r.get("xbrl"))
            ]
            for row in rows[:2]:
                xurl = str(row["xbrl"])
                xr = client.get(xurl)
                xr.raise_for_status()
                sha = hashlib.sha256(xr.content).hexdigest()
                periods = parse_nse_xbrl_document(xr.content, filing_reference=xurl)
                print(f"[NSE XBRL] {symbol} | {xurl.rsplit('/', 1)[-1]} | sha256={sha}")
                for p in periods:
                    items = {i.metric_key: str(i.reported_value) for i in p.items}
                    print(
                        f"  {p.period_start}..{p.period_end} "
                        f"({p.reporting_frequency}, {p.reporting_basis}) -> {len(items)} items"
                    )

        pdf_url = (
            "https://irfc.co.in/sites/default/files/inline-files/Annual%20Report%202024-25_0.pdf"
        )
        pr = client.get(pdf_url)
        pr.raise_for_status()
        pdf_sha = hashlib.sha256(pr.content).hexdigest()
        pdf_period = extract_metrics_from_pdf_bytes(
            pr.content,
            period_start=date(2024, 4, 1),
            period_end=date(2025, 3, 31),
            reporting_frequency="annual",
            reporting_basis="standalone",
            filing_reference=pdf_url,
            max_pages=165,
        )
        print(f"[IRFC PDF] sha256={pdf_sha} | items={len(pdf_period.items)}")
        for item in pdf_period.items:
            print(f"  {item.statement_type}.{item.metric_key} = {item.reported_value} {item.unit}")

    with httpx.Client(
        headers={"User-Agent": "EQUITYINTEL/1.0 (research@equityintel.local)"},
        timeout=30,
    ) as sec_client:
        sec_url = "https://data.sec.gov/api/xbrl/companyfacts/CIK0001144967.json"
        sr = sec_client.get(sec_url)
        sr.raise_for_status()
        sec_sha = hashlib.sha256(sr.content).hexdigest()
        sec_periods = parse_sec_edgar_companyfacts(
            sr.content, cik="0001144967", target_years={2024, 2025}
        )
        print(f"[SEC EDGAR] HDFCBANK sha256={sec_sha} | periods={len(sec_periods)}")
        for p in sec_periods:
            print(f"  {p.period_start}..{p.period_end}: {len(p.items)} items")


if __name__ == "__main__":
    main()
