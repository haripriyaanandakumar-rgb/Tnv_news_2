"""Automated tests for public news feeds, featured/popular/latest, search, and slug detail."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.dialects import postgresql

from app.models.article import Article
from app.models.enums import ArticleStatus, UserRole
from app.services.article_service import _resolve_search_filter


@pytest.mark.asyncio
async def test_public_news_hides_unpublished_and_supports_filters_sorting_pagination(
    client, user_factory, article_factory
):
    a1 = user_factory(email="news_a1@example.com", role=UserRole.VOLUNTEER)
    a2 = user_factory(email="news_a2@example.com", role=UserRole.VOLUNTEER)

    now = datetime.now(timezone.utc)

    # Unpublished articles (including featured draft) must never appear publicly
    article_factory(
        author_id=a1.id,
        title="Secret Unpublished Metro Draft Story",
        slug="secret-draft-metro",
        district_id=3,
        category_id=2,
        status=ArticleStatus.DRAFT,
        is_featured=True,
    )
    article_factory(
        author_id=a1.id,
        title="Pending Review Madurai Temple Story",
        slug="pending-madurai-story",
        district_id=14,
        category_id=4,
        status=ArticleStatus.PENDING_REVIEW,
    )
    # Article in deactivated category 99 must not appear publicly
    article_factory(
        author_id=a1.id,
        title="Inactive Category Published Story",
        slug="inactive-cat-story",
        district_id=3,
        category_id=99,
        status=ArticleStatus.PUBLISHED,
    )

    # Published articles
    p1 = article_factory(
        author_id=a1.id,
        title="Chennai Metro Phase Two Station Upgrade",
        slug="chennai-metro-upgrade",
        content=" ".join(["metro"] * 220),
        district_id=3,  # Chennai
        category_id=2,  # Infrastructure
        status=ArticleStatus.PUBLISHED,
        views_count=500,
        likes_count=30,
        comments_count=20,  # popularity = 50
        published_at=now - timedelta(days=3),
    )
    p2 = article_factory(
        author_id=a2.id,
        title="Madurai Paddy Irrigation Canal Renewal",
        slug="madurai-paddy-renewal",
        content=" ".join(["irrigation"] * 220),
        district_id=14,  # Madurai
        category_id=3,  # Agriculture
        status=ArticleStatus.PUBLISHED,
        views_count=200,
        likes_count=60,
        comments_count=5,  # popularity = 65
        published_at=now - timedelta(days=1),
    )
    p3 = article_factory(
        author_id=a1.id,
        title="Coimbatore Green Lake Volunteers Drive",
        slug="coimbatore-green-lake",
        content=" ".join(["lake"] * 220),
        district_id=4,  # Coimbatore
        category_id=8,  # Environment
        status=ArticleStatus.PUBLISHED,
        views_count=900,
        likes_count=10,
        comments_count=2,  # popularity = 12
        published_at=now,
    )

    # Default /news returns only the 3 published active-category articles, sorted latest first
    resp = await client.get("/api/v1/news")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 3
    assert [x["id"] for x in data["items"]] == [str(p3.id), str(p2.id), str(p1.id)]

    # Filter by district (slug and name) & category
    by_dist = await client.get("/api/v1/news", params={"district": "chennai"})
    assert by_dist.json()["total"] == 1
    assert by_dist.json()["items"][0]["id"] == str(p1.id)

    by_cat = await client.get("/api/v1/news", params={"category": "agriculture"})
    assert by_cat.json()["total"] == 1
    assert by_cat.json()["items"][0]["id"] == str(p2.id)

    # Filter by author & date range
    by_author = await client.get("/api/v1/news", params={"author_id": str(a1.id)})
    assert by_author.json()["total"] == 2

    recent_date = (now - timedelta(days=1)).date().isoformat()
    by_date = await client.get("/api/v1/news", params={"date_from": recent_date})
    assert by_date.json()["total"] == 2

    # Keyword search on title & content
    search_title = await client.get("/api/v1/news", params={"q": "Metro"})
    assert search_title.json()["total"] == 1
    assert search_title.json()["items"][0]["slug"] == "chennai-metro-upgrade"

    search_content = await client.get("/api/v1/news", params={"q": "irrigation"})
    assert search_content.json()["total"] == 1
    assert search_content.json()["items"][0]["slug"] == "madurai-paddy-renewal"

    # Sorting: oldest, most_viewed, most_liked, popular (likes + comments)
    oldest = await client.get("/api/v1/news", params={"sort": "oldest"})
    assert [x["id"] for x in oldest.json()["items"]] == [str(p1.id), str(p2.id), str(p3.id)]

    most_viewed = await client.get("/api/v1/news", params={"sort": "most_viewed"})
    assert [x["id"] for x in most_viewed.json()["items"]] == [str(p3.id), str(p1.id), str(p2.id)]

    most_liked = await client.get("/api/v1/news", params={"sort": "most_liked"})
    assert [x["id"] for x in most_liked.json()["items"]] == [str(p2.id), str(p1.id), str(p3.id)]

    # Pagination
    paged = await client.get("/api/v1/news", params={"page": 2, "limit": 2})
    assert paged.status_code == 200
    assert paged.json()["total"] == 3
    assert paged.json()["pages"] == 2
    assert len(paged.json()["items"]) == 1


@pytest.mark.asyncio
async def test_latest_featured_popular_and_slug_detail_endpoints(
    client, user_factory, article_factory
):
    author = user_factory(email="feat_author@example.com", role=UserRole.VOLUNTEER)
    now = datetime.now(timezone.utc)

    # Unpublished featured story must NOT leak into /news/featured
    article_factory(
        author_id=author.id,
        title="Unpublished Featured Draft Story",
        slug="unpublished-featured",
        status=ArticleStatus.PENDING_REVIEW,
        is_featured=True,
        featured_order=1,
    )

    f2 = article_factory(
        author_id=author.id,
        title="Second Featured Published Story",
        slug="second-featured",
        status=ArticleStatus.PUBLISHED,
        is_featured=True,
        featured_order=2,
        likes_count=10,
        comments_count=40,  # popularity = 50
        published_at=now - timedelta(hours=2),
    )
    f1 = article_factory(
        author_id=author.id,
        title="First Featured Published Story",
        slug="first-featured",
        status=ArticleStatus.PUBLISHED,
        is_featured=True,
        featured_order=1,
        likes_count=100,
        comments_count=20,  # popularity = 120
        published_at=now - timedelta(hours=5),
    )
    non_feat = article_factory(
        author_id=author.id,
        title="Latest Non Featured Published Story",
        slug="latest-non-featured",
        status=ArticleStatus.PUBLISHED,
        is_featured=False,
        likes_count=5,
        comments_count=1,  # popularity = 6
        published_at=now,
    )

    # /news/latest
    latest = await client.get("/api/v1/news/latest")
    assert latest.status_code == 200
    assert [x["slug"] for x in latest.json()["items"]] == [
        "latest-non-featured",
        "second-featured",
        "first-featured",
    ]

    # /news/featured (respects featured_order and excludes unpublished)
    featured = await client.get("/api/v1/news/featured")
    assert featured.status_code == 200
    assert [x["slug"] for x in featured.json()["items"]] == [
        "first-featured",
        "second-featured",
    ]

    # /news/popular (default = likes + comments)
    popular = await client.get("/api/v1/news/popular")
    assert popular.status_code == 200
    assert [x["slug"] for x in popular.json()["items"]] == [
        "first-featured",
        "second-featured",
        "latest-non-featured",
    ]
    assert popular.json()["items"][0]["popularity_score"] == 120

    # /news/{slug} detail exposes published article cleanly without sensitive author info
    detail = await client.get("/api/v1/news/first-featured")
    assert detail.status_code == 200
    body = detail.json()
    assert body["slug"] == "first-featured"
    assert body["content"] == f1.content
    assert body["reading_time_minutes"] >= 1
    assert "email" not in body["author"]
    assert "password_hash" not in body["author"]
    assert "role" not in body["author"]

    # Unpublished slug returns 404 publicly
    hidden = await client.get("/api/v1/news/unpublished-featured")
    assert hidden.status_code == 404


def test_postgresql_full_text_search_clause_compiles():
    """Verify PostgreSQL GIN tsvector + plainto_tsquery clause compiles with bound params."""

    class _PgBind:
        class dialect:
            name = "postgresql"

    class _PgSessionStub:
        def get_bind(self):
            return _PgBind()

    clause = _resolve_search_filter(_PgSessionStub(), "Chennai Metro")
    compiled = clause.compile(dialect=postgresql.dialect())
    sql_text = str(compiled)
    assert "to_tsvector('english'" in sql_text
    assert "plainto_tsquery('english'" in sql_text
    assert "Chennai Metro" in compiled.params.values()
