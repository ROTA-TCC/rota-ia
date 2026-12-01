from __future__ import annotations

import networkx as nx

from app.modules.routing.infrastructure.osrm import OSRMRoute

START = {"lat": -23.5614, "lon": -46.6559}
END = {"lat": -23.5520, "lon": -46.6400}


class StubOSRM:
    def __init__(self, distance_m: float = 1234.5) -> None:
        self.distance_m = distance_m
        self.calls = 0

    async def route(self, **kwargs) -> OSRMRoute:
        self.calls += 1
        return OSRMRoute(
            distance_m=self.distance_m,
            duration_s=300.0,
            coordinates=[(-46.6559, -23.5614), (-46.6400, -23.5520)],
        )


class FailOSRM:
    async def route(self, **kwargs):  # pragma: no cover - só falha se for chamado
        raise AssertionError("OSRM não deveria ser chamado quando o A* funciona")


def test_route_straight_line_for_same_point(client):
    response = client.post(
        "/api/v1/routes",
        json={"start": START, "end": START},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["properties"]["source"] == "straight_line"
    assert body["properties"]["distance_m"] == 0.0
    assert body["geometry"]["type"] == "LineString"
    assert len(body["geometry"]["coordinates"]) == 2


def test_route_osrm_fallback_and_legacy_alias(client, app):
    stub = StubOSRM()
    app.state.ctx.routes._osrm = stub

    for path in ("/api/v1/routes", "/api/v1/route"):
        response = client.post(path, json={"start": START, "end": END})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["properties"]["source"] == "osrm"
        assert body["properties"]["distance_m"] == 1234.5
        assert body["meta"]["bbox"] is not None
        assert "OSRM público" in body["properties"]["warnings"][0]

    assert stub.calls == 2


def test_route_accepts_user_profile_alias(client, app):
    app.state.ctx.routes._osrm = StubOSRM()
    response = client.post(
        "/api/v1/routes",
        json={"start": START, "end": END, "user_profile": "foot"},
    )
    assert response.status_code == 200
    assert response.json()["properties"]["profile"] == "foot"


def test_route_prefers_astar_when_graph_is_available(client, app):
    graph = nx.MultiDiGraph()
    graph.add_node(1, y=START["lat"], x=START["lon"])
    graph.add_node(2, y=END["lat"], x=END["lon"])
    graph.add_edge(1, 2, length=200.0)
    graph.add_edge(2, 1, length=200.0)

    app.state.ctx.graph._graph = graph
    app.state.ctx.graph._source = "test"
    app.state.ctx.routes._osrm = FailOSRM()

    response = client.post(
        "/api/v1/routes",
        json={"start": START, "end": END},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["properties"]["source"] == "astar"
    assert body["properties"]["distance_m"] == 200.0
    assert body["properties"]["duration_s"] > 0
    assert len(body["geometry"]["coordinates"]) == 2


def test_route_rejects_invalid_profile(client):
    response = client.post(
        "/api/v1/routes",
        json={"start": START, "end": END, "profile": "submarine"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
