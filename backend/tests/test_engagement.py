"""Automated tests for likes, bookmarks, threaded comments, view tracking, and news engagement flags."""

import asyncio
import uuid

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
async def test_likes_and_unlike_lifecycle_duplicate_and_unpublished(
    client, user_factory, article_factory
):
    author = user_factory(email="like_author@example.com", role=UserRole.VOLUNTEER)
    user_factory(email="like_r1@example.com", role=UserRole.READER)
    user_factory(email="like_r2@example.com", role=UserRole.READER)

    pub = article_factory(author_id=author.id, status=ArticleStatus.PUBLISHED, slug="like-pub")
    draft = article_factory(author_id=author.id, status=ArticleStatus.DRAFT, slug="like-draft")

    r1_headers = await _auth_headers(client, "like_r1@example.com")
    r2_headers = await _auth_headers(client, "like_r2@example.com")

    # Requires auth and published status
    assert (await client.post(f"/api/v1/articles/{pub.id}/like")).status_code == 401
    assert (
        await client.post(f"/api/v1/articles/{draft.id}/like", headers=r1_headers)
    ).status_code == 404

    # Concurrent duplicate likes from user 1 must count only once
    res1, res2 = await asyncio.gather(
        client.post(f"/api/v1/articles/{pub.id}/like", headers=r1_headers),
        client.post(f"/api/v1/articles/{pub.id}/like", headers=r1_headers),
    )
    assert res1.status_code == 200
    assert res2.status_code == 200
    assert res2.json()["liked"] is True
    assert res2.json()["likes_count"] == 1

    # Second reader likes -> count becomes 2
    r2_like = await client.post(f"/api/v1/articles/{pub.id}/like", headers=r2_headers)
    assert r2_like.status_code == 200
    assert r2_like.json()["likes_count"] == 2

    # User 1 unlikes -> count becomes 1; repeated unlike stays 1 safely
    unlike1 = await client.delete(f"/api/v1/articles/{pub.id}/like", headers=r1_headers)
    assert unlike1.status_code == 200
    assert unlike1.json()["liked"] is False
    assert unlike1.json()["likes_count"] == 1

    unlike_again = await client.delete(f"/api/v1/articles/{pub.id}/like", headers=r1_headers)
    assert unlike_again.status_code == 200
    assert unlike_again.json()["liked"] is False
    assert unlike_again.json()["likes_count"] == 1


@pytest.mark.asyncio
async def test_bookmarks_create_remove_and_private_listing(
    client, user_factory, article_factory
):
    author = user_factory(email="bm_author@example.com", role=UserRole.VOLUNTEER)
    user_factory(email="bm_r1@example.com", role=UserRole.READER)
    user_factory(email="bm_r2@example.com", role=UserRole.READER)
    admin = user_factory(email="bm_admin@example.com", role=UserRole.ADMIN)

    pub1 = article_factory(author_id=author.id, status=ArticleStatus.PUBLISHED, slug="bm-pub-1")
    pub2 = article_factory(author_id=author.id, status=ArticleStatus.PUBLISHED, slug="bm-pub-2")
    draft = article_factory(author_id=author.id, status=ArticleStatus.DRAFT, slug="bm-draft")

    r1_headers = await _auth_headers(client, "bm_r1@example.com")
    r2_headers = await _auth_headers(client, "bm_r2@example.com")
    admin_headers = await _auth_headers(client, "bm_admin@example.com")

    # Unpublished article cannot be bookmarked
    assert (
        await client.post(f"/api/v1/articles/{draft.id}/bookmark", headers=r1_headers)
    ).status_code == 404

    # Bookmark pub1 twice (duplicate safe) then pub2
    bm1 = await client.post(f"/api/v1/articles/{pub1.id}/bookmark", headers=r1_headers)
    assert bm1.status_code == 200 and bm1.json()["bookmarked"] is True
    bm1_dup = await client.post(f"/api/v1/articles/{pub1.id}/bookmark", headers=r1_headers)
    assert bm1_dup.status_code == 200 and bm1_dup.json()["bookmarked"] is True
    await client.post(f"/api/v1/articles/{pub2.id}/bookmark", headers=r1_headers)

    # User 2 bookmarks remain isolated
    r2_list = await client.get("/api/v1/users/me/bookmarks", headers=r2_headers)
    assert r2_list.status_code == 200
    assert r2_list.json()["total"] == 0

    # User 1 sees both bookmarks newest-first with pagination
    r1_page1 = await client.get(
        "/api/v1/users/me/bookmarks", headers=r1_headers, params={"page": 1, "limit": 1}
    )
    assert r1_page1.status_code == 200
    assert r1_page1.json()["total"] == 2
    assert r1_page1.json()["pages"] == 2
    assert r1_page1.json()["items"][0]["article"]["id"] == str(pub2.id)

    # Archive pub2 -> it must immediately disappear from user bookmarks
    await client.post(f"/api/v1/admin/articles/{pub2.id}/archive", headers=admin_headers)
    r1_after_archive = await client.get("/api/v1/users/me/bookmarks", headers=r1_headers)
    assert r1_after_archive.json()["total"] == 1
    assert r1_after_archive.json()["items"][0]["article"]["id"] == str(pub1.id)

    # Remove bookmark & repeated removal safe
    del1 = await client.delete(f"/api/v1/articles/{pub1.id}/bookmark", headers=r1_headers)
    assert del1.status_code == 200 and del1.json()["bookmarked"] is False
    del2 = await client.delete(f"/api/v1/articles/{pub1.id}/bookmark", headers=r1_headers)
    assert del2.status_code == 200 and del2.json()["bookmarked"] is False


@pytest.mark.asyncio
async def test_threaded_comments_replies_editing_and_soft_deletion(
    client, user_factory, article_factory
):
    author = user_factory(email="cmt_author@example.com", role=UserRole.VOLUNTEER)
    user_factory(email="cmt_u1@example.com", role=UserRole.READER, full_name="Priya S")
    user_factory(email="cmt_u2@example.com", role=UserRole.READER, full_name="Karthik V")

    pub1 = article_factory(author_id=author.id, status=ArticleStatus.PUBLISHED, slug="cmt-pub-1")
    pub2 = article_factory(author_id=author.id, status=ArticleStatus.PUBLISHED, slug="cmt-pub-2")
    draft = article_factory(author_id=author.id, status=ArticleStatus.DRAFT, slug="cmt-draft")

    u1_headers = await _auth_headers(client, "cmt_u1@example.com")
    u2_headers = await _auth_headers(client, "cmt_u2@example.com")

    # Unpublished article rejects comments
    assert (await client.get(f"/api/v1/articles/{draft.id}/comments")).status_code == 404
    assert (
        await client.post(
            f"/api/v1/articles/{draft.id}/comments",
            headers=u1_headers,
            json={"content": "Draft comment"},
        )
    ).status_code == 404

    # Top-level comment by u1
    c1_resp = await client.post(
        f"/api/v1/articles/{pub1.id}/comments",
        headers=u1_headers,
        json={"content": "Great civic reporting from Chennai."},
    )
    assert c1_resp.status_code == 201
    c1 = c1_resp.json()
    assert c1["author"]["full_name"] == "Priya S"
    assert "email" not in c1["author"]

    # Invalid parent_id and cross-article parent_id rejected
    assert (
        await client.post(
            f"/api/v1/articles/{pub1.id}/comments",
            headers=u2_headers,
            json={"content": "Bad parent", "parent_id": str(uuid.uuid4())},
        )
    ).status_code == 404
    assert (
        await client.post(
            f"/api/v1/articles/{pub2.id}/comments",
            headers=u2_headers,
            json={"content": "Cross article reply", "parent_id": c1["id"]},
        )
    ).status_code == 400

    # Valid reply by u2 to c1
    r1_resp = await client.post(
        f"/api/v1/articles/{pub1.id}/comments",
        headers=u2_headers,
        json={"content": "Agreed, very helpful details.", "parent_id": c1["id"]},
    )
    assert r1_resp.status_code == 201
    r1 = r1_resp.json()
    assert r1["parent_id"] == c1["id"]

    # u2 cannot edit u1's comment; u1 can edit own comment
    assert (
        await client.patch(
            f"/api/v1/comments/{c1['id']}",
            headers=u2_headers,
            json={"content": "Hijacked edit"},
        )
    ).status_code == 403

    edit_ok = await client.patch(
        f"/api/v1/comments/{c1['id']}",
        headers=u1_headers,
        json={"content": "Updated civic reporting praise."},
    )
    assert edit_ok.status_code == 200
    assert edit_ok.json()["content"] == "Updated civic reporting praise."

    # Soft-delete parent comment c1 (which has reply r1) -> placeholder preserved!
    del_c1 = await client.delete(f"/api/v1/comments/{c1['id']}", headers=u1_headers)
    assert del_c1.status_code == 200
    assert del_c1.json()["deleted"] is True
    assert del_c1.json()["has_replies"] is True

    # Repeated delete is safe and does not fail
    assert (await client.delete(f"/api/v1/comments/{c1['id']}", headers=u1_headers)).status_code == 200

    # Deleted comment cannot be edited or replied to
    assert (
        await client.patch(
            f"/api/v1/comments/{c1['id']}",
            headers=u1_headers,
            json={"content": "Edit after delete"},
        )
    ).status_code == 409
    assert (
        await client.post(
            f"/api/v1/articles/{pub1.id}/comments",
            headers=u2_headers,
            json={"content": "Reply to deleted", "parent_id": c1["id"]},
        )
    ).status_code == 409

    # GET /comments preserves placeholder for c1 and keeps reply r1 intact
    list_with_reply = await client.get(f"/api/v1/articles/{pub1.id}/comments")
    assert list_with_reply.status_code == 200
    items = list_with_reply.json()["items"]
    assert len(items) == 2
    assert items[0]["id"] == c1["id"]
    assert items[0]["is_deleted"] is True
    assert items[0]["content"] == "This comment has been removed"
    assert items[0]["author"] is None
    assert items[1]["id"] == r1["id"]
    assert items[1]["parent_id"] == c1["id"]

    # Now delete leaf reply r1 -> both r1 and orphaned deleted parent c1 disappear from ordinary display
    await client.delete(f"/api/v1/comments/{r1['id']}", headers=u2_headers)
    list_after_leaf_delete = await client.get(f"/api/v1/articles/{pub1.id}/comments")
    assert list_after_leaf_delete.json()["total"] == 0


@pytest.mark.asyncio
async def test_comment_moderation_admin_and_district_scoped_editor(
    client, user_factory, article_factory
):
    author = user_factory(email="cmod_author@example.com", role=UserRole.VOLUNTEER)
    user_factory(email="cmod_reader@example.com", role=UserRole.READER)
    user_factory(
        email="cmod_ed3@example.com", role=UserRole.EDITOR, assigned_district_ids=[3]
    )
    user_factory(
        email="cmod_ed4@example.com", role=UserRole.EDITOR, assigned_district_ids=[4]
    )
    user_factory(email="cmod_admin@example.com", role=UserRole.ADMIN)

    art_chennai = article_factory(
        author_id=author.id, district_id=3, status=ArticleStatus.PUBLISHED, slug="cmod-ch"
    )
    art_coimbatore = article_factory(
        author_id=author.id, district_id=4, status=ArticleStatus.PUBLISHED, slug="cmod-cb"
    )

    r_headers = await _auth_headers(client, "cmod_reader@example.com")
    ed3_headers = await _auth_headers(client, "cmod_ed3@example.com")
    ed4_headers = await _auth_headers(client, "cmod_ed4@example.com")
    adm_headers = await _auth_headers(client, "cmod_admin@example.com")

    c_ch = (
        await client.post(
            f"/api/v1/articles/{art_chennai.id}/comments",
            headers=r_headers,
            json={"content": "Chennai comment"},
        )
    ).json()["id"]
    c_cb = (
        await client.post(
            f"/api/v1/articles/{art_coimbatore.id}/comments",
            headers=r_headers,
            json={"content": "Coimbatore comment"},
        )
    ).json()["id"]

    # Coimbatore editor cannot delete Chennai comment; Chennai editor can
    assert (await client.delete(f"/api/v1/comments/{c_ch}", headers=ed4_headers)).status_code == 403
    assert (await client.delete(f"/api/v1/comments/{c_ch}", headers=ed3_headers)).status_code == 200

    # Admin can moderate Coimbatore comment globally
    assert (await client.delete(f"/api/v1/comments/{c_cb}", headers=adm_headers)).status_code == 200


@pytest.mark.asyncio
async def test_article_view_tracking_and_deduplication(
    client, user_factory, article_factory
):
    author = user_factory(email="vw_author@example.com", role=UserRole.VOLUNTEER)
    user_factory(email="vw_u1@example.com", role=UserRole.READER)

    pub = article_factory(author_id=author.id, status=ArticleStatus.PUBLISHED, slug="vw-pub")
    draft = article_factory(author_id=author.id, status=ArticleStatus.DRAFT, slug="vw-draft")
    u1_headers = await _auth_headers(client, "vw_u1@example.com")

    # Unpublished article rejects view tracking
    assert (await client.post(f"/api/v1/articles/{draft.id}/view")).status_code == 404

    # Anonymous view counted once, repeated anonymous view deduplicated
    anon1 = await client.post(
        f"/api/v1/articles/{pub.id}/view",
        headers={"X-Viewer-Session": "anon-browser-1"},
        json={"read_seconds": 30},
    )
    assert anon1.status_code == 200
    assert anon1.json()["counted"] is True
    assert anon1.json()["views_count"] == 1

    anon2 = await client.post(
        f"/api/v1/articles/{pub.id}/view",
        headers={"X-Viewer-Session": "anon-browser-1"},
        json={"read_seconds": 45},
    )
    assert anon2.status_code == 200
    assert anon2.json()["counted"] is False
    assert anon2.json()["views_count"] == 1

    # Authenticated user counts as a separate view and deduplicates on repeat
    auth1, auth2 = await asyncio.gather(
        client.post(f"/api/v1/articles/{pub.id}/view", headers=u1_headers, json={"read_seconds": 60}),
        client.post(f"/api/v1/articles/{pub.id}/view", headers=u1_headers, json={"read_seconds": 20}),
    )
    assert auth1.status_code == 200
    assert auth2.status_code == 200
    assert auth2.json()["views_count"] == 2
    assert {auth1.json()["counted"], auth2.json()["counted"]} == {True, False}


@pytest.mark.asyncio
async def test_engagement_flags_in_news_and_article_responses(
    client, user_factory, article_factory
):
    author = user_factory(email="flg_author@example.com", role=UserRole.VOLUNTEER)
    user_factory(email="flg_r1@example.com", role=UserRole.READER)
    user_factory(email="flg_r2@example.com", role=UserRole.READER)

    pub = article_factory(author_id=author.id, status=ArticleStatus.PUBLISHED, slug="flg-story")
    r1_headers = await _auth_headers(client, "flg_r1@example.com")
    r2_headers = await _auth_headers(client, "flg_r2@example.com")

    await client.post(f"/api/v1/articles/{pub.id}/like", headers=r1_headers)
    await client.post(f"/api/v1/articles/{pub.id}/bookmark", headers=r1_headers)

    # Anonymous sees false defaults
    anon_detail = (await client.get("/api/v1/news/flg-story")).json()
    assert anon_detail["likes_count"] == 1
    assert anon_detail["is_liked_by_current_user"] is False
    assert anon_detail["is_bookmarked_by_current_user"] is False

    # Reader 1 sees True/True; Reader 2 sees False/False
    r1_detail = (await client.get("/api/v1/news/flg-story", headers=r1_headers)).json()
    assert r1_detail["is_liked_by_current_user"] is True
    assert r1_detail["is_bookmarked_by_current_user"] is True

    r2_feed = (await client.get("/api/v1/news", headers=r2_headers)).json()
    assert r2_feed["items"][0]["is_liked_by_current_user"] is False
    assert r2_feed["items"][0]["is_bookmarked_by_current_user"] is False
