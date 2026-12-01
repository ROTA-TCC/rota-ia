from __future__ import annotations

import asyncio
import random
import time


class CircuitBreaker:
    """Circuit breaker por host: após N falhas, abre por `reset_timeout_s`."""

    def __init__(self, failure_threshold: int, reset_timeout_s: float) -> None:
        self._threshold = max(1, failure_threshold)
        self._reset_timeout_s = reset_timeout_s
        self._failures = 0
        self._opened_at: float | None = None
        self._lock = asyncio.Lock()

    @property
    def is_open(self) -> bool:
        if self._opened_at is None:
            return False
        return (time.monotonic() - self._opened_at) < self._reset_timeout_s

    async def allow_request(self) -> bool:
        async with self._lock:
            if self._opened_at is None:
                return True
            if (time.monotonic() - self._opened_at) >= self._reset_timeout_s:
                self._opened_at = None
                self._failures = 0
                return True
            return False

    async def record_success(self) -> None:
        async with self._lock:
            self._failures = 0
            self._opened_at = None

    async def record_failure(self) -> None:
        async with self._lock:
            self._failures += 1
            if self._failures >= self._threshold:
                self._opened_at = time.monotonic()


async def sleep_backoff(attempt: int, base_s: float = 0.4, max_s: float = 3.0) -> None:
    delay = min(max_s, base_s * (2 ** (attempt - 1)))
    await asyncio.sleep(delay + random.uniform(0, 0.25))
