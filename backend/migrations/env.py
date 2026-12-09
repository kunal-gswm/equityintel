"""Alembic migration environment."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.config import get_settings
from app.corporate_actions import models as _corporate_actions_models  # noqa: F401
from app.db import Base
from app.financials import models as _financials_models  # noqa: F401
from app.frameworks import models as _frameworks_models  # noqa: F401
from app.growth import models as _growth_models  # noqa: F401
from app.market_data import models as _market_data_models  # noqa: F401
from app.provenance import models as _provenance_models  # noqa: F401
from app.quality import models as _quality_models  # noqa: F401
from app.ratios import models as _ratios_models  # noqa: F401
from app.reports import models as _reports_models  # noqa: F401
from app.risks import models as _risks_models  # noqa: F401
from app.sector_templates import models as _sector_templates_models  # noqa: F401
from app.securities import models as _securities_models  # noqa: F401
from app.technicals import models as _technicals_models  # noqa: F401
from app.valuations import models as _valuations_models  # noqa: F401

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _get_url() -> str:
    return get_settings().database_url


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    context.configure(
        url=_get_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = _get_url()

    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
