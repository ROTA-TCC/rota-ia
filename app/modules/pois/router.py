from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_state
from app.core.state import AppState
from app.modules.pois.schemas import PoiCollection
from app.modules.pois.service import normalize_categories

router = APIRouter()


@router.get(
    "",
    response_model=PoiCollection,
    summary="Busca pontos de interesse em um raio",
    response_description="FeatureCollection GeoJSON com metadados da busca.",
)
async def search_pois(
    ctx: Annotated[AppState, Depends(get_state)],
    lat: Annotated[float, Query(ge=-90, le=90, description="Latitude do centro.")],
    lon: Annotated[float, Query(ge=-180, le=180, description="Longitude do centro.")],
    radius_m: Annotated[
        int | None,
        Query(ge=25, description="Raio em metros. Default vem da configuração."),
    ] = None,
    categories: Annotated[
        list[str] | None,
        Query(
            description=("Categorias: cafe, restaurant, viewpoint, park. Aceita repetição ou CSV.")
        ),
    ] = None,
) -> PoiCollection:
    normalize_categories(categories, ctx.settings.poi_default_categories)
    return await ctx.pois.search(
        lat=lat,
        lon=lon,
        radius_m=radius_m,
        categories=categories,
    )
