from __future__ import annotations


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["environment"] == "test"
    assert response.headers["x-request-id"]


def test_ready(client):
    response = client.get("/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["checks"]["http_client"] is True
    assert body["checks"]["graph_loaded"] is False
    assert body["capabilities"]["routes"]["engine"] == "osrm"
    assert body["capabilities"]["guided_routes"]["degraded"] is True
    assert any("Grafo local" in warning for warning in body["warnings"])


def test_model_info(client):
    response = client.get("/api/v1/model")
    assert response.status_code == 200
    body = response.json()
    assert body["loaded"] is False
    assert body["predictor_registered"] is False


def test_request_id_echo(client):
    response = client.get("/health", headers={"x-request-id": "abc-123"})
    assert response.headers["x-request-id"] == "abc-123"
    assert "server-timing" in response.headers


def test_debug_hidden_when_disabled(settings):
    from fastapi.testclient import TestClient

    from app.main import create_app

    app = create_app(settings.model_copy(update={"debug": False}))
    with TestClient(app) as client:
        assert client.get("/api/v1/debug/state").status_code == 404


def test_debug_routes_match_openapi_contract(settings):
    from app.main import create_app

    disabled = create_app(settings.model_copy(update={"debug": False}))
    assert "/api/v1/debug/state" not in disabled.openapi()["paths"]

    enabled = create_app(settings.model_copy(update={"debug": True}))
    assert "/api/v1/debug/state" in enabled.openapi()["paths"]
    assert "/api/v1/debug/overpass" in enabled.openapi()["paths"]
