from __future__ import annotations

import asyncio
import time
from collections.abc import Iterable, Iterator
from typing import Any, Literal
from urllib.parse import quote

from app.core.config import Settings
from app.core.errors import UpstreamUnavailable, ValidationFailed
from app.core.logging import get_logger
from app.modules.pois.infrastructure.fallback import FALLBACK_POIS
from app.modules.pois.infrastructure.images import WikipediaImageClient
from app.modules.pois.infrastructure.landmarks import nearest_landmark_image
from app.modules.pois.infrastructure.overpass import OverpassClient
from app.modules.pois.schemas import (
    PoiAlongRouteCollection,
    PoiAlongRouteMeta,
    PoiCategory,
    PoiCollection,
    PoiFeature,
    PoiMeta,
    PoiProperties,
)
from app.shared.geo import (
    bbox,
    haversine_m,
    nearest_on_polyline_m,
    polyline_length_m,
    sample_polyline,
)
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


def image_url_from_tags(tags: dict[str, str]) -> str | None:
    for key in ("image", "image:url"):
        value = tags.get(key)
        if value and value.startswith(("http://", "https://")):
            return value

    commons = tags.get("wikimedia_commons") or tags.get("image:commons") or tags.get("image")
    if not commons:
        return None
    filename = commons.removeprefix("File:").strip()
    if not filename or ":" in filename or "/" in filename:
        return None
    return (
        "https://commons.wikimedia.org/wiki/Special:FilePath/"
        f"{quote(filename)}?width=640"
    )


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
    def __init__(
        self,
        settings: Settings,
        overpass: OverpassClient,
        images: WikipediaImageClient | None = None,
    ) -> None:
        self._settings = settings
        self._overpass = overpass
        self._images = images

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

    def _build_route_query(
        self,
        points: list[tuple[float, float]],
        radius_m: int,
        categories: list[PoiCategory],
    ) -> str:
        # Overpass aceita uma lista de coordenadas no filtro `around`, formando um corredor.
        coordinates = ",".join(f"{lat:.6f},{lon:.6f}" for lon, lat in points)
        parts = "".join(
            f"nwr{CATEGORY_FILTERS[category]}(around:{radius_m},{coordinates});"
            for category in categories
        )
        return (
            f"[out:json][timeout:{self._settings.overpass_query_timeout_s}];({parts});out center;"
        )

    def _build_route_queries(
        self,
        points: list[tuple[float, float]],
        radius_m: int,
        categories: list[PoiCategory],
    ) -> list[str]:
        chunk_size = max(2, self._settings.poi_along_route_max_query_points)
        if len(points) <= chunk_size:
            return [self._build_route_query(points, radius_m, categories)]
        step = chunk_size - 1
        return [
            self._build_route_query(points[index : index + chunk_size], radius_m, categories)
            for index in range(0, len(points) - 1, step)
        ]

    def _resolve_limit(self, limit: int | None) -> int:
        if limit is None:
            return self._settings.poi_default_limit
        if limit < 1:
            raise ValidationFailed("limit deve ser pelo menos 1.")
        if limit > self._settings.poi_max_limit:
            raise ValidationFailed(
                f"limit excede o máximo permitido ({self._settings.poi_max_limit})."
            )
        return limit

    @staticmethod
    def _validate_offset(offset: int) -> int:
        if offset < 0:
            raise ValidationFailed("offset não pode ser negativo.")
        return offset

    async def _fetch_merged(
        self, query_list: list[str]
    ) -> tuple[list[dict[str, Any]], bool, float | None]:
        merged: dict[tuple[str, Any], dict[str, Any]] = {}
        cached_all = True
        ttl: float | None = None
        for query in query_list:
            result = await self._overpass.elements_with_meta(query)
            for element in result.elements:
                merged[(str(element.get("type")), element.get("id"))] = element
            cached_all = cached_all and result.cached
            if result.cache_ttl_s is not None:
                ttl = result.cache_ttl_s if ttl is None else min(ttl, result.cache_ttl_s)
        return list(merged.values()), cached_all, ttl

    async def _load_elements(
        self, queries: str | list[str], warnings: list[str]
    ) -> tuple[list[dict[str, Any]], Literal["overpass", "fallback"], bool, float | None]:
        query_list = [queries] if isinstance(queries, str) else queries
        budget = self._settings.poi_search_timeout_s
        failure: str | None = None
        try:
            if budget > 0:
                elements, cached_all, ttl = await asyncio.wait_for(
                    self._fetch_merged(query_list), timeout=budget
                )
            else:
                elements, cached_all, ttl = await self._fetch_merged(query_list)
            return elements, "overpass", cached_all, ttl
        except TimeoutError:
            failure = f"Overpass não respondeu em {budget:g}s"
        except UpstreamUnavailable as exc:
            failure = str(exc).rstrip(".")

        if not self._settings.poi_fallback_enabled:
            raise UpstreamUnavailable(f"{failure}; fallback desabilitado.")

        warnings.append(f"{failure}; usando fallback estático de demonstração.")
        logger.warning(
            "pois.fallback.used",
            extra={"reason": failure, "fallback_count": len(FALLBACK_POIS)},
        )
        return FALLBACK_POIS, "fallback", False, None

    @staticmethod
    def _paginate(
        features: list[PoiFeature], limit: int, offset: int, warnings: list[str]
    ) -> list[PoiFeature]:
        page = features[offset : offset + limit]
        if offset + len(page) < len(features):
            warnings.append(
                f"Resultado paginado: {len(page)} de {len(features)} POIs "
                f"(limit={limit}, offset={offset})."
            )
        return page

    async def _enrich_images(
        self, features: list[PoiFeature], *, remote: bool = True
    ) -> list[PoiFeature]:
        if (
            not self._settings.poi_image_enrichment_enabled
            or self._settings.poi_image_enrichment_max <= 0
        ):
            return features

        enrichment: dict[str, tuple[str, str]] = {}

        targets = [feature for feature in features if feature.properties.image_url is None][
            : self._settings.poi_image_enrichment_max
        ]
        if remote and targets and self._images is not None:
            tasks = {
                asyncio.create_task(
                    self._images.nearby_image(
                        feature.geometry.coordinates[1],
                        feature.geometry.coordinates[0],
                    )
                ): feature
                for feature in targets
            }
            budget = self._settings.poi_image_budget_s
            done, pending = await asyncio.wait(tasks, timeout=budget if budget > 0 else None)
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)

            for task in done:
                feature = tasks[task]
                try:
                    url = task.result()
                except Exception:  # noqa: BLE001 - imagem é enriquecimento opcional
                    logger.exception("pois.images.enrichment_failed")
                    continue
                if url:
                    enrichment[feature.id] = (url, "wikipedia_nearby")

        # Último recurso determinístico: uma foto de referência de um ponto próximo.
        for feature in features:
            if feature.properties.image_url or feature.id in enrichment:
                continue
            url = nearest_landmark_image(
                feature.geometry.coordinates[1], feature.geometry.coordinates[0]
            )
            if url:
                enrichment[feature.id] = (url, "landmark_nearby")

        if not enrichment:
            return features

        enriched: list[PoiFeature] = []
        for feature in features:
            item = enrichment.get(feature.id)
            if item is None:
                enriched.append(feature)
                continue
            url, source = item
            enriched.append(
                feature.model_copy(
                    update={
                        "properties": feature.properties.model_copy(
                            update={"image_url": url, "image_source": source}
                        )
                    }
                )
            )
        return enriched

    async def search(
        self,
        *,
        lat: float,
        lon: float,
        radius_m: int | None,
        categories: Iterable[str] | None,
        limit: int | None = None,
        offset: int = 0,
    ) -> PoiCollection:
        started = time.perf_counter()
        radius = radius_m or self._settings.poi_default_radius_m
        if radius < 25:
            raise ValidationFailed("radius_m deve ser pelo menos 25 metros.")
        if radius > self._settings.poi_max_radius_m:
            raise ValidationFailed(
                f"radius_m excede o máximo permitido ({self._settings.poi_max_radius_m} m)."
            )
        limit = self._resolve_limit(limit)
        offset = self._validate_offset(offset)

        resolved = normalize_categories(categories, self._settings.poi_default_categories)
        query = self._build_query(lat, lon, radius, resolved)

        warnings: list[str] = []
        elements, source, cached, cache_ttl_s = await self._load_elements(query, warnings)
        features = self._to_features(
            elements=elements,
            lat=lat,
            lon=lon,
            radius_m=radius,
            categories=set(resolved),
        )
        total = len(features)
        page = self._paginate(features, limit, offset, warnings)
        page = await self._enrich_images(page, remote=source == "overpass")

        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        logger.info(
            "pois.search",
            extra={
                "source": source,
                "count": len(page),
                "total": total,
                "radius_m": radius,
                "categories": [c.value for c in resolved],
                "cached": cached,
                "duration_ms": elapsed_ms,
            },
        )

        return PoiCollection(
            features=page,
            meta=PoiMeta(
                center=LatLon(lat=lat, lon=lon),
                radius_m=radius,
                categories=resolved,
                source=source,
                count=len(page),
                total=total,
                limit=limit,
                offset=offset,
                cached=cached and source == "overpass",
                cache_ttl_s=cache_ttl_s if source == "overpass" else None,
                warnings=warnings,
                elapsed_ms=elapsed_ms,
            ),
        )

    async def search_along_route(
        self,
        *,
        route: list[tuple[float, float]],
        radius_m: int | None,
        categories: Iterable[str] | None,
        limit: int | None = None,
        offset: int = 0,
    ) -> PoiAlongRouteCollection:
        started = time.perf_counter()
        if len(route) < 2:
            raise ValidationFailed("route precisa ter ao menos dois pontos.")
        for lon, lat in route:
            if not (-180 <= lon <= 180 and -90 <= lat <= 90):
                raise ValidationFailed("route contém coordenadas fora dos limites válidos.")

        route_length = polyline_length_m(route)
        if route_length <= 0:
            raise ValidationFailed("route precisa ter comprimento maior que zero.")
        if route_length > self._settings.poi_along_route_max_length_m:
            raise ValidationFailed(
                "route excede o comprimento máximo permitido "
                f"({self._settings.poi_along_route_max_length_m} m)."
            )

        radius = radius_m or self._settings.poi_along_route_default_radius_m
        if radius < 25:
            raise ValidationFailed("radius_m deve ser pelo menos 25 metros.")
        if radius > self._settings.poi_along_route_max_radius_m:
            raise ValidationFailed(
                "radius_m excede o máximo permitido "
                f"({self._settings.poi_along_route_max_radius_m} m)."
            )
        limit = self._resolve_limit(limit)
        offset = self._validate_offset(offset)

        resolved = normalize_categories(categories, self._settings.poi_default_categories)
        spacing = max(radius / 2, 50)
        sampled = sample_polyline(
            route,
            spacing_m=spacing,
            max_points=min(5000, int(route_length / spacing) + 2),
        )
        queries = self._build_route_queries(sampled, radius, resolved)

        warnings: list[str] = []
        elements, source, cached, cache_ttl_s = await self._load_elements(queries, warnings)
        features = self._to_route_features(
            elements=elements,
            route=route,
            radius_m=radius,
            categories=set(resolved),
        )
        total = len(features)
        page = self._paginate(features, limit, offset, warnings)
        page = await self._enrich_images(page, remote=source == "overpass")

        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        logger.info(
            "pois.along_route",
            extra={
                "source": source,
                "count": len(page),
                "total": total,
                "route_length_m": round(route_length, 1),
                "radius_m": radius,
                "categories": [c.value for c in resolved],
                "cached": cached,
                "duration_ms": elapsed_ms,
            },
        )

        return PoiAlongRouteCollection(
            features=page,
            meta=PoiAlongRouteMeta(
                route_length_m=round(route_length, 1),
                bbox=bbox(route),
                radius_m=radius,
                categories=resolved,
                source=source,
                count=len(page),
                total=total,
                limit=limit,
                offset=offset,
                cached=cached and source == "overpass",
                cache_ttl_s=cache_ttl_s if source == "overpass" else None,
                warnings=warnings,
                elapsed_ms=elapsed_ms,
            ),
        )

    def _iter_candidates(
        self,
        elements: Iterable[dict[str, Any]],
        categories: set[PoiCategory],
    ) -> Iterator[tuple[str, PoiCategory, dict[str, str], float, float]]:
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

            osm_id = element.get("id")
            if osm_id is None:
                continue
            osm_type = str(element.get("type") or "node")
            yield f"{osm_type}/{osm_id}", category, clean_tags, poi_lat, poi_lon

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

        for poi_id, category, clean_tags, poi_lat, poi_lon in self._iter_candidates(
            elements, categories
        ):
            distance_m = haversine_m(lat, lon, poi_lat, poi_lon)
            if distance_m > radius_m:
                continue
            image = image_url_from_tags(clean_tags)

            feature = PoiFeature(
                id=poi_id,
                geometry=PointGeometry(coordinates=(round(poi_lon, 7), round(poi_lat, 7))),
                properties=PoiProperties(
                    name=clean_tags.get("name")
                    or clean_tags.get("brand")
                    or CATEGORY_LABELS[category],
                    category=category,
                    distance_m=round(distance_m, 1),
                    image_url=image,
                    image_source="osm" if image else None,
                    tags=clean_tags,
                ),
            )
            existing = by_id.get(poi_id)
            if existing is None or distance_m < existing.properties.distance_m:
                by_id[poi_id] = feature

        return sorted(by_id.values(), key=lambda item: item.properties.distance_m)

    def _to_route_features(
        self,
        *,
        elements: Iterable[dict[str, Any]],
        route: list[tuple[float, float]],
        radius_m: int,
        categories: set[PoiCategory],
    ) -> list[PoiFeature]:
        by_id: dict[str, PoiFeature] = {}

        for poi_id, category, clean_tags, poi_lat, poi_lon in self._iter_candidates(
            elements, categories
        ):
            distance_m, offset_m = nearest_on_polyline_m(poi_lat, poi_lon, route)
            if distance_m > radius_m:
                continue
            image = image_url_from_tags(clean_tags)

            feature = PoiFeature(
                id=poi_id,
                geometry=PointGeometry(coordinates=(round(poi_lon, 7), round(poi_lat, 7))),
                properties=PoiProperties(
                    name=clean_tags.get("name")
                    or clean_tags.get("brand")
                    or CATEGORY_LABELS[category],
                    category=category,
                    distance_m=round(distance_m, 1),
                    image_url=image,
                    image_source="osm" if image else None,
                    route_offset_m=round(offset_m, 1),
                    tags=clean_tags,
                ),
            )
            existing = by_id.get(poi_id)
            if existing is None or distance_m < existing.properties.distance_m:
                by_id[poi_id] = feature

        return sorted(
            by_id.values(),
            key=lambda item: (item.properties.route_offset_m or 0.0, item.properties.distance_m),
        )
