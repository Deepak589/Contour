"""Stable symbol IDs and body hashes (design §13.1).

CodeGraph's node ID hashes the line number (`src/extraction/tree-sitter-helpers.ts:18`), so it
moves when lines shift. F's ID leaves the line out: `hash(file, kind, qualified_name, ordinal)`,
where `ordinal` separates same-named symbols in one file (e.g. a property getter and setter)
in line order.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Iterable


def _h(*parts: str) -> str:
    return hashlib.sha256("\x00".join(parts).encode()).hexdigest()[:16]


def stable_id(file: str, kind: str, qualified_name: str, ordinal: int) -> str:
    return _h(file, kind, qualified_name, str(ordinal))


def body_hash(text: str) -> str:
    return _h(text)


def ordinals(keys: Iterable[tuple[str, str, str]]) -> list[int]:
    """Occurrence index of each (file, kind, qualified_name); input must be in line order."""
    seen: Counter[tuple[str, str, str]] = Counter()
    out = []
    for k in keys:
        out.append(seen[k])
        seen[k] += 1
    return out
