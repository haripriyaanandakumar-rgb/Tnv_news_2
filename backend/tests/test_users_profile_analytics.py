"""Automated tests for user self-profile and personal reading analytics."""

import pytest

from app.models.enums import ArticleStatus, UserRole


async def _auth_headers(client, email: str, password: str = "StrongPass123") -> dict[str, str]:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest.mark.asyncio
async def test_user_profile_retrieval_update_and_escalation_protections(client, user_factory):
    user_factory(email="prof_u1@example.com", full_name="Meera Sundaram", role=UserRole.READER)
    headers = await _auth_headers(client, "prof_u1@example.com")

    assert (await client.get("/api/v1/users/me/profile")).status_code == 401

    get_resp = await client.get("/api/v1/users/me/profile", headers=headers)
    assert get_resp.status_code == 200
    profile = get_resp.json()
    assert profile["email"] == "prof_u1@example.com"
    assert profile["role"] == "reader"
    assert "password_hash" not in profile
    assert "is_anonymized" not in profile

    # Allowed partial update preserves omitted fields
    upd_ok = await client.patch(
        "/api/v1/users/me/profile",
        headers=headers,
        json={
            "bio": "Local civic volunteer from Chennai.",
            "preferred_district_id": 3,
        },
    )
    assert upd_ok.status_code == 200
    upd = upd_ok.json()
    assert upd["full_name"] == "Meera Sundaram"
    assert upd["bio"] == "Local civic volunteer from Chennai."
    assert upd["preferred_district"]["name"] == "Chennai"

    # Attempted role escalation, unsafe email change, or protected field modification rejected
    for forbidden_payload in (
        {"role": "admin"},
        {"email": "hacked@example.com"},
        {"is_active": False},
        {"is_anonymized": True},
    ):
        resp = await client.patch(
            "/api/v1/users/me/profile", headers=headers, json=forbidden_payload
        )
        assert resp.status_code == 422

    # Verify profile identity & role remained intact
    after = (await client.get("/api/v1/users/me/profile", headers=headers)).json()
    assert after["role"] == "reader"
    assert after["email"] == "prof_u1@example.com"


@pytest.mark.asyncio
async def test_personal_reading_analytics_empty_populated_and_isolated(
    client, user_factory, article_factory
):
    author = user_factory(email="ana_author@example.com", role=UserRole.VOLUNTEER)
    user_factory(email="ana_u1@example.com", role=UserRole.READER)
    user_factory(email="ana_u2@example.com", role=UserRole.READER)

    u1_headers = await _auth_headers(client, "ana_u1@example.com")
    u2_headers = await _auth_headers(client, "ana_u2@example.com")

    # Empty account returns zero-safe analytics
    empty_resp = await client.get("/api/v1/users/me/analytics", headers=u1_headers)
    assert empty_resp.status_code == 200
    empty = empty_resp.json()
    assert empty["total_articles_viewed"] == 0
    assert empty["total_read_seconds"] == 0
    assert empty["total_articles_liked"] == 0
    assert empty["total_bookmarks"] == 0
    assert empty["total_comments_posted"] == 0
    assert empty["most_read_districts"] == []
    assert empty["most_read_categories"] == []
    assert empty["recent_reading_activity"] == []

    # Create published stories in Chennai/Politics and Madurai/Agriculture
    a1 = article_factory(
        author_id=author.id,
        title="Chennai Infrastructure Metro Story",
        slug="ana-ch-1",
        district_id=3,
        category_id=1,
        status=ArticleStatus.PUBLISHED,
    )
    a2 = article_factory(
        author_id=author.id,
        title="Madurai Farming Yield Update",
        slug="ana-md-2",
        district_id=14,
        category_id=3,
        status=ArticleStatus.PUBLISHED,
    )

    # User 1 views a1 (90s) and a2 (120s), likes a1, bookmarks a1 & a2, comments on a1
    await client.post(
        f"/api/v1/articles/{a1.id}/view", headers=u1_headers, json={"read_seconds": 90}
    )
    await client.post(
        f"/api/v1/articles/{a2.id}/view", headers=u1_headers, json={"read_seconds": 120}
    )
    await client.post(f"/api/v1/articles/{a1.id}/like", headers=u1_headers)
    await client.post(f"/api/v1/articles/{a1.id}/bookmark", headers=u1_headers)
    await client.post(f"/api/v1/articles/{a2.id}/bookmark", headers=u1_headers)
    await client.post(
        f"/api/v1/articles/{a1.id}/comments",
        headers=u1_headers,
        json={"content": "Helpful metro update."},
    )

    u1_ana = (await client.get("/api/v1/users/me/analytics", headers=u1_headers)).json()
    assert u1_ana["total_articles_viewed"] == 2
    assert u1_ana["total_view_events"] == 2
    assert u1_ana["total_read_seconds"] == 210
    assert u1_ana["total_articles_liked"] == 1
    assert u1_ana["total_bookmarks"] == 2
    assert u1_ana["total_comments_posted"] == 1
    assert len(u1_ana["most_read_districts"]) == 2
    assert len(u1_ana["most_read_categories"]) == 2
    assert len(u1_ana["daily_activity"]) == 1
    assert u1_ana["recent_reading_activity"][0]["slug"] == "ana-md-2"

    # User 2's analytics remain completely isolated at zero
    u2_ana = (await client.get("/api/v1/users/me/analytics", headers=u2_headers)).json()
    assert u2_ana["total_articles_viewed"] == 0
    assert u2_ana["total_articles_liked"] == 0
    assert u2_ana["total_bookmarks"] == 0
    assert u2_ana["total_comments_posted"] == 0
