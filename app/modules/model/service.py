from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from app.core.config import Settings
from app.core.errors import ServiceUnavailable
from app.core.logging import get_logger

logger = get_logger(__name__)


class ModelService:
    """Carrega metadados do checkpoint; inferência só fica ativa com predictor registrado."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._loaded = False
        self._metadata: dict[str, Any] = {}
        self._error: str | None = None
        self._predictor: Callable[[Any], Any] | None = None

    @property
    def loaded(self) -> bool:
        return self._loaded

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

    async def predict(self, payload: Any) -> Any:
        if self._predictor is None:
            raise ServiceUnavailable(
                "Modelo sem predictor registrado. "
                "Use ModelService.register_predictor() ao integrar a inferência."
            )
        return await asyncio.to_thread(self._predictor, payload)

    def info(self) -> dict[str, Any]:
        return {
            "checkpoint": str(self._settings.checkpoint_path),
            "checkpoint_exists": self._settings.checkpoint_path.exists(),
            "loaded": self._loaded,
            "predictor_registered": self._predictor is not None,
            "hyperparams": self._metadata,
            "error": self._error,
        }
