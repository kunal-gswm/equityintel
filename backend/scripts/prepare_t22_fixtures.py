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


def load_expected_hashes(manifest_path: Path = TEJHQ_MANIFEST) -> dict[str, str]:
    """Load pinned filename -> SHA-256 mappings from TEJHQ_SHA256SUMS.txt."""
    expected: dict[str, str] = {}
    for line in manifest_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            sha, fname = line.split(None, 1)
            expected[fname] = sha
    return expected


def fetch_paginated(
    client: httpx.Client,
    *,
    config: str,
    where: str,
    prefix: str,
    expected: dict[str, str],
    out_dir: Path = TEJHQ_DIR,
) -> list[dict[str, object]]:
    """Fetch paginated HF datasets-server responses with fail-closed validation."""
    expected_prefix_pages = {k for k in expected if k.startswith(f"{prefix}_page_")}
    if not expected_prefix_pages:
        raise ValueError(f"No expected page entries found in manifest for prefix '{prefix}'.")

    pages_meta: list[dict[str, object]] = []
    combined_rows: list[dict[str, object]] = []
    staged_pages: dict[str, bytes] = {}
    seen_offsets: set[int] = set()
    offset = 0
    total: int | None = None

    while True:
        if offset in seen_offsets:
            raise ValueError(f"Duplicate page offset {offset} for '{prefix}'.")
        seen_offsets.add(offset)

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
        last_exc: Exception | None = None
        for attempt in range(4):
            try:
                resp = client.get(url, timeout=30)
                if resp.status_code not in {429, 500, 502, 503, 504}:
                    break
            except httpx.TimeoutException as exc:
                last_exc = exc
                resp = None
            time.sleep(1.5 * (attempt + 1))
        if resp is None:
            raise RuntimeError(f"Request timed out for '{url}'") from last_exc
        resp.raise_for_status()

        page_file = f"{prefix}_page_{offset}.json"
        if page_file not in expected_prefix_pages:
            raise ValueError(
                f"Unexpected page filename '{page_file}' not in expected manifest entries."
            )

        page_bytes = resp.content
        sha = hashlib.sha256(page_bytes).hexdigest()
        if sha != expected[page_file]:
            raise RuntimeError(
                f"SHA-256 mismatch for {page_file}: expected {expected[page_file]}, got {sha}"
            )

        payload = json.loads(page_bytes.decode("utf-8"))
        if "num_rows_total" not in payload or "rows" not in payload:
            raise ValueError(f"Malformed response payload for {page_file}.")
        num_rows_total = int(payload["num_rows_total"])
        if num_rows_total <= 0:
            raise ValueError(f"Non-positive num_rows_total={num_rows_total} for {page_file}.")
        if total is None:
            total = num_rows_total
        elif num_rows_total != total:
            raise ValueError(
                f"Inconsistent num_rows_total on {page_file}: "
                f"expected {total}, got {num_rows_total}."
            )

        rows = [item["row"] for item in payload["rows"]]
        expected_rows = min(PAGE_LENGTH, total - offset)
        if not rows and offset < total:
            raise ValueError(f"Empty page {page_file} before expected total {total}.")
        if len(rows) != expected_rows:
            raise ValueError(
                f"Unexpected row count on {page_file}: expected {expected_rows}, got {len(rows)}."
            )

        staged_pages[page_file] = page_bytes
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
        if offset == total:
            break

    assert total is not None
    if len(combined_rows) != total:
        raise ValueError(
            f"Combined row count {len(combined_rows)} does not match num_rows_total={total}."
        )
    if set(staged_pages.keys()) != expected_prefix_pages:
        missing = sorted(expected_prefix_pages - set(staged_pages.keys()))
        extra = sorted(set(staged_pages.keys()) - expected_prefix_pages)
        raise ValueError(
            f"Fetched page set mismatch for '{prefix}': missing={missing}, extra={extra}."
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    for page_file, page_bytes in staged_pages.items():
        (out_dir / page_file).write_bytes(page_bytes)
    (out_dir / f"{prefix}_pages.json").write_text(
        json.dumps(pages_meta, indent=2), encoding="utf-8"
    )
    (out_dir / f"{prefix}.json").write_bytes(json.dumps(combined_rows, indent=2).encode("utf-8"))
    return pages_meta


def prepare_fixtures(
    tejhq_dir: Path = TEJHQ_DIR,
    manifest_path: Path = TEJHQ_MANIFEST,
) -> dict[str, int]:
    """Download and verify all TejHQ dataset artifacts into the gitignored fixture cache."""
    expected = load_expected_hashes(manifest_path)
    with httpx.Client() as client:
        fetch_paginated(
            client,
            config="nse",
            where='"symbol"=\'IREDA\' AND "year">=2024',
            prefix="tejhq_nse_IREDA",
            expected=expected,
            out_dir=tejhq_dir,
        )
        fetch_paginated(
            client,
            config="nse",
            where='"symbol"=\'INFY\' AND "year">=2024',
            prefix="tejhq_nse_INFY",
            expected=expected,
            out_dir=tejhq_dir,
        )
        fetch_paginated(
            client,
            config="actions",
            where="\"symbol\"='INFY'",
            prefix="tejhq_actions_INFY",
            expected=expected,
            out_dir=tejhq_dir,
        )

    for fname, exp_sha in expected.items():
        path = tejhq_dir / fname
        if not path.is_file():
            raise RuntimeError(f"Missing prepared fixture: {path}")
        actual_sha = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual_sha != exp_sha:
            raise RuntimeError(f"Checksum mismatch for {fname}: {actual_sha} != {exp_sha}")

    return {"verified_tejhq_files": len(expected)}


if __name__ == "__main__":
    print(json.dumps(prepare_fixtures(), indent=2))
