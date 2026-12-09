"""T23 security and operational hardening regression tests."""

from __future__ import annotations

import logging
import socket
from collections.abc import Generator
from unittest.mock import MagicMock
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import Base, create_db_engine, create_session_factory, get_db
from app.main import create_app
from app.market_data.adapter import NseBhavcopyAdapter, ProviderFetchError
from app.security import (
    SecretRedactingFilter,
    redact_secrets,
    sanitize_download_filename,
    validate_http_url,
)


def test_production_settings_reject_missing_or_unsafe_defaults() -> None:
    """Production env must reject default/missing CORS and relative SQLite URLs."""
    with pytest.raises(ValidationError, match="EQUITYINTEL_CORS_ORIGINS"):
        Settings(env="production", database_url="sqlite:///E:/prod/equityintel.db")

    with pytest.raises(ValidationError, match="EQUITYINTEL_DATABASE_URL"):
        Settings(env="production", cors_origins="https://research.example.com")

    prod = Settings(
        env="production",
        cors_origins="https://research.example.com",
        database_url="sqlite:///E:/prod/equityintel.db",
    )
    assert prod.parsed_cors_origins() == ["https://research.example.com"]

    # Production rejects HTTP origins, credentials, query strings, and fragments
    with pytest.raises(ValidationError, match="https"):
        Settings(
            env="production",
            cors_origins="http://research.example.com",
            database_url="sqlite:///E:/prod/equityintel.db",
        )
    for bad_origin in (
        "https://user:pass@research.example.com",
        "https://research.example.com?foo=bar",
        "https://research.example.com#section",
    ):
        with pytest.raises(ValidationError, match="invalid CORS origin"):
            Settings(
                env="production",
                cors_origins=bad_origin,
                database_url="sqlite:///E:/prod/equityintel.db",
            )

    # Development and test environments continue accepting HTTP origins
    dev = Settings(env="development", cors_origins="http://localhost:3000")
    assert dev.parsed_cors_origins() == ["http://localhost:3000"]


def test_cors_rejects_wildcard_and_unapproved_origins() -> None:
    """Wildcard or malformed CORS origins are rejected; unapproved origins get no ACAO."""
    with pytest.raises(ValidationError, match="wildcard"):
        Settings(cors_origins="*")
    with pytest.raises(ValidationError, match="invalid CORS origin"):
        Settings(cors_origins="ftp://bad.example.com")

    app = create_app(
        Settings(
            env="production",
            cors_origins="https://app.example.com",
            database_url="sqlite:///E:/prod/equityintel.db",
        )
    )
    client = TestClient(app)

    # Docs are disabled in production
    assert client.get("/api/docs").status_code == 404
    assert client.get("/api/openapi.json").status_code == 404

    allowed = client.get("/api/v1/health", headers={"Origin": "https://app.example.com"})
    assert allowed.status_code == 200
    assert allowed.headers.get("access-control-allow-origin") == "https://app.example.com"
    assert "content-disposition" in (
        allowed.headers.get("access-control-expose-headers") or ""
    ).lower()

    rejected = client.get("/api/v1/health", headers={"Origin": "https://evil.example.com"})
    assert rejected.status_code == 200
    assert "access-control-allow-origin" not in rejected.headers
    assert rejected.headers.get("x-content-type-options") == "nosniff"
    assert rejected.headers.get("x-frame-options") == "DENY"
    assert rejected.headers.get("cache-control") == "no-store"


def test_secret_redaction_in_strings_logs_and_settings() -> None:
    """Credentials in DSNs, bearer headers, and key=value strings are redacted."""
    dsn = "postgresql+psycopg://admin:SuperSecret123@db.internal:5432/equityintel"
    assert redact_secrets(dsn) == "postgresql+psycopg://***:***@db.internal:5432/equityintel"
    assert "SuperSecret123" not in Settings(database_url=dsn).redacted_database_url()
    assert redact_secrets("Authorization: Bearer abc.def.ghi") == "Authorization: Bearer ***"
    assert redact_secrets("api_key=my_secret_key_99") == "api_key=***"

    record = logging.LogRecord(
        name="test",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg="Failed connecting to %s with token=%s",
        args=(dsn, "tok123"),
        exc_info=None,
    )
    assert SecretRedactingFilter().filter(record) is True
    formatted = record.getMessage()
    assert "SuperSecret123" not in formatted
    assert "tok123" not in formatted


def test_path_traversal_and_provider_url_validation() -> None:
    """Download filenames and provider URLs reject traversal and non-HTTP schemes."""
    assert sanitize_download_filename("../../etc/passwd") == "passwd"
    assert sanitize_download_filename("..\\..\\secret.pdf") == "secret.pdf"
    assert sanitize_download_filename("..") == "report.pdf"
    assert (
        sanitize_download_filename("INFY_2026-12-08_1234abcd.pdf") == "INFY_2026-12-08_1234abcd.pdf"
    )

    assert validate_http_url("https://example.com/data.csv") == "https://example.com/data.csv"
    with pytest.raises(ValueError, match="http or https"):
        validate_http_url("file:///etc/passwd")

    adapter = NseBhavcopyAdapter()
    with pytest.raises(ProviderFetchError, match="http or https"):
        adapter.fetch_csv("file:///etc/passwd")


def test_sanitized_errors_readiness_and_db_rollback(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unhandled/PDF errors are sanitized, /ready checks DB safely, and get_db rolls back."""
    app = create_app(Settings(env="test"))

    @app.get("/api/v1/_test_boom")
    def _boom() -> None:
        raise RuntimeError("secret_password=leaked_value")

    client = TestClient(app, raise_server_exceptions=False)
    boom_resp = client.get("/api/v1/_test_boom")
    assert boom_resp.status_code == 500
    assert boom_resp.json() == {"detail": "Internal server error."}
    assert "leaked_value" not in boom_resp.text

    # Safe 404 on unknown report ID & invalid UUID 422
    assert client.get(f"/api/v1/reports/{uuid4()}/pdf").status_code == 404
    assert client.get("/api/v1/reports/not-a-uuid").status_code == 422

    # Readiness check: healthy SQLite vs failing DB
    db_path = tmp_path / "ready_test.db"  # type: ignore[operator]
    engine = create_db_engine(f"sqlite:///{db_path.as_posix()}")
    Base.metadata.create_all(engine)
    session_factory = create_session_factory(engine)

    def _ok_db() -> Generator[Session, None, None]:
        s = session_factory()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _ok_db
    ok_ready = client.get("/api/v1/ready")
    assert ok_ready.status_code == 200
    assert ok_ready.json() == {"status": "ready", "database": "ok"}

    def _bad_db() -> Generator[Session, None, None]:
        mock_session = MagicMock(spec=Session)
        mock_session.execute.side_effect = RuntimeError("postgresql://user:pw@host/db down")
        yield mock_session

    app.dependency_overrides[get_db] = _bad_db
    bad_ready = client.get("/api/v1/ready")
    assert bad_ready.status_code == 503
    assert bad_ready.json() == {"status": "not_ready", "database": "unavailable"}
    assert "pw" not in bad_ready.text

    # PDF render failure returns sanitized 500 without leaking exception text
    mock_run = MagicMock()
    monkeypatch.setattr(
        "app.reports.router.service.get_research_report_by_id", lambda _db, _id: mock_run
    )
    monkeypatch.setattr(
        "app.reports.router.render_research_report_pdf",
        lambda _run: (_ for _ in ()).throw(RuntimeError("api_key=leaked_pdf_secret")),
    )
    pdf_err = client.get(f"/api/v1/reports/{uuid4()}/pdf")
    assert pdf_err.status_code == 500
    assert pdf_err.json() == {"detail": "Failed to render PDF for the requested report."}
    assert "leaked_pdf_secret" not in pdf_err.text

    app.dependency_overrides.clear()
    engine.dispose()

    # get_db rolls back and closes on exception
    mock_db = MagicMock(spec=Session)
    monkeypatch.setattr(
        "app.db.get_settings", lambda: Settings(database_url=f"sqlite:///{db_path.as_posix()}")
    )
    monkeypatch.setattr("app.db.create_session_factory", lambda _e: lambda: mock_db)
    gen = get_db()
    next(gen)
    with pytest.raises(RuntimeError):
        gen.throw(RuntimeError("boom"))
    mock_db.rollback.assert_called_once()
    mock_db.close.assert_called_once()


def _mock_dns(monkeypatch: pytest.MonkeyPatch, host_to_ip: dict[str, str]) -> None:
    def _fake_getaddrinfo(
        host: str, port: object, *_args: object, **_kwargs: object
    ) -> list[tuple[object, ...]]:
        ip = host_to_ip.get(host.lower(), "93.184.216.34")
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        return [(family, socket.SOCK_STREAM, 6, "", (ip, int(port or 443)))]

    monkeypatch.setattr("app.security.socket.getaddrinfo", _fake_getaddrinfo)


def test_provider_fetch_normal_and_approved_https_redirect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Normal NSE response and HTTPS redirect to an approved public NSE host succeed."""
    _mock_dns(
        monkeypatch,
        {
            "www.nseindia.com": "93.184.216.34",
            "archives.nseindia.com": "93.184.216.35",
        },
    )

    def _handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://www.nseindia.com/start.csv":
            return httpx.Response(
                302, headers={"Location": "https://archives.nseindia.com/final.csv"}
            )
        if str(request.url) == "https://archives.nseindia.com/final.csv":
            return httpx.Response(200, text="SYMBOL,SERIES,DATE1\nINFY,EQ,2026-12-08\n")
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(_handler), follow_redirects=False) as client:
        adapter = NseBhavcopyAdapter(client=client)
        assert "INFY,EQ" in adapter.fetch_csv("https://archives.nseindia.com/final.csv")
        assert "INFY,EQ" in adapter.fetch_csv("https://archives.nseindia.com:443/final.csv")
        assert "INFY,EQ" in adapter.fetch_csv("https://www.nseindia.com/start.csv")

    # Redirect to approved HTTPS hostname on explicit port 443 succeeds
    def _port443_redirect(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://www.nseindia.com/start443.csv":
            return httpx.Response(
                302, headers={"Location": "https://archives.nseindia.com:443/final.csv"}
            )
        return httpx.Response(200, text="SYMBOL,SERIES,DATE1\nINFY,EQ,2026-12-08\n")

    with httpx.Client(
        transport=httpx.MockTransport(_port443_redirect), follow_redirects=False
    ) as client:
        adapter = NseBhavcopyAdapter(client=client)
        assert "INFY,EQ" in adapter.fetch_csv("https://www.nseindia.com/start443.csv")


@pytest.mark.parametrize(
    ("initial_url", "expected_msg"),
    [
        ("http://www.nseindia.com/bhav.csv", "https"),
        ("https://archives.nseindia.com:8443/bhav.csv", "port 8443"),
        ("https://archives.nseindia.com:99999/bhav.csv", "invalid port"),
    ],
)
def test_provider_initial_http_and_bad_ports_rejected_before_transport(
    monkeypatch: pytest.MonkeyPatch,
    initial_url: str,
    expected_msg: str,
) -> None:
    """Initial HTTP URLs, non-443 ports, and malformed ports never reach HTTP transport."""
    _mock_dns(
        monkeypatch, {"www.nseindia.com": "93.184.216.34", "archives.nseindia.com": "93.184.216.35"}
    )
    transport_calls = 0

    def _never_called(_request: httpx.Request) -> httpx.Response:
        nonlocal transport_calls
        transport_calls += 1
        return httpx.Response(200, text="unexpected")

    with httpx.Client(
        transport=httpx.MockTransport(_never_called), follow_redirects=False
    ) as client:
        adapter = NseBhavcopyAdapter(client=client)
        with pytest.raises(ProviderFetchError, match=expected_msg):
            adapter.fetch_csv(initial_url)
    assert transport_calls == 0


@pytest.mark.parametrize(
    ("location", "dns_override", "expected_msg"),
    [
        ("https://localhost/evil.csv", {"localhost": "127.0.0.1"}, "allowlist"),
        ("https://archives.nseindia.com/a.csv", {"archives.nseindia.com": "127.0.0.1"}, "public"),
        ("https://archives.nseindia.com/a.csv", {"archives.nseindia.com": "10.0.0.5"}, "public"),
        (
            "https://archives.nseindia.com/a.csv",
            {"archives.nseindia.com": "169.254.169.254"},
            "public",
        ),
        ("http://archives.nseindia.com/downgrade.csv", {}, "https"),
        ("https://archives.nseindia.com:8443/altport.csv", {}, "port 8443"),
        ("https://archives.nseindia.com:99999/badport.csv", {}, "invalid port"),
        ("https://evil.example.com/steal.csv", {}, "allowlist"),
        ("file:///etc/passwd", {}, "http or https"),
        ("", {}, "Location"),
    ],
)
def test_provider_redirect_ssrf_and_invalid_targets_rejected(
    monkeypatch: pytest.MonkeyPatch,
    location: str,
    dns_override: dict[str, str],
    expected_msg: str,
) -> None:
    """Redirects to localhost, private/link-local IPs, HTTP downgrades, or bad targets fail."""
    host_map = {"www.nseindia.com": "93.184.216.34", **dns_override}
    _mock_dns(monkeypatch, host_map)

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "www.nseindia.com":
            headers = {"Location": location} if location != "" else {}
            return httpx.Response(302, headers=headers)
        raise AssertionError("Should never follow blocked redirect target")

    with httpx.Client(transport=httpx.MockTransport(_handler), follow_redirects=False) as client:
        adapter = NseBhavcopyAdapter(client=client)
        with pytest.raises(ProviderFetchError, match=expected_msg):
            adapter.fetch_csv("https://www.nseindia.com/bhav.csv")


def test_provider_redirect_loop_and_max_redirects_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Redirect loops and chains exceeding max_redirects fail closed."""
    _mock_dns(
        monkeypatch,
        {
            "www.nseindia.com": "93.184.216.34",
            "archives.nseindia.com": "93.184.216.35",
        },
    )

    def _loop_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "www.nseindia.com":
            return httpx.Response(302, headers={"Location": "https://archives.nseindia.com/step"})
        return httpx.Response(302, headers={"Location": "https://www.nseindia.com/step"})

    with httpx.Client(
        transport=httpx.MockTransport(_loop_handler), follow_redirects=False
    ) as client:
        adapter = NseBhavcopyAdapter(client=client)
        with pytest.raises(ProviderFetchError, match="loop"):
            adapter.fetch_csv("https://www.nseindia.com/step")

    def _chain_handler(request: httpx.Request) -> httpx.Response:
        hop = int(request.url.params.get("hop", "0"))
        return httpx.Response(
            302, headers={"Location": f"https://archives.nseindia.com/step?hop={hop + 1}"}
        )

    with httpx.Client(
        transport=httpx.MockTransport(_chain_handler), follow_redirects=False
    ) as client:
        adapter = NseBhavcopyAdapter(client=client, max_redirects=3)
        with pytest.raises(ProviderFetchError, match="Maximum provider redirects"):
            adapter.fetch_csv("https://www.nseindia.com/step?hop=0")


def test_pdf_endpoint_cors_exposes_content_disposition(
    tmp_path, monkeypatch: pytest.MonkeyPatch  # type: ignore[no-untyped-def]
) -> None:
    """PDF export exposes Content-Disposition for approved origins and omits ACAO otherwise."""
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    from app.config import get_settings

    db_file = tmp_path / "pdf_cors.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("EQUITYINTEL_DATABASE_URL", db_url)
    get_settings.cache_clear()

    alembic_cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(alembic_cfg, "head")

    app = create_app(
        Settings(
            env="production",
            cors_origins="https://app.example.com",
            database_url=db_url,
        )
    )
    client = TestClient(app)

    company_resp = client.post(
        "/api/v1/securities/companies",
        json={
            "legal_name": "PDF CORS Test Ltd",
            "common_name": "PDFCORS",
            "sector": "Information Technology",
        },
    )
    assert company_resp.status_code == 201
    company_id = company_resp.json()["id"]

    report_resp = client.post(
        f"/api/v1/reports/companies/{company_id}/generate",
        json={"as_of_date": "2026-03-31", "created_by": "cors-test"},
    )
    assert report_resp.status_code == 201
    report_id = report_resp.json()["id"]

    approved = client.get(
        f"/api/v1/reports/{report_id}/pdf",
        headers={"Origin": "https://app.example.com"},
    )
    assert approved.status_code == 200
    assert approved.headers.get("content-type") == "application/pdf"
    assert approved.content.startswith(b"%PDF-")
    cd = approved.headers.get("content-disposition") or ""
    assert cd.startswith('attachment; filename="')
    assert ".." not in cd and "/" not in cd and "\\" not in cd
    assert approved.headers.get("access-control-allow-origin") == "https://app.example.com"
    assert "content-disposition" in (
        approved.headers.get("access-control-expose-headers") or ""
    ).lower()

    unapproved = client.get(
        f"/api/v1/reports/{report_id}/pdf",
        headers={"Origin": "https://evil.example.com"},
    )
    assert unapproved.status_code == 200
    assert "access-control-allow-origin" not in unapproved.headers
    get_settings.cache_clear()
