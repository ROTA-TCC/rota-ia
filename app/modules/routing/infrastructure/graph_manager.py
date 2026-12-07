from __future__ import annotations

import asyncio
import pickle
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.core.logging import get_logger
from app.shared.geo import haversine_m

logger = get_logger(__name__)


class GraphRoutingError(Exception):
    pass


class GraphManager:
    # Pickle é usado apenas para cache local gerado pelo próprio backend.
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._graph: Any | None = None
        self._source: str = "unavailable"
        self._error: str | None = None
        self._lock = asyncio.Lock()

    @property
    def graph(self) -> Any | None:
        return self._graph

    @property
    def source(self) -> str:
        return self._source

    async def load(self) -> None:
        async with self._lock:
            if self._graph is not None:
                return

            cache_path = self._settings.graph_cache_path
            if cache_path.exists():
                try:
                    self._graph = await asyncio.to_thread(self._read_cache, cache_path)
                    self._source = "cache"
                    logger.info(
                        "graph.loaded",
                        extra={
                            "source": "cache",
                            "nodes": self._graph.number_of_nodes(),
                            "edges": self._graph.number_of_edges(),
                        },
                    )
                    return
                except Exception as exc:  # noqa: BLE001 - cache corrompido é esperado
                    self._error = f"{type(exc).__name__}: {exc}"
                    logger.warning("graph.cache.invalid", extra={"error": self._error})

            if not self._settings.graph_download_on_missing:
                self._source = "unavailable"
                logger.warning("graph.download.disabled")
                return

            try:
                self._graph = await asyncio.to_thread(self._download)
                self._source = "download"
                self._error = None
                logger.info(
                    "graph.loaded",
                    extra={
                        "source": "download",
                        "nodes": self._graph.number_of_nodes(),
                        "edges": self._graph.number_of_edges(),
                    },
                )
            except Exception as exc:  # noqa: BLE001 - osmnx é opcional
                self._graph = None
                self._source = "unavailable"
                self._error = f"{type(exc).__name__}: {exc}"
                logger.warning("graph.download.failed", extra={"error": self._error})

    def _read_cache(self, path: Path) -> Any:
        with path.open("rb") as handle:
            graph = pickle.load(handle)  # noqa: S301 - cache local confiável
        if not hasattr(graph, "nodes") or graph.number_of_nodes() == 0:
            raise ValueError("cache sem nós")
        return graph

    def _download(self) -> Any:
        import osmnx as ox

        settings = self._settings
        graph = ox.graph_from_point(
            (settings.graph_center_lat, settings.graph_center_lon),
            dist=settings.graph_radius_m,
            network_type=settings.graph_network_type,
        )
        if graph.number_of_nodes() == 0:
            raise ValueError("grafo baixado sem nós")

        settings.graph_cache_path.parent.mkdir(parents=True, exist_ok=True)
        with settings.graph_cache_path.open("wb") as handle:
            pickle.dump(graph, handle, protocol=pickle.HIGHEST_PROTOCOL)
        return graph

    def nearest_node(self, lat: float, lon: float) -> Any:
        graph = self._graph
        if graph is None:
            raise GraphRoutingError("Grafo local não carregado.")

        if graph.graph.get("crs"):
            try:
                import osmnx as ox

                return ox.distance.nearest_nodes(graph, lon, lat)
            except ImportError:
                pass
            except Exception:  # noqa: BLE001 - grafo pode não ser compatível com osmnx
                logger.debug("graph.nearest.osmnx_failed", exc_info=True)

        # Fallback linear para grafos pequenos ou sem metadados do osmnx.
        best_node: Any | None = None
        best_distance = float("inf")
        for node, data in graph.nodes(data=True):
            node_lat = data.get("y")
            node_lon = data.get("x")
            if node_lat is None or node_lon is None:
                continue
            distance = haversine_m(lat, lon, float(node_lat), float(node_lon))
            if distance < best_distance:
                best_distance = distance
                best_node = node
        if best_node is None:
            raise GraphRoutingError("Grafo sem coordenadas de nós.") from None
        return best_node

    def node_distance_m(self, node: Any, lat: float, lon: float) -> float:
        graph = self._graph
        if graph is None:
            raise GraphRoutingError("Grafo local não carregado.")
        data = graph.nodes[node]
        return haversine_m(lat, lon, float(data["y"]), float(data["x"]))

    def status(self) -> dict[str, Any]:
        graph = self._graph
        return {
            "loaded": graph is not None,
            "source": self._source,
            "nodes": graph.number_of_nodes() if graph is not None else 0,
            "edges": graph.number_of_edges() if graph is not None else 0,
            "cache_path": str(self._settings.graph_cache_path),
            "error": self._error,
        }
