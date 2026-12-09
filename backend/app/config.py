"""Application configuration loaded from environment variables."""

from functools import lru_cache
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.security import redact_secrets


class Settings(BaseSettings):
    """Runtime settings for the EQUITYINTEL API."""

    model_config = SettingsConfigDict(
        env_prefix="EQUITYINTEL_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: Literal["development", "test", "production"] = "development"
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    cors_origins: str = "http://localhost:3000"
    database_url: str = "sqlite:///./equityintel.db"

    @field_validator("host", "database_url")
    @classmethod
    def validate_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("value must not be empty")
        return cleaned

    @field_validator("cors_origins")
    @classmethod
    def validate_cors_origins(cls, value: str) -> str:
        origins = [origin.strip() for origin in value.split(",") if origin.strip()]
        for origin in origins:
            if origin == "*":
                raise ValueError("wildcard '*' CORS origin is not permitted")
            parsed = urlparse(origin)
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or parsed.query
                or parsed.fragment
                or parsed.path not in {"", "/"}
            ):
                raise ValueError("invalid CORS origin")
        return value

    @model_validator(mode="after")
    def validate_production_safety(self) -> "Settings":
        if self.env == "production":
            origins = self.parsed_cors_origins()
            if "cors_origins" not in self.model_fields_set or not origins:
                raise ValueError(
                    "EQUITYINTEL_CORS_ORIGINS must be explicitly configured in production"
                )
            for origin in origins:
                if urlparse(origin).scheme != "https":
                    raise ValueError("production CORS origins must use https")
            if (
                "database_url" not in self.model_fields_set
                or self.database_url == "sqlite:///./equityintel.db"
            ):
                raise ValueError(
                    "EQUITYINTEL_DATABASE_URL must be explicitly configured in production"
                )
        return self

    def parsed_cors_origins(self) -> list[str]:
        """Return non-empty CORS origin strings."""
        return [
            origin.strip().rstrip("/") for origin in self.cors_origins.split(",") if origin.strip()
        ]

    def redacted_database_url(self) -> str:
        """Return database_url with any embedded credentials redacted."""
        return redact_secrets(self.database_url)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
