"""In-memory sliding-window rate limiters for login brute-force and public newsletter endpoints."""

import threading
import time
from collections import defaultdict, deque

from fastapi import status

from app.core.config import get_settings
from app.core.exceptions import AppException


class SlidingWindowRateLimiter:
    """Thread-safe sliding-window attempt tracker without external dependencies."""

    def __init__(self) -> None:
        self._attempts: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float, window_seconds: int) -> deque[float]:
        bucket = self._attempts[key]
        cutoff = now - window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        return bucket

    def check_allowed(
        self,
        key: str,
        *,
        max_attempts: int,
        window_seconds: int,
        error_message: str,
        error_code: str,
    ) -> None:
        """Raise 429 Too Many Requests when attempts within the window reach max_attempts."""
        now = time.monotonic()
        with self._lock:
            bucket = self._prune(key, now, window_seconds)
            if len(bucket) >= max_attempts:
                raise AppException(
                    message=error_message,
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    error_code=error_code,
                )

    def record(self, key: str, *, window_seconds: int) -> None:
        """Record an attempt timestamp inside the active window."""
        now = time.monotonic()
        with self._lock:
            bucket = self._prune(key, now, window_seconds)
            bucket.append(now)

    def check_and_record(
        self,
        key: str,
        *,
        max_attempts: int,
        window_seconds: int,
        error_message: str,
        error_code: str,
    ) -> None:
        """Atomically enforce the rate limit and record the current request."""
        now = time.monotonic()
        with self._lock:
            bucket = self._prune(key, now, window_seconds)
            if len(bucket) >= max_attempts:
                raise AppException(
                    message=error_message,
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    error_code=error_code,
                )
            bucket.append(now)

    def reset(self, key: str) -> None:
        """Remove tracked attempts for a single key."""
        with self._lock:
            self._attempts.pop(key, None)

    def clear_all(self) -> None:
        """Reset all tracked attempts (useful for isolated tests)."""
        with self._lock:
            self._attempts.clear()


class LoginRateLimiter(SlidingWindowRateLimiter):
    """Tracks failed login attempts per (client_ip, email)."""

    @staticmethod
    def _make_key(client_ip: str, email: str) -> str:
        return f"login:{client_ip}:{email.strip().lower()}"

    def check_allowed(self, client_ip: str, email: str) -> None:  # type: ignore[override]
        settings = get_settings()
        super().check_allowed(
            self._make_key(client_ip, email),
            max_attempts=settings.LOGIN_MAX_ATTEMPTS,
            window_seconds=settings.LOGIN_LOCKOUT_SECONDS,
            error_message=(
                "Too many failed login attempts. "
                "Please wait a few minutes before trying again."
            ),
            error_code="too_many_login_attempts",
        )

    def record_failure(self, client_ip: str, email: str) -> None:
        settings = get_settings()
        super().record(
            self._make_key(client_ip, email),
            window_seconds=settings.LOGIN_LOCKOUT_SECONDS,
        )

    def reset(self, client_ip: str, email: str) -> None:  # type: ignore[override]
        super().reset(self._make_key(client_ip, email))


class NewsletterRateLimiter(SlidingWindowRateLimiter):
    """Rate-limits public newsletter subscription requests per client IP."""

    def check_and_record_ip(self, client_ip: str) -> None:
        settings = get_settings()
        super().check_and_record(
            f"newsletter:{client_ip}",
            max_attempts=settings.NEWSLETTER_RATE_LIMIT_MAX_ATTEMPTS,
            window_seconds=settings.NEWSLETTER_RATE_LIMIT_WINDOW_SECONDS,
            error_message=(
                "Too many newsletter subscription requests. "
                "Please wait a few minutes before trying again."
            ),
            error_code="too_many_newsletter_requests",
        )


login_rate_limiter = LoginRateLimiter()
newsletter_rate_limiter = NewsletterRateLimiter()
