from __future__ import annotations

import time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import get_state
from app.core.state import AppState

router = APIRouter(tags=["health"])


@router.get("/health", summary="Liveness probe")
async def health(
    ctx: Annotated[AppState, Depends(get_state)],
) -> dict[str, Any]:
    return {
        "status": "ok",
        "service": ctx.settings.app_name,
        "version": ctx.settings.version,
        "environment": ctx.settings.environment,
        "uptime_s": round(time.monotonic() - ctx.started_at, 1),
    }


@router.get("/ready", summary="Readiness probe")
async def ready(
    ctx: Annotated[AppState, Depends(get_state)],
    response: Response,
) -> dict[str, Any]:
    http_ok = not ctx.http.is_closed
    ready_now = http_ok
    if not ready_now:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    graph_loaded = ctx.graph.graph is not None
    model_loaded = ctx.model.loaded
    guided_ready = graph_loaded and model_loaded and ctx.model.predictor_registered

    warnings: list[str] = []
    if not graph_loaded:
        warnings.append(
            "Grafo local não carregado: /routes usa OSRM e /routes/guided cai para a rota base."
        )
    if not model_loaded:
        warnings.append(
            "Checkpoint do modelo não carregado: /routes/guided e /model/predict degradados."
        )
    elif not ctx.model.predictor_registered:
        warnings.append("Predictor não registrado: /model/predict indisponível.")

    return {
        "status": "ready" if ready_now else "unavailable",
        "checks": {
            "http_client": http_ok,
            "graph_loaded": graph_loaded,
            "graph_source": ctx.graph.source,
            "model_loaded": model_loaded,
            "guided_routing": guided_ready,
            "overpass_hosts": len(ctx.settings.overpass_hosts),
            "osrm_base_url": ctx.settings.osrm_base_url,
        },
        "capabilities": {
            "pois": {"available": True},
            "routes": {
                "available": True,
                "engine": "astar+osrm" if graph_loaded else "osrm",
            },
            "guided_routes": {
                "available": guided_ready,
                "degraded": not guided_ready,
            },
            "model_inference": {
                "available": model_loaded and ctx.model.predictor_registered,
                "requires_graph_for_auto_inputs": True,
            },
        },
        "warnings": warnings,
    }
