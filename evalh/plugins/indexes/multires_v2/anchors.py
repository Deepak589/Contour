"""R1 anchor routing: typed anchors → weighted RRF seeds (docs/index_research_plan.md).

An issue text mixes evidence of different kinds: traceback frames, quoted error strings,
identifier-looking tokens, file paths, and prose. F's `seeds` runs a single RRF over the whole
issue, so a long prose paragraph can outvote a precise frame. Here each kind gets its own
ranked list from the same rankers and the RRF sum is weighted per kind.

Exactness guarantee: a query with no typed anchor (`TYPED_ANCHOR_KINDS`) falls back to
`seeds.seeds` unchanged, so R1 can only change behaviour where it has evidence to act on.
Nothing here is signed off: the component stays out of studied runs until gate R-G (and an
`ADDONS.md` proposal) pass.
"""

from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from evalh.plugins.indexes.multires_v2 import seeds as sd

TYPED_ANCHOR_KINDS = ("frame", "quoted", "ident", "path")
PROSE_KIND = "prose"
ANCHOR_KINDS = (*TYPED_ANCHOR_KINDS, PROSE_KIND)

# Weights are unfitted placeholders: R4/Step 0 fit them on dev150 only, under gate R-G.
DEFAULT_ANCHOR_WEIGHTS: dict[str, float] = {
    "frame": 2.0,
    "path": 1.5,
    "quoted": 1.5,
    "ident": 1.0,
    "prose": 0.5,
    "dense": 1.0,
    "pinned": 1.0,
}

_FRAME = re.compile(r'File "([^"\n]+)", line (\d+)')
_QUOTED = re.compile(r'"([^"\n]{3,})"|\'([^\'\n]{3,})\'|`([^`\n]+)`')
_PATH = re.compile(r"([\w./\\-]+\.pyi?)\b(?::\d+|, line \d+)?")


@dataclass(frozen=True)
class Anchor:
    """One typed piece of the query."""

    kind: str
    text: str


def parse(query: str) -> list[Anchor]:
    """Typed anchors in a fixed order; frames and quoted text are removed from the prose."""
    out: list[Anchor] = []
    covered = query
    for path, line in _FRAME.findall(query):
        out.append(Anchor("frame", f"{path}:{line}"))
        covered = covered.replace(f'File "{path}", line {line}', " ")
    for match in _QUOTED.finditer(covered):
        text = next(group for group in match.groups() if group)
        out.append(Anchor("quoted", text))
        covered = covered.replace(match.group(0), " ")
    for match in _PATH.finditer(covered):
        out.append(Anchor("path", match.group(0)))
        covered = covered.replace(match.group(0), " ")
    for token in sd.identifiers(covered):
        out.append(Anchor("ident", token))
    rest = " ".join(covered.split())
    if rest:
        out.append(Anchor(PROSE_KIND, rest))
    return out


def _join(anchors: Sequence[Anchor], kind: str) -> str:
    return " ".join(anchor.text for anchor in anchors if anchor.kind == kind)


def _merge(*lists: Sequence[str]) -> list[str]:
    """Ordered dedupe of several ranked lists (first occurrence wins)."""
    out: list[str] = []
    for ranked in lists:
        for node_id in ranked:
            if node_id not in out:
                out.append(node_id)
    return out


def anchor_lists(
    con: sqlite3.Connection,
    query: str,
    parsed: Sequence[Anchor] | None = None,
    dense: Sequence[str] = (),
) -> dict[str, list[str]]:
    """Ranked node ids per anchor kind, using the same rankers `seeds` uses."""
    anchors = list(parse(query) if parsed is None else parsed)
    out: dict[str, list[str]] = {}
    frames = _join(anchors, "frame")
    if frames:
        out["frame"] = _merge(sd.pinned(con, frames), sd.exact(con, frames))
    paths = _join(anchors, "path")
    if paths:
        out["path"] = _merge(sd.pinned(con, paths), sd.bm25(con, paths))
    quoted = _join(anchors, "quoted")
    if quoted:
        out["quoted"] = sd.bm25(con, quoted)
    idents = _join(anchors, "ident")
    if idents:
        out["ident"] = _merge(sd.exact(con, idents), sd.bm25(con, idents))
    prose = _join(anchors, PROSE_KIND)
    if prose:
        out[PROSE_KIND] = sd.bm25(con, prose)
    if dense:
        out["dense"] = list(dense[: sd.TOP])
    return {kind: ranked for kind, ranked in out.items() if ranked}


def weighted_rrf(
    lists: Mapping[str, Sequence[str]],
    weights: Mapping[str, float] | None = None,
    k: int = sd.RRF_K,
    top: int = sd.TOP,
) -> dict[str, float]:
    """RRF with a per-list weight: `Σ_kind w[kind] / (k + rank)`."""
    scale = dict(DEFAULT_ANCHOR_WEIGHTS if weights is None else weights)
    s0: dict[str, float] = defaultdict(float)
    for kind, ranked in lists.items():
        weight = float(scale.get(kind, 1.0))
        for rank, node_id in enumerate(ranked[:top], start=1):
            s0[node_id] += weight / (k + rank)
    return dict(s0)


def anchor_seeds(
    con: sqlite3.Connection,
    query: str,
    dense: Sequence[str] = (),
    weights: Mapping[str, float] | None = None,
) -> sd.Seeds:
    """Weighted-RRF seeds over typed anchors; exactly F's seeds when nothing types."""
    parsed = parse(query)
    if not any(anchor.kind in TYPED_ANCHOR_KINDS for anchor in parsed):
        return sd.seeds(con, query, dense)
    lists = anchor_lists(con, query, parsed, dense)
    pins = sd.pinned(con, query)
    if pins:
        lists["pinned"] = pins
    s0 = weighted_rrf(lists, weights)
    return sd.Seeds(s0, pins, lists)
