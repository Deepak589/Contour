import numpy as np
import pytest

from evalh.plugins.indexes.common.codegraph_db import EDGE_KINDS, Edges
from evalh.plugins.indexes.multires_v2 import centrality as c
from evalh.plugins.indexes.multires_v2 import spread

EQUAL = dict.fromkeys(c.FITTED, 1.0)


def _random_edges(n: int, m: int, seed: int) -> Edges:
    rng = np.random.default_rng(seed)
    return Edges(
        rng.integers(0, n, m).astype(np.int32),
        rng.integers(0, n, m).astype(np.int32),
        rng.integers(0, len(EDGE_KINDS), m).astype(np.int8),
        rng.choice([0.4, 0.65, 0.9, 1.0], m),
    )


def _dense_undirected_ppr(n: int, e: Edges, s: np.ndarray) -> np.ndarray:
    """Reference: undirected weights A + Aᵀ, dangling rows jump to s, exact linear solve."""
    w = np.zeros((n, n))
    np.add.at(w, (e.src, e.dst), e.confidence)
    np.add.at(w, (e.dst, e.src), e.confidence)
    rows = w.sum(axis=1)
    p = np.where(rows[:, None] > 0, w / np.where(rows > 0, rows, 1)[:, None], s[None, :])
    return c.ALPHA * np.linalg.solve(np.eye(n) - (1 - c.ALPHA) * p.T, s)


def test_every_edge_kind_in_one_group() -> None:
    kinds = [k for g in c.GROUPS.values() for k in g]
    assert sorted(kinds) == sorted(EDGE_KINDS)


@pytest.mark.parametrize("seed", range(5))
def test_rho_one_equal_tau_matches_undirected_ppr(seed: int) -> None:
    n = 40
    e = _random_edges(n, 90, seed)  # sparse enough to leave isolated (dangling) nodes
    g = c.transition(n, e, EQUAL, rho=1.0)
    s = spread.seed_vector(n, {0: 1 / 61, 3: 1 / 62, 7: 1 / 63})
    pi, _ = c.ppr(g, s)
    assert abs(pi.sum() - 1) < 1e-12
    np.testing.assert_allclose(pi, _dense_undirected_ppr(n, e, s), atol=1e-6)


def test_duplicate_graph() -> None:
    """Two disjoint copies: seeds in copy 1 leave copy 2 at 0; hub scale is unchanged."""
    n = 30
    e = _random_edges(n, 80, 7)
    two = Edges(
        np.concatenate([e.src, e.src + n]).astype(np.int32),
        np.concatenate([e.dst, e.dst + n]).astype(np.int32),
        np.concatenate([e.kind, e.kind]),
        np.concatenate([e.confidence, e.confidence]),
    )
    tau = {"hierarchy": 0.5, "type_use": 0.7, "reference": 0.3, "containment": 0.2}
    g1, g2 = c.transition(n, e, tau, 0.4), c.transition(2 * n, two, tau, 0.4)
    seeds = {1: 0.5, 4: 0.25}
    pi1, _ = c.ppr(g1, spread.seed_vector(n, seeds))
    pi2, _ = c.ppr(g2, spread.seed_vector(2 * n, seeds))
    np.testing.assert_allclose(pi2[:n], pi1, atol=1e-9)
    assert pi2[n:].max() == 0
    h1 = spread.hub(c.global_pagerank(g1), 0.5)
    h2 = spread.hub(c.global_pagerank(g2), 0.5)
    np.testing.assert_allclose(h2, np.concatenate([h1, h1]), rtol=1e-4)


def test_rel_range_and_validation() -> None:
    n = 25
    g = c.transition(n, _random_edges(n, 60, 3), EQUAL, 0.5)
    r = spread.rel(g, c.global_pagerank(g), {2: 1.0, 5: 0.5}, beta=0.5)
    assert r.max() == 1 and r.min() >= 0
    with pytest.raises(ValueError):
        spread.seed_vector(n, {})
    with pytest.raises(ValueError):
        c.transition(n, _random_edges(n, 5, 0), {"calls": 1.0}, 0.5)
    with pytest.raises(ValueError):
        c.transition(n, _random_edges(n, 5, 0), EQUAL, 1.5)
