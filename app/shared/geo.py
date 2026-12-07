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


def _local_xy(
    origin_lat: float, origin_lon: float, lat: float, lon: float
) -> tuple[float, float]:
    """Plano local em metros; preciso o bastante para trechos urbanos curtos."""
    x = math.radians(lon - origin_lon) * math.cos(math.radians(origin_lat)) * EARTH_RADIUS_M
    y = math.radians(lat - origin_lat) * EARTH_RADIUS_M
    return x, y


def polyline_length_m(coordinates: list[tuple[float, float]]) -> float:
    return sum(
        haversine_m(lat1, lon1, lat2, lon2)
        for (lon1, lat1), (lon2, lat2) in zip(coordinates[:-1], coordinates[1:], strict=False)
    )


def nearest_on_polyline_m(
    lat: float, lon: float, coordinates: list[tuple[float, float]]
) -> tuple[float, float]:
    """Distância até a polilinha e deslocamento desde o início, ambos em metros."""
    if not coordinates:
        return math.inf, 0.0
    if len(coordinates) == 1:
        only_lon, only_lat = coordinates[0]
        return haversine_m(lat, lon, only_lat, only_lon), 0.0

    best_distance = math.inf
    best_offset = 0.0
    cumulative = 0.0
    for (lon_a, lat_a), (lon_b, lat_b) in zip(coordinates[:-1], coordinates[1:], strict=False):
        segment = haversine_m(lat_a, lon_a, lat_b, lon_b)
        bx, by = _local_xy(lat_a, lon_a, lat_b, lon_b)
        px, py = _local_xy(lat_a, lon_a, lat, lon)
        denom = bx * bx + by * by
        t = 0.0 if denom == 0 else max(0.0, min(1.0, (px * bx + py * by) / denom))
        distance = math.hypot(px - t * bx, py - t * by)
        if distance < best_distance:
            best_distance = distance
            best_offset = cumulative + t * segment
        cumulative += segment
    return best_distance, best_offset


def sample_polyline(
    coordinates: list[tuple[float, float]], *, spacing_m: float, max_points: int
) -> list[tuple[float, float]]:
    """Reamostra a polilinha preservando extremos e limitando o número de pontos."""
    if len(coordinates) <= 2 or max_points < 2:
        return list(coordinates)

    spacing = max(spacing_m, 1.0)
    sampled = [coordinates[0]]
    carried = 0.0
    for (lon_a, lat_a), (lon_b, lat_b) in zip(coordinates[:-1], coordinates[1:], strict=False):
        segment = haversine_m(lat_a, lon_a, lat_b, lon_b)
        if segment == 0:
            continue
        walked = spacing - carried
        while walked <= segment:
            fraction = walked / segment
            sampled.append((lon_a + (lon_b - lon_a) * fraction, lat_a + (lat_b - lat_a) * fraction))
            walked += spacing
        carried = segment - (walked - spacing)
    sampled.append(coordinates[-1])

    if len(sampled) <= max_points:
        return sampled
    step = (len(sampled) - 1) / (max_points - 1)
    return [sampled[round(index * step)] for index in range(max_points)]
