"""Authentication request and response schemas."""

import re
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from app.models.enums import UserRole


def _validate_password_strength(value: str) -> str:
    """Enforce baseline password complexity (letters + digits, 8+ chars)."""
    if len(value) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    if not re.search(r"[A-Za-z]", value):
        raise ValueError("Password must include at least one letter.")
    if not re.search(r"\d", value):
        raise ValueError("Password must include at least one number.")
    return value


class RegisterRequest(BaseModel):
    """Public reader registration payload (client cannot specify role)."""

    full_name: str = Field(..., min_length=2, max_length=120, examples=["Kavitha Raj"])
    email: EmailStr = Field(..., examples=["kavitha@example.com"])
    password: str = Field(..., min_length=8, max_length=128, examples=["SecurePass123"])
    preferred_district_id: int | None = Field(default=None, ge=1, examples=[3])
    bio: str | None = Field(default=None, max_length=500)

    @field_validator("full_name")
    @classmethod
    def clean_full_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Full name must contain at least 2 non-space characters.")
        return cleaned

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().lower()

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        return _validate_password_strength(value)


class LoginRequest(BaseModel):
    """User login credentials."""

    email: EmailStr = Field(..., examples=["kavitha@example.com"])
    password: str = Field(..., min_length=1, max_length=128, examples=["SecurePass123"])

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().lower()


class RefreshTokenRequest(BaseModel):
    """Refresh token rotation request."""

    refresh_token: str = Field(..., min_length=10)


class LogoutRequest(BaseModel):
    """Logout request revoking the active refresh token."""

    refresh_token: str = Field(..., min_length=10)


class ChangePasswordRequest(BaseModel):
    """Authenticated password update payload."""

    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)

    @field_validator("new_password")
    @classmethod
    def validate_new_password(cls, value: str) -> str:
        return _validate_password_strength(value)

    @model_validator(mode="after")
    def ensure_different_password(self) -> "ChangePasswordRequest":
        if self.new_password == self.current_password:
            raise ValueError("New password must be different from your current password.")
        return self


class UserOut(BaseModel):
    """Safe public/session user representation (never exposes password or token hashes)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    full_name: str
    email: EmailStr
    role: UserRole
    avatar_url: str | None = None
    bio: str | None = None
    preferred_district_id: int | None = None
    is_active: bool
    assigned_district_ids: list[int] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class TokenResponse(BaseModel):
    """Access and rotated refresh token pair."""

    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class AuthResponse(TokenResponse):
    """Authenticated user payload returned after registration or login."""

    user: UserOut
