"""Hybrid seeds (§13.2 step 1, S3-2): RRF over BM25, dense and exact rankers, plus pinned seeds.

    s0(v) = Σ_r 1 / (k + rank_r(v)),  k = 60, top 50 of each ranker

Seeds are CodeGraph node IDs, so a pinned file seeds its `file` node. The exact ranker and pinned
seeds follow the ADDONS §5 item 2 draft (not yet signed off): exact = identifier tokens matched to
`name` / `qualified_name`, co-location boost as F0 (`src/context/index.ts:554-574`); paths and
`path:line` become pinned seeds.
"""

from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from collections.abc import Sequence
from typing import NamedTuple

RRF_K = 60
TOP = 50

# Identifier-looking token: dotted/`::` name, or a word with `_`, a camelCase hump or a `(`.
_IDENT = re.compile(
    r"`([A-Za-z_]\w*(?:(?:\.|::)[A-Za-z_]\w*)*)[^`\s]*`|([A-Za-z_][A-Za-z0-9_]*(?:(?:\.|::)[A-Za-z_][A-Za-z0-9_]*)*)(\()?"
)
# `django/db/models/query.py:123`, or a traceback line `File ".../query.py", line 123`.
_PATH = re.compile(r"([\w./\\-]+\.pyi?)\b(?:\"?, line |:)?(\d+)?")


class Seeds(NamedTuple):
    s0: dict[str, float]  # node_id → RRF score
    pinned: list[str]  # node_ids the selector must always show (file or enclosing symbol)
    ranked: dict[str, list[str]]  # ranker → top node_ids, for recall diagnostics


def _looks_like_ident(tok: str, backticked: bool, call: bool) -> bool:
    return (
        backticked
        or call
        or "_" in tok.strip("_")
        or "." in tok
        or "::" in tok
        or re.search(r"[a-z][A-Z]", tok) is not None
    )


def identifiers(query: str) -> list[str]:
    out: list[str] = []
    for m in _IDENT.finditer(query):
        tick, tok, call = m.group(1), m.group(2), m.group(3)
        t = (tick or tok or "").strip("()")
        if t and _looks_like_ident(t, tick is not None, call is not None) and t not in out:
            out.append(t)
    return out


def bm25(con: sqlite3.Connection, query: str, top: int = TOP) -> list[str]:
    terms = sorted({t.lower() for t in re.findall(r"[A-Za-z0-9]+", query) if len(t) > 1})
    if not terms:
        return []
    match = " OR ".join(f'"{t}"' for t in terms)
    rows = con.execute(
        "SELECT s.node_id FROM fts JOIN symbols s USING (stable_id) WHERE fts MATCH ?"
        " ORDER BY bm25(fts), s.stable_id LIMIT ?",
        (match, top),
    )
    return [r[0] for r in rows]


def exact(con: sqlite3.Connection, query: str, top: int = TOP) -> list[str]:
    """Rank: qualified match > co-located names in one file > case-sensitive > body size."""
    scored: dict[str, tuple[int, int, int]] = {}  # node_id → (qualified, case, body lines)
    names_in_file: dict[str, set[str]] = defaultdict(set)
    file_of: dict[str, str] = {}
    for tok in identifiers(query):
        parts = re.split(r"\.|::", tok)
        rows = con.execute(
            "SELECT node_id, file, name, qualified_name, end_line - start_line FROM symbols"
            " WHERE name = ? COLLATE NOCASE",
            (parts[-1],),
        ).fetchall()
        for node_id, file, name, qn, size in rows:
            qual = len(parts) > 1 and re.split(r"\.|::", qn)[-len(parts) :] == parts
            key = (int(qual), int(name == parts[-1]), size)
            scored[node_id] = max(scored.get(node_id, key), key)
            names_in_file[file].add(name.lower())
            file_of[node_id] = file
    order = sorted(
        scored,
        key=lambda v: (
            -scored[v][0],
            -len(names_in_file[file_of[v]]),
            -scored[v][1],
            -scored[v][2],
            v,
        ),
    )
    return order[:top]


def _resolve(paths: Sequence[str], mention: str) -> str | None:
    """Indexed path that is the longest suffix of `mention` (tracebacks carry absolute paths)."""
    parts = mention.replace("\\", "/").split("/")
    for i in range(len(parts)):
        tail = "/".join(parts[i:])
        hits = [p for p in paths if p == tail]
        if hits:
            return hits[0]
    return None


def pinned(con: sqlite3.Connection, query: str) -> list[str]:
    paths = [r[0] for r in con.execute("SELECT path FROM files")]
    out: list[str] = []
    for m in _PATH.finditer(query):
        path = _resolve(paths, m.group(1))
        if path is None:
            continue
        row = None
        if m.group(2):
            row = con.execute(
                "SELECT node_id FROM symbols WHERE file = ? AND start_line <= ? AND end_line >= ?"
                " ORDER BY end_line - start_line, stable_id LIMIT 1",
                (path, int(m.group(2)), int(m.group(2))),
            ).fetchone()
        if row is None:
            row = con.execute("SELECT node_id FROM files WHERE path = ?", (path,)).fetchone()
        if row and row[0] and row[0] not in out:
            out.append(row[0])
    return out


def rrf(lists: Sequence[Sequence[str]], k: int = RRF_K, top: int = TOP) -> dict[str, float]:
    s0: dict[str, float] = defaultdict(float)
    for ranked in lists:
        for rank, v in enumerate(ranked[:top], start=1):
            s0[v] += 1 / (k + rank)
    return dict(s0)


def seeds(con: sqlite3.Connection, query: str, dense: Sequence[str] = ()) -> Seeds:
    """`dense` is the dense ranker's node_ids, best first (step 4a); empty for F − hybrid runs."""
    ranked = {"bm25": bm25(con, query), "dense": list(dense[:TOP]), "exact": exact(con, query)}
    pins = pinned(con, query)
    # Pinned seeds enter as rank 1 of their own list, so the walk starts from them too.
    s0 = rrf([*ranked.values(), *([p] for p in pins)])
    return Seeds(s0, pins, ranked)
