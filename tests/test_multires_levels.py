from pathlib import Path

import pytest
from cg_fixture import make_db
from hypothesis import given, settings
from hypothesis import strategies as st

from evalh.plugins.indexes.multires_v2 import levels, sidedb

SRC_V1 = '''\
import os


@decorator
def foo(a, b):
    """Foo does a thing."""
    return a + b


class Bar:
    """A bar."""

    x = 1

    def m(self):
        return self.x
'''


def _nodes(
    src: str, bar_name: str = "Bar"
) -> list[tuple[str, str, str, str, str, int, int, None, None]]:
    lines = src.split("\n")

    def at(prefix: str) -> int:
        return next(i for i, line in enumerate(lines) if line.startswith(prefix)) + 1

    foo, bar, m = at("def foo"), at(f"class {bar_name}"), at("    def m")
    return [
        ("id_foo", "function", "foo", "a.foo", "a.py", foo, foo + 2, None, None),
        ("id_bar", "class", bar_name, f"a.{bar_name}", "a.py", bar, m + 1, None, None),
        ("id_m", "method", "m", f"a.{bar_name}.m", "a.py", m, m + 1, None, None),
        ("id_imp", "import", "os", "os", "a.py", 1, 1, None, None),  # not a unit
    ]


def _build(
    tmp: Path, src: str, name: str, bar_name: str = "Bar", cache: Path | None = None
) -> Path:
    tree = tmp / f"tree_{name}"
    tree.mkdir()
    (tree / "a.py").write_text(src, encoding="utf-8", newline="\n")
    db = make_db(tmp / f"cg_{name}.db", _nodes(src, bar_name), edges=[])
    out = tmp / f"side_{name}.db"
    sidedb.build(db, tree, out, cache)
    return out


def _ids(side: Path) -> dict[str, tuple[str, str]]:
    import sqlite3

    con = sqlite3.connect(side)
    rows = con.execute("SELECT qualified_name, stable_id, body_hash FROM symbols").fetchall()
    con.close()
    return {q: (s, h) for q, s, h in rows}


def test_ids_survive_line_shift_and_change_on_rename(tmp_path: Path) -> None:
    v1 = _ids(_build(tmp_path, SRC_V1, "v1"))
    assert set(v1) == {"a.foo", "a.Bar", "a.Bar.m"}  # import is not a unit
    shifted = SRC_V1.replace("class Bar", "\n\n\nclass Bar")
    v2 = _ids(_build(tmp_path, shifted, "v2"))
    assert v2 == v1  # same IDs and body hashes
    renamed = _ids(_build(tmp_path, SRC_V1.replace("Bar", "Baz"), "v3", bar_name="Baz"))
    assert renamed["a.foo"] == v1["a.foo"]
    assert renamed["a.Baz"][0] != v1["a.Bar"][0]


def test_cache_hit_on_second_build(tmp_path: Path) -> None:
    cache = tmp_path / "cache.db"
    first = _build(tmp_path, SRC_V1, "c1", cache=cache)
    tree, db = tmp_path / "tree_c1", tmp_path / "cg_c1.db"
    counts = sidedb.build(db, tree, tmp_path / "side_c2.db", cache)
    assert counts["cache_hits"] == 1 and counts["symbols"] == 3
    assert _ids(first) == _ids(tmp_path / "side_c2.db")


def test_failed_build_leaves_no_side_db(tmp_path: Path) -> None:
    tree, out = tmp_path / "tree", tmp_path / "side.db"
    tree.mkdir()  # a.py missing from the checkout
    db = make_db(tmp_path / "cg.db", _nodes(SRC_V1, "Bar"), edges=[])
    with pytest.raises(FileNotFoundError):
        sidedb.build(db, tree, out)
    assert not out.exists()
    (tree / "a.py").write_text(SRC_V1, encoding="utf-8", newline="\n")
    assert sidedb.build(db, tree, out)["symbols"] == 3  # retry works despite the leftover .tmp


def test_skeletons() -> None:
    lines = SRC_V1.split("\n")
    root = levels.parse(SRC_V1.encode())
    foo = levels.skeleton(root, lines, 4, 6)  # CodeGraph starts at `def`
    assert foo == '@decorator\ndef foo(a, b):\n    """Foo does a thing."""\n    ...'
    bar = levels.skeleton(root, lines, 9, 15)
    assert bar == 'class Bar:\n    """A bar."""\n    x = 1\n    def m(self):\n        ...'


# Random function bodies: plain statements of random length, nested if-blocks, comments, blanks.
_stmt = st.integers(1, 120).map(lambda k: ["x = " + repr("a" * k)])
_body = st.recursive(
    st.lists(_stmt, min_size=1, max_size=4).map(lambda ls: [line for s in ls for line in s]),
    lambda inner: st.lists(
        st.one_of(
            _stmt,
            inner.map(lambda b: ["if x:", *("    " + line for line in b)]),
            st.just(["# a comment", ""]),
        ),
        min_size=1,
        max_size=6,
    ).map(lambda ls: [line for s in ls for line in s]),
    max_leaves=30,
)


@settings(max_examples=200, deadline=None)
@given(body=_body, cap=st.integers(1, 400))
def test_chunks_tile_body_exactly_once(body: list[str], cap: int) -> None:
    lines = ["def f():", *("    " + line if line else "" for line in body), "    return x"]
    src = "\n".join(lines) + "\n"
    root = levels.parse(src.encode())
    r0, r1 = 0, len(lines) - 1
    rows = levels.chunks(
        levels.covering(root, src.split("\n"), r0, r1), r0, r1, src.split("\n"), cap
    )
    covered = [r for s, e in rows for r in range(s, e + 1)]
    assert covered == list(range(r0, r1 + 1))  # contiguous, in order, no gaps, no overlaps
    assert all(s <= e for s, e in rows)
    # Every generated statement is one line, so a chunk over the cap holds one non-blank row.
    split = src.split("\n")
    for s, e in rows:
        if levels.nws(split[s : e + 1]) > cap:
            assert sum(1 for line in split[s : e + 1] if line.strip()) == 1
