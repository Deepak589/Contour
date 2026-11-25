"""Read-only access to CodeGraph's `codegraph.db` (pinned `f72c9d2`, `src/db/schema.sql`).

Opened with `mode=ro&immutable=1` (S0-5): no -shm/-wal/lock files, so it works on a read-only
bind mount. Safe only because the DB is frozen for the whole run.
"""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path
from typing import NamedTuple

import numpy as np
import numpy.typing as npt

# Order copied from CodeGraph `src/types.ts:64-78`; an edge's kind is its index here.
EDGE_KINDS = (
    "contains",
    "calls",
    "imports",
    "exports",
    "extends",
    "implements",
    "references",
    "type_of",
    "returns",
    "instantiates",
    "overrides",
    "decorates",
    "navigates",
)
_KIND_CODE = {k: i for i, k in enumerate(EDGE_KINDS)}


class Node(NamedTuple):
    id: str
    kind: str
    name: str
    qualified_name: str
    file_path: str
    start_line: int
    end_line: int
    signature: str | None
    docstring: str | None


class Edges(NamedTuple):
    """Edges as parallel arrays over node positions (index into the node list)."""

    src: npt.NDArray[np.int32]
    dst: npt.NDArray[np.int32]
    kind: npt.NDArray[np.int8]  # index into EDGE_KINDS
    confidence: npt.NDArray[np.float64]  # metadata.confidence, 1 when absent


class FileRow(NamedTuple):
    content_hash: str
    generated: bool


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def connect(db: Path) -> sqlite3.Connection:
    if not db.is_file():  # sqlite would otherwise fail with a vague "unable to open"
        raise FileNotFoundError(db)
    return sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro&immutable=1", uri=True)


def load_nodes(con: sqlite3.Connection) -> list[Node]:
    rows = con.execute(
        "SELECT id, kind, name, qualified_name, file_path, start_line, end_line, signature,"
        " docstring FROM nodes ORDER BY rowid"
    )
    return [Node(*r) for r in rows]


def load_edges(con: sqlite3.Connection, nodes: list[Node]) -> Edges:
    """Edges whose two ends are both in `nodes`; CodeGraph's FKs aren't enforced, so drop strays."""
    index = {n.id: i for i, n in enumerate(nodes)}
    rows = con.execute(
        "SELECT source, target, kind, COALESCE(json_extract(metadata, '$.confidence'), 1)"
        " FROM edges ORDER BY id"
    )
    keep = [
        (index[s], index[t], _KIND_CODE[k], c) for s, t, k, c in rows if s in index and t in index
    ]
    return Edges(
        np.array([k[0] for k in keep], dtype=np.int32),
        np.array([k[1] for k in keep], dtype=np.int32),
        np.array([k[2] for k in keep], dtype=np.int8),
        np.array([k[3] for k in keep], dtype=np.float64),
    )


def load_files(con: sqlite3.Connection) -> dict[str, FileRow]:
    rows = con.execute("SELECT path, content_hash, generated FROM files")
    return {p: FileRow(h, bool(g)) for p, h, g in rows}
