"""Comprehensive automated tests for Step 9: E-Paper PDF uploads, storage, lifecycle, signed access, and notifications."""

import io
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from pypdf import PdfWriter
from sqlalchemy import func, select

from app.core.config import get_settings
from app.main import app as fastapi_app
from app.models.enums import EPaperStatus, UserRole
from app.models.epaper import EPaperEdition
from app.models.subscription import EmailJob, Notification
from app.services.storage_service import (
    SupabaseStorageService,
    get_epaper_storage_service,
)


def _build_valid_pdf_bytes(*, pages: int = 2, title: str = "TNV Daily E-Paper") -> bytes:
    """Create a minimal real PDF in memory for signature, page count, and metadata tests."""
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    writer.add_metadata({"/Title": title, "/Author": "TNV Editorial"})
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


VALID_PDF_2P = _build_valid_pdf_bytes(pages=2, title="TNV Chennai Morning")
MINIMAL_SYNTHETIC_PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00"


class MockedEPaperStorageService(SupabaseStorageService):
    """Mock private Supabase Storage bucket for E-Paper PDF tests."""

    def __init__(self, *, bucket_public: bool = False) -> None:
        super().__init__(
            supabase_url="https://mock.supabase.co",
            service_role_key="mock-service-role-key",
            bucket_name="tnv-epaper",
            bucket_public=bucket_public,
            signed_url_expires_seconds=3600,
        )
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.fail_upload = False
        self.fail_delete = False
        self.deleted_paths: list[str] = []
        self.sign_counter = 0

    def _upload_sync(self, storage_path: str, data: bytes, content_type: str) -> None:
        if self.fail_upload:
            raise RuntimeError("Simulated Supabase E-Paper upload outage")
        self.objects[storage_path] = (data, content_type)

    def _delete_sync(self, storage_path: str) -> None:
        if self.fail_delete:
            raise RuntimeError("Simulated Supabase E-Paper delete outage")
        self.deleted_paths.append(storage_path)
        self.objects.pop(storage_path, None)

    def _get_public_url_sync(self, storage_path: str) -> str:
        return f"https://mock.supabase.co/storage/v1/object/public/{self.bucket_name}/{storage_path}"

    def _create_signed_url_sync(self, storage_path: str, expires_in: int) -> str:
        self.sign_counter += 1
        return (
            f"https://mock.supabase.co/storage/v1/object/sign/{self.bucket_name}/"
            f"{storage_path}?token=epaper-view-{self.sign_counter}-exp-{expires_in}"
        )

    def _create_signed_download_url_sync(
        self,
        storage_path: str,
        expires_in: int,
        download_filename: str,
    ) -> str:
        self.sign_counter += 1
        return (
            f"https://mock.supabase.co/storage/v1/object/sign/{self.bucket_name}/"
            f"{storage_path}?token=epaper-dl-{self.sign_counter}-exp-{expires_in}"
            f"&download={download_filename}"
        )


@pytest.fixture()
def epaper_storage_mock():
    """Install a private-bucket mocked SupabaseStorageService for E-Paper tests."""
    service = MockedEPaperStorageService(bucket_public=False)
    fastapi_app.dependency_overrides[get_epaper_storage_service] = lambda: service
    try:
        yield service
    finally:
        fastapi_app.dependency_overrides.pop(get_epaper_storage_service, None)


async def _auth_headers(client, email: str, password: str = "StrongPass123") -> dict[str, str]:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


# --- 1. Upload Authorization, PDF Validation & Metadata Extraction ---


@pytest.mark.asyncio
async def test_epaper_upload_permissions_validation_and_metadata(
    client, user_factory, db_session, epaper_storage_mock
):
    reader = user_factory(email="ep_reader@example.com", role=UserRole.READER)
    volunteer = user_factory(email="ep_vol@example.com", role=UserRole.VOLUNTEER)
    editor = user_factory(
        email="ep_ed@example.com", role=UserRole.EDITOR, assigned_district_ids=[3]
    )
    admin = user_factory(email="ep_admin@example.com", role=UserRole.ADMIN)
    super_admin = user_factory(email="ep_sa@example.com", role=UserRole.SUPER_ADMIN)

    reader_hdrs = await _auth_headers(client, "ep_reader@example.com")
    vol_hdrs = await _auth_headers(client, "ep_vol@example.com")
    ed_hdrs = await _auth_headers(client, "ep_ed@example.com")
    admin_hdrs = await _auth_headers(client, "ep_admin@example.com")
    sa_hdrs = await _auth_headers(client, "ep_sa@example.com")

    form_data = {
        "title": "Morning City Edition",
        "publication_date": "2026-11-25",
        "newspaper_title": "TNV News",
        "description": "Morning print edition.",
        "edition_number": "Issue 1",
    }

    # Unauthorized roles rejected
    assert (
        await client.post(
            "/api/v1/epaper/upload",
            data=form_data,
            files={"file": ("issue1.pdf", VALID_PDF_2P, "application/pdf")},
        )
    ).status_code == 401
    for hdrs in (reader_hdrs, vol_hdrs, ed_hdrs):
        r = await client.post(
            "/api/v1/epaper/upload",
            headers=hdrs,
            data=form_data,
            files={"file": ("issue1.pdf", VALID_PDF_2P, "application/pdf")},
        )
        assert r.status_code == 403

    # Empty PDF rejected (400)
    empty_resp = await client.post(
        "/api/v1/epaper/upload",
        headers=admin_hdrs,
        data=form_data,
        files={"file": ("empty.pdf", b"", "application/pdf")},
    )
    assert empty_resp.status_code == 400
    assert empty_resp.json()["error"]["code"] == "empty_file"

    # Non-PDF signature disguised with .pdf extension rejected (415)
    fake_sig = await client.post(
        "/api/v1/epaper/upload",
        headers=admin_hdrs,
        data=form_data,
        files={"file": ("fake.pdf", PNG_BYTES, "application/pdf")},
    )
    assert fake_sig.status_code == 415
    assert fake_sig.json()["error"]["code"] == "invalid_pdf_signature"

    # Valid PDF with wrong MIME or wrong extension rejected (400)
    bad_mime = await client.post(
        "/api/v1/epaper/upload",
        headers=admin_hdrs,
        data=form_data,
        files={"file": ("doc.pdf", VALID_PDF_2P, "text/plain")},
    )
    assert bad_mime.status_code == 400
    assert bad_mime.json()["error"]["code"] == "mime_signature_mismatch"

    bad_ext = await client.post(
        "/api/v1/epaper/upload",
        headers=admin_hdrs,
        data=form_data,
        files={"file": ("doc.exe", VALID_PDF_2P, "application/pdf")},
    )
    assert bad_ext.status_code == 400
    assert bad_ext.json()["error"]["code"] == "extension_signature_mismatch"

    # Oversized PDF (> 50 MB) rejected incrementally without touching storage
    settings = get_settings()
    oversized_bytes = VALID_PDF_2P + (b"0" * (2 * 1024 * 1024))
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(settings, "MAX_EPAPER_PDF_SIZE_MB", 1)
        too_big = await client.post(
            "/api/v1/epaper/upload",
            headers=admin_hdrs,
            data=form_data,
            files={"file": ("big.pdf", oversized_bytes, "application/pdf")},
        )
    assert too_big.status_code == 413
    assert too_big.json()["error"]["code"] == "file_too_large"
    assert len(epaper_storage_mock.objects) == 0

    # Successful admin upload (with path-traversal attempt in filename ignored!)
    ok_resp = await client.post(
        "/api/v1/epaper/upload",
        headers=admin_hdrs,
        data=form_data,
        files={"file": ("../../evil/secret.pdf", VALID_PDF_2P, "application/pdf")},
    )
    assert ok_resp.status_code == 201
    ed_data = ok_resp.json()
    assert ed_data["status"] == "draft"
    assert ed_data["page_count"] == 2
    assert ed_data["file_size_bytes"] == len(VALID_PDF_2P)
    assert ed_data["pdf_metadata"]["title"] == "TNV Chennai Morning"

    db_row = await db_session.scalar(
        select(EPaperEdition).where(EPaperEdition.id == UUID(ed_data["id"]))
    )
    assert db_row is not None
    assert "evil" not in db_row.storage_path
    assert ".." not in db_row.storage_path
    assert db_row.storage_path.startswith("epaper/")
    assert db_row.storage_path.endswith(".pdf")

    # Duplicate edition for same (publication_date, edition_number) rejected (409)
    dup_resp = await client.post(
        "/api/v1/epaper/upload",
        headers=sa_hdrs,
        data=form_data,
        files={"file": ("issue1_dup.pdf", VALID_PDF_2P, "application/pdf")},
    )
    assert dup_resp.status_code == 409
    assert dup_resp.json()["error"]["code"] == "duplicate_epaper_edition"

    # Malformed minimal synthetic PDF still succeeds gracefully when pypdf metadata fails
    sa_resp = await client.post(
        "/api/v1/epaper/upload",
        headers=sa_hdrs,
        data={
            "title": "Evening Special Edition",
            "publication_date": "2026-11-25",
            "edition_number": "Issue 2",
        },
        files={"file": ("evening.pdf", MINIMAL_SYNTHETIC_PDF, "application/pdf")},
    )
    assert sa_resp.status_code == 201
    assert sa_resp.json()["page_count"] is None


# --- 2. Privacy, Listing, Latest, Metadata Update, Signed View/Download & Safe Deletion ---


@pytest.mark.asyncio
async def test_epaper_lifecycle_privacy_signed_urls_and_safe_deletion(
    client, user_factory, db_session, epaper_storage_mock
):
    reader = user_factory(email="ep2_reader@example.com", role=UserRole.READER)
    editor = user_factory(
        email="ep2_ed@example.com", role=UserRole.EDITOR, assigned_district_ids=[3]
    )
    admin = user_factory(email="ep2_admin@example.com", role=UserRole.ADMIN)

    reader_hdrs = await _auth_headers(client, "ep2_reader@example.com")
    ed_hdrs = await _auth_headers(client, "ep2_ed@example.com")
    admin_hdrs = await _auth_headers(client, "ep2_admin@example.com")

    # Latest 404 before any published edition exists
    assert (await client.get("/api/v1/epaper/latest")).status_code == 404

    # Upload draft edition 1 (2026-11-24) and draft edition 2 (2026-11-25)
    e1 = (
        await client.post(
            "/api/v1/epaper/upload",
            headers=admin_hdrs,
            data={"title": "November 24 Daily", "publication_date": "2026-11-24"},
            files={"file": ("nov24.pdf", VALID_PDF_2P, "application/pdf")},
        )
    ).json()
    e2 = (
        await client.post(
            "/api/v1/epaper/upload",
            headers=admin_hdrs,
            data={"title": "November 25 Daily", "publication_date": "2026-11-25"},
            files={"file": ("nov25.pdf", VALID_PDF_2P, "application/pdf")},
        )
    ).json()

    # Draft privacy: hidden from public list, detail, view, download
    pub_list_0 = await client.get("/api/v1/epaper")
    assert pub_list_0.status_code == 200
    assert pub_list_0.json()["total"] == 0
    assert (await client.get("/api/v1/epaper?status=draft", headers=reader_hdrs)).status_code == 403

    for path in (
        f"/api/v1/epaper/{e1['id']}",
        f"/api/v1/epaper/{e1['id']}/view",
        f"/api/v1/epaper/{e1['id']}/download",
    ):
        assert (await client.get(path)).status_code == 401
        assert (await client.get(path, headers=reader_hdrs)).status_code == 403
        assert (await client.get(path, headers=ed_hdrs)).status_code == 403
        assert (await client.get(path, headers=admin_hdrs)).status_code == 200

    # Metadata update forbids changing status directly (422) and forbids duplicate date (409)
    assert (
        await client.patch(
            f"/api/v1/epaper/{e1['id']}",
            headers=admin_hdrs,
            json={"status": "published"},
        )
    ).status_code == 422

    assert (
        await client.patch(
            f"/api/v1/epaper/{e1['id']}",
            headers=admin_hdrs,
            json={"publication_date": "2026-11-25"},
        )
    ).status_code == 409

    upd = await client.patch(
        f"/api/v1/epaper/{e1['id']}",
        headers=admin_hdrs,
        json={"title": "November 24 Updated Edition", "description": "Revised morning edition."},
    )
    assert upd.status_code == 200
    assert upd.json()["title"] == "November 24 Updated Edition"
    assert upd.json()["status"] == "draft"

    # Publish e1 -> visible publicly & becomes /latest
    pub1 = await client.patch(f"/api/v1/epaper/{e1['id']}/publish", headers=admin_hdrs)
    assert pub1.status_code == 200
    assert pub1.json()["status"] == "published"

    latest1 = await client.get("/api/v1/epaper/latest")
    assert latest1.status_code == 200
    assert latest1.json()["id"] == e1["id"]

    # Publish e2 -> preserves e1 and updates /latest to e2
    pub2 = await client.patch(f"/api/v1/epaper/{e2['id']}/publish", headers=admin_hdrs)
    assert pub2.status_code == 200
    assert (await client.get("/api/v1/epaper")).json()["total"] == 2
    assert (await client.get("/api/v1/epaper/latest")).json()["id"] == e2["id"]

    # Public signed URLs for view and download + URL refresh on repeated calls
    v1 = await client.get(f"/api/v1/epaper/{e2['id']}/view")
    v2 = await client.get(f"/api/v1/epaper/{e2['id']}/view")
    assert v1.status_code == 200
    assert v2.status_code == 200
    assert v1.json()["is_public"] is False
    assert v1.json()["expires_in_seconds"] == 3600
    assert v1.json()["url"] != v2.json()["url"]  # fresh short-lived token per call

    dl = await client.get(f"/api/v1/epaper/{e2['id']}/download")
    assert dl.status_code == 200
    assert dl.json()["filename"].endswith(".pdf")
    assert "attachment" in dl.json()["content_disposition"]
    assert "download=" in dl.json()["url"]

    # Published edition cannot be deleted without force=true
    del_blocked = await client.delete(f"/api/v1/epaper/{e1['id']}", headers=admin_hdrs)
    assert del_blocked.status_code == 409

    # Archive e1 -> hidden from public endpoints, accessible only to admin
    arch1 = await client.patch(f"/api/v1/epaper/{e1['id']}/archive", headers=admin_hdrs)
    assert arch1.status_code == 200
    assert arch1.json()["status"] == "archived"

    assert (await client.get("/api/v1/epaper")).json()["total"] == 1
    assert (await client.get(f"/api/v1/epaper/{e1['id']}")).status_code == 401
    assert (await client.get(f"/api/v1/epaper/{e1['id']}/download", headers=reader_hdrs)).status_code == 403
    assert (await client.get(f"/api/v1/epaper/{e1['id']}/view", headers=admin_hdrs)).status_code == 200

    # Cannot publish an archived edition
    assert (
        await client.patch(f"/api/v1/epaper/{e1['id']}/publish", headers=admin_hdrs)
    ).status_code == 409

    # Delete archived edition safely (storage object removed + DB row removed)
    e1_row = await db_session.scalar(
        select(EPaperEdition).where(EPaperEdition.id == UUID(e1["id"]))
    )
    assert e1_row is not None
    e1_path = e1_row.storage_path

    del_ok = await client.delete(f"/api/v1/epaper/{e1['id']}", headers=admin_hdrs)
    assert del_ok.status_code == 200
    assert del_ok.json()["deleted"] is True
    assert e1_path in epaper_storage_mock.deleted_paths
    assert e1_path not in epaper_storage_mock.objects


# --- 3. Notifications on Publication & Duplicate Prevention ---


@pytest.mark.asyncio
async def test_epaper_publication_notifications_district_scoping_and_dedup(
    client, user_factory, db_session, epaper_storage_mock
):
    admin = user_factory(email="epn_admin@example.com", role=UserRole.ADMIN)
    sub_chennai = user_factory(email="epn_sub3@example.com", role=UserRole.READER)
    sub_madurai = user_factory(email="epn_sub14@example.com", role=UserRole.READER)

    admin_hdrs = await _auth_headers(client, "epn_admin@example.com")
    sub3_hdrs = await _auth_headers(client, "epn_sub3@example.com")
    sub14_hdrs = await _auth_headers(client, "epn_sub14@example.com")

    await client.post("/api/v1/subscriptions/districts/3", headers=sub3_hdrs)
    await client.post("/api/v1/subscriptions/districts/14", headers=sub14_hdrs)

    # Upload Chennai E-Paper as draft -> ZERO notifications created on upload!
    draft_ep = (
        await client.post(
            "/api/v1/epaper/upload",
            headers=admin_hdrs,
            data={
                "title": "Chennai District Supplement",
                "publication_date": "2026-11-25",
                "district_id": "3",
            },
            files={"file": ("chennai.pdf", VALID_PDF_2P, "application/pdf")},
        )
    ).json()
    assert (await client.get("/api/v1/notifications", headers=sub3_hdrs)).json()["total"] == 0
    assert (await client.get("/api/v1/notifications", headers=sub14_hdrs)).json()["total"] == 0

    # Publish Chennai edition -> ONLY Chennai subscriber notified + EmailJob created
    pub_resp = await client.patch(
        f"/api/v1/epaper/{draft_ep['id']}/publish", headers=admin_hdrs
    )
    assert pub_resp.status_code == 200

    sub3_notifs = (await client.get("/api/v1/notifications", headers=sub3_hdrs)).json()
    sub14_notifs = (await client.get("/api/v1/notifications", headers=sub14_hdrs)).json()
    assert sub3_notifs["total"] == 1
    assert sub3_notifs["items"][0]["type"] == "epaper_published"
    assert sub14_notifs["total"] == 0

    job_count_1 = await db_session.scalar(
        select(func.count())
        .select_from(EmailJob)
        .where(
            EmailJob.recipient_email == "epn_sub3@example.com",
            EmailJob.template_name == "epaper_published",
        )
    )
    assert job_count_1 == 1

    # Retrying publish must NOT duplicate notifications or EmailJobs
    pub_retry = await client.patch(
        f"/api/v1/epaper/{draft_ep['id']}/publish", headers=admin_hdrs
    )
    assert pub_retry.status_code == 200
    assert (await client.get("/api/v1/notifications", headers=sub3_hdrs)).json()["total"] == 1

    job_count_2 = await db_session.scalar(
        select(func.count())
        .select_from(EmailJob)
        .where(
            EmailJob.recipient_email == "epn_sub3@example.com",
            EmailJob.template_name == "epaper_published",
        )
    )
    assert job_count_2 == 1


# --- 4. Storage Outage & Compensating Cleanup on DB Failure ---


@pytest.mark.asyncio
async def test_epaper_storage_failure_and_compensating_cleanup(
    client, user_factory, db_session, epaper_storage_mock, monkeypatch
):
    user_factory(email="ep_fail_adm@example.com", role=UserRole.ADMIN)
    admin_hdrs = await _auth_headers(client, "ep_fail_adm@example.com")

    # 1. Storage upload failure -> 502 and 0 DB rows created
    epaper_storage_mock.fail_upload = True
    fail_resp = await client.post(
        "/api/v1/epaper/upload",
        headers=admin_hdrs,
        data={"title": "Storage Failure Test", "publication_date": "2026-11-25"},
        files={"file": ("fail.pdf", VALID_PDF_2P, "application/pdf")},
    )
    assert fail_resp.status_code == 502
    assert (
        await db_session.scalar(select(func.count()).select_from(EPaperEdition))
    ) == 0

    # 2. DB commit failure after storage upload -> compensating delete cleans up object
    epaper_storage_mock.fail_upload = False
    from tests.conftest import SyncToAsyncSessionAdapter

    monkeypatch.setattr(
        SyncToAsyncSessionAdapter,
        "commit",
        AsyncMock(side_effect=RuntimeError("Simulated DB commit outage")),
    )
    db_fail = await client.post(
        "/api/v1/epaper/upload",
        headers=admin_hdrs,
        data={"title": "DB Failure Cleanup Test", "publication_date": "2026-11-25"},
        files={"file": ("cleanup.pdf", VALID_PDF_2P, "application/pdf")},
    )
    assert db_fail.status_code == 503
    assert len(epaper_storage_mock.objects) == 0
    assert len(epaper_storage_mock.deleted_paths) == 1
