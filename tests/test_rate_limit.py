from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app


def _app(settings, **overrides):
    values = {
        "rate_limit_enabled": True,
        "rate_limit_requests": 2,
        "rate_limit_window_s": 60,
        "debug": False,
    }
    values.update(overrides)
    return create_app(settings.model_copy(update=values))


def test_rate_limit_returns_429_with_headers(settings):
    with TestClient(_app(settings)) as client:
        assert client.get("/health").status_code == 200

        assert client.get("/api/v1/model").status_code == 200
        assert client.get("/api/v1/model").status_code == 200
        limited = client.get("/api/v1/model")

        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "rate_limited"
        assert limited.headers["retry-after"]
        assert limited.headers["x-ratelimit-remaining"] == "0"

        # Probes não consomem o limite.
        assert client.get("/health").status_code == 200
        assert client.get("/ready").status_code == 200


def test_rate_limit_uses_forwarded_for_when_enabled(settings):
    with TestClient(_app(settings, rate_limit_requests=1)) as client:
        assert (
            client.get(
                "/api/v1/model", headers={"x-forwarded-for": "203.0.113.10"}
            ).status_code
            == 200
        )
        assert (
            client.get(
                "/api/v1/model", headers={"x-forwarded-for": "203.0.113.10"}
            ).status_code
            == 429
        )
        # Entradas à esquerda do XFF podem ser spoofadas; vale o último hop.
        assert (
            client.get(
                "/api/v1/model", headers={"x-forwarded-for": "198.51.100.9, 203.0.113.10"}
            ).status_code
            == 429
        )
        assert (
            client.get(
                "/api/v1/model", headers={"x-forwarded-for": "203.0.113.11"}
            ).status_code
            == 200
        )
