"""Offline recall bench: F recall@20 and the F0 pool ceiling (design §13.2 / S3-4).

Two measurements per (task, query):

* **F recall@20** — seed the multires ranker (`seeds` → `transition` → `ppr` → `rel`),
  take the top 20 nodes, and count how many of the task's gold symbols appear there.
* **F0 pool ceiling** — reproduce CodeGraph F0's bounded explore as an *approximation*:
  lexical entry points over the same DB plus a breadth-first walk (depth 3) that skips
  `contains` edges, capped at 200 nodes. Record whether any gold symbol is in that pool
  at all (ADDONS §5.5). `contains` edges are 59,010 of Django's 194,344 edges, so leaving
  them out is what makes the pool a ceiling rather than a guarantee.

No network, no live API. `Index.side` is optional: without the F side DB the seeds fall
back to the same lexical entry points, which keeps the bench usable on a bare CodeGraph DB.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from evalh.plugins.indexes.common import codegraph_db as cg
from evalh.plugins.indexes.multires_v2 import centrality as ce
from evalh.plugins.indexes.multires_v2 import seeds as sd
from evalh.plugins.indexes.multires_v2 import spread as sp

TOP = 20
F0_POOL_CAP = 200
F0_DEPTH = 3
F0_ENTRY = 8

# Placeholder selector parameters: Stage-1 fits τ/ρ/β on dev150 (design §13.3a).
# Until then every τ group is 1 and ρ/β are unremarkable midpoints.
DEFAULT_TAU: dict[str, float] = dict.fromkeys(ce.FITTED, 1.0)
DEFAULT_RHO = 0.5
DEFAULT_BETA = 0.5

_CONTAINS = cg.EDGE_KINDS.index("contains")
_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")


@dataclass
class Index:
    """A CodeGraph index loaded for the bench."""

    nodes: list[cg.Node]
    edges: cg.Edges
    side: sqlite3.Connection | None
    sym_of_id: dict[str, int]  # F stable_id → node position
    names: dict[str, set[int]]  # symbol name → node positions (name and qualified tail)
    adj: dict[int, list[int]]  # undirected neighbours, `contains` edges excluded

    def close(self) -> None:
        if self.side is not None:
            self.side.close()
            self.side = None


def load_index(db: Path, side: Path | None = None) -> Index:
    """Load a CodeGraph DB and, when given, the matching F side DB (`symbols` table)."""
    con = cg.connect(db)
    nodes = cg.load_nodes(con)
    edges = cg.load_edges(con, nodes)
    con.close()

    pos = {n.id: i for i, n in enumerate(nodes)}
    names: dict[str, set[int]] = {}
    for i, n in enumerate(nodes):
        for name in {n.name, n.qualified_name.rsplit(".", 1)[-1]}:
            if name:
                names.setdefault(name, set()).add(i)

    sym_of_id: dict[str, int] = {}
    side_con: sqlite3.Connection | None = None
    if side is not None:
        side_con = sqlite3.connect(f"file:{side}?immutable=1", uri=True)
        for stable_id, node_id in side_con.execute("SELECT stable_id, node_id FROM symbols"):
            position = pos.get(node_id)
            if position is not None:
                sym_of_id[stable_id] = position

    adj: dict[int, list[int]] = {}
    keep = edges.kind != _CONTAINS
    for src, dst in zip(edges.src[keep].tolist(), edges.dst[keep].tolist(), strict=True):
        adj.setdefault(src, []).append(dst)
        adj.setdefault(dst, []).append(src)

    return Index(nodes, edges, side_con, sym_of_id, names, adj)


def _tokens(query: str) -> list[str]:
    out: list[str] = []
    for token in _TOKEN.findall(query.lower()):
        out.append(token)
        out.extend(part for part in token.split("_") if len(part) >= 3)
    return out


def lexical_entry(nodes: Sequence[cg.Node], query: str, k: int = F0_ENTRY) -> list[int]:
    """Top-`k` node positions by lexical overlap with `query` (an F0 exploration stand-in)."""
    tokens = set(_tokens(query))
    if not tokens:
        return []
    scored: list[tuple[float, int]] = []
    for i, node in enumerate(nodes):
        name = node.name.lower()
        qualified = node.qualified_name.lower()
        path = node.file_path.lower()
        body = f"{node.signature or ''} {node.docstring or ''}".lower()
        score = 0.0
        for token in tokens:
            if token == name:
                score += 5.0
            elif token in name:
                score += 3.0
            if token in qualified:
                score += 2.0
            if token in path:
                score += 1.0
            if token in body:
                score += 0.5
        if score > 0:
            scored.append((-score, i))
    scored.sort()
    return [i for _, i in scored[:k]]


def seed_positions(
    index: Index, query: str, dense: Sequence[str] = (), top: int = sd.TOP
) -> dict[int, float]:
    """RRF seed scores keyed by node position (F stable_ids mapped through the side DB)."""
    if index.side is None:
        entry = lexical_entry(index.nodes, query, top)
        return {p: 1.0 / (sd.RRF_K + rank) for rank, p in enumerate(entry)}
    found = sd.seeds(index.side, query, dense)
    out: dict[int, float] = {}
    for stable_id, score in found.s0.items():
        position = index.sym_of_id.get(stable_id)
        if position is not None:
            out[position] = out.get(position, 0.0) + score
    return out


@dataclass
class Bench:
    """A loaded index plus the fixed selector parameters for one run."""

    index: Index
    tau: Mapping[str, float] = field(default_factory=lambda: dict(DEFAULT_TAU))
    rho: float = DEFAULT_RHO
    beta: float = DEFAULT_BETA
    alpha: float = ce.ALPHA
    _graph: ce.Graph | None = field(default=None, init=False, repr=False)
    _pi_g: np.ndarray | None = field(default=None, init=False, repr=False)

    @property
    def graph(self) -> ce.Graph:
        if self._graph is None:
            self._graph = ce.transition(len(self.index.nodes), self.index.edges, self.tau, self.rho)
        return self._graph

    @property
    def pi_g(self) -> np.ndarray:
        if self._pi_g is None:
            self._pi_g = ce.global_pagerank(self.graph)
        return self._pi_g

    def rank_f(self, query: str, dense: Sequence[str] = (), top: int = TOP) -> list[int]:
        """Top-`top` node positions by F relevance, or `[]` when no seed resolves."""
        s0 = seed_positions(self.index, query, dense)
        if not s0:
            return []
        rel = sp.rel(self.graph, self.pi_g, s0, self.beta, alpha=self.alpha)
        order = np.argsort(-rel, kind="stable")
        return [int(i) for i in order[:top] if rel[i] > 0]

    def f0_pool(
        self,
        query: str,
        entry: int = F0_ENTRY,
        depth: int = F0_DEPTH,
        cap: int = F0_POOL_CAP,
    ) -> set[int]:
        """Approximation of CodeGraph F0's 200-node explore pool."""
        return f0_pool(self.index, query, entry=entry, depth=depth, cap=cap)

    def run_task(
        self,
        task_id: str,
        gold_symbols: Sequence[str],
        query: str,
        query_set: str = "issue",
        dense: Sequence[str] = (),
    ) -> RecallRow:
        return run_task(self, task_id, gold_symbols, query, query_set=query_set, dense=dense)


def f0_pool(index: Index, query: str, *, entry: int, depth: int, cap: int) -> set[int]:
    """Lexical entry points + breadth-first walk over non-`contains` edges, capped."""
    starts = lexical_entry(index.nodes, query, entry)
    seen = set(starts)
    frontier = list(starts)
    for _ in range(depth):
        nxt: list[int] = []
        for node in frontier:
            for nbr in index.adj.get(node, ()):
                if nbr not in seen:
                    seen.add(nbr)
                    nxt.append(nbr)
                    if len(seen) >= cap:
                        return seen
        frontier = nxt
        if not frontier:
            break
    return seen


def recall_at_k(
    ranked: Sequence[int], gold: Sequence[str], names: Mapping[str, set[int]], k: int = TOP
) -> tuple[list[str], int]:
    """Gold names with at least one node in the top-`k` ranks, and the gold count."""
    top = set(ranked[:k])
    hits = [g for g in gold if names.get(g, set()) & top]
    return hits, len(gold)


def gold_in_pool(pool: set[int], gold: Sequence[str], names: Mapping[str, set[int]]) -> list[str]:
    """Gold names with at least one node in the F0 pool."""
    return [g for g in gold if names.get(g, set()) & pool]


@dataclass(frozen=True)
class RecallRow:
    task_id: str
    query_set: str
    query: str
    recall_hits: int
    gold: int
    recall_at_20: float
    ranked_hits: list[str]
    f0_hits: list[str]
    f0_pool_size: int

    @property
    def f0_any_hit(self) -> bool:
        return bool(self.f0_hits)


def run_task(
    bench: Bench,
    task_id: str,
    gold_symbols: Sequence[str],
    query: str,
    query_set: str = "issue",
    dense: Sequence[str] = (),
) -> RecallRow:
    ranked = bench.rank_f(query, dense)
    hits, gold = recall_at_k(ranked, gold_symbols, bench.index.names)
    pool = bench.f0_pool(query)
    return RecallRow(
        task_id=task_id,
        query_set=query_set,
        query=query,
        recall_hits=len(hits),
        gold=gold,
        recall_at_20=(len(hits) / gold) if gold else 0.0,
        ranked_hits=hits,
        f0_hits=gold_in_pool(pool, gold_symbols, bench.index.names),
        f0_pool_size=len(pool),
    )
