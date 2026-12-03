"""Tests for R1 anchor routing (`multires_v2/anchors`, `docs/index_research_plan.md`)."""

import sqlite3
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from evalh.plugins.indexes.multires_v2 import anchors, sidedb
from evalh.plugins.indexes.multires_v2 import seeds as sd

# node_id, stable_id, file, name, qualified_name, start_line, end_line, l1_chars
_ROWS = [
    ("n1", "s1", "django/db/models/query.py", "filter", "QuerySet.filter", 100, 140, 420),
    ("n2", "s2", "django/db/models/sql/compiler.py", "compile", "SQLCompiler.compile", 60, 90, 300),
    ("n3", "s3", "django/core/exceptions.py", "ValidationError", "ValidationError", 10, 30, 120),
]
_ISSUE = (
    "Traceback (most recent call last):\n"
    '  File "django/db/models/query.py", line 120, in filter\n'
    'ValidationError: "Cannot combine a unique query with a non-unique query"\n'
    "The QuerySet.filter call raises when the queryset is already sliced."
)


def _side_db(path: Path, rows: list[tuple[str, str, str, str, str, int, int, int]]) -> Path:
    """Minimal F side DB: the `symbols`, `files` and `fts` rows the seed rankers read."""
    con = sqlite3.connect(path)
    con.executescript(sidedb.SCHEMA)
    for node_id, stable_id, file, name, qualified_name, start, end, l1_chars in rows:
        con.execute(
            "INSERT INTO symbols VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                stable_id,
                node_id,
                file,
                "function",
                name,
                qualified_name,
                0,
                start,
                end,
                "h",
                0,
                "",
                l1_chars,
            ),
        )
        con.execute("INSERT INTO files VALUES (?, ?, ?)", (file, node_id, "c"))
        con.execute(
            "INSERT INTO fts (ident, signature, docstring, literals, stable_id)"
            " VALUES (?, ?, ?, ?, ?)",
            (sidedb.split_ident(name), "", "", "", stable_id),
        )
    con.commit()
    con.close()
    return path


def _con(tmp_path: Path) -> sqlite3.Connection:
    return sqlite3.connect(_side_db(tmp_path / "side.db", _ROWS))


def test_parse_splits_typed_anchors() -> None:
    parsed = anchors.parse(_ISSUE)
    kinds = [anchor.kind for anchor in parsed]
    assert kinds.count("frame") == 1
    assert kinds.count("quoted") == 1  # the frame's own path stays a frame, not a quote
    assert "ident" in kinds
    frame = next(anchor for anchor in parsed if anchor.kind == "frame")
    assert frame.text == "django/db/models/query.py:120"
    quoted = next(anchor for anchor in parsed if anchor.kind == "quoted")
    assert quoted.text == "Cannot combine a unique query with a non-unique query"


def test_prose_query_falls_back_to_f_seeds(tmp_path: Path) -> None:
    con = _con(tmp_path)
    try:
        query = "the validation error message when the queryset is already sliced"
        assert anchors.anchor_seeds(con, query) == sd.seeds(con, query)
    finally:
        con.close()


def test_frame_anchor_pins_its_symbol(tmp_path: Path) -> None:
    con = _con(tmp_path)
    try:
        found = anchors.anchor_seeds(con, _ISSUE)
        assert found.pinned == ["n1"]
        assert "n1" in found.s0
        assert "frame" in found.ranked
    finally:
        con.close()


def test_blank_query_falls_back_to_f_seeds(tmp_path: Path) -> None:
    con = _con(tmp_path)
    try:
        assert anchors.anchor_seeds(con, "   ") == sd.seeds(con, "   ")
    finally:
        con.close()


@given(st.lists(st.text(alphabet="abc", max_size=6), max_size=4))
def test_weighted_rrf_matches_plain_rrf_at_unit_weights(items: list[str]) -> None:
    ranked = [item for item in items if item]
    assert anchors.weighted_rrf({"ident": ranked}, {"ident": 1.0}) == sd.rrf([ranked])
