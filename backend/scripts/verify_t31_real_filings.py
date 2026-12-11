"""Reconcile extracted filing metrics strictly against ``t31_reconciliation_manifest.json``.

Does NOT perform automated NSE XBRL downloading (source is ``restricted``).
Supply any restricted local XBRL files explicitly with ``--local-xbrl <path>``.

Run from ``backend/``:
    uv run python -m scripts.verify_t31_real_filings
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx

from app.financials.acquisition import (
    ExtractedPeriod,
    extract_metrics_from_pdf_bytes,
    parse_nse_xbrl_document,
    parse_sec_edgar_companyfacts,
)

DEFAULT_MANIFEST_PATH = Path(__file__).with_name("t31_reconciliation_manifest.json")


def reconcile_period_against_entry(
    *,
    raw_bytes: bytes,
    periods: list[ExtractedPeriod],
    entry: dict[str, Any],
) -> list[str]:
    """Return a list of reconciliation errors (empty list means exact match)."""
    errors: list[str] = []
    eid = entry.get("id", "unknown")

    actual_sha = hashlib.sha256(raw_bytes).hexdigest()
    expected_sha = entry["expected_sha256"]
    if actual_sha != expected_sha:
        errors.append(f"{eid}: checksum mismatch (expected {expected_sha}, got {actual_sha})")

    target_start = date.fromisoformat(entry["period_start"])
    target_end = date.fromisoformat(entry["period_end"])
    target_freq = entry["reporting_frequency"]
    target_basis = entry["reporting_basis"]

    matched = [
        p
        for p in periods
        if p.period_start == target_start
        and p.period_end == target_end
        and p.reporting_frequency == target_freq
        and p.reporting_basis == target_basis
    ]
    if not matched:
        errors.append(
            f"{eid}: period not found ({target_start}..{target_end}, {target_freq}, {target_basis})"
        )
        return errors

    period = matched[0]
    by_key = {i.metric_key: (i.reported_value, i.unit) for i in period.items}

    for metric_key, spec in entry.get("expected_metrics", {}).items():
        if metric_key not in by_key:
            errors.append(f"{eid}: missing required metric '{metric_key}'")
            continue
        actual_val, actual_unit = by_key[metric_key]
        expected_val = Decimal(spec["value"])
        expected_unit = spec["unit"]
        if actual_val != expected_val:
            errors.append(
                f"{eid}: metric '{metric_key}' value mismatch "
                f"(expected {expected_val}, got {actual_val})"
            )
        if actual_unit != expected_unit:
            errors.append(
                f"{eid}: metric '{metric_key}' unit mismatch "
                f"(expected {expected_unit}, got {actual_unit})"
            )

    for absent_key in entry.get("must_be_absent", []):
        if absent_key in by_key:
            errors.append(
                f"{eid}: metric '{absent_key}' must be absent but got {by_key[absent_key]}"
            )

    return errors


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST_PATH)
    parser.add_argument(
        "--local-xbrl",
        type=Path,
        default=None,
        help="Optional path to an analyst-supplied local XBRL XML document to parse.",
    )
    args = parser.parse_args()

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    all_errors: list[str] = []

    with (
        httpx.Client(
            headers={"User-Agent": "EQUITYINTEL/1.0 (research@equityintel.local)"},
            timeout=30,
        ) as sec_client,
        httpx.Client(
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=30,
            follow_redirects=True,
        ) as ir_client,
    ):
        for entry in manifest.get("entries", []):
            kind = entry["source_kind"]
            ref = entry["source_reference"]
            if kind == "sec_edgar":
                r = sec_client.get(ref)
                r.raise_for_status()
                raw_bytes = r.content
                periods = parse_sec_edgar_companyfacts(
                    raw_bytes,
                    cik=entry["cik"],
                    target_years={date.fromisoformat(entry["period_end"]).year},
                )
            elif kind == "company_pdf":
                r = ir_client.get(ref)
                r.raise_for_status()
                raw_bytes = r.content
                extracted = extract_metrics_from_pdf_bytes(
                    raw_bytes,
                    period_start=date.fromisoformat(entry["period_start"]),
                    period_end=date.fromisoformat(entry["period_end"]),
                    reporting_frequency=entry["reporting_frequency"],
                    reporting_basis=entry["reporting_basis"],
                    filing_reference=ref,
                    max_pages=entry.get("max_pages"),
                )
                periods = [extracted]
            elif kind == "local_xbrl":
                if args.local_xbrl is None:
                    print(f"[SKIP] {entry['id']}: supply --local-xbrl to verify restricted XBRL.")
                    continue
                raw_bytes = args.local_xbrl.read_bytes()
                periods = parse_nse_xbrl_document(raw_bytes, filing_reference=ref)
            else:
                all_errors.append(f"{entry.get('id')}: unsupported source_kind '{kind}'")
                continue

            errs = reconcile_period_against_entry(raw_bytes=raw_bytes, periods=periods, entry=entry)
            if errs:
                all_errors.extend(errs)
                for e in errs:
                    print(f"[FAIL] {e}", file=sys.stderr)
            else:
                print(
                    f"[PASS] {entry['id']} | sha256={entry['expected_sha256'][:12]}... "
                    f"| metrics={len(entry.get('expected_metrics', {}))}"
                )

    if all_errors:
        print(f"Reconciliation failed with {len(all_errors)} error(s).", file=sys.stderr)
        raise SystemExit(1)
    print("All manifest entries reconciled successfully.")


if __name__ == "__main__":
    main()
