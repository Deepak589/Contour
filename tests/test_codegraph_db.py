from pathlib import Path

import pytest
from cg_fixture import make_db

from evalh.plugins.indexes.common import codegraph_db as cg


def _db(tmp_path: Path) -> Path:
    return make_db(
        tmp_path / "codegraph.db",
        nodes=[
            ("f1", "file", "a.py", "a.py", "a.py", 1, 9, None, None),
            ("n1", "function", "foo", "a.foo", "a.py", 1, 4, "def foo()", "Foo."),
            ("n2", "function", "bar", "a.bar", "a.py", 5, 9, None, None),
        ],
        edges=[
            ("f1", "n1", "contains", None),
            ("n1", "n2", "calls", 0.65),
            ("n1", "gone", "calls", 0.9),  # target missing: dropped
        ],
        files=[("a.py", "h1", False)],
    )


def test_loads_nodes_edges_files(tmp_path: Path) -> None:
    db = _db(tmp_path)
    con = cg.connect(db)
    nodes = cg.load_nodes(con)
    e = cg.load_edges(con, nodes)
    files = cg.load_files(con)
    con.close()

    assert [n.id for n in nodes] == ["f1", "n1", "n2"]
    assert nodes[1].signature == "def foo()" and nodes[2].docstring is None
    assert e.src.tolist() == [0, 1] and e.dst.tolist() == [1, 2]
    assert [cg.EDGE_KINDS[k] for k in e.kind] == ["contains", "calls"]
    assert e.confidence.tolist() == [1.0, 0.65]  # absent → 1
    assert files == {"a.py": cg.FileRow("h1", False)}


def test_read_only_and_unchanged(tmp_path: Path) -> None:
    db = _db(tmp_path)
    before = cg.sha256(db)
    con = cg.connect(db)
    with pytest.raises(Exception, match="readonly"):
        con.execute("DELETE FROM nodes")
    con.close()
    assert cg.sha256(db) == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["codegraph.db"]  # no -wal / -shm


def test_missing_db_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        cg.connect(tmp_path / "nope.db")
