"""Automated tests for authentication, JWT security, refresh rotation, and rate limiting."""

from datetime import datetime, timedelta, timezone

import jwt
import pytest

from app.core.config import get_settings
from app.models.enums import UserRole
from app.models.user import RefreshToken


async def _login_tokens(client, email: str, password: str = "StrongPass123") -> dict:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert resp.status_code == 200
    return resp.json()


@pytest.mark.asyncio
async def test_successful_registration_and_default_reader_role(client):
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "  Arjun Kumar  ",
            "email": "Arjun.Kumar@Example.COM",
            "password": "Password123",
            "preferred_district_id": 3,
            "role": "super_admin",  # Client-supplied role must never elevate privileges
        },
    )
    assert response.status_code == 201
    data = response.json()
    assert data["token_type"] == "bearer"
    assert "access_token" in data and "refresh_token" in data
    assert data["user"]["email"] == "arjun.kumar@example.com"
    assert data["user"]["full_name"] == "Arjun Kumar"
    assert data["user"]["role"] == "reader"
    assert "password_hash" not in data["user"]
    assert "password" not in data["user"]
    assert "token_hash" not in data


@pytest.mark.asyncio
async def test_duplicate_email_registration_rejected(client):
    payload = {
        "full_name": "Meera Iyer",
        "email": "meera@example.com",
        "password": "Password123",
    }
    first = await client.post("/api/v1/auth/register", json=payload)
    assert first.status_code == 201

    second = await client.post(
        "/api/v1/auth/register",
        json={**payload, "email": "MEERA@EXAMPLE.COM"},
    )
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "email_already_registered"


@pytest.mark.asyncio
async def test_successful_login_and_get_current_user(client, user_factory):
    user_factory(email="reader1@example.com", full_name="Reader One")
    login_data = await _login_tokens(client, "READER1@EXAMPLE.COM")
    access_token = login_data["access_token"]

    me_resp = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert me_resp.status_code == 200
    assert me_resp.json()["email"] == "reader1@example.com"
    assert me_resp.json()["role"] == "reader"


@pytest.mark.asyncio
async def test_incorrect_password_and_brute_force_lockout(client, user_factory):
    settings = get_settings()
    user_factory(email="victim@example.com")

    for _ in range(settings.LOGIN_MAX_ATTEMPTS):
        resp = await client.post(
            "/api/v1/auth/login",
            json={"email": "victim@example.com", "password": "WrongPassword9"},
        )
        assert resp.status_code == 401
        assert resp.json()["error"]["code"] == "invalid_credentials"

    locked = await client.post(
        "/api/v1/auth/login",
        json={"email": "victim@example.com", "password": "StrongPass123"},
    )
    assert locked.status_code == 429
    assert locked.json()["error"]["code"] == "too_many_login_attempts"


@pytest.mark.asyncio
async def test_access_token_validation_rejects_missing_or_refresh_token(client, user_factory):
    user_factory(email="tokentest@example.com")
    tokens = await _login_tokens(client, "tokentest@example.com")

    missing = await client.get("/api/v1/auth/me")
    assert missing.status_code == 401

    wrong_type = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {tokens['refresh_token']}"},
    )
    assert wrong_type.status_code == 401
    assert wrong_type.json()["error"]["code"] == "invalid_token_type"


@pytest.mark.asyncio
async def test_expired_and_wrong_issuer_access_tokens_rejected(client, user_factory):
    settings = get_settings()
    user = user_factory(email="expired@example.com")

    now = datetime.now(timezone.utc)
    expired_jwt = jwt.encode(
        {
            "sub": str(user.id),
            "role": user.role.value,
            "type": "access",
            "jti": "expired-jti",
            "iss": settings.JWT_ISSUER,
            "iat": int((now - timedelta(hours=2)).timestamp()),
            "exp": int((now - timedelta(minutes=5)).timestamp()),
        },
        settings.JWT_SECRET_KEY.get_secret_value(),
        algorithm=settings.JWT_ALGORITHM,
    )
    expired_resp = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {expired_jwt}"},
    )
    assert expired_resp.status_code == 401
    assert expired_resp.json()["error"]["code"] == "token_expired"

    wrong_iss_jwt = jwt.encode(
        {
            "sub": str(user.id),
            "role": user.role.value,
            "type": "access",
            "jti": "wrong-iss-jti",
            "iss": "other-issuer",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=10)).timestamp()),
        },
        settings.JWT_SECRET_KEY.get_secret_value(),
        algorithm=settings.JWT_ALGORITHM,
    )
    iss_resp = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {wrong_iss_jwt}"},
    )
    assert iss_resp.status_code == 401
    assert iss_resp.json()["error"]["code"] == "invalid_token"


@pytest.mark.asyncio
async def test_refresh_token_rotation_and_reuse_detection(client, user_factory, db_session):
    user = user_factory(email="rotate@example.com")
    tokens = await _login_tokens(client, "rotate@example.com")
    old_refresh = tokens["refresh_token"]

    # Access token must not work on /refresh
    bad_refresh = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": tokens["access_token"]},
    )
    assert bad_refresh.status_code == 401
    assert bad_refresh.json()["error"]["code"] == "invalid_token_type"

    # Valid refresh rotates token
    rotated = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": old_refresh},
    )
    assert rotated.status_code == 200
    new_refresh = rotated.json()["refresh_token"]
    assert new_refresh != old_refresh

    # Reusing the old revoked refresh token must fail AND revoke the newly issued token
    reuse = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": old_refresh},
    )
    assert reuse.status_code == 401
    assert reuse.json()["error"]["code"] == "refresh_token_reused"

    # The previously valid new_refresh must now also be revoked
    after_reuse = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": new_refresh},
    )
    assert after_reuse.status_code == 401
    assert after_reuse.json()["error"]["code"] == "refresh_token_reused"

    # Confirm DB has zero unrevoked refresh tokens for this user
    from sqlalchemy import func, select

    active_count = await db_session.scalar(
        select(func.count())
        .select_from(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
    )
    assert active_count == 0


@pytest.mark.asyncio
async def test_logout_revokes_refresh_token_and_protects_other_users(client, user_factory):
    user_factory(email="u1@example.com")
    user_factory(email="u2@example.com")

    u1_tokens = await _login_tokens(client, "u1@example.com")
    u2_tokens = await _login_tokens(client, "u2@example.com")

    # User 2 cannot revoke User 1's refresh token
    cross_logout = await client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {u2_tokens['access_token']}"},
        json={"refresh_token": u1_tokens["refresh_token"]},
    )
    assert cross_logout.status_code == 403

    # User 1 logs out cleanly
    logout_resp = await client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {u1_tokens['access_token']}"},
        json={"refresh_token": u1_tokens["refresh_token"]},
    )
    assert logout_resp.status_code == 200

    # Refreshing with logged-out token fails
    post_logout_refresh = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": u1_tokens["refresh_token"]},
    )
    assert post_logout_refresh.status_code == 401


@pytest.mark.asyncio
async def test_change_password_and_session_revocation(client, user_factory):
    user_factory(email="pwchange@example.com")
    tokens = await _login_tokens(client, "pwchange@example.com")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}

    wrong_old = await client.post(
        "/api/v1/auth/change-password",
        headers=headers,
        json={"current_password": "WrongOldPassword1", "new_password": "NewStrongPass99"},
    )
    assert wrong_old.status_code == 401

    ok_resp = await client.post(
        "/api/v1/auth/change-password",
        headers=headers,
        json={"current_password": "StrongPass123", "new_password": "NewStrongPass99"},
    )
    assert ok_resp.status_code == 200

    # Old refresh token was revoked on password change
    old_refresh_resp = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": tokens["refresh_token"]},
    )
    assert old_refresh_resp.status_code == 401

    # Old password no longer logs in; new password succeeds
    old_login = await client.post(
        "/api/v1/auth/login",
        json={"email": "pwchange@example.com", "password": "StrongPass123"},
    )
    assert old_login.status_code == 401

    new_login = await client.post(
        "/api/v1/auth/login",
        json={"email": "pwchange@example.com", "password": "NewStrongPass99"},
    )
    assert new_login.status_code == 200


@pytest.mark.asyncio
async def test_inactive_and_anonymized_account_rejection(client, user_factory):
    user_factory(email="inactive@example.com", is_active=False)
    user_factory(email="anon@example.com", is_active=True, is_anonymized=True)

    inactive_login = await client.post(
        "/api/v1/auth/login",
        json={"email": "inactive@example.com", "password": "StrongPass123"},
    )
    assert inactive_login.status_code == 403
    assert inactive_login.json()["error"]["code"] == "account_inactive"

    anon_login = await client.post(
        "/api/v1/auth/login",
        json={"email": "anon@example.com", "password": "StrongPass123"},
    )
    assert anon_login.status_code == 403
    assert anon_login.json()["error"]["code"] == "account_inactive"

    # Also ensure an already-issued token fails once deactivated by an admin
    active_user = user_factory(email="soon_disabled@example.com", role=UserRole.READER)
    admin_user = user_factory(email="admin_ctrl@example.com", role=UserRole.ADMIN)

    user_tokens = await _login_tokens(client, "soon_disabled@example.com")
    admin_tokens = await _login_tokens(client, "admin_ctrl@example.com")

    disable_resp = await client.patch(
        f"/api/v1/admin/users/{active_user.id}/status",
        headers={"Authorization": f"Bearer {admin_tokens['access_token']}"},
        json={"is_active": False, "reason": "Policy violation"},
    )
    assert disable_resp.status_code == 200
    assert disable_resp.json()["is_active"] is False

    me_after = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {user_tokens['access_token']}"},
    )
    assert me_after.status_code == 403
    assert me_after.json()["error"]["code"] == "account_inactive"

    refresh_after = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": user_tokens["refresh_token"]},
    )
    assert refresh_after.status_code == 401
