from __future__ import annotations

import asyncio

import httpx
import pytest

from app.core.errors import UpstreamUnavailable
from app.modules.pois.infrastructure.overpass import OverpassClient
from app.shared.cache import TTLCache
from app.shared.geo import haversine_m


def _settings(settings, **overrides):
    return settings.model_copy(update=overrides)


async def test_overpass_falls_back_to_next_host(settings):
    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if "host1" in str(request.url):
            return httpx.Response(503, json={"error": "down"})
        return httpx.Response(
            200,
            json={
                "elements": [{"type": "node", "id": 1, "lat": -23.56, "lon": -46.65, "tags": {}}]
            },
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = OverpassClient(
        _settings(
            settings,
            overpass_hosts=["https://host1/api", "https://host2/api"],
            overpass_retries=0,
        ),
        http,
    )
    try:
        elements = await client.elements("[out:json];node(1);out;")
    finally:
        await http.aclose()

    assert len(elements) == 1
    assert calls == ["https://host1/api", "https://host2/api"]


async def test_overpass_circuit_breaker_stops_calling_dead_hosts(settings):
    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(503, json={"error": "down"})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = OverpassClient(
        _settings(
            settings,
            overpass_hosts=["https://host1/api", "https://host2/api"],
            overpass_retries=0,
            overpass_circuit_failure_threshold=2,
            overpass_circuit_reset_s=60,
        ),
        http,
    )
    try:
        for index in range(2):
            with pytest.raises(UpstreamUnavailable):
                await client.elements(f"[out:json];node({index});out;")
        assert len(calls) == 4  # 2 hosts x 2 chamadas

        with pytest.raises(UpstreamUnavailable):
            await client.elements("[out:json];node(99);out;")
        assert len(calls) == 4  # breakers abertos: nenhuma chamada nova
    finally:
        await http.aclose()


async def test_ttl_cache_single_flight():
    cache = TTLCache(ttl_s=60)
    calls = 0

    async def factory() -> str:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.02)
        return "value"

    results = await asyncio.gather(*(cache.get_or_set("key", factory) for _ in range(8)))
    assert results == ["value"] * 8
    assert calls == 1

    assert await cache.get_or_set("key", factory) == "value"
    assert calls == 1


def test_haversine_known_distance():
    # Cerca de 1,1 km entre MASP e Avenida Paulista (aprox.).
    distance = haversine_m(-23.5614, -46.6559, -23.5520, -46.6400)
    assert 1500 < distance < 2200
