"""Seeded PPR with hub correction → per-query relevance `rel` ∈ (0, 1] (design §13.2, steps 2-3)."""

from __future__ import annotations

from collections.abc import Mapping

import numpy as np

from evalh.plugins.indexes.multires_v2.centrality import ALPHA, Graph, Vec, ppr


def seed_vector(n: int, s0: Mapping[int, float]) -> Vec:
    """s0_norm: RRF seed scores (node position → score) normalised to sum 1."""
    s = np.zeros(n)
    for v, score in s0.items():
        s[v] += score
    total = s.sum()
    if total <= 0 or (s < 0).any():
        raise ValueError("seed scores must be non-negative with a positive sum")
    return s / total


def hub(pi_g: Vec, beta: float) -> Vec:
    """h(v)^β with h = max(N·π_g, 1): mean-1 scale, so only above-average hubs are demoted."""
    return np.maximum(len(pi_g) * pi_g, 1.0) ** beta


def rel(
    g: Graph,
    pi_g: Vec,
    s0: Mapping[int, float],
    beta: float,
    prior: Vec | None = None,
    alpha: float = ALPHA,
) -> Vec:
    """`prior` (prior.path_prior) multiplies lift before normalising, so rel stays in (0, 1]."""
    pi_s, _ = ppr(g, seed_vector(g.n, s0), alpha)
    lift = pi_s / hub(pi_g, beta)
    if prior is not None:
        lift = lift * prior
    return lift / lift.max()
