"""FastAPI application entry point."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import Settings, get_settings
from app.corporate_actions.router import router as corporate_actions_router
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
from app.technicals.router import router as technicals_router
from app.valuations.router import router as valuations_router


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
            allow_methods=["GET", "POST"],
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
