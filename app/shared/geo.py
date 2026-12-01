from __future__ import annotations

import math

EARTH_RADIUS_M = 6_371_008.8


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distância geodésica aproximada em metros."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def point_geometry(lat: float, lon: float) -> dict[str, object]:
    # GeoJSON usa [lon, lat].
    return {"type": "Point", "coordinates": [round(lon, 7), round(lat, 7)]}


def line_geometry(coordinates: list[tuple[float, float]]) -> dict[str, object]:
    # GeoJSON usa [lon, lat].
    return {
        "type": "LineString",
        "coordinates": [[round(lon, 7), round(lat, 7)] for lon, lat in coordinates],
    }


def bbox(coordinates: list[tuple[float, float]]) -> list[float] | None:
    if not coordinates:
        return None
    lons = [lon for lon, _ in coordinates]
    lats = [lat for _, lat in coordinates]
    return [min(lons), min(lats), max(lons), max(lats)]
