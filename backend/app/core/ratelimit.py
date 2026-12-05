"""Per-client rate limiting for sensitive endpoints (sign-in, session refresh).

The per-account lockout (auth service) stops guessing one password; this limit stops one
client from trying many accounts (password spraying) or hammering the refresh endpoint.

Sliding one-minute window kept in process memory: no new infrastructure. With several API
worker processes each process counts separately, so the effective limit is
`limit x workers`; put a limit at the reverse proxy as well in production (see the project
guide). The client address comes from `request.client`, which uvicorn sets from
X-Forwarded-For only when started with `--proxy-headers --forwarded-allow-ips=<proxy>`.
"""

import threading
import time
from collections import deque
from collections.abc import Callable

from fastapi import Request

from app.core.config import get_settings
from app.services.errors import TooManyRequests

WINDOW_SECONDS = 60.0


class SlidingWindowLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, now: float | None = None) -> int:
        """Record one attempt. Returns 0 if allowed, else seconds until the next is allowed."""
        now = time.monotonic() if now is None else now
        with self._lock:
            q = self._hits.setdefault(key, deque())
            while q and now - q[0] >= WINDOW_SECONDS:
                q.popleft()
            if len(q) >= limit:
                return int(WINDOW_SECONDS - (now - q[0])) + 1
            q.append(now)
            if len(self._hits) > 50_000:  # bound memory under a flood of distinct addresses
                for k in [
                    k for k, v in self._hits.items() if not v or now - v[-1] >= WINDOW_SECONDS
                ]:
                    del self._hits[k]
            return 0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = SlidingWindowLimiter()


def rate_limit(name: str, per_minute: Callable[[], int]) -> Callable[[Request], None]:
    """FastAPI dependency limiting `name` to `per_minute()` requests per client address."""

    def dep(request: Request) -> None:
        client = request.client.host if request.client else "unknown"
        wait = limiter.hit(f"{name}:{client}", per_minute())
        if wait:
            raise TooManyRequests(
                "Too many attempts from this device. Please wait and try again.", retry_after=wait
            )

    return dep


login_limit = rate_limit("login", lambda: get_settings().login_rate_limit_per_minute)
refresh_limit = rate_limit("refresh", lambda: get_settings().refresh_rate_limit_per_minute)
