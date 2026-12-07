from __future__ import annotations

from pydantic import BaseModel, Field, field_validator, model_validator


class PredictRequest(BaseModel):
    """Entrada do endpoint de inferência.

    Os tensores usam o mesmo espaço de índices do ``node_to_idx`` do checkpoint.
    ``x`` e ``edge_index`` são derivados do grafo local quando omitidos;
    ``seq_node_ids`` aceita IDs OSM no lugar de ``seq_indices``.
    """

    edge_index: list[list[int]] | None = None
    user_embed: list[float] | None = None
    seq_indices: list[int] | None = None
    seq_node_ids: list[int] | None = None
    x: list[list[float]] | None = None
    top_k: int = Field(default=10, ge=1, le=100)
    seed: int | None = None

    @field_validator("edge_index")
    @classmethod
    def _validate_edge_index(cls, value: list[list[int]] | None) -> list[list[int]] | None:
        if value is None:
            return value
        if len(value) != 2:
            raise ValueError("edge_index deve ter exatamente 2 linhas [src, dst]")
        if len(value[0]) != len(value[1]):
            raise ValueError("edge_index com linhas src/dst de tamanhos diferentes")
        return value

    @model_validator(mode="after")
    def _require_sequence(self) -> PredictRequest:
        if not self.seq_indices and not self.seq_node_ids:
            raise ValueError("informe seq_indices ou seq_node_ids")
        return self
