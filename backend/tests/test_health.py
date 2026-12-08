"""Smoke tests for health endpoint and configuration validation."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import Settings
from app.main import create_app


def test_health_endpoint_returns_ok() -> None:
    settings = Settings(env="test")
    client = TestClient(create_app(settings))

    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "equityintel-api",
        "environment": "test",
    }


def test_invalid_environment_raises_validation_error() -> None:
    with pytest.raises(ValidationError):
        Settings(env="staging")  # type: ignore[arg-type]


def test_invalid_port_raises_validation_error() -> None:
    with pytest.raises(ValidationError):
        Settings(port=70000)


def test_empty_host_raises_validation_error() -> None:
    with pytest.raises(ValidationError):
        Settings(host="   ")
