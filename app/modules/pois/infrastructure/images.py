from __future__ import annotations

import asyncio
from typing import Any

import httpx

from app.core.config import Settings
from app.core.logging import get_logger
from app.shared.cache import TTLCache

logger = get_logger(__name__)

WIKIPEDIA_API = "https://pt.wikipedia.org/w/api.php"


class WikipediaImageClient:
    """Busca a foto de um verbete geograficamente próximo para enriquecer um POI."""

    def __init__(self, settings: Settings, http: httpx.AsyncClient) -> None:
        self._settings = settings
        self._http = http
        self._cache = TTLCache(ttl_s=settings.poi_image_cache_ttl_s, max_entries=2048)
        # Evita rajadas no mesmo IP; a API do Wikimedia limita requisições paralelas.
        self._semaphore = asyncio.Semaphore(1)

    async def nearby_image(self, lat: float, lon: float) -> str | None:
        # ~11 m de precisão: POIs vizinhos compartilham a mesma consulta.
        key = f"{lat:.4f},{lon:.4f}"
        result = await self._cache.get_or_set_result(key, lambda: self._fetch(lat, lon))
        return result.value

    async def _get(self, params: dict[str, Any]) -> httpx.Response:
        async with self._semaphore:
            response = await self._http.get(
                WIKIPEDIA_API,
                params=params,
                headers={"User-Agent": self._settings.http_user_agent},
                timeout=self._settings.poi_image_timeout_s,
            )
            if response.status_code == 429:
                await asyncio.sleep(min(0.4, self._settings.poi_image_timeout_s))
                response = await self._http.get(
                    WIKIPEDIA_API,
                    params=params,
                    headers={"User-Agent": self._settings.http_user_agent},
                    timeout=self._settings.poi_image_timeout_s,
                )
            return response

    async def _fetch(self, lat: float, lon: float) -> str | None:
        try:
            titles = await self._nearby_titles(lat, lon)
            if not titles:
                return None
            return await self._page_image(titles)
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            logger.info("pois.images.failed", extra={"error": type(exc).__name__})
            return None

    async def _nearby_titles(self, lat: float, lon: float) -> list[str]:
        params = {
            "action": "query",
            "format": "json",
            "formatversion": 2,
            "list": "geosearch",
            "gscoord": f"{lat}|{lon}",
            "gsradius": self._settings.poi_image_search_radius_m,
            "gslimit": 5,
            "gsnamespace": 0,
        }
        for attempt in range(2):
            response = await self._get(params)
            if response.status_code != 200:
                logger.info("pois.images.http_error", extra={"status": response.status_code})
                return []
            payload = response.json()
            if payload.get("error"):
                # A busca geográfica do Wikimedia às vezes responde "too busy" com 200.
                logger.info(
                    "pois.images.api_error",
                    extra={"code": payload["error"].get("code")},
                )
                if attempt == 0:
                    await asyncio.sleep(0.3)
                    continue
                return []
            items = (payload.get("query") or {}).get("geosearch") or []
            return [str(item["title"]) for item in items if item.get("title")]
        return []

    async def _page_image(self, titles: list[str]) -> str | None:
        response = await self._get(
            {
                "action": "query",
                "format": "json",
                "formatversion": 2,
                "titles": "|".join(titles),
                "prop": "pageimages",
                "piprop": "thumbnail",
                "pithumbsize": 640,
            }
        )
        if response.status_code != 200:
            logger.info("pois.images.http_error", extra={"status": response.status_code})
            return None

        pages = (response.json().get("query") or {}).get("pages") or []
        by_title = {
            str(page.get("title")): (page.get("thumbnail") or {}).get("source")
            for page in pages
        }
        for title in titles:
            url = by_title.get(title)
            if url:
                return str(url)
        return None
