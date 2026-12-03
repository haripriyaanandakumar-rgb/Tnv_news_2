"""Centralized SQLAlchemy 2.0 async and sync database engines and FastAPI session dependency."""

from collections.abc import AsyncGenerator
from urllib.parse import urlparse

from fastapi import status
from sqlalchemy import Engine, create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings
from app.core.exceptions import AppException
from app.core.logging import get_logger

logger = get_logger(__name__)

_async_engine: AsyncEngine | None = None
_async_session_factory: async_sessionmaker[AsyncSession] | None = None
_sync_engine: Engine | None = None


def _build_async_connect_args(database_url: str) -> dict[str, object]:
    """Build safe asyncpg driver options (disables prepared cache on PgBouncer port 6543)."""
    parsed = urlparse(database_url)
    connect_args: dict[str, object] = {"timeout": 15}
    if parsed.port == 6543:
        # Supabase transaction pooler (PgBouncer) requires disabling statement cache.
        connect_args["statement_cache_size"] = 0
    return connect_args


def get_async_engine() -> AsyncEngine:
    """Lazily initialize and return the singleton async SQLAlchemy engine."""
    global _async_engine
    if _async_engine is None:
        settings = get_settings()
        if not settings.DATABASE_URL:
            raise AppException(
                message="Database connection is not configured.",
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                error_code="database_not_configured",
            )
        _async_engine = create_async_engine(
            settings.DATABASE_URL,
            echo=False,
            pool_pre_ping=True,
            pool_recycle=1800,
            pool_size=5,
            max_overflow=10,
            connect_args=_build_async_connect_args(settings.DATABASE_URL),
        )
    return _async_engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return the singleton AsyncSession factory."""
    global _async_session_factory
    if _async_session_factory is None:
        _async_session_factory = async_sessionmaker(
            bind=get_async_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )
    return _async_session_factory


def AsyncSessionLocal() -> AsyncSession:
    """Create a new AsyncSession instance using the configured factory."""
    return get_session_factory()()


def get_sync_engine() -> Engine:
    """Lazily initialize and return the synchronous engine used by Alembic migrations."""
    global _sync_engine
    if _sync_engine is None:
        settings = get_settings()
        if not settings.DATABASE_URL_SYNC:
            raise RuntimeError(
                "DATABASE_URL_SYNC must be set in backend/.env for Alembic migrations."
            )
        _sync_engine = create_engine(
            settings.DATABASE_URL_SYNC,
            pool_pre_ping=True,
            pool_recycle=1800,
        )
    return _sync_engine


async def dispose_engines() -> None:
    """Cleanly close database connection pools on application shutdown."""
    global _async_engine, _async_session_factory, _sync_engine
    if _async_engine is not None:
        await _async_engine.dispose()
        _async_engine = None
        _async_session_factory = None
    if _sync_engine is not None:
        _sync_engine.dispose()
        _sync_engine = None


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency that provides an AsyncSession with safe rollback on failure."""
    session = AsyncSessionLocal()
    try:
        yield session
    except SQLAlchemyError as exc:
        await session.rollback()
        logger.error("Database session error (%s)", type(exc).__name__)
        raise AppException(
            message="A database error occurred while processing the request.",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error_code="database_error",
        ) from exc
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()
