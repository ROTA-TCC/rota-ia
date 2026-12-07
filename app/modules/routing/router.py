from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import get_state
from app.core.state import AppState
from app.modules.routing.schemas import RouteRequest, RouteResponse

router = APIRouter()


@router.post(
    "",
    response_model=RouteResponse,
    summary="Gera rota entre dois pontos",
    response_description="Feature GeoJSON LineString com distância, duração e avisos.",
)
async def create_route(
    ctx: Annotated[AppState, Depends(get_state)],
    payload: RouteRequest,
) -> RouteResponse:
    return await ctx.routes.plan(payload)


@router.post(
    "/guided",
    response_model=RouteResponse,
    summary="Gera rota guiada pelo modelo com fallback",
    response_description=(
        "Feature GeoJSON LineString. O modelo propõe waypoints, validados no grafo; "
        "sem confiança, a rota A*/OSRM é mantida."
    ),
)
async def create_guided_route(
    ctx: Annotated[AppState, Depends(get_state)],
    payload: RouteRequest,
) -> RouteResponse:
    return await ctx.routes.plan_guided(payload)
