"""Production-readiness tests for JWT validation, CORS, proxy IP spoofing, and SMTP-disabled safety."""

from unittest.mock import patch

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from starlette.requests import Request

from app.api.deps import get_client_ip
from app.core.config import Settings, get_settings
from app.models.subscription import EmailJob


def _make_request(*, client_host: str | None, x_forwarded_for: str | None = None) -> Request:
    headers = []
    if x_forwarded_for is not None:
        headers.append((b"x-forwarded-for", x_forwarded_for.encode("latin-1")))
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": headers,
        "client": (client_host, 12345) if client_host else None,
    }
    return Request(scope)


def test_production_secret_and_cors_validation():
    # Development still allows default config safely
    dev = Settings(_env_file=None, APP_ENV="development", DEBUG=True)
    assert dev.APP_ENV == "development"

    # Production rejects template/placeholder secret even if >= 32 chars
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            APP_ENV="production",
            DEBUG=False,
            JWT_SECRET_KEY="replace-with-a-long-random-secret-at-least-32-chars",
        )

    # Staging also rejects weak/low-entropy secret
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            APP_ENV="staging",
            DEBUG=False,
            JWT_SECRET_KEY="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        )

    # Production rejects wildcard CORS origin
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            APP_ENV="production",
            DEBUG=False,
            JWT_SECRET_KEY="R9#kL2pQ8!mZ4xV7wN1cB5tY6uH3jF0sD9eA2gW",
            CORS_ORIGINS=["*"],
        )

    # Production accepts strong high-entropy secret and explicit origin
    prod = Settings(
        _env_file=None,
        APP_ENV="production",
        DEBUG=False,
        JWT_SECRET_KEY="R9#kL2pQ8!mZ4xV7wN1cB5tY6uH3jF0sD9eA2gW",
        CORS_ORIGINS=["https://news.example.org"],
    )
    assert prod.APP_ENV == "production"

    # Wildcard TRUSTED_PROXY_HOSTS='*' is always rejected
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            TRUSTED_PROXY_HOSTS="*",
        )

    # Enabling TRUST_PROXY_HEADERS in production with an empty proxy host list is rejected
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            APP_ENV="production",
            DEBUG=False,
            JWT_SECRET_KEY="R9#kL2pQ8!mZ4xV7wN1cB5tY6uH3jF0sD9eA2gW",
            CORS_ORIGINS=["https://tnv-news.haripriyaanand24.workers.dev"],
            TRUST_PROXY_HEADERS=True,
            TRUSTED_PROXY_HOSTS=[],
        )

    # Render-style single origin, trailing slash, disabled proxy forwarding, and Supabase pooler URI normalization
    render_like = Settings(
        _env_file=None,
        APP_ENV="production",
        DEBUG=False,
        JWT_SECRET_KEY="R9#kL2pQ8!mZ4xV7wN1cB5tY6uH3jF0sD9eA2gW",
        CORS_ORIGINS="https://tnv-news.haripriyaanand24.workers.dev/",
        TRUST_PROXY_HEADERS=False,
        TRUSTED_PROXY_HOSTS='["127.0.0.1","::1"]',
        DATABASE_URL="postgresql://user:pass@aws-0-ap-south-1.pooler.supabase.com:6543/postgres",
        DATABASE_URL_SYNC="postgres://user:pass@aws-0-ap-south-1.pooler.supabase.com:5432/postgres",
    )
    assert render_like.CORS_ORIGINS == ["https://tnv-news.haripriyaanand24.workers.dev"]
    assert render_like.TRUST_PROXY_HEADERS is False
    assert render_like.TRUSTED_PROXY_HOSTS == ["127.0.0.1", "::1"]
    assert render_like.DATABASE_URL.startswith("postgresql+asyncpg://")
    assert render_like.DATABASE_URL_SYNC.startswith("postgresql+psycopg://")


def test_proxy_forwarded_for_ignored_unless_trusted():
    settings = get_settings()

    # Default (TRUST_PROXY_HEADERS=False): ignore client-supplied X-Forwarded-For spoofing
    with patch.object(settings, "TRUST_PROXY_HEADERS", False):
        req = _make_request(client_host="198.51.100.10", x_forwarded_for="203.0.113.99")
        assert get_client_ip(req) == "198.51.100.10"

    # Even if runtime state contains '*', wildcard proxy trust is rejected and X-Forwarded-For is ignored
    with (
        patch.object(settings, "TRUST_PROXY_HEADERS", True),
        patch.object(settings, "TRUSTED_PROXY_HOSTS", ["*"]),
    ):
        req_wildcard = _make_request(
            client_host="198.51.100.10",
            x_forwarded_for="203.0.113.99",
        )
        assert get_client_ip(req_wildcard) == "198.51.100.10"

    # Untrusted peer host even when TRUST_PROXY_HEADERS=True: ignore X-Forwarded-For
    with (
        patch.object(settings, "TRUST_PROXY_HEADERS", True),
        patch.object(settings, "TRUSTED_PROXY_HOSTS", ["127.0.0.1", "::1"]),
    ):
        req_untrusted = _make_request(
            client_host="198.51.100.10",
            x_forwarded_for="203.0.113.99",
        )
        assert get_client_ip(req_untrusted) == "198.51.100.10"

        # Trusted local reverse proxy: use right-most untrusted hop (prevents client prepend spoofing)
        req_trusted = _make_request(
            client_host="127.0.0.1",
            x_forwarded_for="10.0.0.1, 203.0.113.77, 127.0.0.1",
        )
        assert get_client_ip(req_trusted) == "203.0.113.77"


@pytest.mark.asyncio
async def test_smtp_disabled_does_not_claim_email_sent(client, db_session):
    settings = get_settings()
    with patch.object(settings, "SMTP_ENABLED", False):
        resp = await client.post(
            "/api/v1/newsletter/subscribe",
            json={"email": "smtp_off_qa@example.com", "consent": True},
        )
        assert resp.status_code == 202
        body = resp.json()
        assert body["status"] == "email_delivery_disabled"
        assert "has been sent" not in body["message"].lower()

        job = await db_session.scalar(
            select(EmailJob).where(EmailJob.recipient_email == "smtp_off_qa@example.com")
        )
        assert job is not None
        assert job.status == "skipped"
