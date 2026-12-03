"""Offline recall bench: F recall@20 and the F0 pool ceiling (design §13.2 / S3-4).

Two measurements per (task, query):

* **F recall@5 / recall@20** — seed the multires ranker (`seeds` → `transition` → `ppr` → `rel`),
  take the top `k` nodes, and count how many of the task's gold symbols appear there.
  `tokens_to_first_gold` sums the L1 skeleton sizes (side-DB `l1_chars`, else the checkout)
  until the first gold node: the reading cost paid before the first useful hit.
* **Baselines** — the same rows for `bm25` (node-text BM25, no F index needed) and `lexical`
  (CodeGraph-style lexical entry points), so a recall number is never reported alone.
* **F0 pool ceiling** — reproduce CodeGraph F0's bounded explore as an *approximation*:
  lexical entry points over the same DB plus a breadth-first walk (depth 3) that skips
  `contains` edges, capped at 200 nodes. Record whether any gold symbol is in that pool
  at all (ADDONS §5.5). `contains` edges are 59,010 of Django's 194,344 edges, so leaving
  them out is what makes the pool a ceiling rather than a guarantee.

No network, no live API. `Index.side` is optional: without the F side DB the seeds fall
back to the same lexical entry points, which keeps the bench usable on a bare CodeGraph DB.
"""

from __future__ import annotations

import math
import re
import sqlite3
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from evalh.plugins.indexes.common import codegraph_db as cg
from evalh.plugins.indexes.multires_v2 import centrality as ce
from evalh.plugins.indexes.multires_v2 import levels as lv
from evalh.plugins.indexes.multires_v2 import seeds as sd
from evalh.plugins.indexes.multires_v2 import spread as sp

TOP = 20
F0_POOL_CAP = 200
F0_DEPTH = 3
F0_ENTRY = 8
RECALL_5 = 5
RANKERS = ("f", "bm25", "lexical")
BM25_K1 = 1.2
BM25_B = 0.75

# Placeholder selector parameters: Stage-1 fits τ/ρ/β on dev150 (design §13.3a).
# Until then every τ group is 1 and ρ/β are unremarkable midpoints.
DEFAULT_TAU: dict[str, float] = dict.fromkeys(ce.FITTED, 1.0)
DEFAULT_RHO = 0.5
DEFAULT_BETA = 0.5

_CONTAINS = cg.EDGE_KINDS.index("contains")
_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")


@dataclass(frozen=True)
class _Bm25:
    """Corpus statistics for the lexical baseline, built once per index."""

    docs: list[list[str]]
    df: dict[str, int]
    avgdl: float


@dataclass
class Index:
    """A CodeGraph index loaded for the bench."""

    nodes: list[cg.Node]
    edges: cg.Edges
    side: sqlite3.Connection | None
    sym_of_id: dict[str, int]  # F stable_id → node position
    names: dict[str, set[int]]  # symbol name → node positions (name and qualified tail)
    adj: dict[int, list[int]]  # undirected neighbours, `contains` edges excluded
    l1_chars: dict[int, int] = field(default_factory=dict)  # node position → L1 skeleton chars
    source_root: Path | None = None  # checkout the index was built from (L1 fallback)
    _sources: dict[str, tuple[list[str], Any] | None] = field(
        default_factory=dict, init=False, repr=False
    )
    _bm25: _Bm25 | None = field(default=None, init=False, repr=False)

    def close(self) -> None:
        if self.side is not None:
            self.side.close()
            self.side = None

    def bm25(self) -> _Bm25:
        """The lazily built lexical-baseline corpus."""
        if self._bm25 is None:
            self._bm25 = _bm25_model(self.nodes)
        return self._bm25


def load_index(db: Path, side: Path | None = None, source_root: Path | None = None) -> Index:
    """Load a CodeGraph DB, the matching F side DB (`symbols`) and a checkout for L1 sizes."""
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
    l1_chars: dict[int, int] = {}
    side_con: sqlite3.Connection | None = None
    if side is not None:
        side_con = sqlite3.connect(f"file:{side}?immutable=1", uri=True)
        rows = side_con.execute("SELECT stable_id, node_id, l1_chars FROM symbols")
        for stable_id, node_id, chars in rows:
            position = pos.get(node_id)
            if position is not None:
                sym_of_id[stable_id] = position
                l1_chars[position] = int(chars)

    adj: dict[int, list[int]] = {}
    keep = edges.kind != _CONTAINS
    for src, dst in zip(edges.src[keep].tolist(), edges.dst[keep].tolist(), strict=True):
        adj.setdefault(src, []).append(dst)
        adj.setdefault(dst, []).append(src)

    return Index(
        nodes=nodes,
        edges=edges,
        side=side_con,
        sym_of_id=sym_of_id,
        names=names,
        adj=adj,
        l1_chars=l1_chars,
        source_root=source_root,
    )


def _tokens(query: str) -> list[str]:
    out: list[str] = []
    for token in _TOKEN.findall(query.lower()):
        out.append(token)
        out.extend(part for part in token.split("_") if len(part) >= 3)
    return out


def _bm25_model(nodes: Sequence[cg.Node]) -> _Bm25:
    """Term counts for the lexical baseline over node text (name, qualified, path, body)."""
    docs: list[list[str]] = []
    df: dict[str, int] = {}
    for node in nodes:
        text = " ".join(
            [
                node.name,
                *node.qualified_name.split("."),
                node.file_path,
                node.signature or "",
                node.docstring or "",
            ]
        )
        tokens = _tokens(text)
        docs.append(tokens)
        for term in set(tokens):
            df[term] = df.get(term, 0) + 1
    total = sum(len(d) for d in docs)
    return _Bm25(docs, df, (total / len(docs)) if docs else 0.0)


def bm25_rank(index: Index, query: str, top: int = TOP) -> list[int]:
    """BM25 baseline over node text: the "no index at all" row of the bench."""
    terms = sorted(set(_tokens(query)))
    if not terms:
        return []
    model = index.bm25()
    n = len(model.docs)
    scores = np.zeros(n)
    for term in terms:
        df = model.df.get(term, 0)
        if not df:
            continue
        idf = math.log(1.0 + (n - df + 0.5) / (df + 0.5))
        for i, doc in enumerate(model.docs):
            tf = doc.count(term)
            if tf:
                norm = tf + BM25_K1 * (1 - BM25_B + BM25_B * len(doc) / model.avgdl)
                scores[i] += idf * tf * (BM25_K1 + 1) / norm
    order = np.argsort(-scores, kind="stable")
    return [int(i) for i in order[:top] if scores[i] > 0]


def _read_units(root: Path, rel: str) -> tuple[list[str], Any] | None:
    """Decoded lines plus the parsed tree for one checkout file, or `None` if unreadable."""
    try:
        source = (root / rel).read_bytes()
    except OSError:
        return None
    return source.decode("utf-8", errors="replace").split("\n"), lv.parse(source)


def l1_size(index: Index, position: int) -> int | None:
    """L1 skeleton size in non-whitespace chars: side-DB `l1_chars`, else the checkout."""
    known = index.l1_chars.get(position)
    if known is not None:
        return known
    if index.source_root is None:
        return None
    node = index.nodes[position]
    if node.file_path not in index._sources:
        index._sources[node.file_path] = _read_units(index.source_root, node.file_path)
    entry = index._sources[node.file_path]
    if entry is None:
        return None
    lines, root = entry
    r0, r1 = node.start_line - 1, node.end_line - 1
    if r0 < 0 or r1 < r0 or r1 >= len(lines):
        return None
    try:
        text = lv.skeleton(root, lines, r0, r1)
    except (IndexError, ValueError):
        return None
    return lv.nws(text.split("\n"))


def tokens_to_first_gold(
    index: Index, ranked: Sequence[int], gold: Sequence[str], names: Mapping[str, set[int]]
) -> int | None:
    """L1 chars delivered in rank order up to the first gold node; `None` when unreached."""
    if not gold:
        return None
    total = 0
    for position in ranked:
        size = l1_size(index, position)
        if size is None:
            return None
        total += size
        if any(position in names.get(g, ()) for g in gold):
            return total
    return None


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

    def rank(self, ranker: str, query: str, dense: Sequence[str] = (), top: int = TOP) -> list[int]:
        """Top-`top` node positions from one of `RANKERS` (`f`, `bm25`, `lexical`)."""
        if ranker == "f":
            return self.rank_f(query, dense, top)
        if ranker == "bm25":
            return bm25_rank(self.index, query, top)
        if ranker == "lexical":
            return lexical_entry(self.index.nodes, query, top)
        raise ValueError(f"unknown ranker {ranker!r}; expected one of {RANKERS}")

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
        ranker: str = "f",
    ) -> RecallRow:
        return run_task(
            self, task_id, gold_symbols, query, query_set=query_set, dense=dense, ranker=ranker
        )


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
    ranker: str = "f"
    recall_hits_5: int = 0
    recall_at_5: float = 0.0
    ttfg_chars: int | None = None
    elapsed_ms: float = 0.0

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
    ranker: str = "f",
) -> RecallRow:
    started = time.perf_counter()
    ranked = bench.rank(ranker, query, dense)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    hits, gold = recall_at_k(ranked, gold_symbols, bench.index.names)
    hits_5, _ = recall_at_k(ranked, gold_symbols, bench.index.names, k=RECALL_5)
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
        ranker=ranker,
        recall_hits_5=len(hits_5),
        recall_at_5=(len(hits_5) / gold) if gold else 0.0,
        ttfg_chars=tokens_to_first_gold(bench.index, ranked, gold_symbols, bench.index.names),
        elapsed_ms=elapsed_ms,
    )
