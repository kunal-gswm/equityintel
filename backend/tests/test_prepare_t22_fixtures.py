"""Mocked HTTP tests for fail-closed pagination in scripts.prepare_t22_fixtures."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from scripts.prepare_t22_fixtures import fetch_paginated


def _make_page_bytes(rows: list[dict[str, object]], num_rows_total: int) -> bytes:
    return json.dumps(
        {"rows": [{"row": r} for r in rows], "num_rows_total": num_rows_total}
    ).encode("utf-8")


def _mock_client(pages_by_offset: dict[int, bytes]) -> httpx.Client:
    def _handler(request: httpx.Request) -> httpx.Response:
        qs = parse_qs(urlparse(str(request.url)).query)
        offset = int(qs["offset"][0])
        body = pages_by_offset.get(offset)
        if body is None:
            return httpx.Response(404, json={"error": "unexpected offset"})
        return httpx.Response(200, content=body)

    return httpx.Client(transport=httpx.MockTransport(_handler))


def test_prepare_t22_fixtures_successful_final_partial_page(tmp_path: Path) -> None:
    """A 100 + 29 = 129-row query passes pagination and SHA-256 verification."""
    p0 = _make_page_bytes([{"i": i} for i in range(100)], 129)
    p100 = _make_page_bytes([{"i": i} for i in range(100, 129)], 129)
    expected = {
        "tejhq_nse_TEST_page_0.json": hashlib.sha256(p0).hexdigest(),
        "tejhq_nse_TEST_page_100.json": hashlib.sha256(p100).hexdigest(),
    }
    with _mock_client({0: p0, 100: p100}) as client:
        meta = fetch_paginated(
            client,
            config="nse",
            where="\"symbol\"='TEST'",
            prefix="tejhq_nse_TEST",
            expected=expected,
            out_dir=tmp_path,
        )
    assert [m["offset"] for m in meta] == [0, 100]
    assert [m["returned_rows"] for m in meta] == [100, 29]
    assert (tmp_path / "tejhq_nse_TEST_pages.json").is_file()
    combined = json.loads((tmp_path / "tejhq_nse_TEST.json").read_text(encoding="utf-8"))
    assert len(combined) == 129


def test_prepare_t22_fixtures_rejects_empty_intermediate_page(tmp_path: Path) -> None:
    """Empty intermediate page fails closed without writing manifest or combined output."""
    p0 = _make_page_bytes([], 129)
    p100 = _make_page_bytes([{"i": i} for i in range(29)], 129)
    expected = {
        "tejhq_nse_TEST_page_0.json": hashlib.sha256(p0).hexdigest(),
        "tejhq_nse_TEST_page_100.json": hashlib.sha256(p100).hexdigest(),
    }
    with _mock_client({0: p0, 100: p100}) as client, pytest.raises(ValueError, match="Empty page"):
        fetch_paginated(
            client,
            config="nse",
            where="\"symbol\"='TEST'",
            prefix="tejhq_nse_TEST",
            expected=expected,
            out_dir=tmp_path,
        )
    assert not (tmp_path / "tejhq_nse_TEST_pages.json").exists()
    assert not (tmp_path / "tejhq_nse_TEST.json").exists()


def test_prepare_t22_fixtures_rejects_changed_num_rows_total(tmp_path: Path) -> None:
    """Inconsistent num_rows_total across pages fails closed."""
    p0 = _make_page_bytes([{"i": i} for i in range(100)], 129)
    p100 = _make_page_bytes([{"i": i} for i in range(29)], 130)
    expected = {
        "tejhq_nse_TEST_page_0.json": hashlib.sha256(p0).hexdigest(),
        "tejhq_nse_TEST_page_100.json": hashlib.sha256(p100).hexdigest(),
    }
    with (
        _mock_client({0: p0, 100: p100}) as client,
        pytest.raises(ValueError, match="Inconsistent num_rows_total"),
    ):
        fetch_paginated(
            client,
            config="nse",
            where="\"symbol\"='TEST'",
            prefix="tejhq_nse_TEST",
            expected=expected,
            out_dir=tmp_path,
        )
    assert not (tmp_path / "tejhq_nse_TEST_pages.json").exists()


def test_prepare_t22_fixtures_rejects_short_intermediate_page(tmp_path: Path) -> None:
    """Short intermediate page (e.g. 99 rows when 100 expected) fails closed."""
    p0 = _make_page_bytes([{"i": i} for i in range(99)], 129)
    p100 = _make_page_bytes([{"i": i} for i in range(29)], 129)
    expected = {
        "tejhq_nse_TEST_page_0.json": hashlib.sha256(p0).hexdigest(),
        "tejhq_nse_TEST_page_100.json": hashlib.sha256(p100).hexdigest(),
    }
    with (
        _mock_client({0: p0, 100: p100}) as client,
        pytest.raises(ValueError, match="Unexpected row count"),
    ):
        fetch_paginated(
            client,
            config="nse",
            where="\"symbol\"='TEST'",
            prefix="tejhq_nse_TEST",
            expected=expected,
            out_dir=tmp_path,
        )
    assert not (tmp_path / "tejhq_nse_TEST_pages.json").exists()


def test_prepare_t22_fixtures_rejects_missing_expected_page(tmp_path: Path) -> None:
    """If manifest expects page_100 but API claims total=100, fail closed on missing page."""
    p0 = _make_page_bytes([{"i": i} for i in range(100)], 100)
    expected = {
        "tejhq_nse_TEST_page_0.json": hashlib.sha256(p0).hexdigest(),
        "tejhq_nse_TEST_page_100.json": "0" * 64,
    }
    with (
        _mock_client({0: p0}) as client,
        pytest.raises(ValueError, match="Fetched page set mismatch"),
    ):
        fetch_paginated(
            client,
            config="nse",
            where="\"symbol\"='TEST'",
            prefix="tejhq_nse_TEST",
            expected=expected,
            out_dir=tmp_path,
        )
    assert not (tmp_path / "tejhq_nse_TEST_pages.json").exists()


def test_prepare_t22_fixtures_rejects_unexpected_extra_page(tmp_path: Path) -> None:
    """If API returns a page_100 not present in manifest, fail closed."""
    p0 = _make_page_bytes([{"i": i} for i in range(100)], 129)
    p100 = _make_page_bytes([{"i": i} for i in range(29)], 129)
    expected = {
        "tejhq_nse_TEST_page_0.json": hashlib.sha256(p0).hexdigest(),
    }
    with (
        _mock_client({0: p0, 100: p100}) as client,
        pytest.raises(ValueError, match="Unexpected page filename"),
    ):
        fetch_paginated(
            client,
            config="nse",
            where="\"symbol\"='TEST'",
            prefix="tejhq_nse_TEST",
            expected=expected,
            out_dir=tmp_path,
        )
    assert not (tmp_path / "tejhq_nse_TEST_pages.json").exists()
