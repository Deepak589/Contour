"""Whole-graph transition, power iteration and global PageRank (design §13.2, S3-3).

NumPy COO + bincount, as measured in S0-5 (p95 351 ms on 1.19M edges); no SciPy.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import NamedTuple

import numpy as np
import numpy.typing as npt

from evalh.plugins.indexes.common.codegraph_db import EDGE_KINDS, Edges

ALPHA = 0.25  # fixed (§13.2)
TOL = 1e-6  # L1 change between iterations
MAX_ITER = 200

# τ groups over CodeGraph's 13 edge kinds (§13.2). `calls` is fixed at 1; the other four are fitted.
GROUPS: dict[str, tuple[str, ...]] = {
    "calls": ("calls",),
    "hierarchy": ("extends", "implements", "overrides"),
    "type_use": ("instantiates", "type_of", "returns", "decorates"),
    "reference": ("imports", "exports", "references", "navigates"),
    "containment": ("contains",),
}
FITTED = ("hierarchy", "type_use", "reference", "containment")

Vec = npt.NDArray[np.float64]


class Graph(NamedTuple):
    n: int
    src: npt.NDArray[np.int32]
    dst: npt.NDArray[np.int32]
    p: Vec  # P(src → dst); rows sum to 1 for non-dangling nodes
    dangling: npt.NDArray[np.intp]  # nodes with no outgoing weight


def tau_per_kind(tau: Mapping[str, float]) -> Vec:
    """τ per EDGE_KINDS index from the 4 fitted group values."""
    if set(tau) != set(FITTED):
        raise ValueError(f"tau needs exactly {FITTED}, got {sorted(tau)}")
    group_of = {k: g for g, kinds in GROUPS.items() for k in kinds}
    full = {"calls": 1.0, **tau}
    return np.array([full[group_of[k]] for k in EDGE_KINDS])


def transition(n: int, edges: Edges, tau: Mapping[str, float], rho: float) -> Graph:
    """Forward w = τ·c, reverse w = ρ·τ·c; row-normalised. Parallel edges add up."""
    if not 0 <= rho <= 1:
        raise ValueError(f"rho must be in [0, 1], got {rho}")
    w = tau_per_kind(tau)[edges.kind] * edges.confidence
    src = np.concatenate([edges.src, edges.dst])
    dst = np.concatenate([edges.dst, edges.src])
    w = np.concatenate([w, rho * w])
    keep = w > 0
    src, dst, w = src[keep], dst[keep], w[keep]
    out = np.bincount(src, weights=w, minlength=n)
    return Graph(n, src, dst, w / out[src], np.flatnonzero(out == 0))


def ppr(g: Graph, s: Vec, alpha: float = ALPHA) -> tuple[Vec, int]:
    """π = α·s + (1−α)·Pᵀπ; mass on dangling nodes returns to s, so π sums to 1."""
    pi = s.copy()
    for it in range(1, MAX_ITER + 1):
        walk = np.bincount(g.dst, weights=g.p * pi[g.src], minlength=g.n)
        nxt = alpha * s + (1 - alpha) * (walk + pi[g.dangling].sum() * s)
        if np.abs(nxt - pi).sum() < TOL:
            return nxt, it
        pi = nxt
    return pi, MAX_ITER  # shortcut: silent cap; S0-5 never needed > 43 iterations


def global_pagerank(g: Graph) -> Vec:
    return ppr(g, np.full(g.n, 1 / g.n))[0]
