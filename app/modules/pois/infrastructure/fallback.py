from __future__ import annotations

from typing import Any

# Formato de elemento OSM para reaproveitar a normalização quando todos os hosts falham.
FALLBACK_POIS: list[dict[str, Any]] = [
    {
        "type": "node",
        "id": 1001,
        "lat": -23.5615,
        "lon": -46.6559,
        "tags": {"name": "MASP", "tourism": "museum"},
    },
    {
        "type": "node",
        "id": 1002,
        "lat": -23.5629,
        "lon": -46.6544,
        "tags": {"name": "Café Floresta", "amenity": "cafe"},
    },
    {
        "type": "node",
        "id": 1003,
        "lat": -23.5594,
        "lon": -46.6588,
        "tags": {"name": "Praça da Liberdade", "leisure": "park"},
    },
    {
        "type": "node",
        "id": 1004,
        "lat": -23.5608,
        "lon": -46.6602,
        "tags": {"name": "Mirante do Itália", "tourism": "viewpoint"},
    },
    {
        "type": "node",
        "id": 1005,
        "lat": -23.5631,
        "lon": -46.6537,
        "tags": {"name": "Café do MASP", "amenity": "cafe"},
    },
    {
        "type": "node",
        "id": 1006,
        "lat": -23.5648,
        "lon": -46.6528,
        "tags": {"name": "Jardins Café", "amenity": "cafe"},
    },
    {
        "type": "node",
        "id": 1007,
        "lat": -23.5588,
        "lon": -46.6615,
        "tags": {"name": "Parque Trianon", "leisure": "park"},
    },
    {
        "type": "node",
        "id": 1008,
        "lat": -23.5622,
        "lon": -46.6571,
        "tags": {"name": "Restaurante da Praça", "amenity": "restaurant"},
    },
]
