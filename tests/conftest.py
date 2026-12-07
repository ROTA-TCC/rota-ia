from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        environment="test",
        debug=True,
        log_json=False,
        cache_dir=tmp_path / "cache",
        checkpoint_path=tmp_path / "checkpoints" / "model.pt",
        graph_cache_path=tmp_path / "cache" / "graph.pkl",
        graph_download_on_missing=False,
        overpass_hosts=[],
        poi_fallback_enabled=True,
        poi_image_enrichment_enabled=False,
        rate_limit_enabled=False,
        osrm_base_url="http://osrm.invalid",
        routing_timeout_s=1.0,
        cors_origins=[],
    )


@pytest.fixture
def app(settings: Settings):
    return create_app(settings)


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client
