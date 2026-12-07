from __future__ import annotations

import networkx as nx

START = {"lat": -23.5614, "lon": -46.6559}
END = {"lat": -23.5520, "lon": -46.6400}


class FailOSRM:
    async def route(self, **kwargs):  # pragma: no cover - só falha se for chamado
        raise AssertionError("OSRM não deveria ser chamado quando o A* funciona")


def _graph() -> nx.MultiDiGraph:
    graph = nx.MultiDiGraph()
    graph.add_node(1, y=START["lat"], x=START["lon"])
    graph.add_node(2, y=-23.5567, x=-46.6479)
    graph.add_node(3, y=-23.5535, x=-46.6425)
    graph.add_node(4, y=END["lat"], x=END["lon"])
    # Rota base 1 -> 2 -> 4 = 4000 m; via waypoint 3 = 5000 m (1.25x).
    # Comprimentos >= distância geométrica mantêm a heurística haversine admissível.
    graph.add_edge(1, 2, length=2000.0)
    graph.add_edge(2, 4, length=2000.0)
    graph.add_edge(1, 3, length=2500.0)
    graph.add_edge(3, 4, length=2500.0)
    return graph


def _prepare(app, scores: list[float], indices: list[int]) -> None:
    app.state.ctx.graph._graph = _graph()
    app.state.ctx.graph._source = "test"
    app.state.ctx.routes._osrm = FailOSRM()
    app.state.ctx.model._loaded = True
    app.state.ctx.model._payload = {
        "node_to_idx": {1: 0, 2: 1, 3: 2, 4: 3},
        "hyperparams": {
            "hidden_dim": 8,
            "user_embed_dim": 4,
            "node_feat_dim": 4,
            "num_nodes": 4,
        },
    }
    app.state.ctx.model.register_predictor(
        lambda payload: {
            "top_indices": [indices],
            "top_scores": [scores],
            "warnings": [],
        }
    )


def test_guided_route_uses_confident_waypoint(client, app):
    _prepare(app, scores=[0.9, 0.1], indices=[2, 0])

    response = client.post(
        "/api/v1/routes/guided",
        json={"start": START, "end": END},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["properties"]["source"] == "model_guided"
    assert body["properties"]["distance_m"] == 5000.0
    coordinates = body["geometry"]["coordinates"]
    assert len(coordinates) == 3
    assert coordinates[1] == [-46.6425, -23.5535]


def test_guided_route_rejects_low_confidence(client, app):
    _prepare(app, scores=[1e-6], indices=[2])

    response = client.post(
        "/api/v1/routes/guided",
        json={"start": START, "end": END},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["properties"]["source"] == "astar"
    assert body["properties"]["distance_m"] == 4000.0
    assert any("sem confiança" in warning for warning in body["properties"]["warnings"])


def test_guided_route_without_model_falls_back(client, app):
    app.state.ctx.graph._graph = _graph()
    app.state.ctx.graph._source = "test"
    app.state.ctx.routes._osrm = FailOSRM()

    response = client.post(
        "/api/v1/routes/guided",
        json={"start": START, "end": END},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["properties"]["source"] == "astar"
    assert any("Modelo indisponível" in warning for warning in body["properties"]["warnings"])


def test_guided_route_discards_waypoint_above_detour_limit(client, app):
    _prepare(app, scores=[0.9], indices=[2])
    app.state.ctx.settings.model_max_detour_ratio = 1.1

    response = client.post(
        "/api/v1/routes/guided",
        json={"start": START, "end": END},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["properties"]["source"] == "astar"
    assert any("desvio" in warning for warning in body["properties"]["warnings"])
