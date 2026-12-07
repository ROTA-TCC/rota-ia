from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends

from app.api.deps import get_state
from app.core.state import AppState
from app.modules.model.schemas import PredictRequest

router = APIRouter()


@router.get("", summary="Estado do modelo de IA")
async def model_info(
    ctx: Annotated[AppState, Depends(get_state)],
) -> dict[str, Any]:
    return ctx.model.info()


@router.post("/predict", summary="Próximo nó provável para uma sequência")
async def predict(
    payload: PredictRequest,
    ctx: Annotated[AppState, Depends(get_state)],
) -> dict[str, Any]:
    return await ctx.model.predict(payload.model_dump(), graph=ctx.graph.graph)
