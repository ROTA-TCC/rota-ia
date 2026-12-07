from __future__ import annotations

import asyncio
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.modules.pois.service import image_url_from_tags

MASP = {"lat": -23.5614, "lon": -46.6559}


def _element(osm_id: int, lat: float, lon: float, **tags: str) -> dict:
    return {"type": "node", "id": osm_id, "lat": lat, "lon": lon, "tags": tags}


class StubOverpassHTTP:
    def __init__(self, elements: list[dict]) -> None:
        self.elements = elements
        self.calls = 0
        self.queries: list[str] = []

    async def post(self, url: str, **kwargs) -> httpx.Response:
        self.calls += 1
        self.queries.append(kwargs.get("data", {}).get("data", ""))
        return httpx.Response(200, json={"elements": self.elements})


class SlowOverpassHTTP:
    def __init__(self, delay_s: float = 1.0) -> None:
        self.delay_s = delay_s
        self.calls = 0

    async def post(self, url: str, **kwargs) -> httpx.Response:
        self.calls += 1
        await asyncio.sleep(self.delay_s)
        return httpx.Response(200, json={"elements": []})


class StubImages:
    def __init__(self, url: str | None = "https://img.test/nearby.jpg") -> None:
        self.url = url
        self.calls: list[tuple[float, float]] = []

    async def nearby_image(self, lat: float, lon: float) -> str | None:
        self.calls.append((lat, lon))
        return self.url


@pytest.fixture
def overpass_client(settings):
    app = create_app(
        settings.model_copy(
            update={
                "overpass_hosts": ["https://overpass.test/api/interpreter"],
                "poi_fallback_enabled": False,
            }
        )
    )
    with TestClient(app) as client:
        yield client, app


def _use_stub(app, elements: list[dict]) -> StubOverpassHTTP:
    stub = StubOverpassHTTP(elements)
    app.state.ctx.pois._overpass._http = stub
    return stub


def _app_with_budget(settings, *, timeout: float, fallback: bool = True):
    return create_app(
        settings.model_copy(
            update={
                "overpass_hosts": ["https://overpass.test/api/interpreter"],
                "poi_fallback_enabled": fallback,
                "poi_search_timeout_s": timeout,
            }
        )
    )


def test_pois_fallback_returns_geojson(client):
    response = client.get(
        "/api/v1/pois",
        params={**MASP, "radius_m": 1500, "categories": "cafe,park,viewpoint"},
    )
    assert response.status_code == 200

    body = response.json()
    assert body["type"] == "FeatureCollection"
    assert body["meta"]["source"] == "fallback"
    assert body["meta"]["count"] == len(body["features"]) > 0
    assert body["meta"]["total"] == body["meta"]["count"]
    assert body["meta"]["center"] == MASP
    assert body["meta"]["warnings"]
    assert response.headers["x-cache"] == "MISS"
    assert response.headers["cache-control"] == "no-store"

    allowed = {"cafe", "park", "viewpoint"}
    for feature in body["features"]:
        assert feature["type"] == "Feature"
        assert feature["geometry"]["type"] == "Point"
        lon, lat = feature["geometry"]["coordinates"]
        assert -47 < lon < -46 and -24 < lat < -23
        assert feature["properties"]["category"] in allowed
        assert feature["properties"]["distance_m"] <= 1500


def test_pois_accepts_csv_and_repeated_categories(client):
    repeated = client.get(
        "/api/v1/pois",
        params=[
            ("lat", MASP["lat"]),
            ("lon", MASP["lon"]),
            ("categories", "cafe"),
            ("categories", "park"),
        ],
    )
    csv = client.get(
        "/api/v1/pois",
        params={**MASP, "categories": "cafe,park"},
    )
    assert repeated.status_code == csv.status_code == 200
    assert repeated.json()["meta"]["categories"] == csv.json()["meta"]["categories"]


def test_pois_invalid_category_returns_envelope(client):
    response = client.get(
        "/api/v1/pois",
        params={**MASP, "categories": "cine"},
    )
    assert response.status_code == 400
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert "cine" in body["error"]["message"]


def test_pois_radius_above_max_returns_envelope(client):
    response = client.get(
        "/api/v1/pois",
        params={**MASP, "radius_m": 99999},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "validation_error"


def test_pois_invalid_coordinates_returns_422(client):
    response = client.get("/api/v1/pois", params={"lat": 123, "lon": 0})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_pois_category_filter_returns_only_requested(overpass_client):
    client, app = overpass_client
    stub = _use_stub(
        app,
        [
            _element(1, -23.5610, -46.6550, amenity="cafe", name="Café"),
            _element(2, -23.5620, -46.6560, leisure="park", name="Parque"),
            _element(3, -23.5600, -46.6540, amenity="restaurant", name="Restaurante"),
        ],
    )

    response = client.get("/api/v1/pois", params={**MASP, "categories": "cafe"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert [feature["properties"]["category"] for feature in body["features"]] == ["cafe"]
    assert body["meta"]["categories"] == ["cafe"]
    assert body["meta"]["source"] == "overpass"
    assert stub.calls == 1


def test_pois_default_categories_include_restaurant(overpass_client):
    client, app = overpass_client
    stub = _use_stub(
        app,
        [_element(10, -23.5610, -46.6550, amenity="restaurant", name="Cantina")],
    )

    response = client.get("/api/v1/pois", params=MASP)
    assert response.status_code == 200, response.text
    body = response.json()
    assert "restaurant" in body["meta"]["categories"]
    assert [feature["properties"]["category"] for feature in body["features"]] == [
        "restaurant"
    ]
    assert '["amenity"="restaurant"]' in stub.queries[0]


def test_pois_cache_headers_and_meta(overpass_client):
    client, app = overpass_client
    stub = _use_stub(app, [_element(20, -23.5610, -46.6550, amenity="cafe")])

    first = client.get("/api/v1/pois", params=MASP)
    assert first.status_code == 200
    assert first.headers["x-cache"] == "MISS"
    assert first.headers["cache-control"].startswith("public, max-age=")
    assert first.json()["meta"]["cached"] is False
    assert first.json()["meta"]["cache_ttl_s"] > 0

    second = client.get("/api/v1/pois", params=MASP)
    assert second.status_code == 200
    assert second.headers["x-cache"] == "HIT"
    assert second.json()["meta"]["cached"] is True
    assert second.json()["meta"]["cache_ttl_s"] > 0
    assert stub.calls == 1


def test_pois_uses_fallback_when_overpass_exceeds_budget(settings):
    app = _app_with_budget(settings, timeout=0.05)
    with TestClient(app) as client:
        stub = SlowOverpassHTTP()
        app.state.ctx.pois._overpass._http = stub

        started = time.perf_counter()
        response = client.get("/api/v1/pois", params={**MASP, "categories": "cafe"})
        elapsed = time.perf_counter() - started

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["meta"]["source"] == "fallback"
    assert body["features"]
    assert any("não respondeu" in warning for warning in body["meta"]["warnings"])
    assert elapsed < 1.0
    assert stub.calls == 1


def test_along_route_uses_fallback_when_overpass_exceeds_budget(settings):
    app = _app_with_budget(settings, timeout=0.05)
    route = {
        "type": "LineString",
        "coordinates": [[-46.6602, -23.5608], [-46.6537, -23.5631]],
    }
    with TestClient(app) as client:
        app.state.ctx.pois._overpass._http = SlowOverpassHTTP()

        started = time.perf_counter()
        response = client.post(
            "/api/v1/pois/along-route", json={"route": route, "radius_m": 800}
        )
        elapsed = time.perf_counter() - started

    assert response.status_code == 200, response.text
    assert response.json()["meta"]["source"] == "fallback"
    assert any("não respondeu" in w for w in response.json()["meta"]["warnings"])
    assert elapsed < 1.0


def test_pois_timeout_without_fallback_returns_502(settings):
    app = _app_with_budget(settings, timeout=0.05, fallback=False)
    with TestClient(app) as client:
        app.state.ctx.pois._overpass._http = SlowOverpassHTTP()

        response = client.get("/api/v1/pois", params=MASP)

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "upstream_unavailable"
    assert "não respondeu" in response.json()["error"]["message"]


def test_pois_limit_and_offset_paginate(overpass_client):
    client, app = overpass_client
    _use_stub(
        app,
        [
            _element(30 + index, -23.5614 + index * 0.001, -46.6559, amenity="cafe")
            for index in range(5)
        ],
    )

    first = client.get("/api/v1/pois", params={**MASP, "limit": 2})
    assert first.status_code == 200
    first_body = first.json()
    assert first_body["meta"]["count"] == 2
    assert first_body["meta"]["total"] == 5
    assert first_body["meta"]["limit"] == 2
    assert first_body["meta"]["warnings"]

    second = client.get("/api/v1/pois", params={**MASP, "limit": 2, "offset": 2})
    second_body = second.json()
    assert second_body["meta"]["offset"] == 2
    assert [f["id"] for f in second_body["features"]] != [
        f["id"] for f in first_body["features"]
    ]

    too_big = client.get("/api/v1/pois", params={**MASP, "limit": 501})
    assert too_big.status_code == 400
    assert too_big.json()["error"]["code"] == "validation_error"


def test_pois_exposes_image_url_when_osm_tag_exists(overpass_client):
    client, app = overpass_client
    _use_stub(
        app,
        [
            _element(
                40,
                -23.5610,
                -46.6550,
                amenity="cafe",
                wikimedia_commons="File:Cafe exemplo.jpg",
            )
        ],
    )
    response = client.get("/api/v1/pois", params=MASP)
    feature = response.json()["features"][0]
    assert feature["properties"]["image_url"] == (
        "https://commons.wikimedia.org/wiki/Special:FilePath/Cafe%20exemplo.jpg?width=640"
    )


def test_image_url_from_tags():
    assert image_url_from_tags({"image": "https://example.com/a.jpg"}) == (
        "https://example.com/a.jpg"
    )
    assert image_url_from_tags({"wikimedia_commons": "File:Foo Bar.jpg"}) == (
        "https://commons.wikimedia.org/wiki/Special:FilePath/Foo%20Bar.jpg?width=640"
    )
    assert image_url_from_tags({"wikimedia_commons": "Category:Foo"}) is None
    assert image_url_from_tags({}) is None


def test_pois_enriches_missing_image_from_nearby_wikipedia(settings):
    app = create_app(
        settings.model_copy(
            update={
                "overpass_hosts": ["https://overpass.test/api/interpreter"],
                "poi_fallback_enabled": False,
                "poi_image_enrichment_enabled": True,
                "poi_image_enrichment_max": 2,
            }
        )
    )
    with TestClient(app) as client:
        _use_stub(
            app,
            [
                _element(50, -23.5610, -46.6550, amenity="cafe", name="Sem foto"),
                _element(
                    51,
                    -23.5620,
                    -46.6560,
                    amenity="cafe",
                    name="Com foto",
                    image="https://example.com/foto.jpg",
                ),
            ],
        )
        images = StubImages()
        app.state.ctx.pois._images = images

        response = client.get("/api/v1/pois", params=MASP)

    assert response.status_code == 200, response.text
    by_name = {feature["properties"]["name"]: feature for feature in response.json()["features"]}
    assert by_name["Sem foto"]["properties"]["image_url"] == "https://img.test/nearby.jpg"
    assert by_name["Sem foto"]["properties"]["image_source"] == "wikipedia_nearby"
    assert by_name["Com foto"]["properties"]["image_url"] == "https://example.com/foto.jpg"
    assert by_name["Com foto"]["properties"]["image_source"] == "osm"
    assert len(images.calls) == 1  # só o POI sem imagem consulta o Commons


def test_pois_falls_back_to_nearby_landmark_image(settings):
    app = create_app(
        settings.model_copy(
            update={
                "overpass_hosts": ["https://overpass.test/api/interpreter"],
                "poi_fallback_enabled": False,
                "poi_image_enrichment_enabled": True,
            }
        )
    )
    with TestClient(app) as client:
        _use_stub(
            app,
            [
                _element(60, -23.5614, -46.6559, amenity="cafe", name="Perto do MASP"),
                _element(61, -23.5590, -46.6610, amenity="cafe", name="Perto do Trianon"),
            ],
        )
        app.state.ctx.pois._images = StubImages(url=None)

        response = client.get("/api/v1/pois", params=MASP)

    assert response.status_code == 200, response.text
    for feature in response.json()["features"]:
        assert feature["properties"]["image_source"] == "landmark_nearby"
        assert feature["properties"]["image_url"].startswith(
            "https://thumb.wikimedia.org/"
        )


def test_pois_along_route_returns_corridor_ordered_by_offset(client):
    route = {
        "type": "LineString",
        "coordinates": [[-46.6602, -23.5608], [-46.6537, -23.5631]],
    }
    response = client.post(
        "/api/v1/pois/along-route",
        json={"route": route, "radius_m": 800, "limit": 50},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["type"] == "FeatureCollection"
    assert body["meta"]["source"] == "fallback"
    assert body["meta"]["warnings"]
    assert body["meta"]["route_length_m"] > 0
    assert body["meta"]["bbox"] is not None
    assert body["meta"]["count"] == len(body["features"]) > 0

    offsets = [feature["properties"]["route_offset_m"] for feature in body["features"]]
    assert offsets == sorted(offsets)
    for feature in body["features"]:
        assert feature["properties"]["distance_m"] <= 800
        assert feature["properties"]["route_offset_m"] is not None
        assert "image_url" in feature["properties"]


def test_pois_along_route_paginates_and_accepts_geometry_alias(client):
    route = {
        "type": "LineString",
        "coordinates": [[-46.6602, -23.5608], [-46.6537, -23.5631]],
    }
    response = client.post(
        "/api/v1/pois/along-route",
        json={"geometry": route, "radius_m": 800, "limit": 2},
    )
    assert response.status_code == 200, response.text
    meta = response.json()["meta"]
    assert meta["count"] <= 2
    assert meta["total"] >= meta["count"]
    assert meta["limit"] == 2


def test_pois_along_route_rejects_invalid_route(client):
    response = client.post(
        "/api/v1/pois/along-route",
        json={"route": {"type": "LineString", "coordinates": [[-46.65, -23.56]]}},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "validation_error"
