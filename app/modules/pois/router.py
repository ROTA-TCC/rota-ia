from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import get_state
from app.core.state import AppState
from app.modules.pois.schemas import (
    PoiAlongRouteCollection,
    PoiAlongRouteRequest,
    PoiCollection,
)

router = APIRouter()


def _cache_headers(source: str, cached: bool, cache_ttl_s: float | None) -> dict[str, str]:
    headers = {"x-cache": "HIT" if cached else "MISS"}
    if source == "overpass" and cache_ttl_s and cache_ttl_s > 0:
        headers["cache-control"] = f"public, max-age={max(1, int(cache_ttl_s))}"
    else:
        headers["cache-control"] = "no-store"
    return headers


@router.get(
    "",
    response_model=PoiCollection,
    summary="Busca pontos de interesse em um raio",
    response_description="FeatureCollection GeoJSON com metadados da busca.",
)
async def search_pois(
    ctx: Annotated[AppState, Depends(get_state)],
    response: Response,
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
    limit: Annotated[
        int | None,
        Query(ge=1, description="Máximo de features retornadas. Default vem da configuração."),
    ] = None,
    offset: Annotated[int, Query(ge=0, description="Deslocamento para paginação.")] = 0,
) -> PoiCollection:
    collection = await ctx.pois.search(
        lat=lat,
        lon=lon,
        radius_m=radius_m,
        categories=categories,
        limit=limit,
        offset=offset,
    )
    response.headers.update(
        _cache_headers(
            collection.meta.source,
            collection.meta.cached,
            collection.meta.cache_ttl_s,
        )
    )
    response.headers["x-total-count"] = str(collection.meta.total)
    return collection


@router.post(
    "/along-route",
    response_model=PoiAlongRouteCollection,
    summary="Busca POIs em um corredor ao longo de uma rota",
    response_description="FeatureCollection GeoJSON ordenada pelo deslocamento na rota.",
)
async def search_pois_along_route(
    ctx: Annotated[AppState, Depends(get_state)],
    response: Response,
    payload: PoiAlongRouteRequest,
) -> PoiAlongRouteCollection:
    collection = await ctx.pois.search_along_route(
        route=list(payload.route.coordinates),
        radius_m=payload.radius_m,
        categories=payload.categories,
        limit=payload.limit,
        offset=payload.offset,
    )
    response.headers.update(
        _cache_headers(
            collection.meta.source,
            collection.meta.cached,
            collection.meta.cache_ttl_s,
        )
    )
    response.headers["x-total-count"] = str(collection.meta.total)
    return collection
