from __future__ import annotations

MASP = {"lat": -23.5614, "lon": -46.6559}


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
    assert body["meta"]["center"] == MASP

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
