from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_state
from app.core.errors import NotFoundError
from app.core.state import AppState

router = APIRouter()


def require_debug(
    ctx: Annotated[AppState, Depends(get_state)],
) -> AppState:
    if not ctx.settings.is_debug_enabled:
        # 404 em vez de 403 para não revelar a existência do endpoint.
        raise NotFoundError("Recurso não encontrado.")
    return ctx


@router.get("/overpass", summary="Diagnóstico dos hosts Overpass")
async def overpass_diagnostics(
    ctx: Annotated[AppState, Depends(require_debug)],
    lat: float = Query(default=-23.5614, ge=-90, le=90),
    lon: float = Query(default=-46.6559, ge=-180, le=180),
    radius_m: int = Query(default=300, ge=25, le=1000),
) -> dict[str, Any]:
    query = f'[out:json][timeout:10];node["amenity"="cafe"](around:{radius_m},{lat},{lon});out 5;'
    results = await ctx.pois.probe(query)
    return {"query": query, "results": results}


@router.get("/state", summary="Snapshot do estado interno")
async def state_snapshot(
    ctx: Annotated[AppState, Depends(require_debug)],
) -> dict[str, Any]:
    return {
        "environment": ctx.settings.environment,
        "graph": ctx.graph.status(),
        "model": ctx.model.info(),
        "overpass_hosts": ctx.settings.overpass_hosts,
    }
