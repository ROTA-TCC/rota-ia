from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx

from app.core.config import Settings
from app.core.errors import UpstreamUnavailable
from app.core.logging import get_logger
from app.shared.cache import TTLCache
from app.shared.resilience import CircuitBreaker, sleep_backoff

logger = get_logger(__name__)

RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


@dataclass(frozen=True)
class OverpassElements:
    elements: list[dict[str, Any]]
    cached: bool
    cache_ttl_s: float | None = None


def _hostname(url: str) -> str:
    return urlparse(url).netloc or url


class OverpassClient:
    """Tenta hosts na ordem configurada; breaker aberto pula host sem custo de rede."""

    def __init__(
        self,
        settings: Settings,
        http: httpx.AsyncClient,
        cache: TTLCache | None = None,
    ) -> None:
        self._settings = settings
        self._http = http
        self._cache = cache or TTLCache(
            ttl_s=settings.overpass_cache_ttl_s,
            max_entries=settings.overpass_cache_max_entries,
        )
        self._breakers = {
            host: CircuitBreaker(
                failure_threshold=settings.overpass_circuit_failure_threshold,
                reset_timeout_s=settings.overpass_circuit_reset_s,
            )
            for host in settings.overpass_hosts
        }
        self._headers = {
            "User-Agent": settings.http_user_agent,
            "Accept": "application/json",
            "Accept-Language": "pt-BR,pt;q=0.9",
        }

    async def elements(self, query: str) -> list[dict[str, Any]]:
        return (await self.elements_with_meta(query)).elements

    async def elements_with_meta(self, query: str) -> OverpassElements:
        async def _load() -> list[dict[str, Any]]:
            return await self._fetch(query)

        result = await self._cache.get_or_set_result(query, _load)
        return OverpassElements(
            elements=result.value,
            cached=result.cached,
            cache_ttl_s=result.ttl_remaining_s,
        )

    async def _fetch(self, query: str) -> list[dict[str, Any]]:
        if not self._settings.overpass_hosts:
            raise UpstreamUnavailable("Nenhum host Overpass configurado.")

        errors: list[dict[str, str]] = []
        attempts = max(0, self._settings.overpass_retries) + 1

        for host in self._settings.overpass_hosts:
            breaker = self._breakers[host]
            if not await breaker.allow_request():
                errors.append({"host": _hostname(host), "error": "circuit_open"})
                logger.warning("overpass.host.skipped", extra={"host": _hostname(host)})
                continue

            for attempt in range(1, attempts + 1):
                try:
                    response = await self._http.post(
                        host,
                        data={"data": query},
                        headers=self._headers,
                        timeout=self._settings.overpass_timeout_s,
                    )
                except httpx.HTTPError as exc:
                    errors.append({"host": _hostname(host), "error": type(exc).__name__})
                    logger.warning(
                        "overpass.request.failed",
                        extra={
                            "host": _hostname(host),
                            "attempt": attempt,
                            "error": type(exc).__name__,
                        },
                    )
                    if attempt < attempts:
                        await sleep_backoff(attempt)
                        continue
                    break

                if response.status_code == 200:
                    try:
                        payload = response.json()
                    except ValueError:
                        await breaker.record_failure()
                        errors.append({"host": _hostname(host), "error": "invalid_json"})
                        break

                    elements = payload.get("elements")
                    if not isinstance(elements, list):
                        await breaker.record_failure()
                        errors.append({"host": _hostname(host), "error": "invalid_payload"})
                        break

                    remark = payload.get("remark")
                    if remark:
                        # Overpass devolve 200 com ``remark`` em timeout/saturação. Tratar como
                        # sucesso viraria falha da fonte em "nenhum POI" (e envenenaria o cache).
                        await breaker.record_failure()
                        errors.append(
                            {"host": _hostname(host), "error": f"overpass_remark: {remark}"[:200]}
                        )
                        logger.warning(
                            "overpass.remark",
                            extra={"host": _hostname(host), "remark": str(remark)[:200]},
                        )
                        break

                    await breaker.record_success()
                    logger.info(
                        "overpass.success",
                        extra={
                            "host": _hostname(host),
                            "attempt": attempt,
                            "count": len(elements),
                        },
                    )
                    return elements

                await breaker.record_failure()
                errors.append({"host": _hostname(host), "error": f"http_{response.status_code}"})
                logger.warning(
                    "overpass.http.error",
                    extra={
                        "host": _hostname(host),
                        "attempt": attempt,
                        "status_code": response.status_code,
                    },
                )
                if response.status_code in RETRYABLE_STATUS and attempt < attempts:
                    await sleep_backoff(attempt)
                    continue
                break

        raise UpstreamUnavailable("Overpass indisponível em todos os hosts.", details=errors)

    async def probe(self, query: str) -> list[dict[str, Any]]:
        # Ignora breaker de propósito: o diagnóstico precisa medir o estado real de cada host.
        async def _probe_one(host: str) -> dict[str, Any]:
            result: dict[str, Any] = {
                "host": _hostname(host),
                "status": None,
                "time_s": None,
                "count": 0,
                "error": None,
            }
            started = time.perf_counter()
            try:
                response = await self._http.post(
                    host,
                    data={"data": query},
                    headers=self._headers,
                    timeout=self._settings.overpass_timeout_s,
                )
                result["status"] = response.status_code
                result["time_s"] = round(time.perf_counter() - started, 2)
                if response.status_code == 200:
                    result["count"] = len(response.json().get("elements", []))
            except Exception as exc:  # noqa: BLE001 - diagnóstico precisa capturar tudo
                result["time_s"] = round(time.perf_counter() - started, 2)
                result["error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
            return result

        return list(
            await asyncio.gather(*(_probe_one(host) for host in self._settings.overpass_hosts))
        )
