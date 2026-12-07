from __future__ import annotations

import asyncio

import pytest

torch = pytest.importorskip("torch")
pytest.importorskip("torch_geometric")

from fastapi.testclient import TestClient  # noqa: E402

from app.core.errors import ValidationFailed  # noqa: E402
from app.main import create_app  # noqa: E402
from app.modules.model.predictor import RouteDiffusionModel  # noqa: E402

HYPERPARAMS = {
    "hidden_dim": 8,
    "user_embed_dim": 4,
    "node_feat_dim": 4,
    "num_nodes": 12,
}


def _write_checkpoint(path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    model = RouteDiffusionModel(
        node_feat_dim=HYPERPARAMS["node_feat_dim"],
        user_embed_dim=HYPERPARAMS["user_embed_dim"],
        hidden_dim=HYPERPARAMS["hidden_dim"],
        num_nodes=HYPERPARAMS["num_nodes"],
    )
    torch.save(
        {
            "model_state_dict": model.state_dict(),
            "hyperparams": HYPERPARAMS,
            "node_to_idx": {100 + i: i for i in range(HYPERPARAMS["num_nodes"])},
        },
        path,
    )


def _payload(**overrides) -> dict:
    payload = {
        "x": torch.randn(HYPERPARAMS["num_nodes"], HYPERPARAMS["node_feat_dim"]).tolist(),
        "edge_index": [[0, 1, 2, 3], [1, 2, 3, 0]],
        "user_embed": [0.1] * HYPERPARAMS["user_embed_dim"],
        "seq_indices": [0, 1, 2],
        "top_k": 3,
    }
    payload.update(overrides)
    return payload


def test_checkpoint_predictor_registered_and_runs(settings):
    _write_checkpoint(settings.checkpoint_path)
    app = create_app(settings)
    with TestClient(app) as client:
        body = client.get("/api/v1/model").json()
        assert body["loaded"] is True
        assert body["predictor_registered"] is True

        result = asyncio.run(app.state.ctx.model.predict(_payload()))
        assert len(result["top_indices"]) == 1
        assert len(result["top_indices"][0]) == 3
        assert len(result["top_scores"][0]) == 3
        assert result["warnings"] == []

        with pytest.raises(ValidationFailed, match="payload do predictor"):
            asyncio.run(app.state.ctx.model.predict({"x": _payload()["x"]}))


def test_predict_endpoint_is_deterministic_with_seed(settings):
    _write_checkpoint(settings.checkpoint_path)
    app = create_app(settings)
    with TestClient(app) as client:
        payload = _payload(seed=7)
        first = client.post("/api/v1/model/predict", json=payload)
        second = client.post("/api/v1/model/predict", json=payload)

        assert first.status_code == 200
        assert first.json()["top_indices"] == second.json()["top_indices"]


def test_predict_endpoint_defaults_x_with_warning(settings):
    _write_checkpoint(settings.checkpoint_path)
    app = create_app(settings)
    with TestClient(app) as client:
        payload = _payload()
        payload.pop("x")
        response = client.post("/api/v1/model/predict", json=payload)

        assert response.status_code == 200
        assert response.json()["warnings"]


def test_predict_endpoint_rejects_wrong_x_shape(settings):
    _write_checkpoint(settings.checkpoint_path)
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/model/predict",
            json=_payload(x=[[0.0, 0.0, 0.0]]),
        )

        assert response.status_code == 400
        assert response.json()["error"]["code"] == "validation_error"


def test_predict_endpoint_derives_inputs_from_graph(settings):
    import pickle

    import networkx as nx

    _write_checkpoint(settings.checkpoint_path)
    graph = nx.MultiDiGraph()
    for i in range(6):
        graph.add_node(100 + i, x=-46.63 + i * 1e-4, y=-23.55 - i * 1e-4)
    for i in range(5):
        graph.add_edge(100 + i, 101 + i, length=10.0)
    settings.graph_cache_path.parent.mkdir(parents=True, exist_ok=True)
    with settings.graph_cache_path.open("wb") as handle:
        pickle.dump(graph, handle)

    app = create_app(settings)
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/model/predict",
            json={
                "seq_node_ids": [100, 101, 102],
                "user_embed": [0.1] * HYPERPARAMS["user_embed_dim"],
                "seed": 1,
            },
        )

        assert response.status_code == 200
        warnings = response.json()["warnings"]
        assert any("x derivado" in warning for warning in warnings)
        assert any("edge_index derivado" in warning for warning in warnings)


def test_predict_without_predictor_returns_503(client):
    response = client.post("/api/v1/model/predict", json=_payload())
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "service_unavailable"
