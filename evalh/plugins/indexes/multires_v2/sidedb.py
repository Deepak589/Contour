"""Side database per (repo, commit), keyed to CodeGraph node rows (design §13.1, S3-1).

    symbols: stable_id, node_id, file, kind, name, qualified_name, ordinal, lines, body_hash,
             handle_chars, l1, l1_chars
    chunks:  stable_id, ord, lines, chunk_hash, chars  (L2; text is read from the checkout;
             rows of nested defs/classes belong to those symbols, not to their parent)
    files:   path, CodeGraph file node_id, content_hash (NULL for files with no symbols)
    fts:     FTS5 over split identifiers, signature, docstring, string literals (§13.1)
    meta:    build parameters (`chunk_cap`)

Per-file build cache: a per-repo SQLite keyed by the file's bytes and its CodeGraph node ranges,
so a file unchanged between commits is not re-parsed.

    python -m evalh.plugins.indexes.multires_v2.sidedb CODEGRAPH_DB TREE OUT [--cap N] [--cache C]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Any

from evalh.plugins.indexes.common import codegraph_db as cg
from evalh.plugins.indexes.multires_v2 import ids, levels

UNIT_KINDS = frozenset({"class", "function", "method", "variable", "constant"})
DEF_KINDS = frozenset({"class", "function", "method"})  # nested ones are cut out of the parent's L2
CACHE_VERSION = 2  # bump when file_units output changes, or stale cache rows are reused

SCHEMA = """
CREATE TABLE symbols (
    stable_id TEXT PRIMARY KEY, node_id TEXT NOT NULL, file TEXT NOT NULL, kind TEXT NOT NULL,
    name TEXT NOT NULL, qualified_name TEXT NOT NULL, ordinal INTEGER NOT NULL,
    start_line INTEGER NOT NULL, end_line INTEGER NOT NULL, body_hash TEXT NOT NULL,
    handle_chars INTEGER NOT NULL, l1 TEXT NOT NULL, l1_chars INTEGER NOT NULL
);
CREATE TABLE chunks (
    stable_id TEXT NOT NULL, ord INTEGER NOT NULL, start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL, chunk_hash TEXT NOT NULL, chars INTEGER NOT NULL,
    PRIMARY KEY (stable_id, ord)
);
CREATE INDEX symbols_name ON symbols (name COLLATE NOCASE);
CREATE INDEX symbols_file ON symbols (file);
CREATE TABLE files (path TEXT PRIMARY KEY, node_id TEXT, content_hash TEXT);
CREATE VIRTUAL TABLE fts USING fts5(ident, signature, docstring, literals, stable_id UNINDEXED);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
_CACHE_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS file_units (key TEXT PRIMARY KEY, payload TEXT NOT NULL)"
)


def split_ident(name: str) -> str:
    """`QuerySet` → `query set`; FTS5's unicode61 already splits `snake_case` and `a::b`."""
    return " ".join(re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+", name)).lower()


def file_units(
    path: str, source: bytes, nodes: list[cg.Node], cap: int = levels.CHUNK_CAP
) -> list[dict[str, Any]]:
    """Units for one file's symbol nodes (line order). Depends only on the arguments."""
    lines = source.decode("utf-8", errors="replace").split("\n")
    root = levels.parse(source)
    keys = [(path, n.kind, n.qualified_name) for n in nodes]
    literals = levels.literals_by_symbol(root, [(n.start_line - 1, n.end_line - 1) for n in nodes])
    defs = [
        (levels.decorated_start(root, lines, n.start_line - 1, n.end_line - 1), n.end_line - 1, n)
        for n in nodes
        if n.kind in DEF_KINDS
    ]
    out = []
    for n, ordinal, lits in zip(nodes, ids.ordinals(keys), literals, strict=True):
        r0, r1 = n.start_line - 1, min(n.end_line, len(lines)) - 1
        sid = ids.stable_id(path, n.kind, n.qualified_name, ordinal)
        bhash = ids.body_hash("\n".join(lines[r0 : r1 + 1]))
        l1 = levels.skeleton(root, lines, r0, r1)
        holes = [(d0, d1) for d0, d1, d in defs if d is not n and r0 < d0 and d1 <= r1]
        chunk_rows = levels.body_chunks(root, lines, r0, r1, holes, cap)
        out.append(
            {
                "stable_id": sid,
                "ordinal": ordinal,
                "body_hash": bhash,
                "handle_chars": len(
                    levels.handle(path, n.start_line, n.end_line, n.name, bhash, sid)
                ),
                "l1": l1,
                "literals": " ".join(lits),
                "chunks": [
                    [s + 1, e + 1, ids.body_hash(text := "\n".join(lines[s : e + 1])), len(text)]
                    for s, e in chunk_rows
                ],
            }
        )
    return out


def build(
    codegraph: Path,
    tree: Path,
    out: Path,
    cache: Path | None = None,
    cap: int = levels.CHUNK_CAP,
) -> dict[str, int]:
    """Write the side DB for checkout `tree` indexed by `codegraph`. Returns counts."""
    if out.exists():
        raise FileExistsError(out)  # side DBs are per commit; never overwrite one in place
    con = cg.connect(codegraph)
    nodes = cg.load_nodes(con)
    con.close()
    by_file: dict[str, list[cg.Node]] = defaultdict(list)
    file_node = {n.file_path: n.id for n in nodes if n.kind == "file"}
    for n in nodes:
        if n.kind in UNIT_KINDS:
            by_file[n.file_path].append(n)

    cc = sqlite3.connect(cache) if cache else None
    if cc:
        cc.execute(_CACHE_SCHEMA)
    tmp = out.with_name(out.name + ".tmp")  # renamed to `out` only once complete
    tmp.unlink(missing_ok=True)  # leftover of a failed build
    db = sqlite3.connect(tmp)
    try:  # close on failure too, or Windows keeps the .tmp locked
        db.executescript(SCHEMA)
        hits = 0
        for path in sorted(by_file):
            file_nodes = sorted(by_file[path], key=lambda n: (n.start_line, n.end_line, n.id))
            source = (tree / path).read_bytes()
            chash = hashlib.sha256(source).hexdigest()
            spans = [
                (n.kind, n.qualified_name, n.name, n.start_line, n.end_line) for n in file_nodes
            ]
            key = ids.body_hash(json.dumps([CACHE_VERSION, cap, path, chash, spans]))
            row = (
                cc.execute("SELECT payload FROM file_units WHERE key = ?", (key,)).fetchone()
                if cc
                else None
            )
            if row:
                units, hits = json.loads(row[0]), hits + 1
            else:
                units = file_units(path, source, file_nodes, cap)
                if cc:
                    cc.execute("INSERT INTO file_units VALUES (?, ?)", (key, json.dumps(units)))
            db.execute("INSERT INTO files VALUES (?, ?, ?)", (path, file_node.get(path), chash))
            for n, u in zip(file_nodes, units, strict=True):
                db.execute(
                    "INSERT INTO symbols VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        u["stable_id"],
                        n.id,
                        path,
                        n.kind,
                        n.name,
                        n.qualified_name,
                        u["ordinal"],
                        n.start_line,
                        n.end_line,
                        u["body_hash"],
                        u["handle_chars"],
                        u["l1"],
                        len(u["l1"]),
                    ),
                )
                db.execute(
                    "INSERT INTO fts VALUES (?, ?, ?, ?, ?)",
                    (
                        f"{n.name} {n.qualified_name} {split_ident(n.name)}",
                        n.signature or "",
                        n.docstring or "",
                        u["literals"],
                        u["stable_id"],
                    ),
                )
                db.executemany(
                    "INSERT INTO chunks VALUES (?, ?, ?, ?, ?, ?)",
                    [(u["stable_id"], i, *c) for i, c in enumerate(u["chunks"])],
                )
        db.executemany("INSERT OR IGNORE INTO files VALUES (?, ?, NULL)", sorted(file_node.items()))
        db.execute("INSERT INTO meta VALUES ('chunk_cap', ?)", (str(cap),))
        db.commit()
        counts = {
            "files": len(by_file),
            "symbols": db.execute("SELECT count(*) FROM symbols").fetchone()[0],
            "chunks": db.execute("SELECT count(*) FROM chunks").fetchone()[0],
            "cache_hits": hits,
        }
    finally:
        db.close()
    tmp.replace(out)
    if cc:
        cc.commit()
        cc.close()
    return counts


def main() -> None:
    p = argparse.ArgumentParser(description="Build F's side DB for one (repo, commit).")
    p.add_argument("codegraph", type=Path, help="CodeGraph's codegraph.db (opened read-only)")
    p.add_argument("tree", type=Path, help="checkout the index was built from")
    p.add_argument("out", type=Path, help="side DB to write (must not exist)")
    p.add_argument("--cap", type=int, default=levels.CHUNK_CAP, help="L2 cap, non-whitespace chars")
    p.add_argument("--cache", type=Path, help="per-repo build cache")
    a = p.parse_args()
    print(json.dumps(build(a.codegraph, a.tree, a.out, a.cache, a.cap)))


if __name__ == "__main__":
    main()
