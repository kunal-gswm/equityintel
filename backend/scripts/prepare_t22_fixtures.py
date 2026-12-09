"""Fetch and SHA-256 verify TejHQ secondary market/actions fixtures.

TejHQ dataset artifacts (`tejhq/indian-markets`) are not redistributed in Git because
the upstream MIT license covers pipeline code only, not exchange-derived data.
Run this script before executing `tests/test_t22_pilot_validation.py` on a clean clone.

Publication uses portable backup-and-replace with rollback on handled exceptions; it
guarantees all-or-nothing staged validation prior to publication, not crash-atomic
directory visibility across OS processes.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
from contextlib import nullcontext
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
TRANSIENT_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
MAX_HTTP_ATTEMPTS = 4
QUERY_SPECS: tuple[tuple[str, str, str], ...] = (
    ("nse", '"symbol"=\'IREDA\' AND "year">=2024', "tejhq_nse_IREDA"),
    ("nse", '"symbol"=\'INFY\' AND "year">=2024', "tejhq_nse_INFY"),
    ("actions", "\"symbol\"='INFY'", "tejhq_actions_INFY"),
)


def load_expected_hashes(manifest_path: Path = TEJHQ_MANIFEST) -> dict[str, str]:
    """Load pinned filename -> SHA-256 mappings from TEJHQ_SHA256SUMS.txt."""
    expected: dict[str, str] = {}
    for line in manifest_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            sha, fname = line.split(None, 1)
            expected[fname] = sha
    return expected


def _get_with_bounded_retry(client: httpx.Client, url: str) -> httpx.Response:
    """Perform GET with bounded retries on transient 429/5xx or transport errors."""
    last_exc: Exception | None = None
    for attempt in range(MAX_HTTP_ATTEMPTS):
        try:
            resp = client.get(url, timeout=30)
            if resp.status_code not in TRANSIENT_STATUS_CODES:
                resp.raise_for_status()
                return resp
            if attempt == MAX_HTTP_ATTEMPTS - 1:
                resp.raise_for_status()
        except httpx.TransportError as exc:
            last_exc = exc
            if attempt == MAX_HTTP_ATTEMPTS - 1:
                raise RuntimeError(
                    f"Transport error after {MAX_HTTP_ATTEMPTS} attempts: {url}"
                ) from exc
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Exhausted retries for '{url}'") from last_exc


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
        resp = _get_with_bounded_retry(client, url)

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


def _verify_staged_inventory(staged_dir: Path, expected: dict[str, str]) -> None:
    """Verify all pinned pages, manifests, and combined row counts in staged_dir."""
    for fname, exp_sha in expected.items():
        path = staged_dir / fname
        if not path.is_file():
            raise RuntimeError(f"Missing staged fixture: {path}")
        actual_sha = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual_sha != exp_sha:
            raise RuntimeError(f"Checksum mismatch for {fname}: {actual_sha} != {exp_sha}")

    for _, _, prefix in QUERY_SPECS:
        manifest_file = staged_dir / f"{prefix}_pages.json"
        combined_file = staged_dir / f"{prefix}.json"
        if not manifest_file.is_file() or not combined_file.is_file():
            raise RuntimeError(f"Missing staged manifest or combined dataset for '{prefix}'.")
        pages_meta = json.loads(manifest_file.read_text(encoding="utf-8"))
        combined_rows = json.loads(combined_file.read_text(encoding="utf-8"))
        if not pages_meta:
            raise RuntimeError(f"Empty manifest for '{prefix}'.")
        advertised_total = int(pages_meta[0]["num_rows_total"])
        if sum(int(p["returned_rows"]) for p in pages_meta) != advertised_total:
            raise RuntimeError(f"Manifest row sum mismatch for '{prefix}'.")
        if len(combined_rows) != advertised_total:
            raise RuntimeError(
                f"Combined row count {len(combined_rows)} != {advertised_total} for '{prefix}'."
            )


def _publish_staged_dir(staged_dir: Path, target_dir: Path) -> None:
    """Publish staged_dir via backup-and-replace with rollback on handled exceptions.

    Note: Because `target_dir` is moved to a backup path before `staged_dir` is moved
    into place, there is a brief window where `target_dir` is absent; this is not
    crash-atomic directory replacement. If rollback itself fails, the backup directory
    is preserved and an explicit error naming its path is raised.
    """
    backup_dir: Path | None = None
    if target_dir.exists():
        backup_dir = Path(
            tempfile.mkdtemp(prefix=f".{target_dir.name}_backup_", dir=target_dir.parent)
        )
        # Remove empty mkdtemp dir so os.replace can move target_dir onto backup_dir
        backup_dir.rmdir()
        os.replace(target_dir, backup_dir)
    try:
        os.replace(staged_dir, target_dir)
    except Exception as publish_exc:
        if backup_dir is not None and backup_dir.exists() and not target_dir.exists():
            try:
                os.replace(backup_dir, target_dir)
            except Exception as rollback_exc:
                raise RuntimeError(
                    f"Fixture publication failed ({publish_exc}) and rollback failed; "
                    f"preserved backup at '{backup_dir}'."
                ) from rollback_exc
        raise
    else:
        if backup_dir is not None and backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)


def prepare_fixtures(
    tejhq_dir: Path = TEJHQ_DIR,
    manifest_path: Path = TEJHQ_MANIFEST,
    client: httpx.Client | None = None,
) -> dict[str, int]:
    """Stage, verify, and publish all TejHQ dataset artifacts with rollback on error."""
    tejhq_dir.parent.mkdir(parents=True, exist_ok=True)
    expected = load_expected_hashes(manifest_path)

    with (
        tempfile.TemporaryDirectory(prefix=".tejhq_staging_", dir=tejhq_dir.parent) as tmp_root,
        nullcontext(client) if client is not None else httpx.Client() as http_client,
    ):
        staged_dir = Path(tmp_root) / "staged"
        staged_dir.mkdir(parents=True, exist_ok=True)
        for config, where, prefix in QUERY_SPECS:
            fetch_paginated(
                http_client,
                config=config,
                where=where,
                prefix=prefix,
                expected=expected,
                out_dir=staged_dir,
            )
        _verify_staged_inventory(staged_dir, expected)
        _publish_staged_dir(staged_dir, tejhq_dir)

    return {"verified_tejhq_files": len(expected)}


if __name__ == "__main__":
    print(json.dumps(prepare_fixtures(), indent=2))
