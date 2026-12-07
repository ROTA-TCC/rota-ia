from __future__ import annotations

import asyncio

import httpx
import pytest

from app.core.errors import UpstreamUnavailable
from app.modules.pois.infrastructure.overpass import OverpassClient
from app.shared.cache import TTLCache
from app.shared.geo import haversine_m, nearest_on_polyline_m, sample_polyline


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


async def test_overpass_remark_is_failure_and_not_cached(settings):
    calls: list[str] = []
    state = {"fail": True}

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if state["fail"]:
            return httpx.Response(
                200,
                json={"elements": [], "remark": "runtime error: Query timed out"},
            )
        return httpx.Response(
            200,
            json={
                "elements": [
                    {"type": "node", "id": 1, "lat": -23.56, "lon": -46.65, "tags": {}}
                ]
            },
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = OverpassClient(
        _settings(
            settings,
            overpass_hosts=["https://host1/api"],
            overpass_retries=0,
        ),
        http,
    )
    try:
        with pytest.raises(UpstreamUnavailable):
            await client.elements("[out:json];node(1);out;")

        state["fail"] = False
        elements = await client.elements("[out:json];node(1);out;")
    finally:
        await http.aclose()

    assert len(elements) == 1
    assert len(calls) == 2  # a falha com remark não envenenou o cache


async def test_overpass_remark_tries_next_host(settings):
    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if "host1" in str(request.url):
            return httpx.Response(200, json={"elements": [], "remark": "runtime error"})
        return httpx.Response(
            200,
            json={
                "elements": [
                    {"type": "node", "id": 2, "lat": -23.56, "lon": -46.65, "tags": {}}
                ]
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
        elements = await client.elements("[out:json];node(2);out;")
    finally:
        await http.aclose()

    assert len(elements) == 1
    assert calls == ["https://host1/api", "https://host2/api"]


async def test_ttl_cache_reports_hit_and_remaining_ttl():
    cache = TTLCache(ttl_s=60)
    calls = 0

    async def factory() -> str:
        nonlocal calls
        calls += 1
        return "value"

    first = await cache.get_or_set_result("key", factory)
    second = await cache.get_or_set_result("key", factory)

    assert first.cached is False
    assert second.cached is True
    assert second.ttl_remaining_s is not None
    assert 0 < second.ttl_remaining_s <= 60
    assert calls == 1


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


def test_nearest_on_polyline_measures_segments_not_only_vertices():
    route = [(-46.6600, -23.5600), (-46.6500, -23.5600)]
    point_lat = -23.5600 + 100 / 111_320  # ~100 m ao norte do meio do trecho

    distance, offset = nearest_on_polyline_m(point_lat, -46.6550, route)

    assert 90 < distance < 110
    assert 400 < offset < 600


def test_sample_polyline_preserves_endpoints_and_limit():
    route = [(-46.66 + index * 0.001, -23.56) for index in range(20)]

    sampled = sample_polyline(route, spacing_m=50, max_points=8)

    assert len(sampled) == 8
    assert sampled[0] == route[0]
    assert sampled[-1] == route[-1]
