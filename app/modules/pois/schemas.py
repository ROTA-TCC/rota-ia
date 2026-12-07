from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

from app.shared.schemas import LatLon, LineStringGeometry, PointGeometry


class PoiCategory(StrEnum):
    CAFE = "cafe"
    RESTAURANT = "restaurant"
    VIEWPOINT = "viewpoint"
    PARK = "park"


class PoiProperties(BaseModel):
    name: str
    category: PoiCategory
    distance_m: float = Field(
        description="Distância em metros até o centro da busca ou até a rota."
    )
    image_url: str | None = Field(
        default=None,
        description="Imagem do local (tag OSM) ou foto de um lugar próximo no Commons.",
    )
    image_source: Literal["osm", "wikipedia_nearby", "landmark_nearby"] | None = Field(
        default=None, description="Procedência de ``image_url``."
    )
    route_offset_m: float | None = Field(
        default=None,
        description="Deslocamento desde o início da rota; presente em /pois/along-route.",
    )
    tags: dict[str, str] = Field(default_factory=dict)


class PoiFeature(BaseModel):
    type: Literal["Feature"] = "Feature"
    id: str = Field(description="Identificador estável no formato ``tipo/id`` do OSM.")
    geometry: PointGeometry
    properties: PoiProperties


class PoiMeta(BaseModel):
    center: LatLon
    radius_m: int
    categories: list[PoiCategory]
    source: Literal["overpass", "fallback"]
    count: int
    total: int
    limit: int
    offset: int
    cached: bool = False
    cache_ttl_s: float | None = None
    warnings: list[str] = Field(default_factory=list)
    elapsed_ms: float


class PoiCollection(BaseModel):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[PoiFeature]
    meta: PoiMeta


class PoiAlongRouteRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    route: LineStringGeometry = Field(
        validation_alias=AliasChoices("route", "geometry"),
        description="LineString GeoJSON em [lon, lat].",
    )
    radius_m: int | None = Field(
        default=None, description="Meia-largura do corredor em metros."
    )
    categories: list[str] | None = None
    limit: int | None = None
    offset: int = 0

    @field_validator("categories", mode="before")
    @classmethod
    def _split_categories(cls, value: object) -> object:
        if isinstance(value, str):
            return [value]
        return value


class PoiAlongRouteMeta(BaseModel):
    route_length_m: float
    bbox: list[float] | None = None
    radius_m: int
    categories: list[PoiCategory]
    source: Literal["overpass", "fallback"]
    count: int
    total: int
    limit: int
    offset: int
    cached: bool = False
    cache_ttl_s: float | None = None
    warnings: list[str] = Field(default_factory=list)
    elapsed_ms: float


class PoiAlongRouteCollection(BaseModel):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[PoiFeature]
    meta: PoiAlongRouteMeta
