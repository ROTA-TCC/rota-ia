from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from typing import Any

from app.core.config import Settings
from app.core.errors import ServiceUnavailable, ValidationFailed
from app.core.logging import get_logger

logger = get_logger(__name__)


class ModelService:
    """Carrega metadados do checkpoint; inferência só fica ativa com predictor registrado."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._loaded = False
        self._metadata: dict[str, Any] = {}
        self._error: str | None = None
        self._payload: Any | None = None
        self._predictor: Callable[[Any], Any] | None = None

    @property
    def loaded(self) -> bool:
        return self._loaded

    @property
    def payload(self) -> Any | None:
        """Conteúdo bruto do checkpoint, usado para montar o predictor."""
        return self._payload

    @property
    def node_to_idx(self) -> dict[int, int]:
        """Mapeamento ID OSM -> índice salvo no checkpoint."""
        payload = self._payload
        mapping = payload.get("node_to_idx") if isinstance(payload, dict) else None
        return mapping if isinstance(mapping, dict) else {}

    @property
    def predictor_registered(self) -> bool:
        return self._predictor is not None

    def register_predictor(self, predictor: Callable[[Any], Any]) -> None:
        self._predictor = predictor

    async def load(self) -> None:
        checkpoint = self._settings.checkpoint_path
        if not checkpoint.exists():
            logger.info("model.checkpoint.absent", extra={"path": str(checkpoint)})
            return

        try:
            import torch
        except ImportError:
            self._error = "PyTorch não instalado"
            logger.warning("model.torch.unavailable")
            return

        try:
            payload = await asyncio.to_thread(self._load_checkpoint, torch, checkpoint)
        except Exception as exc:  # noqa: BLE001 - checkpoint inválido não derruba o app
            self._error = f"{type(exc).__name__}: {exc}"
            logger.warning("model.checkpoint.invalid", extra={"error": self._error})
            return

        hyperparams = payload.get("hyperparams") if isinstance(payload, dict) else None
        self._metadata = dict(hyperparams) if isinstance(hyperparams, dict) else {}
        self._payload = payload
        self._loaded = True
        self._error = None
        logger.info(
            "model.checkpoint.loaded",
            extra={"keys": sorted(payload.keys()) if isinstance(payload, dict) else []},
        )

    @staticmethod
    def _load_checkpoint(torch_module: Any, path: Any) -> Any:
        try:
            return torch_module.load(path, map_location="cpu", weights_only=False)
        except TypeError:
            # Compatibilidade com torch < 2.0, que não aceita `weights_only`.
            return torch_module.load(path, map_location="cpu")

    async def predict(self, payload: Any, graph: Any | None = None) -> Any:
        if self._predictor is None:
            raise ServiceUnavailable(
                "Modelo sem predictor registrado. "
                "Use ModelService.register_predictor() ao integrar a inferência."
            )
        prepared, warnings = self._prepare_payload(payload, graph)
        result = await asyncio.to_thread(self._predictor, prepared)
        if warnings and isinstance(result, dict):
            result["warnings"] = warnings + list(result.get("warnings") or [])
        return result

    def _prepare_payload(
        self, payload: Mapping[str, Any], graph: Any | None
    ) -> tuple[dict[str, Any], list[str]]:
        """Completa o payload com o grafo local e o mapeamento do checkpoint."""
        from app.modules.model.graph_inputs import (
            build_edge_index,
            build_node_features,
            sequence_indices,
        )

        prepared = dict(payload)
        warnings: list[str] = []
        node_to_idx = self.node_to_idx

        if prepared.get("seq_indices") is None and prepared.get("seq_node_ids"):
            prepared["seq_indices"] = sequence_indices(prepared["seq_node_ids"], node_to_idx)

        if graph is not None and node_to_idx:
            if prepared.get("x") is None:
                prepared["x"] = build_node_features(graph, node_to_idx)
                warnings.append("x derivado do grafo local (grau e coordenadas OSM).")
            if prepared.get("edge_index") is None:
                prepared["edge_index"] = build_edge_index(graph, node_to_idx)
                warnings.append("edge_index derivado do grafo local.")

        if prepared.get("edge_index") is None:
            raise ValidationFailed(
                "payload do predictor sem edge_index e sem grafo local para derivá-lo."
            )
        return prepared, warnings

    def info(self) -> dict[str, Any]:
        return {
            "checkpoint": str(self._settings.checkpoint_path),
            "checkpoint_exists": self._settings.checkpoint_path.exists(),
            "loaded": self._loaded,
            "predictor_registered": self._predictor is not None,
            "hyperparams": self._metadata,
            "error": self._error,
        }
