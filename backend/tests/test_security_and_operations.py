"""T23 security and operational hardening regression tests."""

from __future__ import annotations

import logging
from collections.abc import Generator
from unittest.mock import MagicMock
from uuid import uuid4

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
