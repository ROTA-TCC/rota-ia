"""Arquitetura RouteDiffusion e predictor do checkpoint PyTorch.

Espelha o modelo treinado (GAT + Transformer + difusão). O predictor recebe
tensores já preparados pelo chamador e devolve os nós mais prováveis.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import torch
import torch.nn.functional as F
from torch import nn
from torch_geometric.nn import GATConv

from app.core.errors import ValidationFailed
from app.core.logging import get_logger

logger = get_logger(__name__)

_REQUIRED_PAYLOAD_FIELDS = ("edge_index", "seq_indices")


class GraphContextEncoder(nn.Module):
    """Gera embeddings dos nós do grafo condicionados à preferência do usuário."""

    def __init__(
        self,
        node_feat_dim: int,
        user_embed_dim: int,
        hidden_dim: int,
        num_heads: int = 4,
    ) -> None:
        super().__init__()
        self.gat1 = GATConv(node_feat_dim, hidden_dim, heads=num_heads, concat=False)
        self.gat2 = GATConv(hidden_dim, hidden_dim, heads=1, concat=False)
        self.user_proj = nn.Linear(user_embed_dim, hidden_dim)

    def forward(
        self,
        x: torch.Tensor,
        edge_index: torch.Tensor,
        user_embed: torch.Tensor,
    ) -> tuple[torch.Tensor, torch.Tensor]:
        h = F.elu(self.gat1(x, edge_index))
        h = self.gat2(h, edge_index)
        return h, self.user_proj(user_embed)


class DiffusionTrajectoryGenerator(nn.Module):
    """Transformer sobre a sequência + difusão para gerar o próximo nó."""

    def __init__(
        self,
        node_embed_dim: int,
        user_context_dim: int,
        hidden_dim: int,
        num_nodes: int,
        num_diffusion_steps: int = 10,
    ) -> None:
        super().__init__()
        self.node_embed_dim = node_embed_dim
        self.num_steps = num_diffusion_steps

        self.transformer = nn.TransformerEncoder(
            nn.TransformerEncoderLayer(
                d_model=node_embed_dim + user_context_dim,
                nhead=4,
                dim_feedforward=hidden_dim,
                batch_first=True,
            ),
            num_layers=2,
        )
        self.denoise_net = nn.Sequential(
            nn.Linear(
                (node_embed_dim + user_context_dim) + node_embed_dim + user_context_dim + 1,
                hidden_dim,
            ),
            nn.ReLU(),
            nn.Linear(hidden_dim, hidden_dim),
            nn.ReLU(),
            nn.Linear(hidden_dim, node_embed_dim),
        )
        self.to_node_logits = nn.Linear(node_embed_dim, num_nodes)

    def forward(
        self,
        seq_embeds: torch.Tensor,
        user_context: torch.Tensor,
        target_node_embed: torch.Tensor | None = None,
        t: torch.Tensor | None = None,
        generator: torch.Generator | None = None,
    ) -> torch.Tensor | tuple[torch.Tensor, torch.Tensor]:
        batch_size, seq_len, _ = seq_embeds.shape
        user_ctx_expanded = user_context.unsqueeze(1).expand(-1, seq_len, -1)
        transformer_input = torch.cat([seq_embeds, user_ctx_expanded], dim=-1)
        seq_repr = self.transformer(transformer_input)
        last_repr = seq_repr[:, -1, :]

        if self.training and target_node_embed is not None and t is not None:
            noise = torch.randn_like(target_node_embed)
            noisy_target = target_node_embed + noise * (t.float() / self.num_steps).unsqueeze(-1)
            denoise_input = torch.cat(
                [last_repr, noisy_target, user_context, t.float().unsqueeze(-1)],
                dim=-1,
            )
            predicted_noise = self.denoise_net(denoise_input)
            diffusion_loss = F.mse_loss(predicted_noise, noise)
            node_logits = self.to_node_logits(
                last_repr[:, : self.node_embed_dim] + noisy_target
            )
            return diffusion_loss, node_logits

        current_embed = torch.randn(
            batch_size, self.node_embed_dim, device=seq_embeds.device, generator=generator
        )
        for step in reversed(range(self.num_steps)):
            t_tensor = torch.full(
                (batch_size,), step, device=seq_embeds.device, dtype=torch.long
            )
            denoise_input = torch.cat(
                [last_repr, current_embed, user_context, t_tensor.float().unsqueeze(-1)],
                dim=-1,
            )
            predicted_noise = self.denoise_net(denoise_input)
            current_embed = current_embed - predicted_noise * (1.0 / self.num_steps)
        return self.to_node_logits(current_embed)


class RouteDiffusionModel(nn.Module):
    """Modelo completo: encoder do grafo + gerador de trajetória."""

    def __init__(
        self,
        node_feat_dim: int,
        user_embed_dim: int,
        hidden_dim: int,
        num_nodes: int,
    ) -> None:
        super().__init__()
        self.encoder = GraphContextEncoder(node_feat_dim, user_embed_dim, hidden_dim)
        self.generator = DiffusionTrajectoryGenerator(hidden_dim, hidden_dim, hidden_dim, num_nodes)
        self.num_nodes = num_nodes
        self.node_feat_dim = node_feat_dim
        self.user_embed_dim = user_embed_dim

    def forward(
        self,
        x: torch.Tensor,
        edge_index: torch.Tensor,
        user_embed: torch.Tensor,
        seq_indices: torch.Tensor,
        target_indices: torch.Tensor,
        t: torch.Tensor,
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        node_embeds, user_bias = self.encoder(x, edge_index, user_embed)
        seq_embeds = node_embeds[seq_indices]
        target_embed = node_embeds[target_indices]
        diffusion_loss, node_logits = self.generator(
            seq_embeds, user_bias, target_embed, t
        )
        ce_loss = F.cross_entropy(node_logits, target_indices)
        return diffusion_loss + ce_loss, diffusion_loss, ce_loss


def build_model(hyperparams: Mapping[str, Any]) -> RouteDiffusionModel:
    return RouteDiffusionModel(
        node_feat_dim=int(hyperparams["node_feat_dim"]),
        user_embed_dim=int(hyperparams["user_embed_dim"]),
        hidden_dim=int(hyperparams["hidden_dim"]),
        num_nodes=int(hyperparams["num_nodes"]),
    )


def make_predictor(
    model: RouteDiffusionModel,
) -> Callable[[Mapping[str, Any]], dict[str, Any]]:
    """Cria o callable consumido por ``ModelService.predict``.

    Payload esperado (tensores ou listas):
    - ``x``: features dos nós ``[num_nodes, node_feat_dim]``; se omitido, usa zeros
      e a resposta inclui um aviso;
    - ``edge_index``: arestas ``[2, num_edges]`` no mesmo espaço de índices;
    - ``user_embed``: embedding do usuário ``[user_embed_dim]`` ou ``[batch, ...]``;
    - ``seq_indices``: sequência de nós ``[seq_len]`` ou ``[batch, seq_len]``;
    - ``top_k`` (opcional): quantos nós retornar (default 10);
    - ``seed`` (opcional): torna a amostragem da difusão reproduzível.
    """

    def predict(payload: Mapping[str, Any]) -> dict[str, Any]:
        missing = [field for field in _REQUIRED_PAYLOAD_FIELDS if field not in payload]
        if missing:
            raise ValidationFailed(f"payload do predictor sem campos: {', '.join(missing)}")

        warnings: list[str] = []
        if payload.get("x") is None:
            x = torch.zeros(model.num_nodes, model.node_feat_dim)
            warnings.append(
                "x não informado: usando zeros (sem grafo local para derivá-lo)."
            )
        else:
            x = torch.as_tensor(payload["x"], dtype=torch.float32)

        edge_index = torch.as_tensor(payload["edge_index"], dtype=torch.long)
        seq_indices = torch.as_tensor(payload["seq_indices"], dtype=torch.long)

        generator = None
        if payload.get("seed") is not None:
            generator = torch.Generator()
            generator.manual_seed(int(payload["seed"]))

        if payload.get("user_embed") is None:
            user_embed = torch.randn(model.user_embed_dim, generator=generator)
            warnings.append(
                "user_embed não informado: amostrado aleatoriamente, como no treino."
            )
        else:
            user_embed = torch.as_tensor(payload["user_embed"], dtype=torch.float32)

        if user_embed.dim() == 1:
            user_embed = user_embed.unsqueeze(0)
        if seq_indices.dim() == 1:
            seq_indices = seq_indices.unsqueeze(0)

        _validate_inputs(model, x, edge_index, user_embed, seq_indices)

        with torch.inference_mode():
            node_embeds, user_bias = model.encoder(x, edge_index, user_embed)
            seq_embeds = node_embeds[seq_indices]
            logits = model.generator(seq_embeds, user_bias, generator=generator)

        top_k = int(payload.get("top_k", 10))
        if top_k < 1:
            raise ValidationFailed("top_k deve ser >= 1.")
        k = min(top_k, logits.size(-1))
        scores, indices = logits.softmax(dim=-1).topk(k, dim=-1)
        return {
            "top_indices": indices.tolist(),
            "top_scores": scores.tolist(),
            "warnings": warnings,
        }

    return predict


def _validate_inputs(
    model: RouteDiffusionModel,
    x: torch.Tensor,
    edge_index: torch.Tensor,
    user_embed: torch.Tensor,
    seq_indices: torch.Tensor,
) -> None:
    if x.dim() != 2 or x.shape != (model.num_nodes, model.node_feat_dim):
        raise ValidationFailed(
            f"x deve ter shape [{model.num_nodes}, {model.node_feat_dim}]."
        )
    if edge_index.dim() != 2 or edge_index.shape[0] != 2:
        raise ValidationFailed("edge_index deve ter shape [2, num_edges].")
    if edge_index.numel() and (
        int(edge_index.min()) < 0 or int(edge_index.max()) >= model.num_nodes
    ):
        raise ValidationFailed("edge_index contém índices fora do intervalo de nós.")
    if user_embed.shape[-1] != model.user_embed_dim:
        raise ValidationFailed(f"user_embed deve ter dimensão {model.user_embed_dim}.")
    if seq_indices.numel() == 0 or (
        int(seq_indices.min()) < 0 or int(seq_indices.max()) >= model.num_nodes
    ):
        raise ValidationFailed("seq_indices contém índices fora do intervalo de nós.")


def register_checkpoint_predictor(model_service: Any) -> bool:
    """Monta a arquitetura a partir do checkpoint e registra o predictor."""
    payload = model_service.payload
    if not isinstance(payload, Mapping):
        return False

    state_dict = payload.get("model_state_dict")
    hyperparams = payload.get("hyperparams")
    if not isinstance(state_dict, Mapping) or not isinstance(hyperparams, Mapping):
        logger.warning("model.predictor.checkpoint_incomplete")
        return False

    model = build_model(hyperparams)
    model.load_state_dict(state_dict, strict=True)
    model.eval()
    model_service.register_predictor(make_predictor(model))
    return True
