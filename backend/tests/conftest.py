"""Isolated test fixtures using an in-memory SQLite database adapter (never touches Supabase)."""

import uuid
from collections.abc import AsyncGenerator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import create_engine, event
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.rate_limit import login_rate_limiter, newsletter_rate_limiter
from app.core.security import hash_password
from app.db.base import Base
from app.db.seed import INITIAL_CATEGORIES, TAMIL_NADU_DISTRICTS, _slugify
from app.db.session import get_db
from app.main import app as fastapi_app
from app.models.article import Article, ArticleMedia
from app.models.enums import ArticleStatus, MediaType, UserRole
from app.models.taxonomy import Category, District, EditorDistrictAssignment
from app.models.user import User
from app.services.email_queue_service import (
    clear_email_queue_overrides,
    set_email_queue_overrides,
)


@compiles(PG_UUID, "sqlite")
def _compile_pg_uuid_sqlite(type_, compiler, **kw):
    """Compile PostgreSQL UUID columns as CHAR(36) for isolated SQLite tests."""
    return "CHAR(36)"


class SyncToAsyncSessionAdapter:
    """Wraps a synchronous SQLAlchemy Session with an AsyncSession-compatible interface."""

    def __init__(self, sync_session: Session) -> None:
        self._session = sync_session

    def add(self, instance: Any) -> None:
        self._session.add(instance)

    def add_all(self, instances: list[Any]) -> None:
        self._session.add_all(instances)

    async def execute(self, statement: Any, params: Any = None) -> Any:
        if params is not None:
            return self._session.execute(statement, params)
        return self._session.execute(statement)

    async def scalar(self, statement: Any, params: Any = None) -> Any:
        if params is not None:
            return self._session.scalar(statement, params)
        return self._session.scalar(statement)

    async def scalars(self, statement: Any, params: Any = None) -> Any:
        if params is not None:
            return self._session.scalars(statement, params)
        return self._session.scalars(statement)

    async def get(self, entity: Any, ident: Any) -> Any:
        return self._session.get(entity, ident)

    async def delete(self, instance: Any) -> None:
        self._session.delete(instance)

    async def flush(self) -> None:
        self._session.flush()

    async def commit(self) -> None:
        self._session.commit()

    async def rollback(self) -> None:
        self._session.rollback()

    async def refresh(self, instance: Any) -> None:
        self._session.refresh(instance)

    async def close(self) -> None:
        self._session.close()

    def get_bind(self) -> Any:
        return self._session.get_bind()


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> None:
    """Clear in-memory rate limiters and email queue overrides before every test."""
    login_rate_limiter.clear_all()
    newsletter_rate_limiter.clear_all()
    clear_email_queue_overrides()


@pytest.fixture()
def test_db_session_factory():
    """Create an isolated in-memory SQLite database with TNV News tables."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_sqlite_fks(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    # Temporarily omit PostgreSQL-only GIN index when creating SQLite schema.
    gin_index = next(
        (ix for ix in Article.__table__.indexes if ix.name == "ix_articles_search_gin"),
        None,
    )
    if gin_index is not None:
        Article.__table__.indexes.discard(gin_index)

    try:
        Base.metadata.create_all(bind=engine)
    finally:
        if gin_index is not None:
            Article.__table__.indexes.add(gin_index)

    factory = sessionmaker(
        bind=engine,
        class_=Session,
        expire_on_commit=False,
        autoflush=False,
    )

    # Seed all 38 Tamil Nadu districts, 8 active categories + 1 inactive category for tests
    with factory() as seed_session:
        seed_session.add_all(
            [
                District(id=idx, name=name, slug=_slugify(name))
                for idx, name in enumerate(TAMIL_NADU_DISTRICTS, start=1)
            ]
        )
        seed_session.add_all(
            [
                Category(
                    id=idx,
                    name=name,
                    slug=_slugify(name),
                    description=desc,
                    is_active=True,
                )
                for idx, (name, desc) in enumerate(INITIAL_CATEGORIES, start=1)
            ]
        )
        seed_session.add(
            Category(
                id=99,
                name="Archived Topic",
                slug="archived-topic",
                description="Inactive test category",
                is_active=False,
            )
        )
        seed_session.commit()

    yield factory
    engine.dispose()


@pytest_asyncio.fixture()
async def db_session(test_db_session_factory) -> AsyncGenerator[SyncToAsyncSessionAdapter, None]:
    """Provide an isolated async-adapted session for direct service/dependency tests."""
    sync_session = test_db_session_factory()
    adapter = SyncToAsyncSessionAdapter(sync_session)
    try:
        yield adapter
    finally:
        await adapter.close()


@pytest_asyncio.fixture()
async def client(test_db_session_factory) -> AsyncGenerator[httpx.AsyncClient, None]:
    """HTTP client wired to the FastAPI app with get_db overridden to the test DB."""

    async def _override_get_db() -> AsyncGenerator[SyncToAsyncSessionAdapter, None]:
        sync_session = test_db_session_factory()
        adapter = SyncToAsyncSessionAdapter(sync_session)
        try:
            yield adapter
        finally:
            await adapter.close()

    fastapi_app.dependency_overrides[get_db] = _override_get_db
    set_email_queue_overrides(
        session_factory=lambda: SyncToAsyncSessionAdapter(test_db_session_factory())
    )
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=fastapi_app),
            base_url="http://testserver",
        ) as async_client:
            yield async_client
    finally:
        clear_email_queue_overrides()
        fastapi_app.dependency_overrides.clear()


@pytest.fixture()
def user_factory(test_db_session_factory):
    """Factory to seed users with specific roles and optional editor districts."""

    def _create_user(
        *,
        email: str,
        password: str = "StrongPass123",
        full_name: str = "Test User",
        role: UserRole = UserRole.READER,
        is_active: bool = True,
        is_anonymized: bool = False,
        assigned_district_ids: list[int] | None = None,
    ) -> User:
        with test_db_session_factory() as session:
            user = User(
                id=uuid.uuid4(),
                full_name=full_name,
                email=email.strip().lower(),
                password_hash=hash_password(password),
                role=role,
                is_active=is_active,
                is_anonymized=is_anonymized,
            )
            session.add(user)
            session.flush()
            for district_id in assigned_district_ids or []:
                session.add(
                    EditorDistrictAssignment(user_id=user.id, district_id=district_id)
                )
            session.commit()
            session.refresh(user)
            return user

    return _create_user


@pytest.fixture()
def article_factory(test_db_session_factory):
    """Factory to seed articles in arbitrary workflow states for public/RBAC tests."""

    def _create_article(
        *,
        author_id: uuid.UUID,
        title: str = "Tamil Nadu Civic Infrastructure Progress Report",
        slug: str | None = None,
        description: str = (
            "A comprehensive update covering regional civic works and community volunteers across Tamil Nadu."
        ),
        content: str = (
            "Volunteers and civic engineers collaborated across multiple wards to improve drainage, green cover, "
            "and pedestrian safety. Local residents welcomed the transparent progress tracking and district reports."
        ),
        district_id: int = 3,
        category_id: int = 2,
        status: ArticleStatus = ArticleStatus.PUBLISHED,
        is_featured: bool = False,
        featured_order: int | None = None,
        views_count: int = 0,
        likes_count: int = 0,
        comments_count: int = 0,
        published_at=None,
    ) -> Article:
        from datetime import datetime, timezone

        with test_db_session_factory() as session:
            final_slug = slug or f"{_slugify(title)}-{uuid.uuid4().hex[:6]}"
            pub_dt = published_at
            if pub_dt is None and status == ArticleStatus.PUBLISHED:
                pub_dt = datetime.now(timezone.utc)

            article = Article(
                id=uuid.uuid4(),
                slug=final_slug,
                title=title,
                description=description,
                content=content,
                district_id=district_id,
                category_id=category_id,
                author_id=author_id,
                status=status,
                is_featured=is_featured,
                featured_order=featured_order,
                views_count=views_count,
                likes_count=likes_count,
                comments_count=comments_count,
                published_at=pub_dt,
            )
            session.add(article)
            session.commit()
            session.refresh(article)
            return article

    return _create_article


@pytest.fixture()
def media_factory(test_db_session_factory):
    """Factory to seed ArticleMedia records for attachment ownership tests."""

    def _create_media(*, uploaded_by: uuid.UUID) -> ArticleMedia:
        with test_db_session_factory() as session:
            media = ArticleMedia(
                id=uuid.uuid4(),
                uploaded_by=uploaded_by,
                media_type=MediaType.IMAGE,
                storage_bucket="tnv-media",
                storage_path=f"uploads/{uuid.uuid4().hex}.jpg",
                public_url="https://example.supabase.co/storage/v1/object/public/tnv-media/test.jpg",
                mime_type="image/jpeg",
                file_size_bytes=102400,
            )
            session.add(media)
            session.commit()
            session.refresh(media)
            return media

    return _create_media
