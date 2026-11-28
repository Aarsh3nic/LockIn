"""Per-user token-bucket rate limiter for the booking endpoint (stability measure, Ch. 12).

Each user has a bucket of `burst` tokens that refills at `per_minute / 60` tokens per second.
A booking request takes one token; an empty bucket gives 429 + Retry-After. This stops one
client (a buggy retry loop, a script) from hammering the contended resource, while normal
use (a few clicks) never notices it.

Limitation: state is in-process memory, so each API replica limits independently. With
several replicas the buckets would move to a shared store (e.g. Redis).
"""
import math
import threading
import time
from typing import Callable

from fastapi import Depends, Request

from .auth import current_user_id


class RateLimited(Exception):
    def __init__(self, retry_after: int):
        super().__init__(f"Too many booking requests; retry in {retry_after}s")
        self.retry_after = retry_after


class TokenBucketLimiter:
    MAX_KEYS = 10_000   # bound memory: forget idle users when the table gets large

    def __init__(self, per_minute: float, burst: int, clock: Callable[[], float] = time.monotonic):
        self.rate = per_minute / 60.0
        self.burst = burst
        self._clock = clock
        self._buckets: dict[str, tuple[float, float]] = {}   # key -> (tokens, last refill time)
        self._lock = threading.Lock()

    def acquire(self, key: str) -> float:
        """Take a token. Returns 0 if allowed, otherwise seconds until one is available."""
        with self._lock:
            now = self._clock()
            tokens, last = self._buckets.get(key, (float(self.burst), now))
            tokens = min(self.burst, tokens + (now - last) * self.rate)
            if tokens >= 1:
                if len(self._buckets) >= self.MAX_KEYS and key not in self._buckets:
                    self._buckets.clear()
                self._buckets[key] = (tokens - 1, now)
                return 0.0
            self._buckets[key] = (tokens, now)
            return (1 - tokens) / self.rate if self.rate > 0 else 3600.0


def booking_rate_limit(request: Request, user_id: str = Depends(current_user_id)) -> None:
    """FastAPI dependency for POST /slots/{id}/appointments. Keyed by the authenticated user
    (FastAPI resolves current_user_id once per request and shares it with the handler)."""
    limiter: TokenBucketLimiter = request.app.state.booking_limiter
    wait = limiter.acquire(user_id)
    if wait > 0:
        raise RateLimited(max(1, math.ceil(wait)))
