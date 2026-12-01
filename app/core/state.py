from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import httpx

from app.core.config import Settings

if TYPE_CHECKING:
    from app.modules.model.service import ModelService
    from app.modules.pois.service import PoiService
    from app.modules.routing.infrastructure.graph_manager import GraphManager
    from app.modules.routing.service import RouteService


@dataclass(slots=True)
class AppState:
    settings: Settings
    started_at: float
    http: httpx.AsyncClient
    graph: GraphManager
    model: ModelService
    pois: PoiService
    routes: RouteService
    metadata: dict[str, str] = field(default_factory=dict)
