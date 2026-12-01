from __future__ import annotations

import time
from collections.abc import Iterable
from typing import Any, Literal

from app.core.config import Settings
from app.core.errors import UpstreamUnavailable, ValidationFailed
from app.core.logging import get_logger
from app.modules.pois.infrastructure.fallback import FALLBACK_POIS
from app.modules.pois.infrastructure.overpass import OverpassClient
from app.modules.pois.schemas import (
    PoiCategory,
    PoiCollection,
    PoiFeature,
    PoiMeta,
    PoiProperties,
)
from app.shared.geo import haversine_m
from app.shared.schemas import LatLon, PointGeometry

logger = get_logger(__name__)

# `nwr` inclui nodes, ways e relations; `out center` permite normalizar ways/relations.
CATEGORY_FILTERS: dict[PoiCategory, str] = {
    PoiCategory.CAFE: '["amenity"="cafe"]',
    PoiCategory.RESTAURANT: '["amenity"="restaurant"]',
    PoiCategory.VIEWPOINT: '["tourism"="viewpoint"]',
    PoiCategory.PARK: '["leisure"="park"]',
}

CATEGORY_LABELS: dict[PoiCategory, str] = {
    PoiCategory.CAFE: "Café",
    PoiCategory.RESTAURANT: "Restaurante",
    PoiCategory.VIEWPOINT: "Mirante",
    PoiCategory.PARK: "Parque",
}

_CATEGORY_BY_TAG: tuple[tuple[str, str, PoiCategory], ...] = (
    ("amenity", "cafe", PoiCategory.CAFE),
    ("amenity", "restaurant", PoiCategory.RESTAURANT),
    ("tourism", "viewpoint", PoiCategory.VIEWPOINT),
    ("leisure", "park", PoiCategory.PARK),
)


def classify_tags(tags: dict[str, str]) -> PoiCategory | None:
    for key, value, category in _CATEGORY_BY_TAG:
        if tags.get(key) == value:
            return category
    return None


def normalize_categories(
    values: Iterable[str] | None, defaults: Iterable[str]
) -> list[PoiCategory]:
    raw: list[str] = []
    for value in values or []:
        raw.extend(part.strip() for part in value.split(","))

    if not raw:
        raw = list(defaults)

    resolved: list[PoiCategory] = []
    for item in raw:
        if not item:
            continue
        try:
            category = PoiCategory(item.lower())
        except ValueError as exc:
            valid = ", ".join(c.value for c in PoiCategory)
            raise ValidationFailed(f"Categoria inválida: {item!r}. Válidas: {valid}.") from exc
        if category not in resolved:
            resolved.append(category)

    if not resolved:
        raise ValidationFailed("Informe ao menos uma categoria.")
    return resolved


def _element_coordinates(element: dict[str, Any]) -> tuple[float, float] | None:
    if "lat" in element and "lon" in element:
        try:
            return float(element["lat"]), float(element["lon"])
        except (TypeError, ValueError):
            return None
    center = element.get("center")
    if isinstance(center, dict) and "lat" in center and "lon" in center:
        try:
            return float(center["lat"]), float(center["lon"])
        except (TypeError, ValueError):
            return None
    return None


class PoiService:
    def __init__(self, settings: Settings, overpass: OverpassClient) -> None:
        self._settings = settings
        self._overpass = overpass

    async def probe(self, query: str) -> list[dict[str, Any]]:
        return await self._overpass.probe(query)

    def _build_query(
        self, lat: float, lon: float, radius_m: int, categories: list[PoiCategory]
    ) -> str:
        parts = "".join(
            f"nwr{CATEGORY_FILTERS[category]}(around:{radius_m},{lat:.6f},{lon:.6f});"
            for category in categories
        )
        return (
            f"[out:json][timeout:{self._settings.overpass_query_timeout_s}];({parts});out center;"
        )

    async def search(
        self,
        *,
        lat: float,
        lon: float,
        radius_m: int | None,
        categories: Iterable[str] | None,
    ) -> PoiCollection:
        started = time.perf_counter()
        radius = radius_m or self._settings.poi_default_radius_m
        if radius < 25:
            raise ValidationFailed("radius_m deve ser pelo menos 25 metros.")
        if radius > self._settings.poi_max_radius_m:
            raise ValidationFailed(
                f"radius_m excede o máximo permitido ({self._settings.poi_max_radius_m} m)."
            )

        resolved = normalize_categories(categories, self._settings.poi_default_categories)
        query = self._build_query(lat, lon, radius, resolved)

        source: Literal["overpass", "fallback"] = "overpass"
        try:
            elements = await self._overpass.elements(query)
        except UpstreamUnavailable as exc:
            if not self._settings.poi_fallback_enabled:
                raise
            logger.warning(
                "pois.fallback.used",
                extra={"reason": str(exc), "fallback_count": len(FALLBACK_POIS)},
            )
            elements = FALLBACK_POIS
            source = "fallback"

        features = self._to_features(
            elements=elements,
            lat=lat,
            lon=lon,
            radius_m=radius,
            categories=set(resolved),
        )
        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        logger.info(
            "pois.search",
            extra={
                "source": source,
                "count": len(features),
                "radius_m": radius,
                "categories": [c.value for c in resolved],
                "duration_ms": elapsed_ms,
            },
        )

        return PoiCollection(
            features=features,
            meta=PoiMeta(
                center=LatLon(lat=lat, lon=lon),
                radius_m=radius,
                categories=resolved,
                source=source,
                count=len(features),
                elapsed_ms=elapsed_ms,
            ),
        )

    def _to_features(
        self,
        *,
        elements: Iterable[dict[str, Any]],
        lat: float,
        lon: float,
        radius_m: int,
        categories: set[PoiCategory],
    ) -> list[PoiFeature]:
        by_id: dict[str, PoiFeature] = {}

        for element in elements:
            tags = element.get("tags")
            if not isinstance(tags, dict):
                continue
            clean_tags = {str(key): str(value) for key, value in tags.items() if value is not None}
            category = classify_tags(clean_tags)
            if category is None or category not in categories:
                continue

            coordinates = _element_coordinates(element)
            if coordinates is None:
                continue
            poi_lat, poi_lon = coordinates

            distance_m = haversine_m(lat, lon, poi_lat, poi_lon)
            if distance_m > radius_m:
                continue

            osm_id = element.get("id")
            if osm_id is None:
                continue
            osm_type = str(element.get("type") or "node")
            poi_id = f"{osm_type}/{osm_id}"

            feature = PoiFeature(
                id=poi_id,
                geometry=PointGeometry(coordinates=(round(poi_lon, 7), round(poi_lat, 7))),
                properties=PoiProperties(
                    name=clean_tags.get("name")
                    or clean_tags.get("brand")
                    or CATEGORY_LABELS[category],
                    category=category,
                    distance_m=round(distance_m, 1),
                    tags=clean_tags,
                ),
            )
            existing = by_id.get(poi_id)
            if existing is None or distance_m < existing.properties.distance_m:
                by_id[poi_id] = feature

        return sorted(by_id.values(), key=lambda item: item.properties.distance_m)
