from __future__ import annotations

from dataclasses import dataclass

import httpx

from app.core.config import Settings
from app.core.errors import UpstreamUnavailable
from app.core.logging import get_logger

logger = get_logger(__name__)


@dataclass(slots=True)
class OSRMRoute:
    distance_m: float
    duration_s: float
    coordinates: list[tuple[float, float]]  # [lon, lat]


class OSRMClient:
    def __init__(self, settings: Settings, http: httpx.AsyncClient) -> None:
        self._settings = settings
        self._http = http

    async def route(
        self,
        *,
        start_lat: float,
        start_lon: float,
        end_lat: float,
        end_lon: float,
        profile: str,
    ) -> OSRMRoute:
        base = self._settings.osrm_base_url.rstrip("/")
        url = f"{base}/route/v1/{profile}/{start_lon},{start_lat};{end_lon},{end_lat}"
        params = {
            "overview": "full",
            "geometries": "geojson",
            "alternatives": "false",
            "steps": "false",
        }

        try:
            response = await self._http.get(
                url,
                params=params,
                timeout=self._settings.routing_timeout_s,
            )
        except httpx.HTTPError as exc:
            raise UpstreamUnavailable(
                "OSRM indisponível.",
                details={"error": type(exc).__name__},
            ) from exc

        if response.status_code != 200:
            raise UpstreamUnavailable(
                "OSRM retornou erro.",
                details={"status_code": response.status_code},
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamUnavailable("OSRM retornou JSON inválido.") from exc

        routes = payload.get("routes") or []
        if not routes:
            raise UpstreamUnavailable(
                "OSRM não encontrou rota.",
                details={"code": payload.get("code")},
            )

        route = routes[0]
        coordinates = [(float(lon), float(lat)) for lon, lat in route["geometry"]["coordinates"]]
        if len(coordinates) < 2:
            raise UpstreamUnavailable("OSRM retornou geometria vazia.")

        logger.info(
            "osrm.route",
            extra={
                "profile": profile,
                "distance_m": round(float(route["distance"]), 1),
            },
        )
        return OSRMRoute(
            distance_m=float(route["distance"]),
            duration_s=float(route["duration"]),
            coordinates=coordinates,
        )
