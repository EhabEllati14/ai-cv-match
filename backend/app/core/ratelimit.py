"""In-process sliding-window rate limiter (spec 05 §1).

The MVP runs one backend instance, so in-memory state is correct and avoids a Redis
dependency. The `RateLimiter` interface allows swapping in a shared store later.
"""

import asyncio
import math
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from app.core.errors import RateLimited


@dataclass(frozen=True)
class Limit:
    max_requests: int
    window_s: float


# Spec 05 §1
ANALYSES_PER_SESSION = Limit(5, 3600)
ANALYSES_PER_IP = Limit(10, 3600)
GENERATIONS_PER_SESSION = Limit(10, 3600)
DOWNLOADS_PER_SESSION = Limit(60, 3600)
DEFAULT_PER_SESSION = Limit(120, 60)
SESSIONS_PER_IP = Limit(30, 3600)


class RateLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic, max_keys: int = 100_000) -> None:
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = asyncio.Lock()
        self._max_keys = max_keys

    async def hit(self, key: str, limit: Limit) -> None:
        """Record one request for `key`; raise RateLimited (with retry_after) when over the limit."""
        now = self._clock()
        async with self._lock:
            window = self._hits.get(key)
            if window is None:
                if len(self._hits) >= self._max_keys:
                    self._evict(now)
                window = self._hits[key] = deque()
            while window and window[0] <= now - limit.window_s:
                window.popleft()
            if len(window) >= limit.max_requests:
                retry_after = max(1, math.ceil(window[0] + limit.window_s - now))
                raise RateLimited(details={"retry_after": retry_after})
            window.append(now)

    def _evict(self, now: float, horizon_s: float = 3600) -> None:
        for k in [k for k, w in self._hits.items() if not w or w[-1] <= now - horizon_s]:
            del self._hits[k]

    def reset(self) -> None:
        self._hits.clear()
