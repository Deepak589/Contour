"""F's dense ranker (§13.2: signatures + docstrings, same model and store as Variant C).

Files beside the side DB: `<side>.dense.npy` (memmap rows), `<side>.dense.ids` (node_id per row).
Symbols with neither signature nor docstring get no row; `build` reports their share.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from evalh.plugins.indexes.common import vectors


def texts(side: sqlite3.Connection) -> tuple[list[str], list[str], int]:
    """(node_ids, texts, symbols with no text) in stable_id order.

    CodeGraph's `signature` is only the parameter list (`(self)`), so the qualified name leads.
    """
    rows = side.execute(
        "SELECT s.node_id, s.qualified_name, f.signature, f.docstring"
        " FROM symbols s JOIN fts f USING (stable_id) ORDER BY s.stable_id"
    ).fetchall()
    keep = [(n, f"{qn}{sig}\n{doc}".strip()) for n, qn, sig, doc in rows if (sig or doc).strip()]
    return [n for n, _ in keep], [t for _, t in keep], len(rows) - len(keep)


def build(side_db: Path, encode: vectors.Encode, cache: Path) -> dict[str, float]:
    con = sqlite3.connect(side_db)
    node_ids, docs, empty = texts(con)
    con.close()
    mat, hits = vectors.embed_cached(docs, encode, cache)
    vectors.save(side_db.with_suffix(".dense.npy"), mat)
    side_db.with_suffix(".dense.ids").write_text("\n".join(node_ids), encoding="utf-8")
    total = len(docs) + empty
    return {
        "rows": len(docs),
        "empty": empty,
        "empty_share": empty / total if total else 0.0,
        "cache_hits": hits,
    }


def rank(side_db: Path, query: str, encode: vectors.Encode, top: int = 50) -> list[str]:
    ids = side_db.with_suffix(".dense.ids").read_text(encoding="utf-8").split("\n")
    mat = vectors.open_memmap(side_db.with_suffix(".dense.npy"))
    return [ids[i] for i in vectors.top_k(mat, encode([query])[0], top)]
