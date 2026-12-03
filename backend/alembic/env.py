"""Alembic migration environment configured for TNV News SQLAlchemy 2.0 models."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from app.core.config import get_settings
from app.db.base import Base
import app.models  # noqa: F401  # Registers all 16 models on Base.metadata

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _get_sync_url() -> str:
    """Fetch DATABASE_URL_SYNC from .env via Settings without exposing credentials."""
    settings = get_settings()
    if not settings.DATABASE_URL_SYNC:
        raise RuntimeError(
            "DATABASE_URL_SYNC must be set in backend/.env to run Alembic."
        )
    return settings.DATABASE_URL_SYNC


def include_object(object_, name, type_, reflected, compare_to):
    """Restrict autogenerate to the public schema and ignore unrelated database objects."""
    schema = getattr(object_, "schema", None)
    if schema is not None and schema != "public":
        return False
    # Never drop pre-existing unrelated tables in Supabase public schema.
    if type_ == "table" and reflected and name not in target_metadata.tables:
        return False
    return True


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode without opening a live DB connection."""
    url = _get_sync_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
        include_object=include_object,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode using DATABASE_URL_SYNC."""
    connectable = create_engine(
        _get_sync_url(),
        poolclass=pool.NullPool,
        connect_args={"connect_timeout": 15},
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
            include_object=include_object,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
