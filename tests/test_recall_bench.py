"""Tests for the offline recall bench (`evalh/plugins/indexes/recall`, S3-4 prep)."""

import sqlite3
from pathlib import Path

import pytest
from cg_fixture import make_db

from evalh.plugins.indexes.multires_v2 import sidedb
from evalh.plugins.indexes.recall import bench
from evalh.plugins.indexes.recall.queries import agent_queries, issue_query

# positions: 0 Handler, 1 parse_header, 2 normalize, 3 deep_only
_NODES = [
    ("n1", "class", "Handler", "pkg.mod.Handler", "pkg/mod.py", 1, 40, None, None),
    (
        "n2",
        "function",
        "parse_header",
        "pkg.mod.parse_header",
        "pkg/mod.py",
        42,
        55,
        "(raw)",
        "Parses a raw header line.",
    ),
    ("n3", "function", "normalize", "pkg.mod.normalize", "pkg/mod.py", 57, 60, None, None),
    ("n4", "function", "deep_only", "pkg.other.deep_only", "pkg/other.py", 1, 5, None, None),
]
_EDGES = [
    ("n1", "n2", "contains", None),  # must not be walked
    ("n2", "n3", "calls", 1.0),
    ("n3", "n4", "calls", 0.9),
    ("n4", "n1", "imports", None),
]


def _db(tmp_path: Path) -> Path:
    return make_db(tmp_path / "codegraph.db", nodes=_NODES, edges=_EDGES)


def test_load_index_names_and_adjacency(tmp_path: Path) -> None:
    index = bench.load_index(_db(tmp_path))
    try:
        assert [n.name for n in index.nodes] == [
            "Handler",
            "parse_header",
            "normalize",
            "deep_only",
        ]
        assert index.names["parse_header"] == {1}
        assert index.names["Handler"] == {0}  # qualified-name tail
        assert index.sym_of_id == {}  # no side DB
        assert sorted(index.adj[0]) == [3]  # contains edge to node 1 dropped
        assert sorted(index.adj[2]) == [1, 3]  # undirected
    finally:
        index.close()


def test_lexical_entry_matches_name_and_body(tmp_path: Path) -> None:
    index = bench.load_index(_db(tmp_path))
    try:
        assert bench.lexical_entry(index.nodes, "parse_header")[0] == 1
        assert bench.lexical_entry(index.nodes, "raw") == [1]  # signature + docstring
        assert bench.lexical_entry(index.nodes, "zzz") == []
    finally:
        index.close()


def test_f0_pool_walks_depth_cap_without_contains(tmp_path: Path) -> None:
    index = bench.load_index(_db(tmp_path))
    try:
        assert bench.f0_pool(index, "Handler", entry=8, depth=1, cap=200) == {0, 3}
        assert bench.f0_pool(index, "Handler", entry=8, depth=2, cap=200) == {0, 3, 2}
        assert bench.f0_pool(index, "Handler", entry=8, depth=3, cap=200) == {0, 1, 2, 3}
        assert len(bench.f0_pool(index, "Handler", entry=8, depth=3, cap=2)) == 2
        assert 1 not in bench.f0_pool(index, "Handler", entry=8, depth=1, cap=200)
    finally:
        index.close()


def test_recall_at_k_counts_named_gold(tmp_path: Path) -> None:
    index = bench.load_index(_db(tmp_path))
    try:
        hits, gold = bench.recall_at_k([1, 2, 3], ["parse_header", "missing"], index.names)
        assert hits == ["parse_header"] and gold == 2
        hits, gold = bench.recall_at_k([0], ["parse_header"], index.names)
        assert hits == [] and gold == 1
    finally:
        index.close()


def test_run_task_reports_recall_and_pool_ceiling(tmp_path: Path) -> None:
    index = bench.load_index(_db(tmp_path))
    try:
        b = bench.Bench(index)
        hit = b.run_task("t1", ["deep_only"], "deep_only query", "issue")
        assert hit.recall_hits == 1 and hit.gold == 1
        assert hit.recall_at_20 == 1.0
        assert hit.f0_any_hit is True and hit.f0_pool_size >= 1
        miss = b.run_task("t2", ["not_here"], "deep_only", "issue")
        assert miss.recall_at_20 == 0.0 and miss.f0_hits == [] and miss.f0_any_hit is False
    finally:
        index.close()


def test_query_helpers(tmp_path: Path) -> None:
    assert issue_query("  Fix\n the\tbug  ") == "Fix the bug"
    log = tmp_path / "agent.jsonl"
    log.write_text(
        '{"query": "find parse_header"}\n'
        "not json\n"
        '{"queries": ["alpha", "beta"]}\n'
        '{"q": "gamma"}\n'
        '{"other": 1}\n',
        encoding="utf-8",
    )
    assert agent_queries([log]) == ["find parse_header", "alpha", "beta", "gamma"]


_SIDE = [("s0", "n1", 100), ("s1", "n2", 250), ("s2", "n3", 50), ("s3", "n4", 10)]


def _side_db(path: Path, rows: list[tuple[str, str, int]]) -> Path:
    """Minimal F side DB: the `symbols` rows `load_index` reads (schema: `sidedb.SCHEMA`)."""
    con = sqlite3.connect(path)
    con.executescript(sidedb.SCHEMA)
    for stable_id, node_id, l1_chars in rows:
        con.execute(
            "INSERT INTO symbols VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                stable_id,
                node_id,
                "pkg/mod.py",
                "function",
                "x",
                "pkg.mod.x",
                0,
                1,
                2,
                "h",
                0,
                "",
                l1_chars,
            ),
        )
    con.commit()
    con.close()
    return path


def test_l1_size_prefers_the_side_db(tmp_path: Path) -> None:
    index = bench.load_index(_db(tmp_path), _side_db(tmp_path / "side.db", _SIDE))
    try:
        assert bench.l1_size(index, 1) == 250
        index.l1_chars.clear()
        assert bench.l1_size(index, 1) is None  # no side DB row and no checkout
    finally:
        index.close()


def test_tokens_to_first_gold_sums_l1_chars(tmp_path: Path) -> None:
    index = bench.load_index(_db(tmp_path), _side_db(tmp_path / "side.db", _SIDE))
    try:
        names = index.names
        assert bench.tokens_to_first_gold(index, [0, 2, 1], ["parse_header"], names) == 400
        assert bench.tokens_to_first_gold(index, [0, 2], ["parse_header"], names) is None
        assert bench.tokens_to_first_gold(index, [1], [], names) is None
    finally:
        index.close()


def test_rank_dispatch_and_baselines(tmp_path: Path) -> None:
    index = bench.load_index(_db(tmp_path))
    try:
        b = bench.Bench(index)
        assert b.rank("lexical", "deep_only")[0] == 3
        assert b.rank("bm25", "parse_header")[0] == 1
        with pytest.raises(ValueError):
            b.rank("nope", "anything")
    finally:
        index.close()


def test_run_task_ranker_and_ttfg(tmp_path: Path) -> None:
    index = bench.load_index(_db(tmp_path), _side_db(tmp_path / "side.db", _SIDE))
    try:
        b = bench.Bench(index)
        row = b.run_task("t1", ["deep_only"], "deep_only", "issue", ranker="lexical")
        assert row.ranker == "lexical"
        assert row.recall_hits_5 == 1 and row.recall_at_5 == 1.0
        assert row.ttfg_chars == 10  # deep_only is rank 1 and its L1 is 10 chars
        assert row.elapsed_ms >= 0.0
        plain = b.run_task("t2", ["deep_only"], "deep_only", "issue")
        assert plain.ranker == "f" and plain.ttfg_chars is None
    finally:
        index.close()
