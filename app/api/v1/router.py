from __future__ import annotations

from fastapi import APIRouter

from app.api import debug
from app.modules.model import router as model_router
from app.modules.pois import router as pois_router
from app.modules.routing import router as routing_router

router = APIRouter()

router.include_router(pois_router.router, prefix="/pois", tags=["pois"])
router.include_router(routing_router.router, prefix="/routes", tags=["routing"])
router.include_router(model_router.router, prefix="/model", tags=["model"])
router.include_router(debug.router, prefix="/debug", tags=["debug"])

router.include_router(
    routing_router.router,
    prefix="/route",
    include_in_schema=False,
)
