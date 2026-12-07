from __future__ import annotations

import time
from uuid import uuid4

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

from app.core.logging import get_logger, request_id_ctx

logger = get_logger(__name__)


class RequestContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request_id = request.headers.get("x-request-id") or uuid4().hex
        token = request_id_ctx.set(request_id)
        started = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            elapsed_ms = (time.perf_counter() - started) * 1000
            response.headers["x-request-id"] = request_id
            response.headers["server-timing"] = f"app;dur={elapsed_ms:.1f}"
            return response
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000
            logger.info(
                "http.request",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": status_code,
                    "duration_ms": round(elapsed_ms, 2),
                    "client": request.client.host if request.client else None,
                },
            )
            request_id_ctx.reset(token)


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Limite por cliente em janela fixa, em memória (uma réplica).

    O edge continua sendo o lugar preferido para limites globais; este é o piso de
    proteção quando a API é exposta por túnel público.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        requests: int,
        window_s: float,
        trust_forwarded_for: bool = False,
        exempt_paths: tuple[str, ...] = ("/health", "/ready"),
    ) -> None:
        super().__init__(app)
        self._requests = max(1, requests)
        self._window = max(1.0, float(window_s))
        self._trust_forwarded_for = trust_forwarded_for
        self._exempt = set(exempt_paths)
        self._hits: dict[str, tuple[float, int]] = {}

    def _client_key(self, request: Request) -> str:
        if self._trust_forwarded_for:
            # cf-connecting-ip é sobrescrito pelo Cloudflare; no XFF, o último hop é o
            # endereço visto pelo proxy confiável (entradas anteriores podem ser spoofadas).
            cloudflare = request.headers.get("cf-connecting-ip")
            if cloudflare:
                return cloudflare.strip()
            forwarded = request.headers.get("x-forwarded-for")
            if forwarded:
                return forwarded.split(",")[-1].strip()
        return request.client.host if request.client else "unknown"

    def _prune(self, now: float) -> None:
        expired = [key for key, (start, _) in self._hits.items() if now - start >= self._window]
        for key in expired:
            self._hits.pop(key, None)
        while len(self._hits) > 10_000:
            self._hits.pop(next(iter(self._hits)), None)

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.url.path in self._exempt:
            return await call_next(request)

        now = time.monotonic()
        key = self._client_key(request)
        window_start, count = self._hits.get(key, (now, 0))
        if now - window_start >= self._window:
            window_start, count = now, 0
        count += 1
        self._hits[key] = (window_start, count)
        if len(self._hits) > 10_000:
            self._prune(now)

        reset_after = max(0.0, self._window - (now - window_start))
        headers = {
            "x-ratelimit-limit": str(self._requests),
            "x-ratelimit-remaining": str(max(0, self._requests - count)),
            "x-ratelimit-reset": str(max(1, int(reset_after + 0.999))),
        }
        if count > self._requests:
            headers["retry-after"] = headers["x-ratelimit-reset"]
            return JSONResponse(
                status_code=429,
                content={
                    "error": {
                        "code": "rate_limited",
                        "message": "Muitas requisições; tente novamente em instantes.",
                    }
                },
                headers=headers,
            )

        response = await call_next(request)
        response.headers.update(headers)
        return response
