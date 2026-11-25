"""Build a tiny CodeGraph-shaped DB for tests (columns from `src/db/schema.sql` at `f72c9d2`)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from pathlib import Path

SCHEMA = """
CREATE TABLE nodes (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, qualified_name TEXT NOT NULL,
    file_path TEXT NOT NULL, language TEXT NOT NULL, start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL, start_column INTEGER NOT NULL, end_column INTEGER NOT NULL,
    docstring TEXT, signature TEXT, updated_at INTEGER NOT NULL
);
CREATE TABLE edges (
    id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, target TEXT NOT NULL,
    kind TEXT NOT NULL, metadata TEXT, line INTEGER, col INTEGER, provenance TEXT DEFAULT NULL
);
CREATE TABLE files (
    path TEXT PRIMARY KEY, content_hash TEXT NOT NULL, language TEXT NOT NULL,
    size INTEGER NOT NULL, modified_at INTEGER NOT NULL, indexed_at INTEGER NOT NULL,
    node_count INTEGER DEFAULT 0, errors TEXT, generated INTEGER NOT NULL DEFAULT 0
);
"""

# (id, kind, name, qualified_name, file, start, end, signature, docstring)
NodeSpec = tuple[str, str, str, str, str, int, int, str | None, str | None]
# (source, target, kind, confidence or None)
EdgeSpec = tuple[str, str, str, float | None]


def make_db(
    path: Path,
    nodes: Iterable[NodeSpec],
    edges: Iterable[EdgeSpec],
    files: Iterable[tuple[str, str, bool]] = (),
) -> Path:
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    con.executemany(
        "INSERT INTO nodes (id, kind, name, qualified_name, file_path, language, start_line,"
        " end_line, start_column, end_column, signature, docstring, updated_at)"
        " VALUES (?, ?, ?, ?, ?, 'python', ?, ?, 0, 0, ?, ?, 0)",
        list(nodes),
    )
    con.executemany(
        "INSERT INTO edges (source, target, kind, metadata) VALUES (?, ?, ?, ?)",
        [(s, t, k, None if c is None else json.dumps({"confidence": c})) for s, t, k, c in edges],
    )
    con.executemany(
        "INSERT INTO files VALUES (?, ?, 'python', 0, 0, 0, 0, NULL, ?)",
        [(p, h, int(g)) for p, h, g in files],
    )
    con.commit()
    con.close()
    return path
