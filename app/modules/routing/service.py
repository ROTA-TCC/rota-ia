from __future__ import annotations

import asyncio
from typing import Any

import networkx as nx

from app.core.config import Settings
from app.core.logging import get_logger
from app.modules.routing.infrastructure.graph_manager import (
    GraphManager,
    GraphRoutingError,
)
from app.modules.routing.infrastructure.osrm import OSRMClient
from app.modules.routing.schemas import (
    RouteMeta,
    RouteProfile,
    RouteProperties,
    RouteRequest,
    RouteResponse,
    RouteSource,
)
from app.shared.geo import bbox, haversine_m
from app.shared.schemas import LineStringGeometry

logger = get_logger(__name__)


class RouteService:
    def __init__(
        self,
        settings: Settings,
        graph_manager: GraphManager,
        osrm: OSRMClient,
    ) -> None:
        self._settings = settings
        self._graph = graph_manager
        self._osrm = osrm

    async def plan(self, request: RouteRequest) -> RouteResponse:
        warnings: list[str] = []

        if (
            haversine_m(
                request.start.lat,
                request.start.lon,
                request.end.lat,
                request.end.lon,
            )
            < 1.0
        ):
            return self._straight_line(request, warnings)

        if self._graph.graph is not None:
            try:
                return await asyncio.to_thread(self._plan_astar, request)
            except GraphRoutingError as exc:
                warnings.append(str(exc))
                logger.info(
                    "routing.astar.unavailable",
                    extra={"reason": str(exc)},
                )
            except Exception:  # noqa: BLE001 - fallback deliberado
                warnings.append("Falha inesperada no A*; usando OSRM.")
                logger.exception("routing.astar.failed")

        return await self._plan_osrm(request, warnings)

    def _plan_astar(self, request: RouteRequest) -> RouteResponse:
        graph = self._graph.graph
        if graph is None:
            raise GraphRoutingError("Grafo local não carregado.")

        origin = self._graph.nearest_node(request.start.lat, request.start.lon)
        destination = self._graph.nearest_node(request.end.lat, request.end.lon)

        start_snap = self._graph.node_distance_m(origin, request.start.lat, request.start.lon)
        end_snap = self._graph.node_distance_m(destination, request.end.lat, request.end.lon)
        if max(start_snap, end_snap) > self._settings.routing_max_snap_m:
            raise GraphRoutingError(
                "Pontos fora da cobertura do grafo local "
                f"(snap de {max(start_snap, end_snap):.0f} m)."
            )

        if origin == destination:
            return self._straight_line(request, [])

        try:
            path = nx.astar_path(
                graph,
                origin,
                destination,
                heuristic=self._heuristic(graph),
                weight="length",
            )
        except (nx.NetworkXNoPath, nx.NodeNotFound) as exc:
            raise GraphRoutingError("Sem caminho no grafo local.") from exc

        coordinates = [
            (float(graph.nodes[node]["x"]), float(graph.nodes[node]["y"])) for node in path
        ]
        distance_m = sum(
            self._edge_length(graph, u, v) for u, v in zip(path[:-1], path[1:], strict=False)
        )
        duration_s = distance_m / self._speed(request.profile)

        logger.info(
            "routing.astar",
            extra={
                "nodes": len(path),
                "distance_m": round(distance_m, 1),
                "profile": request.profile.value,
            },
        )
        return self._build_response(
            request=request,
            coordinates=coordinates,
            distance_m=distance_m,
            duration_s=duration_s,
            source=RouteSource.ASTAR,
            warnings=[],
        )

    def _heuristic(self, graph: Any) -> Any:
        def heuristic(current: Any, target: Any) -> float:
            try:
                a = graph.nodes[current]
                b = graph.nodes[target]
                return haversine_m(float(a["y"]), float(a["x"]), float(b["y"]), float(b["x"]))
            except (KeyError, TypeError, ValueError):
                return 0.0  # admissível: degrada para Dijkstra

        return heuristic

    def _edge_length(self, graph: Any, u: Any, v: Any) -> float:
        data = graph.get_edge_data(u, v)
        if not data:
            return self._node_distance(graph, u, v)

        edges = data.values() if graph.is_multigraph() else (data,)
        lengths: list[float] = []
        for edge in edges:
            length = edge.get("length")
            if length is None:
                continue
            try:
                lengths.append(float(length))
            except (TypeError, ValueError):
                continue

        return min(lengths) if lengths else self._node_distance(graph, u, v)

    @staticmethod
    def _node_distance(graph: Any, u: Any, v: Any) -> float:
        a = graph.nodes[u]
        b = graph.nodes[v]
        return haversine_m(float(a["y"]), float(a["x"]), float(b["y"]), float(b["x"]))

    async def _plan_osrm(self, request: RouteRequest, warnings: list[str]) -> RouteResponse:
        osrm_route = await self._osrm.route(
            start_lat=request.start.lat,
            start_lon=request.start.lon,
            end_lat=request.end.lat,
            end_lon=request.end.lon,
            profile=request.profile.value,
        )

        if self._settings.osrm_public_demo:
            warnings.append(
                "OSRM público: a qualidade/aderência ao perfil pode variar. "
                "Em produção, use uma instância OSRM com o perfil correto."
            )

        logger.info(
            "routing.osrm",
            extra={
                "distance_m": round(osrm_route.distance_m, 1),
                "profile": request.profile.value,
            },
        )
        return self._build_response(
            request=request,
            coordinates=osrm_route.coordinates,
            distance_m=osrm_route.distance_m,
            duration_s=osrm_route.duration_s,
            source=RouteSource.OSRM,
            warnings=warnings,
        )

    def _straight_line(self, request: RouteRequest, warnings: list[str]) -> RouteResponse:
        distance_m = haversine_m(
            request.start.lat,
            request.start.lon,
            request.end.lat,
            request.end.lon,
        )
        return self._build_response(
            request=request,
            coordinates=[
                (request.start.lon, request.start.lat),
                (request.end.lon, request.end.lat),
            ],
            distance_m=distance_m,
            duration_s=distance_m / self._speed(request.profile),
            source=RouteSource.STRAIGHT_LINE,
            warnings=warnings,
        )

    def _speed(self, profile: RouteProfile) -> float:
        return {
            RouteProfile.BIKE: self._settings.bike_speed_mps,
            RouteProfile.FOOT: self._settings.foot_speed_mps,
            RouteProfile.CAR: self._settings.car_speed_mps,
        }[profile]

    def _build_response(
        self,
        *,
        request: RouteRequest,
        coordinates: list[tuple[float, float]],
        distance_m: float,
        duration_s: float,
        source: RouteSource,
        warnings: list[str],
    ) -> RouteResponse:
        return RouteResponse(
            geometry=LineStringGeometry(
                coordinates=[(round(lon, 7), round(lat, 7)) for lon, lat in coordinates]
            ),
            properties=RouteProperties(
                source=source,
                distance_m=round(distance_m, 1),
                duration_s=round(duration_s, 1),
                profile=request.profile,
                warnings=warnings,
            ),
            meta=RouteMeta(
                origin=request.start,
                destination=request.end,
                bbox=bbox(coordinates),
                poi_id=request.poi_id,
                poi_category=request.poi_category,
            ),
        )
