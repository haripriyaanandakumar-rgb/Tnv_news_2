"""Authentication endpoints: register, login, refresh, logout, me, and change-password."""

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_client_ip, get_current_user
from app.db.session import get_db
from app.models.user import User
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
from app.schemas.common import ErrorResponse, MessageResponse
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post(
    "/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new reader account",
    responses={
        404: {"model": ErrorResponse, "description": "Preferred district not found"},
        409: {"model": ErrorResponse, "description": "Email already registered"},
    },
)
async def register(
    payload: RegisterRequest,
    db: AsyncSession = Depends(get_db),
) -> AuthResponse:
    """Create a new user with the default `reader` role and issue JWT access/refresh tokens."""
    return await auth_service.register_user(db, payload)


@router.post(
    "/login",
    response_model=AuthResponse,
    summary="Authenticate user and issue JWT tokens",
    responses={
        401: {"model": ErrorResponse, "description": "Invalid credentials"},
        403: {"model": ErrorResponse, "description": "Account inactive or deactivated"},
        429: {"model": ErrorResponse, "description": "Too many failed login attempts"},
    },
)
async def login(
    payload: LoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> AuthResponse:
    """Verify email and password, enforce brute-force lockout, and return JWT tokens."""
    return await auth_service.authenticate_user(db, payload, get_client_ip(request))


@router.post(
    "/refresh",
    response_model=TokenResponse,
    summary="Rotate refresh token and issue a new access token",
    responses={
        401: {"model": ErrorResponse, "description": "Invalid, expired, or reused refresh token"},
        403: {"model": ErrorResponse, "description": "Account inactive"},
    },
)
async def refresh(
    payload: RefreshTokenRequest,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    """Validate refresh token, rotate it, and revoke all user sessions if reuse is detected."""
    return await auth_service.refresh_access_token(db, payload)


@router.post(
    "/logout",
    response_model=MessageResponse,
    summary="Log out and revoke refresh token",
    responses={
        401: {"model": ErrorResponse, "description": "Invalid authentication or refresh token"},
        403: {"model": ErrorResponse, "description": "Cannot revoke another user's token"},
    },
)
async def logout(
    payload: LogoutRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    """Revoke the supplied refresh token belonging to the authenticated user."""
    return await auth_service.logout_user(db, payload, current_user)


@router.get(
    "/me",
    response_model=UserOut,
    summary="Get current authenticated user profile",
    responses={
        401: {"model": ErrorResponse, "description": "Missing or invalid access token"},
        403: {"model": ErrorResponse, "description": "Account inactive"},
    },
)
async def get_me(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UserOut:
    """Return the authenticated user's safe profile, role, and assigned editor districts."""
    return await auth_service.build_user_out(db, current_user)


@router.post(
    "/change-password",
    response_model=MessageResponse,
    summary="Change authenticated user's password",
    responses={
        401: {"model": ErrorResponse, "description": "Incorrect current password"},
    },
)
async def change_password(
    payload: ChangePasswordRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    """Update password after verifying current password and revoke active refresh sessions."""
    return await auth_service.change_password(db, current_user, payload)
