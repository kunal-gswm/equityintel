"""FastAPI application entry point."""

import logging

from fastapi import Depends, FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.corporate_actions.router import router as corporate_actions_router
from app.db import get_db
from app.financials.router import router as financials_router
from app.frameworks.router import router as frameworks_router
from app.growth.router import router as growth_router
from app.market_data.router import router as market_data_router
from app.provenance.router import router as provenance_router
from app.quality.router import router as quality_router
from app.ratios.router import router as ratios_router
from app.reports.router import router as reports_router
from app.risks.router import router as risks_router
from app.sector_templates.router import router as sector_templates_router
from app.securities.router import router as securities_router
from app.security import SecretRedactingFilter, redact_secrets
from app.technicals.router import router as technicals_router
from app.valuations.router import router as valuations_router

logger = logging.getLogger("equityintel.api")
if not any(isinstance(f, SecretRedactingFilter) for f in logger.filters):
    logger.addFilter(SecretRedactingFilter())


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    resolved_settings = settings or get_settings()
    is_prod = resolved_settings.env == "production"

    application = FastAPI(
        title="EQUITYINTEL API",
        docs_url=None if is_prod else "/api/docs",
        redoc_url=None if is_prod else "/api/redoc",
        openapi_url=None if is_prod else "/api/openapi.json",
    )

    origins = resolved_settings.parsed_cors_origins()
    if origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=False,
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type", "Accept"],
            expose_headers=["Content-Disposition"],
        )

    @application.middleware("http")
    async def add_security_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @application.exception_handler(Exception)
    async def sanitized_unhandled_exception_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        logger.error(
            "Unhandled error on %s %s: %s",
            request.method,
            request.url.path,
            redact_secrets(str(exc)),
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Internal server error."},
        )

    @application.get("/api/v1/health", tags=["system"])
    def health() -> dict[str, str]:
        """Return service health status."""
        return {
            "status": "ok",
            "service": "equityintel-api",
            "environment": resolved_settings.env,
        }

    @application.get("/api/v1/ready", tags=["system"])
    def readiness(db: Session = Depends(get_db)) -> JSONResponse:  # noqa: B008
        """Verify database connectivity without exposing connection strings."""
        try:
            db.execute(text("SELECT 1"))
        except Exception as exc:
            logger.error("Readiness DB check failed: %s", redact_secrets(str(exc)))
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"status": "not_ready", "database": "unavailable"},
            )
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={"status": "ready", "database": "ok"},
        )

    application.include_router(securities_router)
    application.include_router(provenance_router)
    application.include_router(market_data_router)
    application.include_router(corporate_actions_router)
    application.include_router(financials_router)
    application.include_router(quality_router)
    application.include_router(ratios_router)
    application.include_router(growth_router)
    application.include_router(technicals_router)
    application.include_router(sector_templates_router)
    application.include_router(valuations_router)
    application.include_router(risks_router)
    application.include_router(frameworks_router)
    application.include_router(reports_router)

    return application


app = create_app()
