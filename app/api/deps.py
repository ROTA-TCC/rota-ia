from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import Request

if TYPE_CHECKING:
    from app.core.state import AppState


def get_state(request: Request) -> AppState:
    return request.app.state.ctx
