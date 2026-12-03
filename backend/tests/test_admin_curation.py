"""Automated tests for admin category management, featured curation, and dashboard stats."""

import pytest

from app.models.enums import ArticleStatus, UserRole
from app.services.admin_curation_service import get_admin_dashboard_stats


async def _auth_headers(client, email: str, password: str = "StrongPass123") -> dict[str, str]:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest.mark.asyncio
async def test_admin_category_crud_and_soft_deactivation(client, user_factory, article_factory):
    vol = user_factory(email="cat_vol@example.com", role=UserRole.VOLUNTEER)
    editor = user_factory(email="cat_ed@example.com", role=UserRole.EDITOR, assigned_district_ids=[3])
    admin = user_factory(email="cat_admin@example.com", role=UserRole.ADMIN)

    vol_headers = await _auth_headers(client, "cat_vol@example.com")
    ed_headers = await _auth_headers(client, "cat_ed@example.com")
    admin_headers = await _auth_headers(client, "cat_admin@example.com")

    # Non-admins cannot manage categories
    assert (
        await client.post(
            "/api/v1/admin/categories", headers=vol_headers, json={"name": "Science"}
        )
    ).status_code == 403
    assert (
        await client.post(
            "/api/v1/admin/categories", headers=ed_headers, json={"name": "Science"}
        )
    ).status_code == 403

    # Admin creates category
    create_resp = await client.post(
        "/api/v1/admin/categories",
        headers=admin_headers,
        json={"name": "Science & Tech", "description": "Research and innovation across TN."},
    )
    assert create_resp.status_code == 201
    cat = create_resp.json()
    assert cat["slug"] == "science-tech"
    assert cat["is_active"] is True

    # Duplicate name or slug rejected
    dup_name = await client.post(
        "/api/v1/admin/categories",
        headers=admin_headers,
        json={"name": "science & tech"},
    )
    assert dup_name.status_code == 409

    # Attach an article to this category, update category metadata, then soft-deactivate
    article_factory(
        author_id=vol.id,
        category_id=cat["id"],
        status=ArticleStatus.PUBLISHED,
        slug="tn-science-story",
    )

    upd_resp = await client.patch(
        f"/api/v1/admin/categories/{cat['id']}",
        headers=admin_headers,
        json={"description": "Updated science & technology coverage."},
    )
    assert upd_resp.status_code == 200
    assert upd_resp.json()["id"] == cat["id"]
    assert upd_resp.json()["description"] == "Updated science & technology coverage."

    deact_resp = await client.patch(
        f"/api/v1/admin/categories/{cat['id']}/status",
        headers=admin_headers,
        json={"is_active": False},
    )
    assert deact_resp.status_code == 200
    assert deact_resp.json()["is_active"] is False

    # Public category endpoints hide deactivated category, while admin list retains it
    assert (await client.get(f"/api/v1/categories/{cat['id']}")).status_code == 404
    pub_cats = await client.get("/api/v1/categories")
    assert all(c["id"] != cat["id"] for c in pub_cats.json()["items"])

    adm_cats = await client.get("/api/v1/admin/categories", headers=admin_headers)
    assert any(c["id"] == cat["id"] and c["is_active"] is False for c in adm_cats.json()["items"])


@pytest.mark.asyncio
async def test_featured_news_management_and_unpublished_rejection(
    client, user_factory, article_factory
):
    vol = user_factory(email="feat_vol@example.com", role=UserRole.VOLUNTEER)
    editor = user_factory(email="feat_ed@example.com", role=UserRole.EDITOR, assigned_district_ids=[3])
    admin = user_factory(email="feat_adm@example.com", role=UserRole.ADMIN)

    ed_headers = await _auth_headers(client, "feat_ed@example.com")
    admin_headers = await _auth_headers(client, "feat_adm@example.com")

    pub1 = article_factory(author_id=vol.id, slug="pub-feat-1", status=ArticleStatus.PUBLISHED)
    pub2 = article_factory(author_id=vol.id, slug="pub-feat-2", status=ArticleStatus.PUBLISHED)
    draft = article_factory(author_id=vol.id, slug="draft-feat", status=ArticleStatus.DRAFT)
    approved = article_factory(
        author_id=vol.id, slug="approved-feat", status=ArticleStatus.EDITOR_APPROVED
    )

    # Editors cannot manage featured articles
    assert (
        await client.post(f"/api/v1/admin/articles/{pub1.id}/feature", headers=ed_headers)
    ).status_code == 403

    # Unpublished articles cannot be featured
    for unpub in (draft, approved):
        bad = await client.post(
            f"/api/v1/admin/articles/{unpub.id}/feature",
            headers=admin_headers,
            json={"featured_order": 1},
        )
        assert bad.status_code == 409
        assert bad.json()["error"]["code"] == "only_published_can_be_featured"

    # Feature pub1 (order 2) and pub2 (order 1)
    f1 = await client.post(
        f"/api/v1/admin/articles/{pub1.id}/feature",
        headers=admin_headers,
        json={"featured_order": 2},
    )
    assert f1.status_code == 200
    assert f1.json()["is_featured"] is True
    assert f1.json()["featured_order"] == 2

    await client.post(
        f"/api/v1/admin/articles/{pub2.id}/feature",
        headers=admin_headers,
        json={"featured_order": 1},
    )

    # Update featured order on pub1 -> 1
    upd_order = await client.post(
        f"/api/v1/admin/articles/{pub1.id}/feature",
        headers=admin_headers,
        json={"featured_order": 1},
    )
    assert upd_order.status_code == 200
    assert upd_order.json()["featured_order"] == 1

    # Admin featured list & public featured list both work
    adm_feat = await client.get("/api/v1/admin/articles/featured", headers=admin_headers)
    assert adm_feat.status_code == 200
    assert adm_feat.json()["total"] == 2

    pub_feat = await client.get("/api/v1/news/featured")
    assert pub_feat.status_code == 200
    assert pub_feat.json()["total"] == 2

    # Remove featured status
    unfeat = await client.delete(
        f"/api/v1/admin/articles/{pub2.id}/feature", headers=admin_headers
    )
    assert unfeat.status_code == 200
    assert unfeat.json()["is_featured"] is False
    assert unfeat.json()["featured_order"] is None

    pub_feat_after = await client.get("/api/v1/news/featured")
    assert pub_feat_after.json()["total"] == 1


@pytest.mark.asyncio
async def test_admin_dashboard_stats_counts_empty_and_populated(
    client, user_factory, article_factory, db_session
):
    # Empty state: 0 users, 0 articles, 8 active categories, 38 districts
    empty_stats = await get_admin_dashboard_stats(db_session)
    assert empty_stats.total_users == 0
    assert empty_stats.total_published_articles == 0
    assert empty_stats.total_active_categories == 8
    assert empty_stats.total_districts == 38

    reader = user_factory(email="st_reader@example.com", role=UserRole.READER)
    vol = user_factory(email="st_vol@example.com", role=UserRole.VOLUNTEER)
    ed = user_factory(email="st_ed@example.com", role=UserRole.EDITOR, assigned_district_ids=[3])
    admin = user_factory(email="st_admin@example.com", role=UserRole.ADMIN)
    sa = user_factory(email="st_sa@example.com", role=UserRole.SUPER_ADMIN)

    article_factory(author_id=vol.id, status=ArticleStatus.PUBLISHED, is_featured=True)
    article_factory(author_id=vol.id, status=ArticleStatus.PUBLISHED, is_featured=False)
    article_factory(author_id=vol.id, status=ArticleStatus.PENDING_REVIEW)
    article_factory(author_id=vol.id, status=ArticleStatus.EDITOR_APPROVED)
    article_factory(author_id=vol.id, status=ArticleStatus.REJECTED)
    article_factory(author_id=vol.id, status=ArticleStatus.DRAFT)
    article_factory(author_id=vol.id, status=ArticleStatus.ARCHIVED)

    ed_headers = await _auth_headers(client, "st_ed@example.com")
    admin_headers = await _auth_headers(client, "st_admin@example.com")

    assert (await client.get("/api/v1/admin/dashboard/stats", headers=ed_headers)).status_code == 403

    stats_resp = await client.get("/api/v1/admin/dashboard/stats", headers=admin_headers)
    assert stats_resp.status_code == 200
    s = stats_resp.json()
    assert s["total_users"] == 5
    assert s["total_readers"] == 1
    assert s["total_volunteers"] == 1
    assert s["total_editors"] == 1
    assert s["total_admins"] == 1
    assert s["total_super_admins"] == 1
    assert s["total_published_articles"] == 2
    assert s["total_featured_articles"] == 1
    assert s["total_pending_review_articles"] == 1
    assert s["total_editor_approved_articles"] == 1
    assert s["total_rejected_articles"] == 1
    assert s["total_draft_articles"] == 1
    assert s["total_archived_articles"] == 1
    assert s["total_active_categories"] == 8
    assert s["total_districts"] == 38
    assert "email" not in str(s)
