from __future__ import annotations

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import health
from app.api.v1.router import router as v1_router
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging, get_logger
from app.core.middleware import RequestContextMiddleware
from app.core.state import AppState
from app.modules.model.service import ModelService
from app.modules.pois.infrastructure.overpass import OverpassClient
from app.modules.pois.service import PoiService
from app.modules.routing.infrastructure.graph_manager import GraphManager
from app.modules.routing.infrastructure.osrm import OSRMClient
from app.modules.routing.service import RouteService

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    configure_logging(settings.log_level, json_output=settings.log_json)
    logger.info(
        "app.startup",
        extra={
            "environment": settings.environment,
            "version": settings.version,
        },
    )

    settings.cache_dir.mkdir(parents=True, exist_ok=True)

    http = httpx.AsyncClient(
        headers={"User-Agent": settings.http_user_agent},
        follow_redirects=True,
        timeout=httpx.Timeout(30.0),
    )
    graph = GraphManager(settings)
    model = ModelService(settings)
    overpass = OverpassClient(settings, http)
    app.state.ctx = AppState(
        settings=settings,
        started_at=time.monotonic(),
        http=http,
        graph=graph,
        model=model,
        pois=PoiService(settings, overpass),
        routes=RouteService(settings, graph, OSRMClient(settings, http)),
    )

    try:
        for name, startup in (("graph", graph.load), ("model", model.load)):
            try:
                await startup()
            except Exception:  # pragma: no cover - falha isolada mantém app degradado
                logger.exception("app.%s.startup_failed", name)
        logger.info(
            "app.ready",
            extra={
                "graph_loaded": graph.graph is not None,
                "graph_source": graph.source,
                "model_loaded": model.loaded,
            },
        )
        yield
    finally:
        await http.aclose()
        logger.info("app.shutdown")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    app = FastAPI(
        title=settings.app_name,
        version=settings.version,
        description=(
            "API de POIs e rotas para São Paulo. Contrato GeoJSON, versionado em /api/v1."
        ),
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
    )
    app.state.settings = settings

    # Prefira same-origin via proxy reverso; CORS só para desenvolvimento com origens separadas.
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["*"],
            expose_headers=["x-request-id", "server-timing"],
        )

    app.add_middleware(RequestContextMiddleware)

    register_exception_handlers(app)
    app.include_router(health.router)
    app.include_router(v1_router, prefix=settings.api_prefix)

    return app


app = create_app()
