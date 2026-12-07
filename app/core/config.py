from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# Só instâncias com cobertura mundial: hosts regionais retornam 200 vazio fora da região.
DEFAULT_OVERPASS_HOSTS = [
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass-api.de/api/interpreter",
]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="ROTAS_",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "Rotas IA"
    version: str = "2.0.0"
    environment: Literal["development", "test", "staging", "production"] = "development"
    debug: bool = False
    host: str = "0.0.0.0"
    port: int = 8000
    api_prefix: str = "/api/v1"
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)

    log_level: str = "INFO"
    log_json: bool = True

    cache_dir: Path = Path("./cache")
    checkpoint_path: Path = Path("./checkpoints/route_diffusion_sao_paulo.pt")

    overpass_hosts: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: list(DEFAULT_OVERPASS_HOSTS)
    )
    overpass_timeout_s: float = 25.0
    overpass_query_timeout_s: int = 20
    overpass_retries: int = 2
    overpass_cache_ttl_s: int = 300
    overpass_cache_max_entries: int = 512
    overpass_circuit_failure_threshold: int = 3
    overpass_circuit_reset_s: float = 60.0
    http_user_agent: str = "RotasIA/2.0 (educational-project; contact@example.com)"

    poi_default_radius_m: int = 1500
    poi_max_radius_m: int = 5000
    poi_default_categories: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["cafe", "restaurant", "viewpoint", "park"]
    )
    poi_default_limit: int = 100
    poi_max_limit: int = 500
    poi_search_timeout_s: float = 6.0
    poi_image_enrichment_enabled: bool = True
    poi_image_enrichment_max: int = 8
    poi_image_timeout_s: float = 1.5
    poi_image_budget_s: float = 2.5
    poi_image_search_radius_m: int = 500
    poi_image_cache_ttl_s: int = 86_400
    poi_along_route_default_radius_m: int = 250
    poi_along_route_max_radius_m: int = 1000
    poi_along_route_max_length_m: int = 50_000
    poi_along_route_max_query_points: int = 120
    poi_fallback_enabled: bool = True

    rate_limit_enabled: bool = True
    rate_limit_requests: int = 120
    rate_limit_window_s: int = 60
    rate_limit_trust_forwarded_for: bool = True

    graph_cache_path: Path = Path("./cache/graph_sao_paulo.pkl")
    graph_center_lat: float = -23.5505
    graph_center_lon: float = -46.6333
    graph_radius_m: int = 800
    graph_network_type: str = "bike"
    graph_download_on_missing: bool = True
    routing_max_snap_m: float = 500.0

    osrm_base_url: str = "https://router.project-osrm.org"
    osrm_public_demo: bool = True
    routing_timeout_s: float = 15.0

    model_min_confidence: float = 1e-3
    model_max_detour_ratio: float = 1.5
    model_sequence_len: int = 15
    model_waypoint_candidates: int = 5
    model_seed: int = 42

    bike_speed_mps: float = 4.17
    foot_speed_mps: float = 1.4
    car_speed_mps: float = 11.1

    @field_validator("cors_origins", "overpass_hosts", "poi_default_categories", mode="before")
    @classmethod
    def _decode_csv(cls, value: object) -> object:
        # NoDecode entrega a string bruta do env; aceitamos CSV e JSON para facilitar deploys.
        if isinstance(value, str):
            value = value.strip()
            if value.startswith("["):
                parsed = json.loads(value)
                if not isinstance(parsed, list):
                    raise ValueError("esperava uma lista JSON")
                return parsed
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("log_level")
    @classmethod
    def _upper_log_level(cls, value: str) -> str:
        return value.upper()

    @field_validator("cache_dir", "checkpoint_path", "graph_cache_path", mode="before")
    @classmethod
    def _expand_path(cls, value: object) -> object:
        if isinstance(value, str):
            return Path(value).expanduser()
        return value

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def is_debug_enabled(self) -> bool:
        return self.debug and not self.is_production


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
