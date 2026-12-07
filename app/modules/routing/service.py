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


def _model_unavailable_reason(model: Any | None) -> str:
    if model is None or not model.loaded:
        return "Modelo indisponível; rota A* mantida."
    return "Modelo sem confiança suficiente; rota A* mantida."


class RouteService:
    def __init__(
        self,
        settings: Settings,
        graph_manager: GraphManager,
        osrm: OSRMClient,
        model: Any | None = None,
    ) -> None:
        self._settings = settings
        self._graph = graph_manager
        self._osrm = osrm
        self._model = model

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
            path, coordinates, distance_m = self._astar_route(graph, origin, destination)
        except (nx.NetworkXNoPath, nx.NodeNotFound) as exc:
            raise GraphRoutingError("Sem caminho no grafo local.") from exc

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

    def _astar_route(
        self, graph: Any, origin: Any, destination: Any
    ) -> tuple[list[Any], list[tuple[float, float]], float]:
        path = nx.astar_path(
            graph,
            origin,
            destination,
            heuristic=self._heuristic(graph),
            weight="length",
        )
        coordinates = [
            (float(graph.nodes[node]["x"]), float(graph.nodes[node]["y"])) for node in path
        ]
        distance_m = sum(
            self._edge_length(graph, u, v) for u, v in zip(path[:-1], path[1:], strict=False)
        )
        return path, coordinates, distance_m

    async def plan_guided(self, request: RouteRequest) -> RouteResponse:
        """Usa o modelo como propositor de waypoint, com gate de confiança e fallback.

        O modelo nunca define a geometria final: waypoints sugeridos são validados
        no grafo e a rota é reconstruída pelo A*, garantindo LineString sobre as
        arestas reais.
        """
        graph = self._graph.graph
        if graph is None:
            response = await self.plan(request)
            response.properties.warnings.append("Grafo local indisponível; rota base mantida.")
            return response

        try:
            origin = self._graph.nearest_node(request.start.lat, request.start.lon)
            destination = self._graph.nearest_node(request.end.lat, request.end.lon)
            max_snap = max(
                self._graph.node_distance_m(origin, request.start.lat, request.start.lon),
                self._graph.node_distance_m(destination, request.end.lat, request.end.lon),
            )
            if max_snap > self._settings.routing_max_snap_m:
                raise GraphRoutingError(
                    f"Pontos fora da cobertura do grafo local (snap de {max_snap:.0f} m)."
                )
            if origin == destination:
                return self._straight_line(request, [])
            baseline_path, baseline_coords, baseline_distance = await asyncio.to_thread(
                self._astar_route, graph, origin, destination
            )
        except Exception as exc:  # noqa: BLE001 - fallback deliberado
            response = await self.plan(request)
            response.properties.warnings.append(
                f"Rota guiada indisponível ({exc}); rota base mantida."
            )
            return response

        suggestions = await self._model_waypoints(graph, baseline_path, destination)
        if not suggestions:
            return self._build_response(
                request=request,
                coordinates=baseline_coords,
                distance_m=baseline_distance,
                duration_s=baseline_distance / self._speed(request.profile),
                source=RouteSource.ASTAR,
                warnings=[_model_unavailable_reason(self._model)],
            )

        best: tuple[float, Any, list[tuple[float, float]], float] | None = None
        for node, score in suggestions:
            try:
                _, coords_a, distance_a = await asyncio.to_thread(
                    self._astar_route, graph, origin, node
                )
                _, coords_b, distance_b = await asyncio.to_thread(
                    self._astar_route, graph, node, destination
                )
            except (nx.NetworkXNoPath, nx.NodeNotFound):
                continue
            total = distance_a + distance_b
            if total > baseline_distance * self._settings.model_max_detour_ratio:
                continue
            if best is None or score > best[0]:
                best = (score, node, coords_a + coords_b[1:], total)

        if best is None:
            return self._build_response(
                request=request,
                coordinates=baseline_coords,
                distance_m=baseline_distance,
                duration_s=baseline_distance / self._speed(request.profile),
                source=RouteSource.ASTAR,
                warnings=[
                    "Sugestões do modelo descartadas (fora do grafo ou acima do desvio "
                    "máximo); rota A* mantida."
                ],
            )

        score, node, coordinates, distance_m = best
        logger.info(
            "routing.model_guided",
            extra={
                "waypoint": node,
                "score": score,
                "distance_m": round(distance_m, 1),
                "baseline_m": round(baseline_distance, 1),
            },
        )
        return self._build_response(
            request=request,
            coordinates=coordinates,
            distance_m=distance_m,
            duration_s=distance_m / self._speed(request.profile),
            source=RouteSource.MODEL_GUIDED,
            warnings=[f"Rota guiada pelo modelo via nó {node} (score {score:.2e})."],
        )

    async def _model_waypoints(
        self, graph: Any, baseline_path: list[Any], destination: Any
    ) -> list[tuple[Any, float]]:
        model = self._model
        if model is None or not model.loaded or not model.predictor_registered:
            return []

        node_to_idx = model.node_to_idx
        # O destino não entra na sequência: queremos prever o próximo nó a partir do caminho.
        path_for_sequence = baseline_path[:-1] if len(baseline_path) > 1 else baseline_path
        sequence = [
            node
            for node in path_for_sequence[: self._settings.model_sequence_len]
            if node in node_to_idx
        ]
        if len(sequence) < 2:
            return []

        # torch/PyG só são importados quando o predictor está de fato registrado.
        from app.modules.model.graph_inputs import build_edge_index, build_node_features

        try:
            x = await asyncio.to_thread(build_node_features, graph, node_to_idx)
            edge_index = await asyncio.to_thread(build_edge_index, graph, node_to_idx)
            result = await model.predict(
                {
                    "x": x,
                    "edge_index": edge_index,
                    "seq_indices": sequence,
                    "top_k": self._settings.model_waypoint_candidates,
                    "seed": self._settings.model_seed,
                }
            )
        except Exception:  # noqa: BLE001 - modelo é opcional no roteamento
            logger.exception("routing.model.failed")
            return []

        scores = (result.get("top_scores") or [[]])[0]
        indices = (result.get("top_indices") or [[]])[0]
        if not scores or scores[0] < self._settings.model_min_confidence:
            return []

        idx_to_node = {index: node for node, index in node_to_idx.items()}
        last_to_destination = self._node_distance_to(graph, sequence[-1], destination)
        waypoints: list[tuple[Any, float]] = []
        for index, score in zip(indices, scores, strict=False):
            node = idx_to_node.get(int(index))
            if node is None or node not in graph or node in baseline_path:
                continue
            if self._node_distance_to(graph, node, destination) >= last_to_destination:
                continue
            waypoints.append((node, float(score)))
        return waypoints

    @staticmethod
    def _node_distance_to(graph: Any, node: Any, target: Any) -> float:
        a = graph.nodes[node]
        b = graph.nodes[target]
        return haversine_m(float(a["y"]), float(a["x"]), float(b["y"]), float(b["x"]))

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
