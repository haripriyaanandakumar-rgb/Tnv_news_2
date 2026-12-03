"""Administrative user management, RBAC role escalation, and editor district endpoints."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_admin
from app.db.session import get_db
from app.models.enums import UserRole
from app.models.user import User
from app.schemas.common import ErrorResponse
from app.schemas.user import (
    AdminDistrictAssignmentRequest,
    AdminRoleUpdateRequest,
    AdminStatusUpdateRequest,
    AdminUserListResponse,
    AdminUserOut,
)
from app.services import admin_user_service

router = APIRouter(prefix="/admin/users", tags=["Admin - Users & RBAC"])


@router.get(
    "",
    response_model=AdminUserListResponse,
    summary="List platform users",
    responses={403: {"model": ErrorResponse, "description": "Admin role required"}},
)
async def list_users(
    role: UserRole | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
    is_active: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
    _: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminUserListResponse:
    """List and filter platform accounts (`admin` and `super_admin` only)."""
    return await admin_user_service.list_users(
        db,
        role=role,
        search=search,
        is_active=is_active,
        page=page,
        limit=limit,
    )


@router.patch(
    "/{user_id}/role",
    response_model=AdminUserOut,
    summary="Update a user's RBAC role",
    responses={
        400: {"model": ErrorResponse, "description": "Invalid role transition"},
        403: {"model": ErrorResponse, "description": "Insufficient privileges"},
        404: {"model": ErrorResponse, "description": "User not found"},
    },
)
async def update_user_role(
    user_id: UUID,
    payload: AdminRoleUpdateRequest,
    actor: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminUserOut:
    """Promote/demote user roles. Only `super_admin` may grant or revoke `admin`/`super_admin`."""
    return await admin_user_service.update_user_role(
        db,
        actor=actor,
        target_user_id=user_id,
        payload=payload,
    )


@router.patch(
    "/{user_id}/status",
    response_model=AdminUserOut,
    summary="Activate or deactivate a user account",
    responses={
        403: {"model": ErrorResponse, "description": "Insufficient privileges"},
        404: {"model": ErrorResponse, "description": "User not found"},
    },
)
async def update_user_status(
    user_id: UUID,
    payload: AdminStatusUpdateRequest,
    actor: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminUserOut:
    """Toggle `is_active` for a user account without deleting historical content."""
    return await admin_user_service.update_user_status(
        db,
        actor=actor,
        target_user_id=user_id,
        payload=payload,
    )


@router.put(
    "/{user_id}/districts",
    response_model=AdminUserOut,
    summary="Assign Tamil Nadu districts to an editor",
    responses={
        400: {"model": ErrorResponse, "description": "Target user is not an editor"},
        403: {"model": ErrorResponse, "description": "Forbidden self-assignment or insufficient privileges"},
        404: {"model": ErrorResponse, "description": "User or district not found"},
    },
)
async def assign_editor_districts(
    user_id: UUID,
    payload: AdminDistrictAssignmentRequest,
    actor: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminUserOut:
    """Replace the districts assigned to an `editor` user."""
    return await admin_user_service.assign_editor_districts(
        db,
        actor=actor,
        target_user_id=user_id,
        payload=payload,
    )
