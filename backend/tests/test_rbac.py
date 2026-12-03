"""Automated tests for RBAC, editor district scoping, and admin/super_admin protections."""

import pytest
from fastapi import Depends, FastAPI
import httpx
from sqlalchemy import select

from app.api.deps import (
    ensure_district_access,
    require_district_access,
    require_editor,
    require_volunteer,
)
from app.core.exceptions import AppException, register_exception_handlers
from app.db.session import get_db
from app.models.enums import UserRole
from app.models.subscription import Notification


async def _token_headers(client, email: str, password: str = "StrongPass123") -> dict[str, str]:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _build_dependency_probe_app(db_override):
    """Create a tiny FastAPI app solely to exercise reusable RBAC/district dependencies."""
    probe = FastAPI()
    register_exception_handlers(probe)
    probe.dependency_overrides[get_db] = db_override

    @probe.get("/probe/volunteer")
    async def _vol(user=Depends(require_volunteer)):
        return {"user_id": str(user.id), "role": user.role.value}

    @probe.get("/probe/editor")
    async def _ed(user=Depends(require_editor)):
        return {"user_id": str(user.id), "role": user.role.value}

    @probe.get("/probe/districts/{district_id}/review")
    async def _dist(district_id: int, user=Depends(require_district_access("district_id"))):
        return {"user_id": str(user.id), "district_id": district_id}

    return probe


@pytest.mark.asyncio
async def test_reader_denied_admin_and_elevated_access(client, user_factory, test_db_session_factory):
    target = user_factory(email="target@example.com", role=UserRole.READER)
    user_factory(email="reader@example.com", role=UserRole.READER)
    headers = await _token_headers(client, "reader@example.com")

    assert (await client.get("/api/v1/admin/users", headers=headers)).status_code == 403
    assert (
        await client.patch(
            f"/api/v1/admin/users/{target.id}/role",
            headers=headers,
            json={"role": "volunteer"},
        )
    ).status_code == 403

    async def _override():
        from tests.conftest import SyncToAsyncSessionAdapter

        s = test_db_session_factory()
        a = SyncToAsyncSessionAdapter(s)
        try:
            yield a
        finally:
            await a.close()

    probe_app = _build_dependency_probe_app(_override)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=probe_app),
        base_url="http://testserver",
    ) as probe_client:
        assert (await probe_client.get("/probe/volunteer", headers=headers)).status_code == 403
        assert (await probe_client.get("/probe/editor", headers=headers)).status_code == 403


@pytest.mark.asyncio
async def test_volunteer_allowed_volunteer_dep_denied_editor_and_admin(
    client, user_factory, test_db_session_factory
):
    user_factory(email="volunteer@example.com", role=UserRole.VOLUNTEER)
    headers = await _token_headers(client, "volunteer@example.com")

    assert (await client.get("/api/v1/admin/users", headers=headers)).status_code == 403

    async def _override():
        from tests.conftest import SyncToAsyncSessionAdapter

        s = test_db_session_factory()
        a = SyncToAsyncSessionAdapter(s)
        try:
            yield a
        finally:
            await a.close()

    probe_app = _build_dependency_probe_app(_override)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=probe_app),
        base_url="http://testserver",
    ) as probe_client:
        vol_resp = await probe_client.get("/probe/volunteer", headers=headers)
        assert vol_resp.status_code == 200
        assert vol_resp.json()["role"] == "volunteer"

        assert (await probe_client.get("/probe/editor", headers=headers)).status_code == 403
        assert (
            await probe_client.get("/probe/districts/3/review", headers=headers)
        ).status_code == 403


@pytest.mark.asyncio
async def test_editor_district_scoping_assigned_vs_unassigned(
    client, user_factory, db_session, test_db_session_factory
):
    editor = user_factory(
        email="editor_chennai@example.com",
        role=UserRole.EDITOR,
        assigned_district_ids=[3],  # Chennai only
    )
    unassigned_editor = user_factory(
        email="editor_none@example.com",
        role=UserRole.EDITOR,
        assigned_district_ids=[],
    )

    editor_headers = await _token_headers(client, "editor_chennai@example.com")
    unassigned_headers = await _token_headers(client, "editor_none@example.com")

    # Editor cannot access admin routes or modify own districts
    assert (await client.get("/api/v1/admin/users", headers=editor_headers)).status_code == 403
    assert (
        await client.put(
            f"/api/v1/admin/users/{editor.id}/districts",
            headers=editor_headers,
            json={"district_ids": [3, 4]},
        )
    ).status_code == 403

    # Direct dependency check: allowed for Chennai (3), denied for Coimbatore (4)
    await ensure_district_access(db_session, editor, 3)
    with pytest.raises(AppException) as exc_info:
        await ensure_district_access(db_session, editor, 4)
    assert exc_info.value.status_code == 403
    assert exc_info.value.error_code == "district_access_denied"

    # Unassigned editor denied everywhere
    with pytest.raises(AppException) as exc_unassigned:
        await ensure_district_access(db_session, unassigned_editor, 3)
    assert exc_unassigned.value.status_code == 403

    # HTTP route probe check
    async def _override():
        from tests.conftest import SyncToAsyncSessionAdapter

        s = test_db_session_factory()
        a = SyncToAsyncSessionAdapter(s)
        try:
            yield a
        finally:
            await a.close()

    probe_app = _build_dependency_probe_app(_override)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=probe_app),
        base_url="http://testserver",
    ) as probe_client:
        ok_dist = await probe_client.get("/probe/districts/3/review", headers=editor_headers)
        assert ok_dist.status_code == 200

        denied_dist = await probe_client.get(
            "/probe/districts/4/review", headers=editor_headers
        )
        assert denied_dist.status_code == 403
        assert denied_dist.json()["error"]["code"] == "district_access_denied"

        denied_none = await probe_client.get(
            "/probe/districts/3/review", headers=unassigned_headers
        )
        assert denied_none.status_code == 403


@pytest.mark.asyncio
async def test_admin_permissions_global_districts_and_escalation_limits(
    client, user_factory, db_session
):
    admin = user_factory(email="admin@example.com", role=UserRole.ADMIN)
    super_admin = user_factory(email="super@example.com", role=UserRole.SUPER_ADMIN)
    reader = user_factory(email="promote_me@example.com", role=UserRole.READER)

    admin_headers = await _token_headers(client, "admin@example.com")

    # Admin has global access to all districts (e.g., 1, 3, 4, 14)
    for d_id in (1, 3, 4, 14):
        await ensure_district_access(db_session, admin, d_id)

    # Admin can promote reader -> volunteer -> editor and assign districts
    promote_resp = await client.patch(
        f"/api/v1/admin/users/{reader.id}/role",
        headers=admin_headers,
        json={"role": "editor", "reason": "Approved district moderator"},
    )
    assert promote_resp.status_code == 200
    assert promote_resp.json()["role"] == "editor"

    assign_resp = await client.put(
        f"/api/v1/admin/users/{reader.id}/districts",
        headers=admin_headers,
        json={"district_ids": [3, 14]},
    )
    assert assign_resp.status_code == 200
    assert assign_resp.json()["assigned_district_ids"] == [3, 14]

    # Verify audit notifications were recorded
    notifs = (
        (
            await db_session.execute(
                select(Notification).where(Notification.user_id == reader.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(notifs) == 2
    assert {n.type for n in notifs} == {"role_updated", "districts_assigned"}

    # Admin CANNOT promote anyone to admin or super_admin
    escalate_admin = await client.patch(
        f"/api/v1/admin/users/{reader.id}/role",
        headers=admin_headers,
        json={"role": "admin"},
    )
    assert escalate_admin.status_code == 403
    assert escalate_admin.json()["error"]["code"] == "super_admin_required"

    escalate_sa = await client.patch(
        f"/api/v1/admin/users/{reader.id}/role",
        headers=admin_headers,
        json={"role": "super_admin"},
    )
    assert escalate_sa.status_code == 403

    # Admin CANNOT modify or deactivate a super_admin
    touch_sa = await client.patch(
        f"/api/v1/admin/users/{super_admin.id}/role",
        headers=admin_headers,
        json={"role": "reader"},
    )
    assert touch_sa.status_code == 403

    deactivate_sa = await client.patch(
        f"/api/v1/admin/users/{super_admin.id}/status",
        headers=admin_headers,
        json={"is_active": False},
    )
    assert deactivate_sa.status_code == 403

    # Admin CANNOT modify own role or own district assignments
    self_role = await client.patch(
        f"/api/v1/admin/users/{admin.id}/role",
        headers=admin_headers,
        json={"role": "super_admin"},
    )
    assert self_role.status_code == 403
    assert self_role.json()["error"]["code"] == "self_role_change_forbidden"

    self_districts = await client.put(
        f"/api/v1/admin/users/{admin.id}/districts",
        headers=admin_headers,
        json={"district_ids": [3]},
    )
    assert self_districts.status_code == 403


@pytest.mark.asyncio
async def test_super_admin_permissions_and_last_super_admin_protection(
    client, user_factory, db_session
):
    super_admin = user_factory(email="root@example.com", role=UserRole.SUPER_ADMIN)
    candidate = user_factory(email="candidate@example.com", role=UserRole.EDITOR)
    sa_headers = await _token_headers(client, "root@example.com")

    # Super Admin has global access to all districts
    for d_id in (1, 3, 4, 14):
        await ensure_district_access(db_session, super_admin, d_id)

    # Super Admin can promote to admin and then to super_admin, and revoke admin
    to_admin = await client.patch(
        f"/api/v1/admin/users/{candidate.id}/role",
        headers=sa_headers,
        json={"role": "admin"},
    )
    assert to_admin.status_code == 200
    assert to_admin.json()["role"] == "admin"

    to_sa = await client.patch(
        f"/api/v1/admin/users/{candidate.id}/role",
        headers=sa_headers,
        json={"role": "super_admin"},
    )
    assert to_sa.status_code == 200
    assert to_sa.json()["role"] == "super_admin"

    revoke_sa = await client.patch(
        f"/api/v1/admin/users/{candidate.id}/role",
        headers=sa_headers,
        json={"role": "volunteer"},
    )
    assert revoke_sa.status_code == 200
    assert revoke_sa.json()["role"] == "volunteer"

    # Super Admin cannot demote self
    self_demote = await client.patch(
        f"/api/v1/admin/users/{super_admin.id}/role",
        headers=sa_headers,
        json={"role": "reader"},
    )
    assert self_demote.status_code == 403

    # Even a second super_admin cannot demote the last remaining active super_admin
    # (Here super_admin is the sole super_admin; confirm direct self-protection & status protection)
    self_deactivate = await client.patch(
        f"/api/v1/admin/users/{super_admin.id}/status",
        headers=sa_headers,
        json={"is_active": False},
    )
    assert self_deactivate.status_code == 403
