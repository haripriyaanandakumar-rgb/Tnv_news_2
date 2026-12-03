"""Reusable FastAPI authentication, RBAC, and editor district-scoping dependencies."""

from collections.abc import Callable
from uuid import UUID

from fastapi import Depends, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AppException
from app.core.security import decode_token
from app.db.session import get_db
from app.models.enums import UserRole
from app.models.taxonomy import EditorDistrictAssignment
from app.models.user import User

bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Authenticate the Bearer access JWT and verify the account is active."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AppException(
            message="Authentication credentials were not provided.",
            status_code=status.HTTP_401_UNAUTHORIZED,
            error_code="not_authenticated",
        )

    claims = decode_token(credentials.credentials, expected_type="access")
    user_id = UUID(str(claims["sub"]))

    user = await db.scalar(select(User).where(User.id == user_id))
    if user is None:
        raise AppException(
            message="Authenticated user account was not found.",
            status_code=status.HTTP_401_UNAUTHORIZED,
            error_code="invalid_token",
        )

    if not user.is_active or user.is_anonymized:
        raise AppException(
            message="This account is inactive or deactivated.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="account_inactive",
        )

    return user


async def get_optional_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User | None:
    """Return the authenticated User if a Bearer token is sent, otherwise None."""
    if credentials is None:
        return None
    return await get_current_user(credentials=credentials, db=db)


def require_roles(*allowed_roles: UserRole) -> Callable[..., User]:
    """Dependency factory enforcing that the authenticated user has one of allowed_roles."""

    async def _role_dependency(
        current_user: User = Depends(get_current_user),
    ) -> User:
        if current_user.role not in allowed_roles:
            raise AppException(
                message="You do not have permission to perform this action.",
                status_code=status.HTTP_403_FORBIDDEN,
                error_code="insufficient_permissions",
            )
        return current_user

    return _role_dependency


require_reader = require_roles(
    UserRole.READER,
    UserRole.VOLUNTEER,
    UserRole.EDITOR,
    UserRole.ADMIN,
    UserRole.SUPER_ADMIN,
)
require_volunteer = require_roles(
    UserRole.VOLUNTEER,
    UserRole.EDITOR,
    UserRole.ADMIN,
    UserRole.SUPER_ADMIN,
)
require_editor = require_roles(
    UserRole.EDITOR,
    UserRole.ADMIN,
    UserRole.SUPER_ADMIN,
)
require_admin = require_roles(
    UserRole.ADMIN,
    UserRole.SUPER_ADMIN,
)
require_super_admin = require_roles(UserRole.SUPER_ADMIN)


async def get_editor_assigned_district_ids(
    db: AsyncSession,
    user_id: UUID,
) -> set[int]:
    """Fetch the set of Tamil Nadu district IDs assigned to an editor."""
    rows = (
        await db.execute(
            select(EditorDistrictAssignment.district_id).where(
                EditorDistrictAssignment.user_id == user_id
            )
        )
    ).scalars().all()
    return set(rows)


async def ensure_district_access(
    db: AsyncSession,
    user: User,
    district_id: int,
) -> None:
    """Verify the user can moderate/access the specified district."""
    if user.role in (UserRole.ADMIN, UserRole.SUPER_ADMIN):
        return

    if user.role == UserRole.EDITOR:
        assigned_ids = await get_editor_assigned_district_ids(db, user.id)
        if district_id not in assigned_ids:
            raise AppException(
                message="You are not assigned to review content for this district.",
                status_code=status.HTTP_403_FORBIDDEN,
                error_code="district_access_denied",
            )
        return

    raise AppException(
        message="You do not have editorial district permissions.",
        status_code=status.HTTP_403_FORBIDDEN,
        error_code="insufficient_permissions",
    )


def require_district_access(param_name: str = "district_id") -> Callable[..., User]:
    """Dependency factory verifying editor/admin access for a route's district_id param."""

    async def _district_dependency(
        request: Request,
        current_user: User = Depends(require_editor),
        db: AsyncSession = Depends(get_db),
    ) -> User:
        raw_value = request.path_params.get(param_name) or request.query_params.get(
            param_name
        )
        if raw_value is None:
            raise AppException(
                message=f"Missing required district parameter '{param_name}'.",
                status_code=status.HTTP_400_BAD_REQUEST,
                error_code="missing_district_id",
            )
        try:
            district_id = int(raw_value)
        except (TypeError, ValueError) as exc:
            raise AppException(
                message=f"Invalid district identifier '{raw_value}'.",
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                error_code="invalid_district_id",
            ) from exc

        await ensure_district_access(db, current_user, district_id)
        return current_user

    return _district_dependency


def get_client_ip(request: Request) -> str:
    """Extract client IP safely, trusting X-Forwarded-For only from explicitly configured proxies."""
    peer_host = request.client.host if request.client and request.client.host else "unknown"
    settings = get_settings()
    if not settings.TRUST_PROXY_HEADERS:
        return peer_host

    trusted_hosts = {
        h.strip() for h in settings.TRUSTED_PROXY_HOSTS if h.strip() and h.strip() != "*"
    }
    if not trusted_hosts or peer_host not in trusted_hosts:
        return peer_host

    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        hops = [part.strip() for part in forwarded_for.split(",") if part.strip()]
        # Walk right-to-left skipping known trusted proxy hops so client-prepended values cannot spoof.
        for hop in reversed(hops):
            if hop not in trusted_hosts:
                return hop
        if hops:
            return hops[0]
    return peer_host
