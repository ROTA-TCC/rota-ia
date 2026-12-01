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
