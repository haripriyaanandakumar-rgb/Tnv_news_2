"""Comprehensive automated tests for Step 8: notifications, preferences, district subscriptions, SMTP queue, breaking news, and newsletter."""

import uuid
from unittest.mock import patch

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.security import hash_token
from app.models.enums import ArticleStatus, UserRole
from app.models.subscription import DistrictSubscription, EmailJob, Notification
from app.services.email_queue_service import (
    clear_email_queue_overrides,
    enqueue_email_job,
    process_email_job,
    set_email_queue_overrides,
)
from app.services.email_service import (
    SMTPPermanentError,
    SMTPTransientError,
    render_email_template,
)


async def _auth_headers(client, email: str, password: str = "StrongPass123") -> dict[str, str]:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _story_payload(district_id: int = 3, **overrides) -> dict:
    base = {
        "title": "Coimbatore Renewable Energy Microgrid Launch",
        "description": (
            "Community volunteers and civic engineers launched a solar microgrid supporting local schools."
        ),
        "content": " ".join(["solar"] * 120),
        "district_id": district_id,
        "category_id": 8,
        "submit_for_review": False,
    }
    base.update(overrides)
    return base


class FakeSmtpSender:
    """Mock SMTP sender simulating success, transient failures, and permanent rejections."""

    def __init__(self, outcomes: list[object] | None = None) -> None:
        self.outcomes = list(outcomes or ["ok"])
        self.sent_calls: list[dict] = []

    async def send_email(
        self,
        *,
        recipient_email: str,
        template_name: str,
        context: dict,
        subject_override: str | None = None,
    ) -> None:
        idx = len(self.sent_calls)
        self.sent_calls.append(
            {
                "recipient_email": recipient_email,
                "template_name": template_name,
                "context": context,
                "subject_override": subject_override,
            }
        )
        outcome = self.outcomes[idx] if idx < len(self.outcomes) else self.outcomes[-1]
        if isinstance(outcome, Exception):
            raise outcome


# --- 1. District Subscriptions ---


@pytest.mark.asyncio
async def test_district_subscriptions_crud_idempotency_and_ownership(
    client, user_factory, db_session
):
    u1 = user_factory(email="sub_u1@example.com", role=UserRole.READER)
    u2 = user_factory(email="sub_u2@example.com", role=UserRole.READER)

    u1_headers = await _auth_headers(client, "sub_u1@example.com")
    u2_headers = await _auth_headers(client, "sub_u2@example.com")

    # Unauthenticated rejected
    assert (await client.get("/api/v1/subscriptions/districts")).status_code == 401
    assert (await client.post("/api/v1/subscriptions/districts/3")).status_code == 401

    # Invalid district ID -> 404
    assert (
        await client.post("/api/v1/subscriptions/districts/999", headers=u1_headers)
    ).status_code == 404
    assert (
        await client.get("/api/v1/subscriptions/districts/999", headers=u1_headers)
    ).status_code == 404
    assert (
        await client.delete("/api/v1/subscriptions/districts/999", headers=u1_headers)
    ).status_code == 404

    # Subscribe to Chennai (id=3)
    sub1 = await client.post("/api/v1/subscriptions/districts/3", headers=u1_headers)
    assert sub1.status_code == 200
    assert sub1.json()["is_subscribed"] is True
    assert sub1.json()["district_id"] == 3

    # Duplicate subscribe is idempotent and prevents duplicate rows
    sub_dup = await client.post("/api/v1/subscriptions/districts/3", headers=u1_headers)
    assert sub_dup.status_code == 200
    assert sub_dup.json()["is_subscribed"] is True

    row_count = await db_session.scalar(
        select(func.count())
        .select_from(DistrictSubscription)
        .where(
            DistrictSubscription.user_id == u1.id,
            DistrictSubscription.district_id == 3,
        )
    )
    assert row_count == 1

    # Raw unsubscribe token is never persisted (stored as 64-char SHA-256 hash)
    stored_sub = await db_session.scalar(
        select(DistrictSubscription).where(
            DistrictSubscription.user_id == u1.id,
            DistrictSubscription.district_id == 3,
        )
    )
    assert stored_sub is not None
    assert len(stored_sub.unsubscribe_token) == 64

    # Check status & listing isolation between u1 and u2
    st1 = await client.get("/api/v1/subscriptions/districts/3", headers=u1_headers)
    assert st1.status_code == 200
    assert st1.json()["is_subscribed"] is True

    st2 = await client.get("/api/v1/subscriptions/districts/3", headers=u2_headers)
    assert st2.status_code == 200
    assert st2.json()["is_subscribed"] is False

    # u2 unsubscribing from district 3 does NOT disturb u1's subscription
    u2_unsub = await client.delete("/api/v1/subscriptions/districts/3", headers=u2_headers)
    assert u2_unsub.status_code == 200
    assert u2_unsub.json()["is_subscribed"] is False

    list_u1 = await client.get("/api/v1/subscriptions/districts", headers=u1_headers)
    assert list_u1.status_code == 200
    assert list_u1.json()["total"] == 1
    assert list_u1.json()["items"][0]["district_id"] == 3

    # u1 unsubscribes -> idempotent on repeat
    unsub1 = await client.delete("/api/v1/subscriptions/districts/3", headers=u1_headers)
    assert unsub1.status_code == 200
    assert unsub1.json()["is_subscribed"] is False

    unsub2 = await client.delete("/api/v1/subscriptions/districts/3", headers=u1_headers)
    assert unsub2.status_code == 200
    assert unsub2.json()["is_subscribed"] is False

    list_u1_after = await client.get("/api/v1/subscriptions/districts", headers=u1_headers)
    assert list_u1_after.json()["total"] == 0


# --- 2. In-App Notifications APIs & Ownership ---


@pytest.mark.asyncio
async def test_in_app_notifications_pagination_filtering_read_delete_and_ownership(
    client, user_factory, test_db_session_factory
):
    owner = user_factory(email="notif_owner@example.com", role=UserRole.READER)
    other = user_factory(email="notif_other@example.com", role=UserRole.READER)

    owner_headers = await _auth_headers(client, "notif_owner@example.com")
    other_headers = await _auth_headers(client, "notif_other@example.com")

    # Seed 3 notifications for owner and 1 for other
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    with test_db_session_factory() as session:
        n1 = Notification(
            id=uuid.uuid4(),
            user_id=owner.id,
            type="article_published",
            title="Oldest",
            message="Msg 1",
            is_read=False,
            created_at=now - timedelta(minutes=10),
        )
        n2 = Notification(
            id=uuid.uuid4(),
            user_id=owner.id,
            type="breaking_news",
            title="Middle",
            message="Msg 2",
            is_read=True,
            created_at=now - timedelta(minutes=5),
        )
        n3 = Notification(
            id=uuid.uuid4(),
            user_id=owner.id,
            type="article_published",
            title="Newest",
            message="Msg 3",
            is_read=False,
            created_at=now,
        )
        n_other = Notification(
            id=uuid.uuid4(),
            user_id=other.id,
            type="breaking_news",
            title="Other User Notif",
            message="Private",
            is_read=False,
        )
        session.add_all([n1, n2, n3, n_other])
        session.commit()
        n1_id, n3_id, n_other_id = n1.id, n3.id, n_other.id

    # Pagination & newest-first order
    page1 = await client.get("/api/v1/notifications?page=1&limit=2", headers=owner_headers)
    assert page1.status_code == 200
    d1 = page1.json()
    assert d1["total"] == 3
    assert d1["unread_count"] == 2
    assert d1["pages"] == 2
    assert [item["title"] for item in d1["items"]] == ["Newest", "Middle"]

    # Unread filter & unread-count endpoint
    unread_only = await client.get("/api/v1/notifications?is_read=false", headers=owner_headers)
    assert unread_only.json()["total"] == 2

    cnt_resp = await client.get("/api/v1/notifications/unread-count", headers=owner_headers)
    assert cnt_resp.status_code == 200
    assert cnt_resp.json()["unread_count"] == 2

    # Ownership / IDOR protection on read & delete
    assert (
        await client.patch(f"/api/v1/notifications/{n_other_id}/read", headers=owner_headers)
    ).status_code == 403
    assert (
        await client.delete(f"/api/v1/notifications/{n_other_id}", headers=owner_headers)
    ).status_code == 403
    assert (
        await client.patch(
            f"/api/v1/notifications/{uuid.uuid4()}/read", headers=owner_headers
        )
    ).status_code == 404

    # Mark one read (idempotent)
    read_one = await client.patch(
        f"/api/v1/notifications/{n3_id}/read", headers=owner_headers
    )
    assert read_one.status_code == 200
    assert read_one.json()["is_read"] is True
    assert (
        await client.get("/api/v1/notifications/unread-count", headers=owner_headers)
    ).json()["unread_count"] == 1

    # Mark all read
    read_all = await client.patch("/api/v1/notifications/read-all", headers=owner_headers)
    assert read_all.status_code == 200
    assert read_all.json()["marked_count"] == 1
    assert read_all.json()["unread_count"] == 0

    # Other user's unread count unaffected
    assert (
        await client.get("/api/v1/notifications/unread-count", headers=other_headers)
    ).json()["unread_count"] == 1

    # Delete owner's notification
    del_resp = await client.delete(
        f"/api/v1/notifications/{n1_id}", headers=owner_headers
    )
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] is True
    assert (
        await client.get("/api/v1/notifications", headers=owner_headers)
    ).json()["total"] == 2


# --- 3. Workflow Triggers, District Subscriber Targeting, Inactive Exclusions & Breaking News ---


@pytest.mark.asyncio
async def test_workflow_district_subscriber_and_breaking_news_notifications(
    client, user_factory, db_session
):
    author = user_factory(email="trig_author@example.com", role=UserRole.VOLUNTEER)
    ed_assigned = user_factory(
        email="trig_ed3@example.com", role=UserRole.EDITOR, assigned_district_ids=[3]
    )
    ed_other = user_factory(
        email="trig_ed14@example.com", role=UserRole.EDITOR, assigned_district_ids=[14]
    )
    ed_inactive = user_factory(
        email="trig_ed_inactive@example.com",
        role=UserRole.EDITOR,
        assigned_district_ids=[3],
        is_active=False,
    )
    admin = user_factory(email="trig_admin@example.com", role=UserRole.ADMIN)
    sub_chennai = user_factory(email="trig_sub3@example.com", role=UserRole.READER)
    sub_madurai = user_factory(email="trig_sub14@example.com", role=UserRole.READER)
    sub_inactive = user_factory(
        email="trig_sub_off@example.com", role=UserRole.READER, is_active=False
    )

    author_hdrs = await _auth_headers(client, "trig_author@example.com")
    ed3_hdrs = await _auth_headers(client, "trig_ed3@example.com")
    ed14_hdrs = await _auth_headers(client, "trig_ed14@example.com")
    admin_hdrs = await _auth_headers(client, "trig_admin@example.com")
    sub3_hdrs = await _auth_headers(client, "trig_sub3@example.com")
    sub14_hdrs = await _auth_headers(client, "trig_sub14@example.com")

    # Seed district subscriptions (plus inactive user manually in DB)
    assert (
        await client.post("/api/v1/subscriptions/districts/3", headers=sub3_hdrs)
    ).status_code == 200
    assert (
        await client.post("/api/v1/subscriptions/districts/14", headers=sub14_hdrs)
    ).status_code == 200
    from datetime import datetime, timezone

    db_session.add(
        DistrictSubscription(
            user_id=sub_inactive.id,
            email=sub_inactive.email,
            district_id=3,
            is_active=True,
            consent_given=True,
            consented_at=datetime.now(timezone.utc),
            confirmed_at=datetime.now(timezone.utc),
            unsubscribe_token=hash_token("inactive-sub-token"),
        )
    )
    await db_session.commit()

    # Create & submit article in district 3 -> assigned active editor receives article_submitted
    create_resp = await client.post(
        "/api/v1/articles",
        headers=author_hdrs,
        json=_story_payload(district_id=3, submit_for_review=True),
    )
    assert create_resp.status_code == 201
    art_id = create_resp.json()["id"]

    ed3_notifs = (await client.get("/api/v1/notifications", headers=ed3_hdrs)).json()["items"]
    assert len(ed3_notifs) == 1
    assert ed3_notifs[0]["type"] == "article_submitted"
    assert ed3_notifs[0]["article_id"] == art_id

    # Other district editor & inactive editor NOT notified
    assert (await client.get("/api/v1/notifications", headers=ed14_hdrs)).json()["total"] == 0
    inactive_notifs = await db_session.scalar(
        select(func.count()).select_from(Notification).where(Notification.user_id == ed_inactive.id)
    )
    assert inactive_notifs == 0

    # Editor approves -> author receives article_editor_approved
    assert (
        await client.post(f"/api/v1/editor/articles/{art_id}/approve", headers=ed3_hdrs)
    ).status_code == 200
    author_notifs_1 = (await client.get("/api/v1/notifications", headers=author_hdrs)).json()["items"]
    assert author_notifs_1[0]["type"] == "article_editor_approved"

    # Admin publishes -> author receives article_published; Chennai subscriber receives district alert
    assert (
        await client.post(f"/api/v1/admin/articles/{art_id}/publish", headers=admin_hdrs)
    ).status_code == 200

    author_types = {
        n["type"] for n in (await client.get("/api/v1/notifications", headers=author_hdrs)).json()["items"]
    }
    assert {"article_editor_approved", "article_published"}.issubset(author_types)

    sub3_notifs = (await client.get("/api/v1/notifications", headers=sub3_hdrs)).json()["items"]
    assert len(sub3_notifs) == 1
    assert sub3_notifs[0]["type"] == "district_article_published"
    assert sub3_notifs[0]["article_id"] == art_id

    # Madurai subscriber & inactive subscriber NOT notified for Chennai publication
    assert (await client.get("/api/v1/notifications", headers=sub14_hdrs)).json()["total"] == 0
    sub_off_cnt = await db_session.scalar(
        select(func.count()).select_from(Notification).where(Notification.user_id == sub_inactive.id)
    )
    assert sub_off_cnt == 0

    # Admin archives another published article -> author notified
    art2_id = (
        await client.post(
            "/api/v1/articles",
            headers=author_hdrs,
            json=_story_payload(district_id=3, submit_for_review=True),
        )
    ).json()["id"]
    await client.post(f"/api/v1/editor/articles/{art2_id}/approve", headers=ed3_hdrs)
    await client.post(f"/api/v1/admin/articles/{art2_id}/publish", headers=admin_hdrs)
    arch_resp = await client.post(
        f"/api/v1/admin/articles/{art2_id}/archive",
        headers=admin_hdrs,
        json={"reason": "Superseded by updated bulletin."},
    )
    assert arch_resp.status_code == 200
    author_types_after = {
        n["type"] for n in (await client.get("/api/v1/notifications", headers=author_hdrs)).json()["items"]
    }
    assert "article_archived" in author_types_after

    # Breaking news RBAC & activation trigger
    # Editor cannot create breaking news for unassigned district or global
    assert (
        await client.post(
            "/api/v1/breaking-news",
            headers=ed3_hdrs,
            json={"headline": "Global breaking news blocked for editor", "is_active": True},
        )
    ).status_code == 403
    assert (
        await client.post(
            "/api/v1/breaking-news",
            headers=ed3_hdrs,
            json={
                "headline": "Madurai flash flood advisory alert",
                "district_id": 14,
                "is_active": True,
            },
        )
    ).status_code == 403

    # Create inactive breaking news first (no notification yet), then activate it
    brk_create = await client.post(
        "/api/v1/breaking-news",
        headers=ed3_hdrs,
        json={
            "headline": "Chennai Metro Phase 2 Trial Run Begins",
            "district_id": 3,
            "article_id": art_id,
            "is_active": False,
        },
    )
    assert brk_create.status_code == 201
    brk_id = brk_create.json()["id"]
    assert (
        await client.get("/api/v1/notifications?type=breaking_news", headers=sub3_hdrs)
    ).json()["total"] == 0

    brk_activate = await client.patch(
        f"/api/v1/breaking-news/{brk_id}",
        headers=ed3_hdrs,
        json={"is_active": True},
    )
    assert brk_activate.status_code == 200
    assert brk_activate.json()["is_active"] is True

    # Chennai subscriber got breaking_news, Madurai subscriber did not
    sub3_brk = (
        await client.get("/api/v1/notifications?type=breaking_news", headers=sub3_hdrs)
    ).json()
    assert sub3_brk["total"] == 1
    assert (
        await client.get("/api/v1/notifications?type=breaking_news", headers=sub14_hdrs)
    ).json()["total"] == 0

    # Public active breaking-news ticker returns it
    ticker = await client.get("/api/v1/breaking-news?district_id=3")
    assert ticker.status_code == 200
    assert ticker.json()["total"] == 1


# --- 4. User Notification Preferences & Essential Security Messages ---


@pytest.mark.asyncio
async def test_notification_preferences_and_essential_security_bypass(
    client, user_factory, db_session
):
    reader = user_factory(email="pref_reader@example.com", role=UserRole.READER)
    author = user_factory(email="pref_author@example.com", role=UserRole.VOLUNTEER)
    admin = user_factory(email="pref_admin@example.com", role=UserRole.ADMIN)

    reader_hdrs = await _auth_headers(client, "pref_reader@example.com")
    author_hdrs = await _auth_headers(client, "pref_author@example.com")
    admin_hdrs = await _auth_headers(client, "pref_admin@example.com")

    # Sensible defaults
    get_def = await client.get("/api/v1/notifications/preferences", headers=reader_hdrs)
    assert get_def.status_code == 200
    assert get_def.json()["in_app_enabled"] is True
    assert get_def.json()["email_enabled"] is True
    assert get_def.json()["district_alerts_enabled"] is True
    assert get_def.json()["breaking_news_enabled"] is True
    assert get_def.json()["editorial_updates_enabled"] is True

    # Cannot escalate role or send forbidden fields via preferences
    bad_upd = await client.patch(
        "/api/v1/notifications/preferences",
        headers=reader_hdrs,
        json={"role": "admin"},
    )
    assert bad_upd.status_code == 422

    # Disable district_alerts_enabled & in_app_enabled
    upd = await client.patch(
        "/api/v1/notifications/preferences",
        headers=reader_hdrs,
        json={"district_alerts_enabled": False, "in_app_enabled": False, "email_enabled": False},
    )
    assert upd.status_code == 200
    assert upd.json()["district_alerts_enabled"] is False
    assert upd.json()["in_app_enabled"] is False
    assert upd.json()["email_enabled"] is False

    # Subscribe to district 3, publish an article in district 3 -> reader is NOT notified due to prefs
    await client.post("/api/v1/subscriptions/districts/3", headers=reader_hdrs)
    art_id = (
        await client.post(
            "/api/v1/articles",
            headers=author_hdrs,
            json=_story_payload(district_id=3, submit_for_review=True),
        )
    ).json()["id"]
    await client.post(f"/api/v1/admin/articles/{art_id}/publish", headers=admin_hdrs, json={"bypass_editorial_review": True, "reason": "Verified municipal update."})

    assert (await client.get("/api/v1/notifications", headers=reader_hdrs)).json()["total"] == 0

    # Essential account security notice (password change) still delivered even with toggles disabled!
    pwd_resp = await client.post(
        "/api/v1/auth/change-password",
        headers=reader_hdrs,
        json={"current_password": "StrongPass123", "new_password": "EvenStrongerPass456!"},
    )
    assert pwd_resp.status_code == 200

    reader_notifs = (await client.get("/api/v1/notifications", headers=reader_hdrs)).json()["items"]
    assert len(reader_notifs) == 1
    assert reader_notifs[0]["type"] == "password_changed"


# --- 5. SMTP Disabled, Mocked Delivery, Retries, Permanent Failures, Dedup & Escaping ---


@pytest.mark.asyncio
async def test_smtp_queue_disabled_success_retries_permanent_failure_and_dedup(
    db_session, user_factory
):
    settings = get_settings()
    user = user_factory(email="smtp_user@example.com", role=UserRole.VOLUNTEER)

    async def _no_sleep(_seconds: float) -> None:
        return None

    # 1. HTML escaping prevents XSS injection & header injection rejected
    subj, text_body, html_body = render_email_template(
        "article_rejected",
        {
            "article_title": "Story <script>alert(1)</script>",
            "reason": 'Check "<img src=x onerror=alert(1)>" sources',
        },
    )
    assert "<script>" not in html_body
    assert "&lt;script&gt;" in html_body
    assert "&lt;img" in html_body

    # Header injection recipient rejected safely at enqueue time
    bad_job = await enqueue_email_job(
        db_session,
        recipient_email="evil@example.com\r\nBcc: victim@example.com",
        template_name="article_published",
        context={"article_title": "Test"},
        idempotency_key="bad-header-key",
    )
    assert bad_job is None

    # 2. SMTP disabled -> marks skipped cleanly without network calls
    with patch.object(settings, "SMTP_ENABLED", False):
        job_disabled = await enqueue_email_job(
            db_session,
            recipient_email=user.email,
            template_name="article_published",
            context={"article_title": "Disabled Test"},
            idempotency_key="disabled-test-1",
        )
        assert job_disabled is not None
        res_disabled = await process_email_job(db_session, job_disabled.id, sleep_fn=_no_sleep)
        assert res_disabled is not None
        assert res_disabled.status == "skipped"
        assert res_disabled.attempt_count == 0

    # 3. Duplicate enqueue with same idempotency_key reuses existing job
    dup_job = await enqueue_email_job(
        db_session,
        recipient_email=user.email,
        template_name="article_published",
        context={"article_title": "Disabled Test"},
        idempotency_key="disabled-test-1",
    )
    assert dup_job is not None
    assert dup_job.id == job_disabled.id

    # 4. SMTP enabled: transient failure then success -> retries & marks Notification.email_sent=True
    notif = Notification(
        id=uuid.uuid4(),
        user_id=user.id,
        type="article_published",
        title="Published",
        message="Live now",
    )
    db_session.add(notif)
    await db_session.commit()

    flaky_sender = FakeSmtpSender(
        outcomes=[SMTPTransientError("Temporary 421 timeout"), "ok"]
    )
    with patch.object(settings, "SMTP_ENABLED", True):
        job_retry = await enqueue_email_job(
            db_session,
            recipient_email=user.email,
            template_name="article_published",
            context={"article_title": "Retry Story"},
            idempotency_key="retry-success-1",
            notification_id=notif.id,
        )
        assert job_retry is not None
        processed = await process_email_job(
            db_session,
            job_retry.id,
            sender=flaky_sender,
            sleep_fn=_no_sleep,
        )
        assert processed is not None
        assert processed.status == "sent"
        assert processed.attempt_count == 2
        assert len(flaky_sender.sent_calls) == 2

        await db_session.refresh(notif)
        assert notif.email_sent is True

        # Re-running process_email_job on already-sent job must NOT resend!
        reprocessed = await process_email_job(
            db_session,
            job_retry.id,
            sender=flaky_sender,
            sleep_fn=_no_sleep,
        )
        assert reprocessed is not None
        assert reprocessed.status == "sent"
        assert len(flaky_sender.sent_calls) == 2

    # 5. Permanent failure stops after 1 attempt without exhausting retries
    perm_sender = FakeSmtpSender(outcomes=[SMTPPermanentError("550 5.1.1 User unknown")])
    with patch.object(settings, "SMTP_ENABLED", True):
        job_perm = await enqueue_email_job(
            db_session,
            recipient_email="bounced@example.com",
            template_name="newsletter_confirmation",
            context={"confirm_url": "http://localhost/confirm?t=1"},
            idempotency_key="perm-fail-1",
        )
        assert job_perm is not None
        res_perm = await process_email_job(
            db_session,
            job_perm.id,
            sender=perm_sender,
            sleep_fn=_no_sleep,
        )
        assert res_perm is not None
        assert res_perm.status == "permanent_failure"
        assert res_perm.attempt_count == 1
        assert len(perm_sender.sent_calls) == 1


# --- 6. Newsletter Consent, Confirmation Tokens, Unsubscribe, Duplicates & Rate Limiting ---


@pytest.mark.asyncio
async def test_newsletter_consent_confirmation_unsubscribe_dedup_and_rate_limit(
    client, user_factory, db_session, test_db_session_factory
):
    # Registered user to verify anti-enumeration response matches unregistered emails
    user_factory(email="existing_user@example.com", role=UserRole.READER)

    # 1. Missing or False consent rejected (422)
    no_consent = await client.post(
        "/api/v1/newsletter/subscribe",
        json={"email": "nl_reader@example.com", "consent": False},
    )
    assert no_consent.status_code == 422

    # 2. Capture confirmation & unsubscribe URLs via mocked SMTP sender
    capture_sender = FakeSmtpSender(outcomes=["ok", "ok", "ok"])
    settings = get_settings()
    set_email_queue_overrides(
        session_factory=lambda: __import__("tests.conftest", fromlist=["SyncToAsyncSessionAdapter"]).SyncToAsyncSessionAdapter(test_db_session_factory()),
        sender=capture_sender,
    )

    try:
        with patch.object(settings, "SMTP_ENABLED", True):
            sub_resp = await client.post(
                "/api/v1/newsletter/subscribe",
                json={"email": "nl_reader@example.com", "district_id": 3, "consent": True},
            )
            assert sub_resp.status_code == 202

            # Existing user email returns identical anti-enumeration payload
            enum_resp = await client.post(
                "/api/v1/newsletter/subscribe",
                json={"email": "existing_user@example.com", "consent": True},
            )
            assert enum_resp.status_code == 202
            assert enum_resp.json() == sub_resp.json()
    finally:
        clear_email_queue_overrides()

    # Check raw confirmation/unsubscribe tokens are NOT stored directly in DB
    sub_row = await db_session.scalar(
        select(DistrictSubscription).where(DistrictSubscription.email == "nl_reader@example.com")
    )
    assert sub_row is not None
    assert sub_row.is_active is False
    assert sub_row.confirmed_at is None
    assert sub_row.confirmation_token_hash is not None

    assert len(capture_sender.sent_calls) >= 1
    first_ctx = capture_sender.sent_calls[0]["context"]
    confirm_url = first_ctx["confirm_url"]
    unsub_url = first_ctx["unsubscribe_url"]
    raw_confirm_token = confirm_url.split("token=")[-1]
    raw_unsub_token = unsub_url.split("token=")[-1]
    assert sub_row.confirmation_token_hash == hash_token(raw_confirm_token)
    assert sub_row.unsubscribe_token == hash_token(raw_unsub_token)
    assert sub_row.confirmation_token_hash != raw_confirm_token
    assert sub_row.unsubscribe_token != raw_unsub_token

    # Unconfirmed subscriber must NOT receive district publication notifications/emails
    author = user_factory(email="nl_author@example.com", role=UserRole.VOLUNTEER)
    admin = user_factory(email="nl_admin@example.com", role=UserRole.ADMIN)
    author_hdrs = await _auth_headers(client, "nl_author@example.com")
    admin_hdrs = await _auth_headers(client, "nl_admin@example.com")

    unconf_art_id = (
        await client.post(
            "/api/v1/articles",
            headers=author_hdrs,
            json=_story_payload(district_id=3, submit_for_review=True),
        )
    ).json()["id"]
    await client.post(
        f"/api/v1/admin/articles/{unconf_art_id}/publish",
        headers=admin_hdrs,
        json={"bypass_editorial_review": True, "reason": "Immediate check"},
    )
    digest_jobs_before = await db_session.scalar(
        select(func.count())
        .select_from(EmailJob)
        .where(
            EmailJob.recipient_email == "nl_reader@example.com",
            EmailJob.template_name == "district_digest",
        )
    )
    assert digest_jobs_before == 0

    # Invalid confirmation token rejected
    assert (
        await client.get("/api/v1/newsletter/confirm?token=invalid-confirmation-token-value")
    ).status_code == 404

    # Valid confirmation token activates subscription & is idempotent on repeat
    conf_ok = await client.get(f"/api/v1/newsletter/confirm?token={raw_confirm_token}")
    assert conf_ok.status_code == 200
    assert conf_ok.json()["status"] == "confirmed"

    conf_repeat = await client.get(f"/api/v1/newsletter/confirm?token={raw_confirm_token}")
    assert conf_repeat.status_code == 200
    assert conf_repeat.json()["status"] == "confirmed"

    # Duplicate active newsletter subscription does not create a second row
    dup_nl = await client.post(
        "/api/v1/newsletter/subscribe",
        json={"email": "nl_reader@example.com", "district_id": 3, "consent": True},
    )
    assert dup_nl.status_code == 202
    sub_count = await db_session.scalar(
        select(func.count())
        .select_from(DistrictSubscription)
        .where(
            DistrictSubscription.email == "nl_reader@example.com",
            DistrictSubscription.district_id == 3,
        )
    )
    assert sub_count == 1

    # Now confirmed subscriber DOES get a district_digest email job on publication
    conf_art_id = (
        await client.post(
            "/api/v1/articles",
            headers=author_hdrs,
            json=_story_payload(district_id=3, submit_for_review=True),
        )
    ).json()["id"]
    await client.post(
        f"/api/v1/admin/articles/{conf_art_id}/publish",
        headers=admin_hdrs,
        json={"bypass_editorial_review": True, "reason": "Confirmed delivery check"},
    )
    digest_jobs_after = await db_session.scalar(
        select(func.count())
        .select_from(EmailJob)
        .where(
            EmailJob.recipient_email == "nl_reader@example.com",
            EmailJob.template_name == "district_digest",
        )
    )
    assert digest_jobs_after == 1

    # Unsubscribe without login (invalid token -> 404; valid token -> 200 & idempotent)
    assert (
        await client.get("/api/v1/newsletter/unsubscribe?token=wrong-unsub-token-123456")
    ).status_code == 404

    unsub_ok = await client.get(f"/api/v1/newsletter/unsubscribe?token={raw_unsub_token}")
    assert unsub_ok.status_code == 200
    assert unsub_ok.json()["status"] == "unsubscribed"

    unsub_repeat = await client.get(f"/api/v1/newsletter/unsubscribe?token={raw_unsub_token}")
    assert unsub_repeat.status_code == 200

    # Old confirmation token cannot reactivate an unsubscribed account
    assert (
        await client.get(f"/api/v1/newsletter/confirm?token={raw_confirm_token}")
    ).status_code == 404

    # Rate limit enforced on public newsletter subscribe endpoint (max 5 attempts)
    with patch.object(settings, "TRUST_PROXY_HEADERS", True):
        for idx in range(5):
            r = await client.post(
                "/api/v1/newsletter/subscribe",
                headers={"X-Forwarded-For": "203.0.113.55"},
                json={"email": f"rl_{idx}@example.com", "consent": True},
            )
            assert r.status_code == 202

        blocked = await client.post(
            "/api/v1/newsletter/subscribe",
            headers={"X-Forwarded-For": "203.0.113.55"},
            json={"email": "rl_blocked@example.com", "consent": True},
        )
        assert blocked.status_code == 429
        assert blocked.json()["error"]["code"] == "too_many_newsletter_requests"
