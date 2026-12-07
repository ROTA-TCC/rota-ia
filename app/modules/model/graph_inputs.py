"""Adapta o grafo viário do app ao espaço de índices do checkpoint.

Reproduz o pré-processamento do treino:

- ``x``: ``[grau / 10, lat / -23.5, lon / -46.6, 1.0]``;
- ``edge_index``: arestas nos dois sentidos;
- ``node_to_idx``: ID OSM do nó -> índice do checkpoint.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

import torch

from app.core.errors import ValidationFailed

NODE_FEAT_DIM = 4


def build_node_features(graph: Any, node_to_idx: Mapping[int, int]) -> torch.Tensor:
    """Monta a matriz de features no índice do checkpoint.

    Nós do checkpoint ausentes do grafo local ficam com ``[0, 0, 0, 1]`` e só
    participam de self-loops.
    """
    x = torch.zeros(len(node_to_idx), NODE_FEAT_DIM)
    x[:, 3] = 1.0
    degrees = dict(graph.degree())
    for node, data in graph.nodes(data=True):
        index = node_to_idx.get(node)
        if index is None:
            continue
        lat = float(data.get("y", 0.0))
        lon = float(data.get("x", 0.0))
        x[index] = torch.tensor(
            [degrees.get(node, 0) / 10.0, lat / -23.5, lon / -46.6, 1.0]
        )
    return x


def build_edge_index(graph: Any, node_to_idx: Mapping[int, int]) -> torch.Tensor:
    """Converte arestas do grafo local para índices do checkpoint (duas direções)."""
    src: list[int] = []
    dst: list[int] = []
    for u, v in graph.edges():
        iu = node_to_idx.get(u)
        iv = node_to_idx.get(v)
        if iu is None or iv is None:
            continue
        src.extend((iu, iv))
        dst.extend((iv, iu))
    if not src:
        raise ValidationFailed("Nenhuma aresta do grafo coincide com os nós do checkpoint.")
    return torch.tensor([src, dst], dtype=torch.long)


def sequence_indices(node_ids: Iterable[int], node_to_idx: Mapping[int, int]) -> list[int]:
    """Mapeia IDs OSM da sequência para os índices do checkpoint."""
    indices: list[int] = []
    missing: list[int] = []
    for node_id in node_ids:
        index = node_to_idx.get(node_id)
        if index is None:
            missing.append(node_id)
        else:
            indices.append(index)
    if missing:
        raise ValidationFailed(
            "Nós fora do grafo do checkpoint: " + ", ".join(str(node) for node in missing[:5])
        )
    if not indices:
        raise ValidationFailed("Sequência vazia após o mapeamento de nós.")
    return indices
