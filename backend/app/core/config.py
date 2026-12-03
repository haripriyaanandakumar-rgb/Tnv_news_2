"""Application configuration loaded safely from environment variables."""

import json
from functools import lru_cache
from typing import Annotated, Any, Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Centralized, validated backend configuration."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application metadata
    APP_NAME: str = "TNV News API"
    APP_VERSION: str = "1.0.0"
    APP_ENV: Literal["development", "staging", "production"] = "development"
    DEBUG: bool = True
    LOG_LEVEL: str = "INFO"
    API_V1_PREFIX: str = "/api/v1"
    CORS_ORIGINS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )
    TRUST_PROXY_HEADERS: bool = False
    TRUSTED_PROXY_HOSTS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["127.0.0.1", "::1", "testclient"]
    )

    @field_validator("CORS_ORIGINS", "TRUSTED_PROXY_HOSTS", mode="before")
    @classmethod
    def parse_string_list(cls, value: Any) -> list[str]:
        """Accept either JSON array strings or comma-separated host/origin lists."""
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith("["):
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    return [str(item).strip().rstrip("/") for item in parsed if str(item).strip()]
            return [item.strip().rstrip("/") for item in raw.split(",") if item.strip()]
        if isinstance(value, list):
            return [str(item).strip().rstrip("/") for item in value if str(item).strip()]
        return []

    @field_validator("TRUSTED_PROXY_HOSTS", mode="after")
    @classmethod
    def reject_wildcard_trusted_proxies(cls, value: list[str]) -> list[str]:
        """Never allow wildcard '*' in TRUSTED_PROXY_HOSTS."""
        if any(host == "*" for host in value):
            raise ValueError(
                "TRUSTED_PROXY_HOSTS cannot contain wildcard '*'. "
                "Configure explicit proxy hosts or keep TRUST_PROXY_HEADERS=false."
            )
        return value

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def normalize_async_database_url(cls, value: Any) -> Any:
        """Ensure postgres:// or postgresql:// URIs default cleanly to asyncpg."""
        if isinstance(value, str):
            trimmed = value.strip()
            if trimmed.startswith("postgres://"):
                return "postgresql+asyncpg://" + trimmed[len("postgres://") :]
            if trimmed.startswith("postgresql://"):
                return "postgresql+asyncpg://" + trimmed[len("postgresql://") :]
            return trimmed
        return value

    @field_validator("DATABASE_URL_SYNC", mode="before")
    @classmethod
    def normalize_sync_database_url(cls, value: Any) -> Any:
        """Ensure postgres:// or postgresql:// sync URIs default cleanly to psycopg."""
        if isinstance(value, str):
            trimmed = value.strip()
            if trimmed.startswith("postgres://"):
                return "postgresql+psycopg://" + trimmed[len("postgres://") :]
            if trimmed.startswith("postgresql://"):
                return "postgresql+psycopg://" + trimmed[len("postgresql://") :]
            return trimmed
        return value

    # Database (configured in Step 2)
    DATABASE_URL: str | None = None
    DATABASE_URL_SYNC: str | None = None
    TEST_DATABASE_URL: str | None = None

    # JWT authentication (configured in Step 3)
    JWT_SECRET_KEY: SecretStr = SecretStr("dev-only-insecure-secret-change-in-env")
    JWT_ALGORITHM: str = "HS256"
    JWT_ISSUER: str = "tnv-news-api"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # Login brute-force protection
    LOGIN_MAX_ATTEMPTS: int = 5
    LOGIN_LOCKOUT_SECONDS: int = 300

    # Supabase Storage (strictly backend-only)
    SUPABASE_URL: str | None = None
    SUPABASE_SERVICE_ROLE_KEY: SecretStr | None = None
    SUPABASE_MEDIA_BUCKET: str = Field(
        default="tnv-media",
        validation_alias=AliasChoices("SUPABASE_MEDIA_BUCKET", "SUPABASE_STORAGE_BUCKET"),
    )
    SUPABASE_MEDIA_BUCKET_PUBLIC: bool = False
    SUPABASE_EPAPER_BUCKET: str = "tnv-epaper"
    SUPABASE_EPAPER_BUCKET_PUBLIC: bool = False
    SUPABASE_SIGNED_URL_EXPIRES_SECONDS: int = 3600

    # Media upload limits
    MAX_IMAGE_SIZE_MB: int = 5
    MAX_VIDEO_SIZE_MB: int = 50
    MAX_EPAPER_PDF_SIZE_MB: int = 50

    # Analytics & deduplication
    VIEW_DEDUP_WINDOW_MINUTES: int = 15
    MAX_READ_SECONDS_PER_PING: int = 3600

    # SMTP notifications
    SMTP_ENABLED: bool = False
    SMTP_HOST: str | None = None
    SMTP_PORT: int = 587
    SMTP_USERNAME: str | None = None
    SMTP_PASSWORD: SecretStr | None = None
    SMTP_FROM_EMAIL: str = "noreply@tnvnews.org"
    SMTP_FROM_NAME: str = "TNV News"
    SMTP_USE_TLS: bool = True
    SMTP_TIMEOUT_SECONDS: int = 10
    EMAIL_MAX_RETRIES: int = 3
    EMAIL_RETRY_BASE_DELAY_SECONDS: int = 5
    EMAIL_RETRY_MAX_DELAY_SECONDS: int = 300

    # Public/API URLs & newsletter rate limiting
    API_BASE_URL: str = "http://localhost:8000"
    PUBLIC_BASE_URL: str = "http://localhost:5173"
    NEWSLETTER_RATE_LIMIT_MAX_ATTEMPTS: int = 5
    NEWSLETTER_RATE_LIMIT_WINDOW_SECONDS: int = 300

    # Seed admin credentials
    SEED_ADMIN_NAME: str = "TNV Super Admin"
    SEED_ADMIN_EMAIL: str = "admin@tnvnews.org"
    SEED_ADMIN_PASSWORD: SecretStr | None = None

    @model_validator(mode="after")
    def validate_production_secrets(self) -> "Settings":
        """Reject placeholder, default, weak, or predictable secrets outside development."""
        if self.APP_ENV in ("staging", "production"):
            secret = self.JWT_SECRET_KEY.get_secret_value().strip()
            lowered = secret.lower()
            forbidden_markers = (
                "replace-with",
                "dev-only",
                "change-in-env",
                "changeme",
                "your-secret",
                "placeholder",
                "default-secret",
                "example-secret",
                "secret-key",
            )
            if (
                len(secret) < 32
                or len(set(secret)) < 10
                or any(marker in lowered for marker in forbidden_markers)
            ):
                raise ValueError(
                    "JWT_SECRET_KEY must be a non-placeholder random secret with at least 32 characters outside development."
                )
            if any(origin.strip() == "*" for origin in self.CORS_ORIGINS):
                raise ValueError(
                    "CORS_ORIGINS cannot contain wildcard '*' when allow_credentials=True in staging/production."
                )
            if self.TRUST_PROXY_HEADERS and not self.TRUSTED_PROXY_HOSTS:
                raise ValueError(
                    "TRUSTED_PROXY_HOSTS must list explicit proxy hosts when TRUST_PROXY_HEADERS is enabled."
                )
            if self.APP_ENV == "production" and self.DEBUG:
                raise ValueError("DEBUG must be false in production.")
        return self

    @property
    def max_image_size_bytes(self) -> int:
        return self.MAX_IMAGE_SIZE_MB * 1024 * 1024

    @property
    def max_video_size_bytes(self) -> int:
        return self.MAX_VIDEO_SIZE_MB * 1024 * 1024

    @property
    def max_epaper_pdf_size_bytes(self) -> int:
        return self.MAX_EPAPER_PDF_SIZE_MB * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance so .env is parsed only once."""
    return Settings()
