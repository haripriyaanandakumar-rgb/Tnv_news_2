"""Authentication service: registration, login, JWT rotation, reuse detection, and logout."""

from datetime import datetime, timezone
from uuid import UUID

from fastapi import status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AppException
from app.core.logging import get_logger
from app.core.rate_limit import login_rate_limiter
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    dummy_verify_password,
    hash_password,
    hash_token,
    verify_password,
)
from app.models.enums import UserRole
from app.models.taxonomy import District, EditorDistrictAssignment
from app.models.user import RefreshToken, User
from app.schemas.auth import (
    AuthResponse,
    ChangePasswordRequest,
    LoginRequest,
    LogoutRequest,
    RefreshTokenRequest,
    RegisterRequest,
    TokenResponse,
    UserOut,
)
from app.schemas.common import MessageResponse

logger = get_logger(__name__)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime) -> datetime:
    """Ensure datetimes from any DB backend are timezone-aware UTC."""
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


async def build_user_out(db: AsyncSession, user: User) -> UserOut:
    """Build a safe UserOut payload including assigned districts for editors."""
    assigned_ids: list[int] = []
    if user.role == UserRole.EDITOR:
        rows = (
            await db.execute(
                select(EditorDistrictAssignment.district_id)
                .where(EditorDistrictAssignment.user_id == user.id)
                .order_by(EditorDistrictAssignment.district_id)
            )
        ).scalars().all()
        assigned_ids = list(rows)

    return UserOut(
        id=user.id,
        full_name=user.full_name,
        email=user.email,
        role=user.role,
        avatar_url=user.avatar_url,
        bio=user.bio,
        preferred_district_id=user.preferred_district_id,
        is_active=user.is_active,
        assigned_district_ids=assigned_ids,
        created_at=user.created_at,
        updated_at=user.updated_at,
    )


async def _issue_token_pair(
    db: AsyncSession,
    user: User,
) -> tuple[str, str, RefreshToken, int]:
    """Generate a new access/refresh JWT pair and store the hashed refresh token."""
    settings = get_settings()
    access_token, _, _ = create_access_token(user.id, user.role)
    refresh_token, rt_jti, rt_expires_at = create_refresh_token(user.id)

    rt_record = RefreshToken(
        user_id=user.id,
        jti=rt_jti,
        token_hash=hash_token(refresh_token),
        expires_at=rt_expires_at,
    )
    db.add(rt_record)
    await db.flush()
    expires_in = settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60
    return access_token, refresh_token, rt_record, expires_in


async def register_user(db: AsyncSession, payload: RegisterRequest) -> AuthResponse:
    """Register a new reader account (always forces UserRole.READER)."""
    existing_id = await db.scalar(select(User.id).where(User.email == payload.email))
    if existing_id is not None:
        raise AppException(
            message="An account with this email address already exists.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="email_already_registered",
        )

    if payload.preferred_district_id is not None:
        district_exists = await db.scalar(
            select(District.id).where(District.id == payload.preferred_district_id)
        )
        if district_exists is None:
            raise AppException(
                message="Selected preferred district does not exist.",
                status_code=status.HTTP_404_NOT_FOUND,
                error_code="district_not_found",
            )

    user = User(
        full_name=payload.full_name,
        email=payload.email,
        password_hash=hash_password(payload.password),
        role=UserRole.READER,
        preferred_district_id=payload.preferred_district_id,
        bio=payload.bio,
        is_active=True,
        is_anonymized=False,
    )
    db.add(user)
    await db.flush()

    access_token, refresh_token, _, expires_in = await _issue_token_pair(db, user)
    await db.commit()
    await db.refresh(user)

    logger.info("Registered new reader user_id=%s", user.id)
    user_out = await build_user_out(db, user)
    return AuthResponse(
        user=user_out,
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=expires_in,
    )


async def authenticate_user(
    db: AsyncSession,
    payload: LoginRequest,
    client_ip: str,
) -> AuthResponse:
    """Authenticate credentials with brute-force protection and issue JWT tokens."""
    login_rate_limiter.check_allowed(client_ip, payload.email)

    user = await db.scalar(select(User).where(User.email == payload.email))
    if user is None:
        dummy_verify_password(payload.password)
        login_rate_limiter.record_failure(client_ip, payload.email)
        raise AppException(
            message="Invalid email or password.",
            status_code=status.HTTP_401_UNAUTHORIZED,
            error_code="invalid_credentials",
        )

    if not verify_password(payload.password, user.password_hash):
        login_rate_limiter.record_failure(client_ip, payload.email)
        raise AppException(
            message="Invalid email or password.",
            status_code=status.HTTP_401_UNAUTHORIZED,
            error_code="invalid_credentials",
        )

    if not user.is_active or user.is_anonymized:
        raise AppException(
            message="This account is inactive or deactivated.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="account_inactive",
        )

    login_rate_limiter.reset(client_ip, payload.email)
    access_token, refresh_token, _, expires_in = await _issue_token_pair(db, user)
    await db.commit()
    await db.refresh(user)

    logger.info("User login succeeded user_id=%s role=%s", user.id, user.role.value)
    user_out = await build_user_out(db, user)
    return AuthResponse(
        user=user_out,
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=expires_in,
    )


async def refresh_access_token(
    db: AsyncSession,
    payload: RefreshTokenRequest,
) -> TokenResponse:
    """Rotate a valid refresh token and revoke all sessions if a revoked token is reused."""
    claims = decode_token(payload.refresh_token, expected_type="refresh")
    jti = str(claims["jti"])
    user_id = UUID(str(claims["sub"]))
    incoming_hash = hash_token(payload.refresh_token)

    rt_record = await db.scalar(
        select(RefreshToken).where(RefreshToken.jti == jti)
    )
    if (
        rt_record is None
        or rt_record.user_id != user_id
        or rt_record.token_hash != incoming_hash
    ):
        raise AppException(
            message="Invalid refresh token.",
            status_code=status.HTTP_401_UNAUTHORIZED,
            error_code="invalid_refresh_token",
        )

    now = _utc_now()

    # Reuse detection: if a previously rotated/revoked token is replayed, revoke all user sessions.
    if rt_record.revoked_at is not None:
        await db.execute(
            update(RefreshToken)
            .where(
                RefreshToken.user_id == user_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        await db.commit()
        logger.warning(
            "Revoked refresh token reuse detected for user_id=%s; all active tokens revoked.",
            user_id,
        )
        raise AppException(
            message="Refresh token has already been revoked. Please log in again.",
            status_code=status.HTTP_401_UNAUTHORIZED,
            error_code="refresh_token_reused",
        )

    if _as_utc(rt_record.expires_at) <= now:
        rt_record.revoked_at = now
        await db.commit()
        raise AppException(
            message="Refresh token has expired.",
            status_code=status.HTTP_401_UNAUTHORIZED,
            error_code="token_expired",
        )

    user = await db.scalar(select(User).where(User.id == user_id))
    if user is None or not user.is_active or user.is_anonymized:
        raise AppException(
            message="This account is inactive or deactivated.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="account_inactive",
        )

    access_token, new_refresh_token, new_rt_record, expires_in = await _issue_token_pair(
        db, user
    )
    rt_record.revoked_at = now
    rt_record.replaced_by_token_id = new_rt_record.id
    await db.commit()

    return TokenResponse(
        access_token=access_token,
        refresh_token=new_refresh_token,
        expires_in=expires_in,
    )


async def logout_user(
    db: AsyncSession,
    payload: LogoutRequest,
    current_user: User,
) -> MessageResponse:
    """Revoke the current user's refresh token."""
    claims = decode_token(payload.refresh_token, expected_type="refresh")
    jti = str(claims["jti"])
    token_user_id = UUID(str(claims["sub"]))
    incoming_hash = hash_token(payload.refresh_token)

    if token_user_id != current_user.id:
        raise AppException(
            message="You cannot revoke another user's refresh token.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="forbidden_token_revocation",
        )

    rt_record = await db.scalar(
        select(RefreshToken).where(
            RefreshToken.jti == jti,
            RefreshToken.user_id == current_user.id,
        )
    )
    if rt_record is None or rt_record.token_hash != incoming_hash:
        raise AppException(
            message="Invalid refresh token.",
            status_code=status.HTTP_401_UNAUTHORIZED,
            error_code="invalid_refresh_token",
        )

    if rt_record.revoked_at is None:
        rt_record.revoked_at = _utc_now()
        await db.commit()

    logger.info("User logged out user_id=%s", current_user.id)
    return MessageResponse(message="Logged out successfully.")


async def change_password(
    db: AsyncSession,
    current_user: User,
    payload: ChangePasswordRequest,
) -> MessageResponse:
    """Verify current password, update Argon2id hash, and revoke active refresh tokens."""
    if not verify_password(payload.current_password, current_user.password_hash):
        raise AppException(
            message="Current password is incorrect.",
            status_code=status.HTTP_401_UNAUTHORIZED,
            error_code="invalid_current_password",
        )

    now = _utc_now()
    current_user.password_hash = hash_password(payload.new_password)
    await db.execute(
        update(RefreshToken)
        .where(
            RefreshToken.user_id == current_user.id,
            RefreshToken.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    await db.commit()

    from app.services.notification_service import notify_security_event

    await notify_security_event(
        db,
        recipient=current_user,
        notif_type="password_changed",
        title="Password changed",
        message=(
            "Your TNV News account password was updated. "
            "If you did not perform this change, contact an administrator immediately."
        ),
        event_key=f"pwd:{now.isoformat()}",
        send_email=True,
    )

    logger.info("Password changed and active sessions revoked for user_id=%s", current_user.id)
    return MessageResponse(
        message="Password updated successfully. Please sign in again with your new password."
    )
