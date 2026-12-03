"""Automated tests for Step 7: media validation, Supabase Storage integration, and deletion."""

from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.exceptions import AppException
from app.main import app as fastapi_app
from app.models.article import ArticleMedia
from app.models.enums import ArticleStatus, MediaType, UserRole
from app.services.storage_service import SupabaseStorageService, get_storage_service

# Minimal valid magic-byte payloads for all 5 supported formats
JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00"
WEBP_BYTES = b"RIFF\x24\x00\x00\x00WEBPVP8 \x18\x00\x00\x00\x30\x01\x00\x9d\x01\x2a\x01\x00\x01\x00"
MP4_BYTES = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom\x00\x00\x00\x08free"
WEBM_BYTES = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01\x42\x82\x84webm\x42\x87\x81\x02"


class MockedSupabaseStorageService(SupabaseStorageService):
    """Subclasses real SupabaseStorageService while mocking low-level SDK HTTP calls."""

    def __init__(self, *, bucket_public: bool = False) -> None:
        super().__init__(
            supabase_url="https://mock.supabase.co",
            service_role_key="mock-service-role-key",
            bucket_name="tnv-media",
            bucket_public=bucket_public,
            signed_url_expires_seconds=3600,
        )
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.fail_upload = False
        self.fail_delete = False
        self.deleted_paths: list[str] = []

    def _upload_sync(self, storage_path: str, data: bytes, content_type: str) -> None:
        if self.fail_upload:
            raise RuntimeError("Simulated Supabase upload outage")
        self.objects[storage_path] = (data, content_type)

    def _delete_sync(self, storage_path: str) -> None:
        if self.fail_delete:
            raise RuntimeError("Simulated Supabase delete outage")
        self.deleted_paths.append(storage_path)
        self.objects.pop(storage_path, None)

    def _get_public_url_sync(self, storage_path: str) -> str:
        return f"https://mock.supabase.co/storage/v1/object/public/{self.bucket_name}/{storage_path}"

    def _create_signed_url_sync(self, storage_path: str, expires_in: int) -> str:
        return (
            f"https://mock.supabase.co/storage/v1/object/sign/{self.bucket_name}/"
            f"{storage_path}?token=signed-exp-{expires_in}"
        )


@pytest.fixture()
def storage_mock():
    """Install a private-bucket mocked SupabaseStorageService via dependency override."""
    service = MockedSupabaseStorageService(bucket_public=False)
    fastapi_app.dependency_overrides[get_storage_service] = lambda: service
    try:
        yield service
    finally:
        fastapi_app.dependency_overrides.pop(get_storage_service, None)


async def _auth_headers(client, email: str, password: str = "StrongPass123") -> dict[str, str]:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("filename", "content", "mime", "expected_type"),
    [
        ("../../evil/photo.jpg", JPEG_BYTES, "image/jpeg", "image"),
        ("diagram.png", PNG_BYTES, "image/png", "image"),
        ("banner.webp", WEBP_BYTES, "image/webp", "image"),
        ("clip.mp4", MP4_BYTES, "video/mp4", "video"),
        ("reel.webm", WEBM_BYTES, "video/webm", "video"),
    ],
)
async def test_successful_media_uploads_for_all_supported_formats(
    client, user_factory, db_session, storage_mock, filename, content, mime, expected_type
):
    user_factory(email="med_vol@example.com", role=UserRole.VOLUNTEER)
    headers = await _auth_headers(client, "med_vol@example.com")

    resp = await client.post(
        "/api/v1/media/upload",
        headers=headers,
        files={"file": (filename, content, mime)},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["media_type"] == expected_type
    assert data["mime_type"] == mime
    assert data["file_size_bytes"] == len(content)
    assert data["is_public"] is False
    assert data["url_expires_in"] == 3600
    assert "?token=signed-exp-3600" in data["url"]

    # Verify DB stores unpredictable safe path and does NOT persist temporary signed URL
    db_row = await db_session.scalar(
        select(ArticleMedia).where(ArticleMedia.id == UUID(data["id"]))
    )
    assert db_row is not None
    assert "evil" not in db_row.storage_path
    assert ".." not in db_row.storage_path
    assert db_row.public_url == ""
    assert "token=" not in db_row.public_url
    assert db_row.storage_path in storage_mock.objects


@pytest.mark.asyncio
async def test_upload_validation_rejects_invalid_signatures_mismatches_empty_and_oversized(
    client, user_factory, storage_mock, monkeypatch
):
    user_factory(email="val_med@example.com", role=UserRole.VOLUNTEER)
    headers = await _auth_headers(client, "val_med@example.com")

    # 1. Empty file
    empty_resp = await client.post(
        "/api/v1/media/upload",
        headers=headers,
        files={"file": ("empty.jpg", b"", "image/jpeg")},
    )
    assert empty_resp.status_code == 400
    assert empty_resp.json()["error"]["code"] == "empty_file"

    # 2. Invalid signature (plaintext / PHP / AVIF disguised as MP4)
    bad_sig = await client.post(
        "/api/v1/media/upload",
        headers=headers,
        files={"file": ("script.jpg", b"<?php echo 'hack'; ?>", "image/jpeg")},
    )
    assert bad_sig.status_code == 415
    assert bad_sig.json()["error"]["code"] == "unsupported_media_signature"

    avif_fake_mp4 = await client.post(
        "/api/v1/media/upload",
        headers=headers,
        files={"file": ("photo.mp4", b"\x00\x00\x00\x18ftypavif\x00\x00\x00\x00", "video/mp4")},
    )
    assert avif_fake_mp4.status_code == 415

    # 3. MIME / Content-Type mismatch (PNG bytes claiming image/jpeg)
    mime_mismatch = await client.post(
        "/api/v1/media/upload",
        headers=headers,
        files={"file": ("photo.png", PNG_BYTES, "image/jpeg")},
    )
    assert mime_mismatch.status_code == 400
    assert mime_mismatch.json()["error"]["code"] == "mime_signature_mismatch"

    # 4. Extension mismatch (PNG bytes with .jpg filename)
    ext_mismatch = await client.post(
        "/api/v1/media/upload",
        headers=headers,
        files={"file": ("fake.jpg", PNG_BYTES, "image/png")},
    )
    assert ext_mismatch.status_code == 400
    assert ext_mismatch.json()["error"]["code"] == "extension_signature_mismatch"

    # 5. Oversized image (> 5 MB)
    oversized_image = JPEG_BYTES + (b"\x00" * (5 * 1024 * 1024 + 128))
    big_img_resp = await client.post(
        "/api/v1/media/upload",
        headers=headers,
        files={"file": ("huge.jpg", oversized_image, "image/jpeg")},
    )
    assert big_img_resp.status_code == 413
    assert big_img_resp.json()["error"]["code"] == "file_too_large"

    # 6. Oversized video (verify 50 MB default & incremental enforcement)
    settings = get_settings()
    assert settings.MAX_VIDEO_SIZE_MB == 50
    monkeypatch.setattr(settings, "MAX_VIDEO_SIZE_MB", 1)
    oversized_video = MP4_BYTES + (b"\x00" * (1 * 1024 * 1024 + 256))
    big_vid_resp = await client.post(
        "/api/v1/media/upload",
        headers=headers,
        files={"file": ("huge.mp4", oversized_video, "video/mp4")},
    )
    assert big_vid_resp.status_code == 413
    assert big_vid_resp.json()["error"]["code"] == "file_too_large"
    assert len(storage_mock.objects) == 0


@pytest.mark.asyncio
async def test_upload_role_and_article_ownership_validation(
    client, user_factory, article_factory, storage_mock
):
    user_factory(email="m_reader@example.com", role=UserRole.READER)
    v1 = user_factory(email="m_v1@example.com", role=UserRole.VOLUNTEER)
    v2 = user_factory(email="m_v2@example.com", role=UserRole.VOLUNTEER)

    r_headers = await _auth_headers(client, "m_reader@example.com")
    v1_headers = await _auth_headers(client, "m_v1@example.com")
    v2_headers = await _auth_headers(client, "m_v2@example.com")

    v1_draft = article_factory(author_id=v1.id, status=ArticleStatus.DRAFT)
    v1_published = article_factory(author_id=v1.id, status=ArticleStatus.PUBLISHED)

    # Unauthenticated & reader rejected
    assert (
        await client.post("/api/v1/media/upload", files={"file": ("a.png", PNG_BYTES, "image/png")})
    ).status_code == 401
    assert (
        await client.post(
            "/api/v1/media/upload",
            headers=r_headers,
            files={"file": ("a.png", PNG_BYTES, "image/png")},
        )
    ).status_code == 403

    # Volunteer 2 cannot attach to Volunteer 1's draft
    other_art = await client.post(
        "/api/v1/media/upload",
        headers=v2_headers,
        data={"article_id": str(v1_draft.id)},
        files={"file": ("a.png", PNG_BYTES, "image/png")},
    )
    assert other_art.status_code == 403

    # Volunteer 1 cannot attach directly to an already published article
    pub_art = await client.post(
        "/api/v1/media/upload",
        headers=v1_headers,
        data={"article_id": str(v1_published.id)},
        files={"file": ("a.png", PNG_BYTES, "image/png")},
    )
    assert pub_art.status_code == 409

    # Volunteer 1 attaches to own draft cleanly
    ok_art = await client.post(
        "/api/v1/media/upload",
        headers=v1_headers,
        data={"article_id": str(v1_draft.id)},
        files={"file": ("a.png", PNG_BYTES, "image/png")},
    )
    assert ok_art.status_code == 201
    assert ok_art.json()["article_id"] == str(v1_draft.id)


@pytest.mark.asyncio
async def test_media_retrieval_signed_vs_public_bucket_and_privacy(
    client, user_factory, article_factory
):
    vol = user_factory(email="ret_vol@example.com", role=UserRole.VOLUNTEER)
    user_factory(email="ret_other@example.com", role=UserRole.VOLUNTEER)

    vol_headers = await _auth_headers(client, "ret_vol@example.com")
    other_headers = await _auth_headers(client, "ret_other@example.com")
    pub_article = article_factory(author_id=vol.id, status=ArticleStatus.PUBLISHED)

    # 1. Private bucket: generates signed URL dynamically & restricts unattached access
    private_storage = MockedSupabaseStorageService(bucket_public=False)
    fastapi_app.dependency_overrides[get_storage_service] = lambda: private_storage
    try:
        up = await client.post(
            "/api/v1/media/upload",
            headers=vol_headers,
            files={"file": ("priv.webp", WEBP_BYTES, "image/webp")},
        )
        media_id = up.json()["id"]

        assert (await client.get(f"/api/v1/media/{media_id}")).status_code == 401
        assert (await client.get(f"/api/v1/media/{media_id}", headers=other_headers)).status_code == 403

        owner_get = await client.get(f"/api/v1/media/{media_id}", headers=vol_headers)
        assert owner_get.status_code == 200
        assert owner_get.json()["is_public"] is False
        assert owner_get.json()["url_expires_in"] == 3600
        assert "token=signed-exp-3600" in owner_get.json()["url"]
    finally:
        fastapi_app.dependency_overrides.pop(get_storage_service, None)

    # 2. Public bucket (explicitly enabled): stores public URL & serves published article media
    public_storage = MockedSupabaseStorageService(bucket_public=True)
    fastapi_app.dependency_overrides[get_storage_service] = lambda: public_storage
    try:
        admin = user_factory(email="ret_admin@example.com", role=UserRole.ADMIN)
        adm_headers = await _auth_headers(client, "ret_admin@example.com")
        up_pub = await client.post(
            "/api/v1/media/upload",
            headers=adm_headers,
            data={"article_id": str(pub_article.id)},
            files={"file": ("pub.png", PNG_BYTES, "image/png")},
        )
        assert up_pub.status_code == 201
        assert up_pub.json()["is_public"] is True
        assert up_pub.json()["url_expires_in"] is None
        assert "/object/public/tnv-media/" in up_pub.json()["url"]

        anon_get = await client.get(f"/api/v1/media/{up_pub.json()['id']}")
        assert anon_get.status_code == 200
        assert anon_get.json()["is_public"] is True
    finally:
        fastapi_app.dependency_overrides.pop(get_storage_service, None)


@pytest.mark.asyncio
async def test_media_deletion_permissions_published_protection_and_missing(
    client, user_factory, article_factory, db_session, storage_mock
):
    vol = user_factory(email="del_vol@example.com", role=UserRole.VOLUNTEER)
    user_factory(email="del_other@example.com", role=UserRole.VOLUNTEER)
    user_factory(email="del_admin@example.com", role=UserRole.ADMIN)

    vol_headers = await _auth_headers(client, "del_vol@example.com")
    other_headers = await _auth_headers(client, "del_other@example.com")
    adm_headers = await _auth_headers(client, "del_admin@example.com")

    unattached_id = (
        await client.post(
            "/api/v1/media/upload",
            headers=vol_headers,
            files={"file": ("del.jpg", JPEG_BYTES, "image/jpeg")},
        )
    ).json()["id"]

    # Missing media -> 404
    assert (
        await client.delete("/api/v1/media/00000000-0000-0000-0000-000000000000", headers=vol_headers)
    ).status_code == 404

    # Other user cannot delete -> 403
    assert (
        await client.delete(f"/api/v1/media/{unattached_id}", headers=other_headers)
    ).status_code == 403

    # Uploader deletes unattached media cleanly
    del_ok = await client.delete(f"/api/v1/media/{unattached_id}", headers=vol_headers)
    assert del_ok.status_code == 200
    assert del_ok.json()["deleted"] is True
    assert len(storage_mock.objects) == 0

    # Media uploaded by vol to draft, then article is published -> uploader cannot break published article (409)
    vol_draft = article_factory(author_id=vol.id, status=ArticleStatus.DRAFT)
    vol_pub_media_id = (
        await client.post(
            "/api/v1/media/upload",
            headers=vol_headers,
            data={"article_id": str(vol_draft.id)},
            files={"file": ("pub.webp", WEBP_BYTES, "image/webp")},
        )
    ).json()["id"]
    await client.post(
        f"/api/v1/admin/articles/{vol_draft.id}/publish",
        headers=adm_headers,
        json={"bypass_editorial_review": True, "reason": "Publish for media deletion guard check."},
    )

    assert (
        await client.delete(f"/api/v1/media/{vol_pub_media_id}", headers=other_headers)
    ).status_code == 403
    assert (
        await client.delete(f"/api/v1/media/{vol_pub_media_id}", headers=vol_headers)
    ).status_code == 409
    assert (
        await client.delete(f"/api/v1/media/{vol_pub_media_id}", headers=adm_headers)
    ).status_code == 409

    force_del = await client.delete(
        f"/api/v1/media/{vol_pub_media_id}",
        headers=adm_headers,
        params={"force": "true"},
    )
    assert force_del.status_code == 200
    assert await db_session.scalar(select(ArticleMedia).where(ArticleMedia.id == UUID(vol_pub_media_id))) is None


@pytest.mark.asyncio
async def test_storage_and_database_consistency_on_failures(
    client, user_factory, db_session, storage_mock, monkeypatch
):
    user_factory(email="fail_vol@example.com", role=UserRole.VOLUNTEER)
    headers = await _auth_headers(client, "fail_vol@example.com")

    # 1. Storage upload failure -> 502 and NO DB row created
    storage_mock.fail_upload = True
    up_fail = await client.post(
        "/api/v1/media/upload",
        headers=headers,
        files={"file": ("fail.png", PNG_BYTES, "image/png")},
    )
    assert up_fail.status_code == 502
    assert up_fail.json()["error"]["code"] == "storage_upload_failed"
    assert (await db_session.scalar(select(ArticleMedia))) is None
    storage_mock.fail_upload = False

    # 2. DB insertion failure after storage upload -> compensating storage delete called
    from tests.conftest import SyncToAsyncSessionAdapter

    monkeypatch.setattr(
        SyncToAsyncSessionAdapter,
        "commit",
        AsyncMock(side_effect=RuntimeError("Simulated DB commit failure")),
    )
    db_fail = await client.post(
        "/api/v1/media/upload",
        headers=headers,
        files={"file": ("cleanup.png", PNG_BYTES, "image/png")},
    )
    assert db_fail.status_code == 503
    assert db_fail.json()["error"]["code"] == "database_error"
    assert len(storage_mock.deleted_paths) == 1
    assert len(storage_mock.objects) == 0
    monkeypatch.undo()

    # 3. Storage deletion failure -> 502 and DB row preserved
    ok_up = await client.post(
        "/api/v1/media/upload",
        headers=headers,
        files={"file": ("keep.jpg", JPEG_BYTES, "image/jpeg")},
    )
    media_id = ok_up.json()["id"]

    storage_mock.fail_delete = True
    del_fail = await client.delete(f"/api/v1/media/{media_id}", headers=headers)
    assert del_fail.status_code == 502
    assert del_fail.json()["error"]["code"] == "storage_delete_failed"
    assert (
        await db_session.scalar(select(ArticleMedia).where(ArticleMedia.id == UUID(media_id)))
    ) is not None
