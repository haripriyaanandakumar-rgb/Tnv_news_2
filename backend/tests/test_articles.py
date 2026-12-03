"""Automated tests for article creation, retrieval privacy, updates, archival, and my-articles."""

import uuid

import pytest
from sqlalchemy import select

from app.models.article import Article, ArticleWorkflowLog
from app.models.enums import ArticleStatus, UserRole


async def _auth_headers(client, email: str, password: str = "StrongPass123") -> dict[str, str]:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _valid_article_payload(**overrides) -> dict:
    base = {
        "title": "Chennai Coastal Volunteers Expand Green Belt",
        "description": (
            "Community volunteers across Chennai planted native saplings and organized weekly coastal cleanups."
        ),
        "content": " ".join(["volunteer"] * 450),  # 450 words -> ceil(450/200) = 3 min reading time
        "district_id": 3,
        "category_id": 8,
        "submit_for_review": False,
    }
    base.update(overrides)
    return base


@pytest.mark.asyncio
async def test_create_article_permissions_slug_reading_time_and_workflow_log(
    client, user_factory, db_session, media_factory
):
    reader = user_factory(email="art_reader@example.com", role=UserRole.READER)
    volunteer = user_factory(email="art_vol@example.com", role=UserRole.VOLUNTEER)
    other_vol = user_factory(email="other_vol@example.com", role=UserRole.VOLUNTEER)

    reader_headers = await _auth_headers(client, "art_reader@example.com")
    vol_headers = await _auth_headers(client, "art_vol@example.com")

    # Unauthenticated and reader attempts rejected
    assert (await client.post("/api/v1/articles", json=_valid_article_payload())).status_code == 401
    assert (
        await client.post("/api/v1/articles", headers=reader_headers, json=_valid_article_payload())
    ).status_code == 403

    # Volunteer creates draft (even if client injects fake author_id / status)
    my_media = media_factory(uploaded_by=volunteer.id)
    create_resp = await client.post(
        "/api/v1/articles",
        headers=vol_headers,
        json=_valid_article_payload(
            author_id=str(reader.id),
            status="published",
            media_ids=[str(my_media.id)],
        ),
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    assert created["author"]["id"] == str(volunteer.id)
    assert created["status"] == "draft"
    assert created["slug"] == "chennai-coastal-volunteers-expand-green-belt"
    assert created["reading_time_minutes"] == 3  # title(6) + desc(13) + 450 = 469 words -> 3 min

    # Duplicate title generates unique slug (-2) and submit_for_review sets pending_review
    second_resp = await client.post(
        "/api/v1/articles",
        headers=vol_headers,
        json=_valid_article_payload(submit_for_review=True),
    )
    assert second_resp.status_code == 201
    second = second_resp.json()
    assert second["slug"] == "chennai-coastal-volunteers-expand-green-belt-2"
    assert second["status"] == "pending_review"

    # Cannot attach another user's uploaded media
    other_media = media_factory(uploaded_by=other_vol.id)
    stolen_media_resp = await client.post(
        "/api/v1/articles",
        headers=vol_headers,
        json=_valid_article_payload(media_ids=[str(other_media.id)]),
    )
    assert stolen_media_resp.status_code == 403

    # Verify workflow audit log was created
    logs = (
        (
            await db_session.execute(
                select(ArticleWorkflowLog).where(
                    ArticleWorkflowLog.article_id == uuid.UUID(second["id"])
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(logs) == 1
    assert logs[0].from_status is None
    assert logs[0].to_status == ArticleStatus.PENDING_REVIEW


@pytest.mark.asyncio
async def test_create_article_validation_failures(client, user_factory):
    user_factory(email="val_vol@example.com", role=UserRole.VOLUNTEER)
    headers = await _auth_headers(client, "val_vol@example.com")

    # Too short title, description, content
    bad = await client.post(
        "/api/v1/articles",
        headers=headers,
        json={"title": "Short", "description": "Too short", "content": "Short", "district_id": 3, "category_id": 1},
    )
    assert bad.status_code == 422

    # Non-existent district or inactive category
    bad_dist = await client.post(
        "/api/v1/articles",
        headers=headers,
        json=_valid_article_payload(district_id=999),
    )
    assert bad_dist.status_code == 404

    bad_cat = await client.post(
        "/api/v1/articles",
        headers=headers,
        json=_valid_article_payload(category_id=99),
    )
    assert bad_cat.status_code == 404


@pytest.mark.asyncio
async def test_article_retrieval_privacy_and_district_scoping(client, user_factory, article_factory):
    author = user_factory(email="priv_author@example.com", role=UserRole.VOLUNTEER)
    other_vol = user_factory(email="priv_other@example.com", role=UserRole.VOLUNTEER)
    reader = user_factory(email="priv_reader@example.com", role=UserRole.READER)
    ed_chennai = user_factory(
        email="priv_ed3@example.com", role=UserRole.EDITOR, assigned_district_ids=[3]
    )
    ed_madurai = user_factory(
        email="priv_ed14@example.com", role=UserRole.EDITOR, assigned_district_ids=[14]
    )
    admin = user_factory(email="priv_admin@example.com", role=UserRole.ADMIN)

    draft = article_factory(author_id=author.id, district_id=3, status=ArticleStatus.DRAFT)
    published = article_factory(author_id=author.id, district_id=3, status=ArticleStatus.PUBLISHED)

    # Published article is publicly accessible
    assert (await client.get(f"/api/v1/articles/{published.id}")).status_code == 200

    # Draft is hidden from anonymous, reader, other volunteer, and unassigned editor
    assert (await client.get(f"/api/v1/articles/{draft.id}")).status_code == 401
    assert (
        await client.get(
            f"/api/v1/articles/{draft.id}",
            headers=await _auth_headers(client, "priv_reader@example.com"),
        )
    ).status_code == 403
    assert (
        await client.get(
            f"/api/v1/articles/{draft.id}",
            headers=await _auth_headers(client, "priv_other@example.com"),
        )
    ).status_code == 403
    assert (
        await client.get(
            f"/api/v1/articles/{draft.id}",
            headers=await _auth_headers(client, "priv_ed14@example.com"),
        )
    ).status_code == 403

    # Draft IS accessible to author, assigned editor, and admin
    for email in ("priv_author@example.com", "priv_ed3@example.com", "priv_admin@example.com"):
        resp = await client.get(
            f"/api/v1/articles/{draft.id}",
            headers=await _auth_headers(client, email),
        )
        assert resp.status_code == 200
        assert resp.json()["id"] == str(draft.id)


@pytest.mark.asyncio
async def test_article_update_ownership_workflow_state_and_protected_fields(
    client, user_factory, article_factory
):
    author = user_factory(email="upd_author@example.com", role=UserRole.VOLUNTEER)
    other_vol = user_factory(email="upd_other@example.com", role=UserRole.VOLUNTEER)
    ed_chennai = user_factory(
        email="upd_ed3@example.com", role=UserRole.EDITOR, assigned_district_ids=[3]
    )
    ed_coimbatore = user_factory(
        email="upd_ed4@example.com", role=UserRole.EDITOR, assigned_district_ids=[4]
    )
    admin = user_factory(email="upd_admin@example.com", role=UserRole.ADMIN)

    draft = article_factory(author_id=author.id, district_id=3, status=ArticleStatus.DRAFT)
    pending = article_factory(
        author_id=author.id, district_id=3, status=ArticleStatus.PENDING_REVIEW
    )

    author_headers = await _auth_headers(client, "upd_author@example.com")
    other_headers = await _auth_headers(client, "upd_other@example.com")
    ed3_headers = await _auth_headers(client, "upd_ed3@example.com")
    ed4_headers = await _auth_headers(client, "upd_ed4@example.com")
    admin_headers = await _auth_headers(client, "upd_admin@example.com")

    # Author updates title on draft; omitted fields (description, district) preserved; protected fields ignored
    upd_ok = await client.patch(
        f"/api/v1/articles/{draft.id}",
        headers=author_headers,
        json={
            "title": "Updated Chennai Coastal Initiative Headline",
            "author_id": str(other_vol.id),
            "status": "published",
        },
    )
    assert upd_ok.status_code == 200
    body = upd_ok.json()
    assert body["title"] == "Updated Chennai Coastal Initiative Headline"
    assert body["description"] == draft.description
    assert body["author"]["id"] == str(author.id)
    assert body["status"] == "draft"

    # Other volunteer cannot update author's draft
    assert (
        await client.patch(
            f"/api/v1/articles/{draft.id}",
            headers=other_headers,
            json={"title": "Unauthorized Edit Attempt By Other"},
        )
    ).status_code == 403

    # Author cannot edit once article is pending_review
    assert (
        await client.patch(
            f"/api/v1/articles/{pending.id}",
            headers=author_headers,
            json={"title": "Author Edit While Pending Review"},
        )
    ).status_code == 409

    # Unassigned editor cannot edit pending article in Chennai
    assert (
        await client.patch(
            f"/api/v1/articles/{pending.id}",
            headers=ed4_headers,
            json={"title": "Unassigned Editor Edit Attempt"},
        )
    ).status_code == 403

    # Assigned editor can edit pending_review article in Chennai
    ed_ok = await client.patch(
        f"/api/v1/articles/{pending.id}",
        headers=ed3_headers,
        json={"title": "Editor Copy-Edited Headline For Chennai"},
    )
    assert ed_ok.status_code == 200
    assert ed_ok.json()["status"] == "pending_review"

    # Admin can update across districts
    adm_ok = await client.patch(
        f"/api/v1/articles/{pending.id}",
        headers=admin_headers,
        json={"district_id": 4},
    )
    assert adm_ok.status_code == 200
    assert adm_ok.json()["district"]["id"] == 4


@pytest.mark.asyncio
async def test_safe_article_archival_preserves_record_and_logs(
    client, user_factory, article_factory, db_session
):
    author = user_factory(email="arch_author@example.com", role=UserRole.VOLUNTEER)
    other_vol = user_factory(email="arch_other@example.com", role=UserRole.VOLUNTEER)
    admin = user_factory(email="arch_admin@example.com", role=UserRole.ADMIN)

    draft = article_factory(author_id=author.id, status=ArticleStatus.DRAFT)
    published = article_factory(
        author_id=author.id, status=ArticleStatus.PUBLISHED, is_featured=True
    )

    author_headers = await _auth_headers(client, "arch_author@example.com")
    other_headers = await _auth_headers(client, "arch_other@example.com")
    admin_headers = await _auth_headers(client, "arch_admin@example.com")

    # Other volunteer cannot archive author's draft; author cannot archive published story
    assert (await client.delete(f"/api/v1/articles/{draft.id}", headers=other_headers)).status_code == 403
    assert (await client.delete(f"/api/v1/articles/{published.id}", headers=author_headers)).status_code == 403

    # Author archives own draft
    arch_draft = await client.delete(f"/api/v1/articles/{draft.id}", headers=author_headers)
    assert arch_draft.status_code == 200
    assert arch_draft.json()["status"] == "archived"

    # Admin archives published story; row and audit log remain in DB (no hard delete)
    arch_pub = await client.delete(f"/api/v1/articles/{published.id}", headers=admin_headers)
    assert arch_pub.status_code == 200
    assert arch_pub.json()["status"] == "archived"

    db_article = await db_session.scalar(select(Article).where(Article.id == published.id))
    assert db_article is not None
    assert db_article.status == ArticleStatus.ARCHIVED
    assert db_article.is_featured is False

    logs = (
        (
            await db_session.execute(
                select(ArticleWorkflowLog).where(ArticleWorkflowLog.article_id == published.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(logs) == 1
    assert logs[0].from_status == ArticleStatus.PUBLISHED
    assert logs[0].to_status == ArticleStatus.ARCHIVED


@pytest.mark.asyncio
async def test_my_articles_endpoint_filtering_and_privacy(client, user_factory, article_factory):
    v1 = user_factory(email="my_v1@example.com", role=UserRole.VOLUNTEER)
    v2 = user_factory(email="my_v2@example.com", role=UserRole.VOLUNTEER)

    article_factory(author_id=v1.id, title="V1 Draft Story For Testing", status=ArticleStatus.DRAFT)
    article_factory(author_id=v1.id, title="V1 Published Story Testing", status=ArticleStatus.PUBLISHED)
    article_factory(author_id=v2.id, title="V2 Private Draft Testing", status=ArticleStatus.DRAFT)

    v1_headers = await _auth_headers(client, "my_v1@example.com")

    assert (await client.get("/api/v1/articles/my")).status_code == 401

    all_my = await client.get("/api/v1/articles/my", headers=v1_headers)
    assert all_my.status_code == 200
    assert all_my.json()["total"] == 2
    assert all(item["author"]["id"] == str(v1.id) for item in all_my.json()["items"])

    drafts_only = await client.get(
        "/api/v1/articles/my", headers=v1_headers, params={"status": "draft"}
    )
    assert drafts_only.status_code == 200
    assert drafts_only.json()["total"] == 1
    assert drafts_only.json()["items"][0]["status"] == "draft"
