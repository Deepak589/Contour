"""Dense vectors (§14): BGE-M3 at a pinned revision, per-repo SQLite cache keyed by content hash,
NumPy memmap per commit, exact cosine. Shared by Variant C and F.

sentence-transformers is in the optional `dense` group (`uv sync --group dense`); it is imported
only when a real model is loaded, so the rest of this module runs without torch.
"""

from __future__ import annotations

import hashlib
import importlib
import sqlite3
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt

MODEL = "BAAI/bge-m3"
REVISION = "5617a9f61b028005a4858fdac845db406aefb181"  # HF commit, 2024-07-03, MIT
DIM = 1024

Mat = npt.NDArray[np.float32]
Encode = Callable[[list[str]], Mat]  # texts → (n, DIM) rows, L2-normalised


def load_encoder(device: str = "cpu", batch_size: int = 32) -> Encode:
    st: Any = importlib.import_module("sentence_transformers")
    model = st.SentenceTransformer(MODEL, revision=REVISION, device=device)

    def encode(texts: list[str]) -> Mat:
        out = model.encode(texts, batch_size=batch_size, normalize_embeddings=True)
        return np.asarray(out, dtype=np.float32)

    return encode


def _key(text: str) -> str:
    return hashlib.sha256(f"{MODEL}@{REVISION}\x00{text}".encode()).hexdigest()


def embed_cached(texts: Sequence[str], encode: Encode, cache: Path) -> tuple[Mat, int]:
    """Rows for `texts`, encoding only those not in `cache`. Returns (matrix, cache hits)."""
    con = sqlite3.connect(cache)
    con.execute("CREATE TABLE IF NOT EXISTS vec (key TEXT PRIMARY KEY, v BLOB NOT NULL)")
    keys = [_key(t) for t in texts]
    have: dict[str, Mat] = {}
    for i in range(0, len(keys), 500):  # stay under SQLite's bound-parameter limit
        part = keys[i : i + 500]
        rows = con.execute(
            f"SELECT key, v FROM vec WHERE key IN ({','.join('?' * len(part))})", part
        )
        have.update((k, np.frombuffer(v, dtype=np.float32)) for k, v in rows)
    todo = sorted({k: t for k, t in zip(keys, texts, strict=True) if k not in have}.items())
    fresh_keys = {k for k, _ in todo}  # duplicates within `texts` are encoded once, not "hits"
    if todo:
        fresh = encode([t for _, t in todo])
        if fresh.shape != (len(todo), DIM):
            raise ValueError(f"encoder returned {fresh.shape}, want ({len(todo)}, {DIM})")
        con.executemany(
            "INSERT INTO vec VALUES (?, ?)",
            [(k, fresh[i].tobytes()) for i, (k, _) in enumerate(todo)],
        )
        con.commit()
        have.update((k, fresh[i]) for i, (k, _) in enumerate(todo))
    con.close()
    mat = np.stack([have[k] for k in keys]) if keys else np.zeros((0, DIM), np.float32)
    return mat, sum(k not in fresh_keys for k in keys)


def save(path: Path, mat: Mat) -> None:
    np.save(path, mat.astype(np.float32, copy=False))


def open_memmap(path: Path) -> Mat:
    m: Mat = np.load(path, mmap_mode="r")
    return m


def top_k(mat: Mat, q: Mat, k: int) -> list[int]:
    """Exact cosine (rows and q are unit vectors); ties broken by row index."""
    scores = mat @ q
    k = min(k, len(scores))
    idx = np.argpartition(-scores, k - 1)[:k] if k else np.array([], dtype=np.intp)
    return sorted(idx.tolist(), key=lambda i: (-float(scores[i]), i))
