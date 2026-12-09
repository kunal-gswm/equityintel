"""Mocked HTTP tests for fail-closed pagination in scripts.prepare_t22_fixtures."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from scripts.prepare_t22_fixtures import _publish_staged_dir, fetch_paginated, prepare_fixtures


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


def _build_three_query_manifest(
    tmp_path: Path,
    *,
    tag: str = "v1",
) -> tuple[Path, dict[tuple[str, str, int], bytes]]:
    k_ireda = ("nse", '"symbol"=\'IREDA\' AND "year">=2024', 0)
    k_infy = ("nse", '"symbol"=\'INFY\' AND "year">=2024', 0)
    k_act = ("actions", "\"symbol\"='INFY'", 0)
    pages: dict[tuple[str, str, int], bytes] = {
        k_ireda: _make_page_bytes([{"sym": "IREDA", "tag": tag}], 1),
        k_infy: _make_page_bytes([{"sym": "INFY", "tag": tag}], 1),
        k_act: _make_page_bytes([{"sym": "INFY", "type": "dividend", "tag": tag}], 1),
    }
    ireda_sha = hashlib.sha256(pages[k_ireda]).hexdigest()
    infy_sha = hashlib.sha256(pages[k_infy]).hexdigest()
    act_sha = hashlib.sha256(pages[k_act]).hexdigest()
    manifest_lines = [
        f"{ireda_sha}  tejhq_nse_IREDA_page_0.json",
        f"{infy_sha}  tejhq_nse_INFY_page_0.json",
        f"{act_sha}  tejhq_actions_INFY_page_0.json",
    ]
    manifest = tmp_path / f"TEJHQ_SHA256SUMS_{tag}.txt"
    manifest.write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")
    return manifest, pages


def _three_query_client(
    pages: dict[tuple[str, str, int], bytes],
    *,
    fail_on: tuple[str, str] | None = None,
    fail_status: int = 404,
) -> httpx.Client:
    def _handler(request: httpx.Request) -> httpx.Response:
        qs = parse_qs(urlparse(str(request.url)).query)
        key = (qs["config"][0], qs["where"][0])
        if fail_on is not None and key == fail_on:
            return httpx.Response(fail_status, json={"error": "simulated failure"})
        body = pages.get((key[0], key[1], int(qs["offset"][0])))
        if body is None:
            return httpx.Response(404, json={"error": "missing"})
        return httpx.Response(200, content=body)

    return httpx.Client(transport=httpx.MockTransport(_handler))


def test_prepare_fixtures_atomic_all_three_queries_succeed(tmp_path: Path) -> None:
    """All three queries succeed and publish the complete expected fixture inventory."""
    manifest, pages = _build_three_query_manifest(tmp_path, tag="v1")
    target_dir = tmp_path / "tejhq"
    with _three_query_client(pages) as client:
        res = prepare_fixtures(tejhq_dir=target_dir, manifest_path=manifest, client=client)
    assert res == {"verified_tejhq_files": 3}
    for name in (
        "tejhq_nse_IREDA_page_0.json",
        "tejhq_nse_IREDA_pages.json",
        "tejhq_nse_IREDA.json",
        "tejhq_nse_INFY_page_0.json",
        "tejhq_nse_INFY_pages.json",
        "tejhq_nse_INFY.json",
        "tejhq_actions_INFY_page_0.json",
        "tejhq_actions_INFY_pages.json",
        "tejhq_actions_INFY.json",
    ):
        assert (target_dir / name).is_file()
    leftover = [p for p in tmp_path.iterdir() if p.name.startswith(".tejhq")]
    assert leftover == []


def test_prepare_fixtures_second_query_failure_publishes_nothing(tmp_path: Path) -> None:
    """If the second query fails after the first completes, no partial fixture set is published."""
    manifest, pages = _build_three_query_manifest(tmp_path, tag="v1")
    target_dir = tmp_path / "tejhq"
    with (
        _three_query_client(pages, fail_on=("nse", '"symbol"=\'INFY\' AND "year">=2024')) as client,
        pytest.raises(httpx.HTTPStatusError),
    ):
        prepare_fixtures(tejhq_dir=target_dir, manifest_path=manifest, client=client)
    assert not target_dir.exists()
    assert [p for p in tmp_path.iterdir() if p.name.startswith(".tejhq")] == []


def test_prepare_fixtures_third_query_failure_publishes_nothing(tmp_path: Path) -> None:
    """Third query failure after first two complete must not publish a partial set."""
    manifest, pages = _build_three_query_manifest(tmp_path, tag="v1")
    target_dir = tmp_path / "tejhq"
    with (
        _three_query_client(pages, fail_on=("actions", "\"symbol\"='INFY'")) as client,
        pytest.raises(httpx.HTTPStatusError),
    ):
        prepare_fixtures(tejhq_dir=target_dir, manifest_path=manifest, client=client)
    assert not target_dir.exists()
    assert [p for p in tmp_path.iterdir() if p.name.startswith(".tejhq")] == []


def test_prepare_fixtures_failed_refresh_preserves_existing_set(tmp_path: Path) -> None:
    """A failed refresh preserves an existing complete fixture set untouched."""
    manifest_v1, pages_v1 = _build_three_query_manifest(tmp_path, tag="v1")
    manifest_v2, pages_v2 = _build_three_query_manifest(tmp_path, tag="v2")
    target_dir = tmp_path / "tejhq"

    with _three_query_client(pages_v1) as client:
        prepare_fixtures(tejhq_dir=target_dir, manifest_path=manifest_v1, client=client)

    with (
        _three_query_client(pages_v2, fail_on=("actions", "\"symbol\"='INFY'")) as client,
        pytest.raises(httpx.HTTPStatusError),
    ):
        prepare_fixtures(tejhq_dir=target_dir, manifest_path=manifest_v2, client=client)

    ireda_rows = json.loads((target_dir / "tejhq_nse_IREDA.json").read_text(encoding="utf-8"))
    assert ireda_rows == [{"sym": "IREDA", "tag": "v1"}]
    assert [p for p in tmp_path.iterdir() if p.name.startswith(".tejhq")] == []


def test_prepare_fixtures_successful_refresh_replaces_existing_set(tmp_path: Path) -> None:
    """A successful refresh atomically replaces the previous complete fixture set."""
    manifest_v1, pages_v1 = _build_three_query_manifest(tmp_path, tag="v1")
    manifest_v2, pages_v2 = _build_three_query_manifest(tmp_path, tag="v2")
    target_dir = tmp_path / "tejhq"

    with _three_query_client(pages_v1) as client:
        prepare_fixtures(tejhq_dir=target_dir, manifest_path=manifest_v1, client=client)
    with _three_query_client(pages_v2) as client:
        prepare_fixtures(tejhq_dir=target_dir, manifest_path=manifest_v2, client=client)

    ireda_rows = json.loads((target_dir / "tejhq_nse_IREDA.json").read_text(encoding="utf-8"))
    assert ireda_rows == [{"sym": "IREDA", "tag": "v2"}]
    assert [p for p in tmp_path.iterdir() if p.name.startswith(".tejhq")] == []


def test_prepare_fixtures_cleans_staging_on_transport_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exhausted transient transport retries raise RuntimeError and clean staging dirs."""
    monkeypatch.setattr("scripts.prepare_t22_fixtures.time.sleep", lambda _: None)
    manifest, _ = _build_three_query_manifest(tmp_path, tag="v1")
    target_dir = tmp_path / "tejhq"

    def _boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("network down", request=request)

    with (
        httpx.Client(transport=httpx.MockTransport(_boom)) as client,
        pytest.raises(RuntimeError, match="Transport error after"),
    ):
        prepare_fixtures(tejhq_dir=target_dir, manifest_path=manifest, client=client)

    assert not target_dir.exists()
    assert [p for p in tmp_path.iterdir() if p.name.startswith(".tejhq")] == []


def test_publish_backup_move_failure_leaves_original_intact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Failure moving existing target to backup leaves the original target intact."""
    target_dir = tmp_path / "tejhq"
    target_dir.mkdir()
    (target_dir / "marker.txt").write_text("old", encoding="utf-8")
    staged_dir = tmp_path / "staged"
    staged_dir.mkdir()
    (staged_dir / "marker.txt").write_text("new", encoding="utf-8")

    def _fail_backup(src: Path, dst: Path) -> None:
        raise OSError("backup move failed")

    monkeypatch.setattr("scripts.prepare_t22_fixtures.os.replace", _fail_backup)
    with pytest.raises(OSError, match="backup move failed"):
        _publish_staged_dir(staged_dir, target_dir)

    assert (target_dir / "marker.txt").read_text(encoding="utf-8") == "old"
    assert [p for p in tmp_path.iterdir() if p.name.startswith(".tejhq")] == []


def test_publish_staged_move_failure_restores_previous_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Failure moving staged dir into target restores the previous target and cleans backup."""
    target_dir = tmp_path / "tejhq"
    target_dir.mkdir()
    (target_dir / "marker.txt").write_text("old", encoding="utf-8")
    staged_dir = tmp_path / "staged"
    staged_dir.mkdir()
    (staged_dir / "marker.txt").write_text("new", encoding="utf-8")

    real_replace = __import__("os").replace

    def _fail_on_staged(src: Path, dst: Path) -> None:
        if Path(src) == staged_dir:
            raise OSError("publish move failed")
        real_replace(src, dst)

    monkeypatch.setattr("scripts.prepare_t22_fixtures.os.replace", _fail_on_staged)
    with pytest.raises(OSError, match="publish move failed"):
        _publish_staged_dir(staged_dir, target_dir)

    assert (target_dir / "marker.txt").read_text(encoding="utf-8") == "old"
    assert [p for p in tmp_path.iterdir() if p.name.startswith(".tejhq")] == []


def test_publish_staged_move_failure_without_previous_target_leaves_no_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Failed publication when no previous target exists leaves no incomplete target dir."""
    target_dir = tmp_path / "tejhq"
    staged_dir = tmp_path / "staged"
    staged_dir.mkdir()
    (staged_dir / "marker.txt").write_text("new", encoding="utf-8")

    def _fail_publish(src: Path, dst: Path) -> None:
        raise OSError("publish failed")

    monkeypatch.setattr("scripts.prepare_t22_fixtures.os.replace", _fail_publish)
    with pytest.raises(OSError, match="publish failed"):
        _publish_staged_dir(staged_dir, target_dir)

    assert not target_dir.exists()
    assert [p for p in tmp_path.iterdir() if p.name.startswith(".tejhq")] == []


def test_publish_rollback_failure_preserves_backup_and_names_location(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If both publish and rollback fail, backup is preserved and named in the error."""
    target_dir = tmp_path / "tejhq"
    target_dir.mkdir()
    (target_dir / "marker.txt").write_text("old", encoding="utf-8")
    staged_dir = tmp_path / "staged"
    staged_dir.mkdir()
    (staged_dir / "marker.txt").write_text("new", encoding="utf-8")

    real_replace = __import__("os").replace

    def _fail_publish_and_rollback(src: Path, dst: Path) -> None:
        if Path(src) == staged_dir:
            raise OSError("publish failed")
        if ".tejhq_backup_" in Path(src).name:
            raise OSError("rollback failed")
        real_replace(src, dst)

    monkeypatch.setattr("scripts.prepare_t22_fixtures.os.replace", _fail_publish_and_rollback)
    with pytest.raises(RuntimeError, match="preserved backup at") as exc_info:
        _publish_staged_dir(staged_dir, target_dir)

    backups = [p for p in tmp_path.iterdir() if p.name.startswith(".tejhq_backup_")]
    assert len(backups) == 1
    assert str(backups[0]) in str(exc_info.value)
    assert (backups[0] / "marker.txt").read_text(encoding="utf-8") == "old"


def test_publish_success_replaces_target_and_cleans_backup(tmp_path: Path) -> None:
    """Successful publication leaves the complete new set and cleans backup directories."""
    target_dir = tmp_path / "tejhq"
    target_dir.mkdir()
    (target_dir / "marker.txt").write_text("old", encoding="utf-8")
    staged_dir = tmp_path / "staged"
    staged_dir.mkdir()
    (staged_dir / "marker.txt").write_text("new", encoding="utf-8")

    _publish_staged_dir(staged_dir, target_dir)

    assert (target_dir / "marker.txt").read_text(encoding="utf-8") == "new"
    assert not staged_dir.exists()
    assert [p for p in tmp_path.iterdir() if p.name.startswith(".tejhq")] == []
