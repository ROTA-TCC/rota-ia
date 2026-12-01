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

    return {
        "status": "ready" if ready_now else "unavailable",
        "checks": {
            "http_client": http_ok,
            "graph_loaded": ctx.graph.graph is not None,
            "model_loaded": ctx.model.loaded,
            "overpass_hosts": len(ctx.settings.overpass_hosts),
            "osrm_base_url": ctx.settings.osrm_base_url,
        },
    }
