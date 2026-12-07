from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.shared.schemas import LatLon, LineStringGeometry


class RouteProfile(StrEnum):
    BIKE = "bike"
    FOOT = "foot"
    CAR = "car"


class RouteSource(StrEnum):
    ASTAR = "astar"
    OSRM = "osrm"
    STRAIGHT_LINE = "straight_line"
    MODEL_GUIDED = "model_guided"


class RouteRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    start: LatLon
    end: LatLon
    profile: RouteProfile = Field(
        default=RouteProfile.BIKE,
        validation_alias=AliasChoices("profile", "user_profile"),
        description="Perfil de deslocamento. ``user_profile`` é aceito por compatibilidade.",
    )
    poi_id: int | None = None
    poi_category: str | None = None


class RouteProperties(BaseModel):
    source: RouteSource
    distance_m: float
    duration_s: float
    profile: RouteProfile
    warnings: list[str] = Field(default_factory=list)


class RouteMeta(BaseModel):
    origin: LatLon
    destination: LatLon
    bbox: list[float] | None = None
    poi_id: int | None = None
    poi_category: str | None = None


class RouteResponse(BaseModel):
    type: Literal["Feature"] = "Feature"
    geometry: LineStringGeometry
    properties: RouteProperties
    meta: RouteMeta
