"""Automated tests for two-stage editorial workflow, admin bypass, and workflow history."""

import uuid

import pytest
from sqlalchemy import select

from app.models.article import Article, ArticleWorkflowLog
from app.models.enums import ArticleStatus, UserRole
from app.models.subscription import Notification


async def _auth_headers(client, email: str, password: str = "StrongPass123") -> dict[str, str]:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _story_payload(district_id: int = 3, **overrides) -> dict:
    base = {
        "title": "Chennai Waterbody Restoration Reaches Key Milestone",
        "description": (
            "Community volunteers and municipal engineers completed desilting works across three urban lakes."
        ),
        "content": " ".join(["restoration"] * 120),
        "district_id": district_id,
        "category_id": 8,
        "submit_for_review": False,
    }
    base.update(overrides)
    return base


@pytest.mark.asyncio
async def test_stage1_submit_workflow_validation_and_permissions(
    client, user_factory, article_factory
):
    author = user_factory(email="wf_author@example.com", role=UserRole.VOLUNTEER)
    other_vol = user_factory(email="wf_other@example.com", role=UserRole.VOLUNTEER)
    reader = user_factory(email="wf_reader@example.com", role=UserRole.READER)

    author_headers = await _auth_headers(client, "wf_author@example.com")
    other_headers = await _auth_headers(client, "wf_other@example.com")
    reader_headers = await _auth_headers(client, "wf_reader@example.com")

    create_resp = await client.post(
        "/api/v1/articles", headers=author_headers, json=_story_payload()
    )
    assert create_resp.status_code == 201
    article_id = create_resp.json()["id"]

    # Unauthorized submissions rejected
    assert (await client.post(f"/api/v1/articles/{article_id}/submit")).status_code == 401
    assert (
        await client.post(f"/api/v1/articles/{article_id}/submit", headers=reader_headers)
    ).status_code == 403
    assert (
        await client.post(f"/api/v1/articles/{article_id}/submit", headers=other_headers)
    ).status_code == 403

    # Incomplete article fails validation on submit
    incomplete = article_factory(
        author_id=author.id,
        title="Short",
        description="Too short",
        content="Too short",
        status=ArticleStatus.DRAFT,
    )
    bad_submit = await client.post(
        f"/api/v1/articles/{incomplete.id}/submit", headers=author_headers
    )
    assert bad_submit.status_code == 422

    # Valid submission transitions draft -> pending_review
    ok_submit = await client.post(
        f"/api/v1/articles/{article_id}/submit", headers=author_headers
    )
    assert ok_submit.status_code == 200
    assert ok_submit.json()["status"] == "pending_review"

    # Duplicate submission prevented
    dup_submit = await client.post(
        f"/api/v1/articles/{article_id}/submit", headers=author_headers
    )
    assert dup_submit.status_code == 409
    assert dup_submit.json()["error"]["code"] == "invalid_workflow_transition"


@pytest.mark.asyncio
async def test_stage2_editor_queue_district_scoping_approval_and_rejection(
    client, user_factory, article_factory, db_session
):
    author = user_factory(email="edq_author@example.com", role=UserRole.VOLUNTEER)
    ed_chennai = user_factory(
        email="edq_chennai@example.com", role=UserRole.EDITOR, assigned_district_ids=[3]
    )
    ed_unassigned = user_factory(
        email="edq_none@example.com", role=UserRole.EDITOR, assigned_district_ids=[]
    )
    admin = user_factory(email="edq_admin@example.com", role=UserRole.ADMIN)

    art_chennai = article_factory(
        author_id=author.id, district_id=3, status=ArticleStatus.PENDING_REVIEW
    )
    art_madurai = article_factory(
        author_id=author.id, district_id=14, status=ArticleStatus.PENDING_REVIEW
    )
    ed_own_pending = article_factory(
        author_id=ed_chennai.id, district_id=3, status=ArticleStatus.PENDING_REVIEW
    )

    ed3_headers = await _auth_headers(client, "edq_chennai@example.com")
    ed_none_headers = await _auth_headers(client, "edq_none@example.com")
    admin_headers = await _auth_headers(client, "edq_admin@example.com")
    author_headers = await _auth_headers(client, "edq_author@example.com")

    # Author/volunteer cannot access editor queue
    assert (await client.get("/api/v1/editor/articles/pending", headers=author_headers)).status_code == 403

    # Unassigned editor sees empty queue
    none_q = await client.get("/api/v1/editor/articles/pending", headers=ed_none_headers)
    assert none_q.status_code == 200
    assert none_q.json()["total"] == 0

    # Chennai editor sees only Chennai pending articles (2), not Madurai (14)
    ed3_q = await client.get("/api/v1/editor/articles/pending", headers=ed3_headers)
    assert ed3_q.status_code == 200
    assert ed3_q.json()["total"] == 2
    assert all(item["district"]["id"] == 3 for item in ed3_q.json()["items"])

    # Admin sees all 3 across all districts
    adm_q = await client.get("/api/v1/editor/articles/pending", headers=admin_headers)
    assert adm_q.status_code == 200
    assert adm_q.json()["total"] == 3

    # Editor cannot approve own article
    self_app = await client.post(
        f"/api/v1/editor/articles/{ed_own_pending.id}/approve",
        headers=ed3_headers,
    )
    assert self_app.status_code == 403
    assert self_app.json()["error"]["code"] == "self_review_forbidden"

    # Editor cannot approve or reject unassigned Madurai article
    assert (
        await client.post(
            f"/api/v1/editor/articles/{art_madurai.id}/approve", headers=ed3_headers
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/api/v1/editor/articles/{art_madurai.id}/reject",
            headers=ed3_headers,
            json={"reason": "Insufficient local sources provided."},
        )
    ).status_code == 403

    # Rejection without meaningful reason fails validation
    bad_rej = await client.post(
        f"/api/v1/editor/articles/{art_chennai.id}/reject",
        headers=ed3_headers,
        json={"reason": "No"},
    )
    assert bad_rej.status_code == 422

    # Editor rejects Chennai article with valid reason -> rejected + notification
    rej_ok = await client.post(
        f"/api/v1/editor/articles/{art_chennai.id}/reject",
        headers=ed3_headers,
        json={"reason": "Please verify municipal water board statistics before resubmitting."},
    )
    assert rej_ok.status_code == 200
    assert rej_ok.json()["status"] == "rejected"
    assert "municipal water board" in rej_ok.json()["rejection_reason"]

    # Author resubmits rejected article -> pending_review
    resubmit = await client.post(
        f"/api/v1/articles/{art_chennai.id}/submit", headers=author_headers
    )
    assert resubmit.status_code == 200
    assert resubmit.json()["status"] == "pending_review"

    # Editor approves Chennai article -> editor_approved
    app_ok = await client.post(
        f"/api/v1/editor/articles/{art_chennai.id}/approve",
        headers=ed3_headers,
        json={"remarks": "Verified and ready for admin publication."},
    )
    assert app_ok.status_code == 200
    assert app_ok.json()["status"] == "editor_approved"

    # Duplicate approval rejected
    dup_app = await client.post(
        f"/api/v1/editor/articles/{art_chennai.id}/approve",
        headers=ed3_headers,
    )
    assert dup_app.status_code == 409

    # Admin can approve across all districts (Madurai)
    adm_app = await client.post(
        f"/api/v1/editor/articles/{art_madurai.id}/approve",
        headers=admin_headers,
        json={"remarks": "Admin reviewed Madurai story."},
    )
    assert adm_app.status_code == 200
    assert adm_app.json()["status"] == "editor_approved"

    # Notifications recorded for author
    notifs = (
        (
            await db_session.execute(
                select(Notification).where(
                    Notification.article_id == art_chennai.id,
                    Notification.user_id == author.id,
                )
            )
        )
        .scalars()
        .all()
    )
    assert {n.type for n in notifs} == {"article_rejected", "article_editor_approved"}


@pytest.mark.asyncio
async def test_final_publication_admin_bypass_and_public_visibility(
    client, user_factory, article_factory, db_session
):
    author = user_factory(email="pub_author@example.com", role=UserRole.VOLUNTEER)
    editor = user_factory(
        email="pub_editor@example.com", role=UserRole.EDITOR, assigned_district_ids=[3]
    )
    admin = user_factory(email="pub_admin@example.com", role=UserRole.ADMIN)
    super_admin = user_factory(email="pub_sa@example.com", role=UserRole.SUPER_ADMIN)

    author_headers = await _auth_headers(client, "pub_author@example.com")
    editor_headers = await _auth_headers(client, "pub_editor@example.com")
    admin_headers = await _auth_headers(client, "pub_admin@example.com")
    sa_headers = await _auth_headers(client, "pub_sa@example.com")

    # Create article -> submit -> editor approve
    art_id = (
        await client.post("/api/v1/articles", headers=author_headers, json=_story_payload())
    ).json()["id"]
    await client.post(f"/api/v1/articles/{art_id}/submit", headers=author_headers)
    await client.post(f"/api/v1/editor/articles/{art_id}/approve", headers=editor_headers)

    # Admin approved queue lists it; editor cannot access /admin/articles/approved or publish
    assert (await client.get("/api/v1/admin/articles/approved", headers=editor_headers)).status_code == 403
    assert (
        await client.post(f"/api/v1/admin/articles/{art_id}/publish", headers=editor_headers)
    ).status_code == 403

    approved_q = await client.get("/api/v1/admin/articles/approved", headers=admin_headers)
    assert approved_q.status_code == 200
    assert approved_q.json()["total"] == 1

    # Normal publication succeeds
    pub_resp = await client.post(
        f"/api/v1/admin/articles/{art_id}/publish",
        headers=admin_headers,
        json={"reason": "Cleared for morning edition."},
    )
    assert pub_resp.status_code == 200
    pub_data = pub_resp.json()
    assert pub_data["status"] == "published"
    assert pub_data["published_at"] is not None

    # Duplicate publication rejected
    dup_pub = await client.post(
        f"/api/v1/admin/articles/{art_id}/publish", headers=admin_headers
    )
    assert dup_pub.status_code == 409

    # Visible through public news APIs
    news_resp = await client.get(f"/api/v1/news/{pub_data['slug']}")
    assert news_resp.status_code == 200

    # --- Admin Bypass Scenarios ---
    pending_art = article_factory(
        author_id=author.id,
        title="Urgent Cyclone Alert For Coastal Districts",
        slug="urgent-cyclone-alert",
        status=ArticleStatus.PENDING_REVIEW,
    )
    # Normal publish from pending_review without bypass fails
    no_bypass = await client.post(
        f"/api/v1/admin/articles/{pending_art.id}/publish",
        headers=sa_headers,
    )
    assert no_bypass.status_code == 409
    assert no_bypass.json()["error"]["code"] == "editorial_review_required"

    # Bypass without reason fails validation
    bad_bypass = await client.post(
        f"/api/v1/admin/articles/{pending_art.id}/publish",
        headers=sa_headers,
        json={"bypass_editorial_review": True},
    )
    assert bad_bypass.status_code == 422

    # Admin cannot bypass-publish their own article
    own_admin_draft = article_factory(
        author_id=admin.id, status=ArticleStatus.DRAFT
    )
    self_pub = await client.post(
        f"/api/v1/admin/articles/{own_admin_draft.id}/publish",
        headers=admin_headers,
        json={"bypass_editorial_review": True, "reason": "Trying to publish own article."},
    )
    assert self_pub.status_code == 403

    # Super Admin explicit bypass succeeds and records reason in workflow logs
    bypass_ok = await client.post(
        f"/api/v1/admin/articles/{pending_art.id}/publish",
        headers=sa_headers,
        json={
            "bypass_editorial_review": True,
            "reason": "Immediate public safety weather bulletin required.",
        },
    )
    assert bypass_ok.status_code == 200
    assert bypass_ok.json()["status"] == "published"

    logs = (
        (
            await db_session.execute(
                select(ArticleWorkflowLog).where(ArticleWorkflowLog.article_id == pending_art.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(logs) == 1
    assert logs[0].from_status == ArticleStatus.PENDING_REVIEW
    assert logs[0].to_status == ArticleStatus.PUBLISHED
    assert "ADMIN BYPASS" in (logs[0].note or "")


@pytest.mark.asyncio
async def test_workflow_history_chronological_and_privacy_controls(client, user_factory):
    author = user_factory(email="hist_author@example.com", role=UserRole.VOLUNTEER)
    other_vol = user_factory(email="hist_other@example.com", role=UserRole.VOLUNTEER)
    ed3 = user_factory(
        email="hist_ed3@example.com", role=UserRole.EDITOR, assigned_district_ids=[3]
    )
    ed4 = user_factory(
        email="hist_ed4@example.com", role=UserRole.EDITOR, assigned_district_ids=[4]
    )
    admin = user_factory(email="hist_admin@example.com", role=UserRole.ADMIN)

    author_headers = await _auth_headers(client, "hist_author@example.com")
    other_headers = await _auth_headers(client, "hist_other@example.com")
    ed3_headers = await _auth_headers(client, "hist_ed3@example.com")
    ed4_headers = await _auth_headers(client, "hist_ed4@example.com")
    admin_headers = await _auth_headers(client, "hist_admin@example.com")

    art_id = (
        await client.post(
            "/api/v1/articles",
            headers=author_headers,
            json=_story_payload(district_id=3, submit_for_review=True),
        )
    ).json()["id"]
    await client.post(
        f"/api/v1/editor/articles/{art_id}/approve",
        headers=ed3_headers,
        json={"remarks": "Checked facts."},
    )
    await client.post(
        f"/api/v1/admin/articles/{art_id}/publish",
        headers=admin_headers,
    )

    # Unrelated user and unassigned editor get 403; anonymous gets 401
    assert (await client.get(f"/api/v1/articles/{art_id}/workflow")).status_code == 401
    assert (
        await client.get(f"/api/v1/articles/{art_id}/workflow", headers=other_headers)
    ).status_code == 403
    assert (
        await client.get(f"/api/v1/articles/{art_id}/workflow", headers=ed4_headers)
    ).status_code == 403

    # Author, assigned editor, and admin get full chronological history without sensitive data
    for hdrs in (author_headers, ed3_headers, admin_headers):
        hist_resp = await client.get(f"/api/v1/articles/{art_id}/workflow", headers=hdrs)
        assert hist_resp.status_code == 200
        hist = hist_resp.json()
        assert hist["current_status"] == "published"
        actions = [entry["action"] for entry in hist["logs"]]
        assert actions == ["created_submitted", "editor_approved", "published"]
        for entry in hist["logs"]:
            assert "email" not in entry["actor"]
            assert "password_hash" not in entry["actor"]
