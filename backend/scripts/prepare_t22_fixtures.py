"""Fetch and SHA-256 verify TejHQ secondary market/actions fixtures for T22 validation.

TejHQ dataset artifacts (`tejhq/indian-markets`) are not redistributed in Git because
the upstream MIT license covers pipeline code only, not exchange-derived data.
Run this script before executing `tests/test_t22_pilot_validation.py` on a clean clone.
"""

from __future__ import annotations

import hashlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlencode

import httpx

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "t22_actual_pilot"
TEJHQ_DIR = FIXTURE_DIR / "tejhq"
TEJHQ_MANIFEST = FIXTURE_DIR / "TEJHQ_SHA256SUMS.txt"

HF_FILTER_URL = "https://datasets-server.huggingface.co/filter"
DATASET = "tejhq/indian-markets"
SPLIT = "train"
PAGE_LENGTH = 100


def _load_expected_hashes() -> dict[str, str]:
    expected: dict[str, str] = {}
    for line in TEJHQ_MANIFEST.read_text(encoding="utf-8").splitlines():
        if line.strip():
            sha, fname = line.split(None, 1)
            expected[fname] = sha
    return expected


def _fetch_paginated(
    client: httpx.Client,
    *,
    config: str,
    where: str,
    prefix: str,
    expected: dict[str, str],
) -> None:
    pages_meta: list[dict[str, object]] = []
    combined_rows: list[dict[str, object]] = []
    offset = 0
    total: int | None = None

    while True:
        query = urlencode(
            {
                "dataset": DATASET,
                "config": config,
                "split": SPLIT,
                "where": where,
                "offset": offset,
                "length": PAGE_LENGTH,
            }
        )
        url = f"{HF_FILTER_URL}?{query}"
        resp: httpx.Response | None = None
        for attempt in range(4):
            resp = client.get(url, timeout=30)
            if resp.status_code not in {429, 500, 502, 503, 504}:
                break
            time.sleep(1.5 * (attempt + 1))
        assert resp is not None
        resp.raise_for_status()
        page_file = f"{prefix}_page_{offset}.json"
        page_bytes = resp.content
        sha = hashlib.sha256(page_bytes).hexdigest()
        if page_file in expected and sha != expected[page_file]:
            raise RuntimeError(
                f"SHA-256 mismatch for {page_file}: expected {expected[page_file]}, got {sha}"
            )
        (TEJHQ_DIR / page_file).write_bytes(page_bytes)

        payload = json.loads(page_bytes.decode("utf-8"))
        rows = [item["row"] for item in payload.get("rows", [])]
        num_rows_total = int(payload["num_rows_total"])
        if total is None:
            total = num_rows_total
        combined_rows.extend(rows)
        pages_meta.append(
            {
                "page_file": page_file,
                "dataset": DATASET,
                "config": config,
                "split": SPLIT,
                "where": where,
                "offset": offset,
                "length": PAGE_LENGTH,
                "returned_rows": len(rows),
                "num_rows_total": num_rows_total,
                "http_status": resp.status_code,
                "source_url": url,
                "retrieved_at": datetime.now(tz=UTC).isoformat(),
                "sha256": sha,
            }
        )
        offset += len(rows)
        if offset >= total or not rows:
            break

    (TEJHQ_DIR / f"{prefix}_pages.json").write_text(
        json.dumps(pages_meta, indent=2), encoding="utf-8"
    )
    combined_file = f"{prefix}.json"
    combined_bytes = json.dumps(combined_rows, indent=2).encode("utf-8")
    (TEJHQ_DIR / combined_file).write_bytes(combined_bytes)


def prepare_fixtures() -> dict[str, int]:
    """Download and verify all TejHQ dataset artifacts into the gitignored fixture cache."""
    TEJHQ_DIR.mkdir(parents=True, exist_ok=True)
    expected = _load_expected_hashes()
    with httpx.Client() as client:
        _fetch_paginated(
            client,
            config="nse",
            where='"symbol"=\'IREDA\' AND "year">=2024',
            prefix="tejhq_nse_IREDA",
            expected=expected,
        )
        _fetch_paginated(
            client,
            config="nse",
            where='"symbol"=\'INFY\' AND "year">=2024',
            prefix="tejhq_nse_INFY",
            expected=expected,
        )
        _fetch_paginated(
            client,
            config="actions",
            where="\"symbol\"='INFY'",
            prefix="tejhq_actions_INFY",
            expected=expected,
        )

    for fname, exp_sha in expected.items():
        path = TEJHQ_DIR / fname
        if not path.is_file():
            raise RuntimeError(f"Missing prepared fixture: {path}")
        actual_sha = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual_sha != exp_sha:
            raise RuntimeError(f"Checksum mismatch for {fname}: {actual_sha} != {exp_sha}")

    return {"verified_tejhq_files": len(expected)}


if __name__ == "__main__":
    print(json.dumps(prepare_fixtures(), indent=2))
