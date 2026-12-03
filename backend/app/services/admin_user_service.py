"""Administrative user management service: RBAC roles, account status, and editor districts."""

from datetime import datetime, timezone
from uuid import UUID

from fastapi import status
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.logging import get_logger
from app.models.enums import UserRole
from app.models.subscription import Notification
from app.models.taxonomy import District, EditorDistrictAssignment
from app.models.user import RefreshToken, User
from app.schemas.user import (
    AdminDistrictAssignmentRequest,
    AdminRoleUpdateRequest,
    AdminStatusUpdateRequest,
    AdminUserListResponse,
    AdminUserOut,
)

logger = get_logger(__name__)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


async def _build_admin_user_out(db: AsyncSession, user: User) -> AdminUserOut:
    assigned_ids = list(
        (
            await db.execute(
                select(EditorDistrictAssignment.district_id)
                .where(EditorDistrictAssignment.user_id == user.id)
                .order_by(EditorDistrictAssignment.district_id)
            )
        )
        .scalars()
        .all()
    )
    return AdminUserOut(
        id=user.id,
        full_name=user.full_name,
        email=user.email,
        role=user.role,
        avatar_url=user.avatar_url,
        bio=user.bio,
        preferred_district_id=user.preferred_district_id,
        is_active=user.is_active,
        is_anonymized=user.is_anonymized,
        deactivated_at=user.deactivated_at,
        assigned_district_ids=assigned_ids,
        created_at=user.created_at,
        updated_at=user.updated_at,
    )


async def list_users(
    db: AsyncSession,
    *,
    role: UserRole | None = None,
    search: str | None = None,
    is_active: bool | None = None,
    page: int = 1,
    limit: int = 20,
) -> AdminUserListResponse:
    """List users for authorized administrators with optional filtering and pagination."""
    filters = []
    if role is not None:
        filters.append(User.role == role)
    if is_active is not None:
        filters.append(User.is_active.is_(is_active))
    if search:
        term = f"%{search.strip()}%"
        filters.append(or_(User.full_name.ilike(term), User.email.ilike(term)))

    count_stmt = select(func.count()).select_from(User)
    data_stmt = select(User).order_by(User.created_at.desc())
    if filters:
        count_stmt = count_stmt.where(*filters)
        data_stmt = data_stmt.where(*filters)

    total = (await db.scalar(count_stmt)) or 0
    users = (
        (await db.execute(data_stmt.offset((page - 1) * limit).limit(limit)))
        .scalars()
        .all()
    )

    items = [await _build_admin_user_out(db, user) for user in users]
    return AdminUserListResponse(items=items, total=total, page=page, limit=limit)


async def update_user_role(
    db: AsyncSession,
    *,
    actor: User,
    target_user_id: UUID,
    payload: AdminRoleUpdateRequest,
) -> AdminUserOut:
    """Update a user's role while enforcing privilege-escalation and audit protections."""
    if target_user_id == actor.id:
        raise AppException(
            message="Users cannot modify their own role.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="self_role_change_forbidden",
        )

    target_user = await db.scalar(select(User).where(User.id == target_user_id))
    if target_user is None:
        raise AppException(
            message="User not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="user_not_found",
        )

    if target_user.is_anonymized:
        raise AppException(
            message="Cannot change the role of an anonymized account.",
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code="anonymized_account",
        )

    elevated_admin_roles = {UserRole.ADMIN, UserRole.SUPER_ADMIN}
    if (
        target_user.role in elevated_admin_roles or payload.role in elevated_admin_roles
    ) and actor.role != UserRole.SUPER_ADMIN:
        raise AppException(
            message="Only a super_admin can grant, modify, or revoke admin/super_admin roles.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="super_admin_required",
        )

    if (
        target_user.role == UserRole.SUPER_ADMIN
        and payload.role != UserRole.SUPER_ADMIN
    ):
        active_super_admins = await db.scalar(
            select(func.count())
            .select_from(User)
            .where(User.role == UserRole.SUPER_ADMIN, User.is_active.is_(True))
        )
        if (active_super_admins or 0) <= 1:
            raise AppException(
                message="Cannot demote the last active super_admin account.",
                status_code=status.HTTP_400_BAD_REQUEST,
                error_code="last_super_admin_protected",
            )

    previous_role = target_user.role
    if previous_role != payload.role:
        target_user.role = payload.role
        if previous_role == UserRole.EDITOR and payload.role != UserRole.EDITOR:
            await db.execute(
                delete(EditorDistrictAssignment).where(
                    EditorDistrictAssignment.user_id == target_user.id
                )
            )

        note_suffix = f" Reason: {payload.reason}" if payload.reason else ""
        db.add(
            Notification(
                user_id=target_user.id,
                type="role_updated",
                title="Account role updated",
                message=(
                    f"Role changed from '{previous_role.value}' to '{payload.role.value}' "
                    f"by actor {actor.id}.{note_suffix}"
                ),
            )
        )
        await db.commit()
        await db.refresh(target_user)

        logger.info(
            "ROLE_AUDIT actor_id=%s target_id=%s from_role=%s to_role=%s",
            actor.id,
            target_user.id,
            previous_role.value,
            payload.role.value,
        )

    return await _build_admin_user_out(db, target_user)


async def update_user_status(
    db: AsyncSession,
    *,
    actor: User,
    target_user_id: UUID,
    payload: AdminStatusUpdateRequest,
) -> AdminUserOut:
    """Activate or deactivate a user account and revoke active tokens when deactivated."""
    if target_user_id == actor.id:
        raise AppException(
            message="Users cannot deactivate or reactivate their own account via admin status.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="self_status_change_forbidden",
        )

    target_user = await db.scalar(select(User).where(User.id == target_user_id))
    if target_user is None:
        raise AppException(
            message="User not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="user_not_found",
        )

    if target_user.is_anonymized:
        raise AppException(
            message="Cannot change status of an anonymized account.",
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code="anonymized_account",
        )

    if (
        target_user.role in {UserRole.ADMIN, UserRole.SUPER_ADMIN}
        and actor.role != UserRole.SUPER_ADMIN
    ):
        raise AppException(
            message="Only a super_admin can change the status of admin accounts.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="super_admin_required",
        )

    if target_user.role == UserRole.SUPER_ADMIN and not payload.is_active:
        active_super_admins = await db.scalar(
            select(func.count())
            .select_from(User)
            .where(User.role == UserRole.SUPER_ADMIN, User.is_active.is_(True))
        )
        if (active_super_admins or 0) <= 1:
            raise AppException(
                message="Cannot deactivate the last active super_admin account.",
                status_code=status.HTTP_400_BAD_REQUEST,
                error_code="last_super_admin_protected",
            )

    now = _utc_now()
    target_user.is_active = payload.is_active
    target_user.deactivated_at = None if payload.is_active else now

    if not payload.is_active:
        await db.execute(
            update(RefreshToken)
            .where(
                RefreshToken.user_id == target_user.id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )

    await db.commit()
    await db.refresh(target_user)
    logger.info(
        "STATUS_AUDIT actor_id=%s target_id=%s is_active=%s",
        actor.id,
        target_user.id,
        payload.is_active,
    )
    return await _build_admin_user_out(db, target_user)


async def assign_editor_districts(
    db: AsyncSession,
    *,
    actor: User,
    target_user_id: UUID,
    payload: AdminDistrictAssignmentRequest,
) -> AdminUserOut:
    """Assign Tamil Nadu districts to an editor (users cannot modify their own assignments)."""
    if target_user_id == actor.id:
        raise AppException(
            message="Users cannot modify their own district assignments.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="self_district_assignment_forbidden",
        )

    target_user = await db.scalar(select(User).where(User.id == target_user_id))
    if target_user is None:
        raise AppException(
            message="User not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="user_not_found",
        )

    if target_user.role != UserRole.EDITOR:
        raise AppException(
            message="District assignments can only be applied to users with the 'editor' role.",
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code="target_must_be_editor",
        )

    unique_ids = sorted(set(payload.district_ids))
    if unique_ids:
        valid_ids = set(
            (
                await db.execute(
                    select(District.id).where(District.id.in_(unique_ids))
                )
            )
            .scalars()
            .all()
        )
        missing = sorted(set(unique_ids) - valid_ids)
        if missing:
            raise AppException(
                message=f"Unknown district IDs: {missing}",
                status_code=status.HTTP_404_NOT_FOUND,
                error_code="district_not_found",
            )

    await db.execute(
        delete(EditorDistrictAssignment).where(
            EditorDistrictAssignment.user_id == target_user.id
        )
    )
    for district_id in unique_ids:
        db.add(
            EditorDistrictAssignment(
                user_id=target_user.id,
                district_id=district_id,
                assigned_by=actor.id,
            )
        )

    db.add(
        Notification(
            user_id=target_user.id,
            type="districts_assigned",
            title="Editorial district assignments updated",
            message=f"Assigned district IDs updated to {unique_ids} by actor {actor.id}.",
        )
    )
    await db.commit()
    await db.refresh(target_user)

    logger.info(
        "DISTRICT_ASSIGN_AUDIT actor_id=%s target_id=%s districts=%s",
        actor.id,
        target_user.id,
        unique_ids,
    )
    return await _build_admin_user_out(db, target_user)
