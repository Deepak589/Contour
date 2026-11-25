import sqlite3
import zlib
from pathlib import Path

import numpy as np
from cg_fixture import make_db

from evalh.plugins.indexes.common import vectors
from evalh.plugins.indexes.multires_v2 import dense, sidedb


def fake_encode(texts: list[str]) -> vectors.Mat:
    """Hashed bag of words, unit length: deterministic stand-in for BGE-M3 (no torch in CI)."""
    out = np.zeros((len(texts), vectors.DIM), np.float32)
    for i, t in enumerate(texts):
        for w in t.lower().split():
            out[i, zlib.crc32(w.encode()) % vectors.DIM] += 1
    return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-9)


def _side(tmp: Path) -> Path:
    tree = tmp / "tree"
    tree.mkdir()
    src = "def parse(x):\n    return x\n\n\ndef render(y):\n    return y\n\n\nZ = 1\n"
    (tree / "m.py").write_text(src, encoding="utf-8", newline="\n")
    db = make_db(
        tmp / "cg.db",
        nodes=[
            ("P", "function", "parse", "m.py::parse", "m.py", 1, 2, "def parse(x)", "Parse a URL."),
            ("R", "function", "render", "m.py::render", "m.py", 5, 6, "def render(y)", None),
            ("Z", "variable", "Z", "m.py::Z", "m.py", 9, 9, None, None),  # no text
        ],
        edges=[],
    )
    sidedb.build(db, tree, tmp / "side.db")
    return tmp / "side.db"


def test_build_cache_and_self_retrieval(tmp_path: Path) -> None:
    side, cache = _side(tmp_path), tmp_path / "emb.db"
    first = dense.build(side, fake_encode, cache)
    assert first == {"rows": 2, "empty": 1, "empty_share": 1 / 3, "cache_hits": 0}
    assert dense.build(side, fake_encode, cache)["cache_hits"] == 2
    con = sqlite3.connect(side)
    node_ids, docs, _ = dense.texts(con)
    for node, text in zip(node_ids, docs, strict=True):
        assert dense.rank(side, text, fake_encode, top=1) == [node]


def test_top_k_exact_order() -> None:
    mat = fake_encode(["a b", "a", "c"])
    assert vectors.top_k(mat, fake_encode(["a"])[0], 2) == [1, 0]
    assert vectors.top_k(mat, fake_encode(["a"])[0], 10) == [1, 0, 2]
