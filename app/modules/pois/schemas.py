from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field

from app.shared.schemas import LatLon, PointGeometry


class PoiCategory(StrEnum):
    CAFE = "cafe"
    RESTAURANT = "restaurant"
    VIEWPOINT = "viewpoint"
    PARK = "park"


class PoiProperties(BaseModel):
    name: str
    category: PoiCategory
    distance_m: float = Field(description="Distância em metros até o centro da busca.")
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
    elapsed_ms: float


class PoiCollection(BaseModel):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[PoiFeature]
    meta: PoiMeta
