"""FastAPI application entry point."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import Settings, get_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    resolved_settings = settings or get_settings()

    application = FastAPI(
        title="EQUITYINTEL API",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )

    origins = resolved_settings.parsed_cors_origins()
    if origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=False,
            allow_methods=["GET"],
            allow_headers=["*"],
        )

    @application.get("/api/v1/health", tags=["system"])
    def health() -> dict[str, str]:
        """Return service health status."""
        return {
            "status": "ok",
            "service": "equityintel-api",
            "environment": resolved_settings.env,
        }

    return application


app = create_app()
