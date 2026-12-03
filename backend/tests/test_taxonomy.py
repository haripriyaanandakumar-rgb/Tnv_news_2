"""Automated tests for reference data APIs: Tamil Nadu districts and active categories."""

import pytest

from app.models.enums import ArticleStatus, UserRole


@pytest.mark.asyncio
async def test_list_all_38_districts_and_search_pagination(client, user_factory, article_factory):
    author = user_factory(email="tax_author@example.com", role=UserRole.VOLUNTEER)
    article_factory(author_id=author.id, district_id=3, status=ArticleStatus.PUBLISHED)
    article_factory(author_id=author.id, district_id=3, status=ArticleStatus.DRAFT)

    resp = await client.get("/api/v1/districts")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 38
    assert len(data["items"]) == 38

    chennai = next(d for d in data["items"] if d["name"] == "Chennai")
    # Only published articles count toward published_articles_count
    assert chennai["published_articles_count"] == 1

    # Search districts by partial name
    search_resp = await client.get("/api/v1/districts", params={"q": "tiru"})
    assert search_resp.status_code == 200
    names = [d["name"] for d in search_resp.json()["items"]]
    assert "Tiruchirappalli" in names
    assert "Tirunelveli" in names
    assert "Chennai" not in names

    # Pagination works
    page2 = await client.get("/api/v1/districts", params={"page": 2, "limit": 10})
    assert page2.status_code == 200
    assert len(page2.json()["items"]) == 10
    assert page2.json()["pages"] == 4


@pytest.mark.asyncio
async def test_get_district_by_id_and_404(client):
    ok = await client.get("/api/v1/districts/3")
    assert ok.status_code == 200
    assert ok.json()["name"] == "Chennai"
    assert ok.json()["slug"] == "chennai"

    missing = await client.get("/api/v1/districts/9999")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "district_not_found"


@pytest.mark.asyncio
async def test_list_active_categories_only_and_get_by_id(client):
    resp = await client.get("/api/v1/categories")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 8
    names = [c["name"] for c in data["items"]]
    assert "Politics" in names
    assert "Environment" in names
    assert "Archived Topic" not in names

    ok = await client.get("/api/v1/categories/1")
    assert ok.status_code == 200
    assert ok.json()["name"] == "Politics"

    # Inactive category must not be returned publicly
    inactive = await client.get("/api/v1/categories/99")
    assert inactive.status_code == 404
    assert inactive.json()["error"]["code"] == "category_not_found"


@pytest.mark.asyncio
async def test_public_cannot_create_edit_or_delete_categories(client, user_factory):
    user_factory(email="pub_reader@example.com", role=UserRole.READER)
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": "pub_reader@example.com", "password": "StrongPass123"},
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    post_resp = await client.post("/api/v1/categories", headers=headers, json={"name": "Tech"})
    assert post_resp.status_code in (404, 405)

    patch_resp = await client.patch("/api/v1/categories/1", headers=headers, json={"name": "Hack"})
    assert patch_resp.status_code in (404, 405)

    del_resp = await client.delete("/api/v1/categories/1", headers=headers)
    assert del_resp.status_code in (404, 405)
