"""Per-visitor request limits (sliding window, in memory).

In memory on purpose: one API process serves the deployment, and a restart only resets the
windows. Running several API processes would give each its own window (a looser limit),
which is acceptable for abuse protection; the daily demo budget is enforced in Postgres.
"""

from __future__ import annotations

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


def client_ip(request: Request) -> str:
    """The visitor's address. Behind a reverse proxy, run uvicorn with --proxy-headers (and
    --forwarded-allow-ips) so this is the real client, not the proxy."""
    return request.client.host if request.client else "unknown"
