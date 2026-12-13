"""Per-visitor request limits (sliding window, in memory).

In memory on purpose: one API process serves the deployment, and a restart only resets the
windows. Running several API processes would give each its own window (a looser limit),
which is acceptable for abuse protection; the daily demo budget is enforced in Postgres.
"""

from __future__ import annotations

import hmac
import ipaddress
import time
from collections import deque
from collections.abc import Callable

from fastapi import Request

_MAX_KEYS = 50_000  # forget idle visitors before memory becomes a concern


class RateLimiter:
    def __init__(
        self, limit: int, window_s: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.limit = limit
        self.window_s = window_s
        self.clock = clock
        self._hits: dict[str, deque[float]] = {}

    def hit(self, key: str) -> float | None:
        """Record one request. Returns None if allowed, else seconds until a slot frees up."""
        now = self.clock()
        hits = self._hits.setdefault(key, deque())
        while hits and hits[0] <= now - self.window_s:
            hits.popleft()
        if len(hits) >= self.limit:
            return max(hits[0] + self.window_s - now, 1.0)
        hits.append(now)
        if len(self._hits) > _MAX_KEYS:
            self._prune(now)
        return None

    def _prune(self, now: float) -> None:
        for key in [k for k, v in self._hits.items() if not v or v[-1] <= now - self.window_s]:
            del self._hits[key]


# Set by the web app's proxy (apps/web/src/proxy.ts). The address is trusted only alongside the
# shared secret: the API is reachable directly, and anyone can send an address header.
PROXY_SECRET_HEADER = "X-OnboardFlow-Proxy-Secret"  # noqa: S105 - a header name, not a secret
CLIENT_IP_HEADER = "X-OnboardFlow-Client-IP"


def client_ip(request: Request) -> str:
    """The visitor's address, for per-visitor limits.

    Requests through the web app all come from the web server, so it forwards the visitor's
    address with a shared secret. Anything else is limited by its own connection address
    (behind a reverse proxy on the API host, run uvicorn with --proxy-headers so that is the
    real client).
    """
    own = request.client.host if request.client else "unknown"
    secret = request.app.state.settings.proxy_secret
    sent = request.headers.get(PROXY_SECRET_HEADER)
    if secret is None or sent is None:
        return own
    if not hmac.compare_digest(sent.encode(), secret.get_secret_value().encode()):
        return own
    claimed = request.headers.get(CLIENT_IP_HEADER, "").strip()
    try:
        return str(ipaddress.ip_address(claimed))
    except ValueError:
        return own
