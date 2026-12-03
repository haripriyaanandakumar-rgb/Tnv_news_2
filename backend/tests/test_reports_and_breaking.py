"""Tests for Content Moderation Reports APIs and Breaking News reactivation/expiry."""

from datetime import datetime, timedelta, timezone

import pytest

from app.core.security import create_access_token
from app.models.curation import BreakingNews
from app.models.enums import ArticleStatus, UserRole


async def _auth_headers(user) -> dict[str, str]:
    token, _, _ = create_access_token(user_id=user.id, role=user.role)
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_create_report_validations_permissions_and_duplicates(
    client, user_factory, article_factory
):
    author = user_factory(email="rep_author@example.com", role=UserRole.VOLUNTEER)
    reader = user_factory(email="rep_reader@example.com", role=UserRole.READER)
    other_reader = user_factory(email="rep_reader2@example.com", role=UserRole.READER)

    pub_art = article_factory(author_id=author.id, district_id=3, status=ArticleStatus.PUBLISHED)
    draft_art = article_factory(author_id=author.id, district_id=3, status=ArticleStatus.DRAFT)

    author_hdrs = await _auth_headers(author)
    reader_hdrs = await _auth_headers(reader)
    other_hdrs = await _auth_headers(other_reader)

    # Unauthenticated report blocked
    anon = await client.post(
        "/api/v1/reports",
        json={"target_type": "article", "target_id": str(pub_art.id), "reason": "Spam link"},
    )
    assert anon.status_code == 401

    # Unpublished article cannot be reported
    unpub = await client.post(
        "/api/v1/reports",
        headers=reader_hdrs,
        json={"target_type": "article", "target_id": str(draft_art.id), "reason": "Misleading"},
    )
    assert unpub.status_code == 404

    # Self-reporting own article rejected
    self_rep = await client.post(
        "/api/v1/reports",
        headers=author_hdrs,
        json={"target_type": "article", "target_id": str(pub_art.id), "reason": "Testing"},
    )
    assert self_rep.status_code == 400

    # Reader creates valid article report
    art_rep = await client.post(
        "/api/v1/reports",
        headers=reader_hdrs,
        json={
            "target_type": "article",
            "target_id": str(pub_art.id),
            "reason": "Unverified claim",
            "details": "Source attribution is missing.",
        },
    )
    assert art_rep.status_code == 201
    art_rep_body = art_rep.json()
    assert art_rep_body["status"] == "open"
    assert art_rep_body["target_type"] == "article"
    assert art_rep_body["target"]["article_slug"] == pub_art.slug
    assert art_rep_body["target"]["district_id"] == 3

    # Duplicate active report by same user rejected (409)
    dup_rep = await client.post(
        "/api/v1/reports",
        headers=reader_hdrs,
        json={"target_type": "article", "target_id": str(pub_art.id), "reason": "Duplicate"},
    )
    assert dup_rep.status_code == 409

    # Comment report lifecycle validation
    cmt_resp = await client.post(
        f"/api/v1/articles/{pub_art.id}/comments",
        headers=other_hdrs,
        json={"content": "Offensive comment content here."},
    )
    assert cmt_resp.status_code == 201
    cmt_id = cmt_resp.json()["id"]

    cmt_rep = await client.post(
        "/api/v1/reports",
        headers=reader_hdrs,
        json={"target_type": "comment", "target_id": cmt_id, "reason": "Abusive language"},
    )
    assert cmt_rep.status_code == 201
    assert cmt_rep.json()["target"]["comment_content"] == "Offensive comment content here."

    # Reporter lists own reports via /reports/my
    my_list = await client.get("/api/v1/reports/my", headers=reader_hdrs)
    assert my_list.status_code == 200
    assert my_list.json()["total"] == 2


@pytest.mark.asyncio
async def test_report_listing_review_resolution_and_rbac(
    client, user_factory, article_factory
):
    author = user_factory(email="mod_author@example.com", role=UserRole.VOLUNTEER)
    reader = user_factory(email="mod_reader@example.com", role=UserRole.READER)
    ed_d3 = user_factory(
        email="mod_ed3@example.com", role=UserRole.EDITOR, assigned_district_ids=[3]
    )
    ed_d5 = user_factory(
        email="mod_ed5@example.com", role=UserRole.EDITOR, assigned_district_ids=[5]
    )
    admin = user_factory(email="mod_admin@example.com", role=UserRole.ADMIN)

    art_d3 = article_factory(author_id=author.id, district_id=3, status=ArticleStatus.PUBLISHED)
    art_d5 = article_factory(author_id=author.id, district_id=5, status=ArticleStatus.PUBLISHED)

    reader_hdrs = await _auth_headers(reader)
    author_hdrs = await _auth_headers(author)
    ed3_hdrs = await _auth_headers(ed_d3)
    ed5_hdrs = await _auth_headers(ed_d5)
    admin_hdrs = await _auth_headers(admin)

    # Create comment on district 3 and report both
    cmt_id = (
        await client.post(
            f"/api/v1/articles/{art_d3.id}/comments",
            headers=author_hdrs,
            json={"content": "Spam advertisement comment"},
        )
    ).json()["id"]

    rep_art_d3 = (
        await client.post(
            "/api/v1/reports",
            headers=reader_hdrs,
            json={"target_type": "article", "target_id": str(art_d3.id), "reason": "Inaccurate"},
        )
    ).json()["id"]
    rep_art_d5 = (
        await client.post(
            "/api/v1/reports",
            headers=reader_hdrs,
            json={"target_type": "article", "target_id": str(art_d5.id), "reason": "Spam"},
        )
    ).json()["id"]
    rep_cmt_d3 = (
        await client.post(
            "/api/v1/reports",
            headers=reader_hdrs,
            json={"target_type": "comment", "target_id": cmt_id, "reason": "Spam comment"},
        )
    ).json()["id"]

    # Reader & Volunteer denied moderation queue
    assert (await client.get("/api/v1/reports", headers=reader_hdrs)).status_code == 403
    assert (await client.get("/api/v1/reports", headers=author_hdrs)).status_code == 403

    # Editor 3 sees district 3 reports only (2 items), cannot review district 5 report
    ed3_list = await client.get("/api/v1/reports", headers=ed3_hdrs)
    assert ed3_list.status_code == 200
    assert ed3_list.json()["total"] == 2
    assert (
        await client.post(f"/api/v1/reports/{rep_art_d5}/review", headers=ed3_hdrs)
    ).status_code == 403

    # Review transition open -> under_review, duplicate /review rejected (409)
    rev_ok = await client.post(
        f"/api/v1/reports/{rep_cmt_d3}/review",
        headers=ed3_hdrs,
        json={"note": "Checking comment policy"},
    )
    assert rev_ok.status_code == 200
    assert rev_ok.json()["status"] == "under_review"
    assert (
        await client.post(f"/api/v1/reports/{rep_cmt_d3}/review", headers=ed3_hdrs)
    ).status_code == 409

    # Editor resolves comment report with delete_comment action
    res_cmt = await client.post(
        f"/api/v1/reports/{rep_cmt_d3}/resolve",
        headers=ed3_hdrs,
        json={
            "decision": "resolved",
            "resolution_note": "Removed promotional comment.",
            "action": "delete_comment",
        },
    )
    assert res_cmt.status_code == 200
    assert res_cmt.json()["status"] == "resolved"
    assert res_cmt.json()["target"]["comment_is_deleted"] is True

    # Editor cannot use archive_article moderation action (403)
    ed_arch = await client.post(
        f"/api/v1/reports/{rep_art_d3}/resolve",
        headers=ed3_hdrs,
        json={
            "decision": "resolved",
            "resolution_note": "Attempt archive as editor.",
            "action": "archive_article",
        },
    )
    assert ed_arch.status_code == 403

    # Dismissing with destructive action rejected (422)
    bad_dismiss = await client.post(
        f"/api/v1/reports/{rep_art_d3}/resolve",
        headers=admin_hdrs,
        json={
            "decision": "dismissed",
            "resolution_note": "Invalid dismiss + archive",
            "action": "archive_article",
        },
    )
    assert bad_dismiss.status_code == 422

    # Admin resolves article report and archives article
    admin_res = await client.post(
        f"/api/v1/reports/{rep_art_d3}/resolve",
        headers=admin_hdrs,
        json={
            "decision": "resolved",
            "resolution_note": "Confirmed misinformation; article archived.",
            "action": "archive_article",
        },
    )
    assert admin_res.status_code == 200
    assert admin_res.json()["status"] == "resolved"
    assert admin_res.json()["target"]["article_status"] == "archived"

    # Re-resolving closed report rejected (409)
    assert (
        await client.post(
            f"/api/v1/reports/{rep_art_d3}/resolve",
            headers=admin_hdrs,
            json={"decision": "dismissed", "resolution_note": "Re-close attempt", "action": "none"},
        )
    ).status_code == 409

    # District 5 editor dismisses district 5 report
    assert (
        await client.post(
            f"/api/v1/reports/{rep_art_d5}/resolve",
            headers=ed5_hdrs,
            json={"decision": "dismissed", "resolution_note": "Reviewed and verified accurate.", "action": "none"},
        )
    ).status_code == 200


@pytest.mark.asyncio
async def test_breaking_news_inactive_listing_reactivation_and_expiry(
    client, user_factory, test_db_session_factory
):
    reader = user_factory(email="brk_reader@example.com", role=UserRole.READER)
    editor3 = user_factory(
        email="brk_ed3@example.com", role=UserRole.EDITOR, assigned_district_ids=[3]
    )
    admin = user_factory(email="brk_admin@example.com", role=UserRole.ADMIN)

    reader_hdrs = await _auth_headers(reader)
    ed3_hdrs = await _auth_headers(editor3)
    admin_hdrs = await _auth_headers(admin)

    # Create statewide alert and district 3 alert
    sw_resp = await client.post(
        "/api/v1/breaking-news",
        headers=admin_hdrs,
        json={"headline": "Statewide weather advisory issued for coastal belts", "is_active": True},
    )
    assert sw_resp.status_code == 201
    sw_id = sw_resp.json()["id"]

    d3_resp = await client.post(
        "/api/v1/breaking-news",
        headers=ed3_hdrs,
        json={"headline": "Chennai Metro service extended tonight", "district_id": 3, "is_active": True},
    )
    assert d3_resp.status_code == 201

    # Seed an already-expired inactive alert directly
    with test_db_session_factory() as session:
        exp_item = BreakingNews(
            headline="Expired historic breaking alert notice",
            district_id=3,
            priority=5,
            is_active=False,
            expires_at=datetime.now(timezone.utc) - timedelta(hours=2),
            created_by=admin.id,
        )
        session.add(exp_item)
        session.commit()
        exp_id = str(exp_item.id)

    # Public / non-privileged users blocked from include_inactive/include_expired
    assert (await client.get("/api/v1/breaking-news?include_inactive=true")).status_code == 401
    assert (
        await client.get("/api/v1/breaking-news?include_inactive=true", headers=reader_hdrs)
    ).status_code == 403
    assert (
        await client.get("/api/v1/breaking-news?is_active=false", headers=reader_hdrs)
    ).status_code == 403

    # Deactivate statewide alert
    deact = await client.patch(
        f"/api/v1/breaking-news/{sw_id}",
        headers=admin_hdrs,
        json={"is_active": False},
    )
    assert deact.status_code == 200
    assert deact.json()["is_active"] is False

    # Public endpoint hides deactivated and expired alerts
    pub = await client.get("/api/v1/breaking-news")
    assert pub.status_code == 200
    pub_ids = {item["id"] for item in pub.json()["items"]}
    assert sw_id not in pub_ids
    assert exp_id not in pub_ids

    # Admin with include_inactive=true sees active + deactivated alerts (not expired unless include_expired=true)
    adm_list = await client.get("/api/v1/breaking-news?include_inactive=true", headers=admin_hdrs)
    assert adm_list.status_code == 200
    adm_ids = {item["id"] for item in adm_list.json()["items"]}
    assert sw_id in adm_ids
    assert exp_id not in adm_ids

    adm_with_exp = await client.get(
        "/api/v1/breaking-news?include_inactive=true&include_expired=true",
        headers=admin_hdrs,
    )
    assert exp_id in {item["id"] for item in adm_with_exp.json()["items"]}

    # Editor 3 sees district 3 items only when include_inactive=true (not statewide sw_id)
    ed_list = await client.get("/api/v1/breaking-news?include_inactive=true", headers=ed3_hdrs)
    assert ed_list.status_code == 200
    assert all(item["district"]["id"] == 3 for item in ed_list.json()["items"])

    # Admin reactivates statewide alert -> reappears on public endpoint
    react = await client.patch(
        f"/api/v1/breaking-news/{sw_id}",
        headers=admin_hdrs,
        json={"is_active": True},
    )
    assert react.status_code == 200
    assert react.json()["is_active"] is True
    assert sw_id in {item["id"] for item in (await client.get("/api/v1/breaking-news")).json()["items"]}

    # Expired alert cannot be reactivated without extending/clearing expires_at (409)
    exp_react_fail = await client.patch(
        f"/api/v1/breaking-news/{exp_id}",
        headers=admin_hdrs,
        json={"is_active": True},
    )
    assert exp_react_fail.status_code == 409

    # Reactivating while clearing expires_at succeeds (200)
    exp_react_ok = await client.patch(
        f"/api/v1/breaking-news/{exp_id}",
        headers=admin_hdrs,
        json={"is_active": True, "expires_at": None},
    )
    assert exp_react_ok.status_code == 200
    assert exp_react_ok.json()["is_active"] is True
