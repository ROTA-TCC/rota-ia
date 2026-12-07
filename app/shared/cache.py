from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

T = TypeVar("T")


@dataclass(frozen=True)
class CacheResult(Generic[T]):
    """Resultado de uma consulta ao cache, com proveniência para o contrato HTTP."""

    value: T
    cached: bool
    ttl_remaining_s: float | None = None


class TTLCache:
    """Cache em memória com TTL, limite de entradas e coalescência de requisições iguais em voo."""

    def __init__(self, ttl_s: float, max_entries: int = 512) -> None:
        self._ttl = ttl_s
        self._max_entries = max(1, max_entries)
        self._data: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._inflight: dict[str, asyncio.Future[Any]] = {}
        self._lock = asyncio.Lock()

    def _get_locked(self, key: str) -> tuple[Any, float] | None:
        item = self._data.get(key)
        if item is None:
            return None
        expires_at, value = item
        remaining = expires_at - time.monotonic()
        if remaining <= 0:
            self._data.pop(key, None)
            return None
        self._data.move_to_end(key)
        return value, remaining

    def _set_locked(self, key: str, value: Any) -> None:
        self._data[key] = (time.monotonic() + self._ttl, value)
        self._data.move_to_end(key)
        while len(self._data) > self._max_entries:
            self._data.popitem(last=False)

    async def get(self, key: str) -> Any | None:
        async with self._lock:
            item = self._get_locked(key)
            return item[0] if item is not None else None

    async def set(self, key: str, value: Any) -> None:
        async with self._lock:
            self._set_locked(key, value)

    async def get_or_set(self, key: str, factory: Callable[[], Awaitable[T]]) -> T:
        return (await self.get_or_set_result(key, factory)).value

    async def get_or_set_result(
        self, key: str, factory: Callable[[], Awaitable[T]]
    ) -> CacheResult[T]:
        if self._ttl <= 0:
            return CacheResult(await factory(), cached=False)

        async with self._lock:
            cached = self._get_locked(key)
            if cached is not None:
                value, remaining = cached
                return CacheResult(value, cached=True, ttl_remaining_s=remaining)
            future = self._inflight.get(key)
            is_owner = future is None
            if future is None:
                future = asyncio.get_running_loop().create_future()
                self._inflight[key] = future
                # Evita warning de future não observado se nenhum caller aguardar este resultado.
                future.add_done_callback(lambda f: f.exception() if not f.cancelled() else None)

        if not is_owner:
            value = await future
            return CacheResult(value, cached=True, ttl_remaining_s=self._ttl)

        try:
            value = await factory()
        except BaseException as exc:
            async with self._lock:
                self._inflight.pop(key, None)
            future.set_exception(exc)
            raise
        async with self._lock:
            self._set_locked(key, value)
            self._inflight.pop(key, None)
        future.set_result(value)
        return CacheResult(value, cached=False, ttl_remaining_s=self._ttl)
