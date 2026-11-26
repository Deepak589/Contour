import sqlite3
from pathlib import Path

import pytest
from cg_fixture import make_db

from evalh.plugins.indexes.multires_v2 import seeds, sidedb

QUERY_PY = """\
class QuerySet:
    def bulk_create(self, objs):
        if not objs:
            raise ValueError("Can't bulk create a multi-table inherited model")
        return objs

    def filter(self, *args):
        return self
"""
UTILS_PY = '''\
def bulk_create(items):
    """Helper with the same name, other file."""
    return items


def parse_header(line):
    raise TypeError("header must be bytes")
'''


@pytest.fixture
def side(tmp_path: Path) -> sqlite3.Connection:
    tree = tmp_path / "tree"
    (tree / "pkg").mkdir(parents=True)
    (tree / "pkg/query.py").write_text(QUERY_PY, encoding="utf-8", newline="\n")
    (tree / "pkg/utils.py").write_text(UTILS_PY, encoding="utf-8", newline="\n")
    (tree / "pkg/__init__.py").write_text("", encoding="utf-8")
    db = make_db(
        tmp_path / "cg.db",
        nodes=[
            ("F_q", "file", "query.py", "pkg/query.py", "pkg/query.py", 1, 8, None, None),
            ("F_u", "file", "utils.py", "pkg/utils.py", "pkg/utils.py", 1, 7, None, None),
            ("F_i", "file", "__init__.py", "pkg/__init__.py", "pkg/__init__.py", 1, 1, None, None),
            ("QS", "class", "QuerySet", "pkg/query.py::QuerySet", "pkg/query.py", 1, 8, None, None),
            (
                "BC",
                "method",
                "bulk_create",
                "pkg/query.py::QuerySet::bulk_create",
                "pkg/query.py",
                2,
                5,
                "def bulk_create(self, objs)",
                None,
            ),
            (
                "FI",
                "method",
                "filter",
                "pkg/query.py::QuerySet::filter",
                "pkg/query.py",
                7,
                8,
                None,
                None,
            ),
            (
                "UB",
                "function",
                "bulk_create",
                "pkg/utils.py::bulk_create",
                "pkg/utils.py",
                1,
                3,
                None,
                "Helper with the same name, other file.",
            ),
            (
                "PH",
                "function",
                "parse_header",
                "pkg/utils.py::parse_header",
                "pkg/utils.py",
                6,
                7,
                None,
                None,
            ),
        ],
        edges=[],
    )
    sidedb.build(db, tree, tmp_path / "side.db")
    return sqlite3.connect(tmp_path / "side.db")


def test_error_string_finds_raising_function(side: sqlite3.Connection) -> None:
    q = "Saving fails with: ValueError: Can't bulk create a multi-table inherited model"
    assert seeds.bm25(side, q)[0] == "BC"  # via the literal, owned by the method, not the class


def test_literal_goes_to_innermost_symbol(side: sqlite3.Connection) -> None:
    lits = dict(side.execute("SELECT stable_id, literals FROM fts").fetchall())
    owners = {
        node: lits[sid] for sid, node in side.execute("SELECT stable_id, node_id FROM symbols")
    }
    assert "multi-table" in owners["BC"] and owners["QS"] == ""
    assert "same name" not in owners["UB"]  # docstring is its own column, not a literal


def test_identifiers_skip_plain_words() -> None:
    q = "The model `save` breaks when QuerySet.bulk_create() calls parse_header or getName"
    assert seeds.identifiers(q) == ["save", "QuerySet.bulk_create", "parse_header", "getName"]
    # Backticked call with arguments: only the leading dotted name counts.
    assert seeds.identifiers("`QuerySet.bulk_create(objs)` and `Model.save(update_fields=x)`") == [
        "QuerySet.bulk_create",
        "Model.save",
    ]


def test_exact_prefers_qualified_then_colocated(side: sqlite3.Connection) -> None:
    assert seeds.exact(side, "QuerySet.bulk_create is slow") == ["BC", "UB"]
    # Bare name: both match; `filter()` co-locates in query.py, so the method there ranks first.
    assert seeds.exact(side, "bulk_create() then filter()")[:2] == ["BC", "FI"]


def test_pinned_from_traceback_and_bare_path(side: sqlite3.Connection) -> None:
    tb = 'File "/venv/site-packages/pkg/utils.py", line 7, in parse_header'
    assert seeds.pinned(side, tb) == ["PH"]
    assert seeds.pinned(side, "see pkg/__init__.py") == ["F_i"]  # no symbols: the file node
    assert seeds.pinned(side, "pkg/query.py:4") == ["BC"]  # innermost enclosing symbol


def test_rrf_and_seeds(side: sqlite3.Connection) -> None:
    assert seeds.rrf([["a", "b"], ["b"]]) == {"a": 1 / 61, "b": 1 / 62 + 1 / 61}
    s = seeds.seeds(side, "pkg/utils.py:7 raises TypeError header must be bytes", dense=["UB"])
    assert s.pinned == ["PH"]
    assert max(s.s0, key=lambda v: s.s0[v]) == "PH"  # pinned + bm25 + nothing else
    assert set(s.ranked) == {"bm25", "dense", "exact"}
