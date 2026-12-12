"""F0 adapter settings (S1-7). No Docker; real-container checks: test_docker_acceptance."""

from __future__ import annotations

from pathlib import Path

import pytest

from evalh.plugins.indexes.codegraph_v1 import SERVE, build_index, f0_env


def test_f0_default_is_upstream_default() -> None:
    # No dedup, no tool allowlist: upstream ships `codegraph_explore` only (tools.ts:2025).
    assert f0_env() == {"CODEGRAPH_NO_DAEMON": "1"}


def test_f0_dedup_and_tools() -> None:
    env = f0_env(dedup=True, tools="explore,search")
    assert env["CODEGRAPH_EXPLORE_DEDUP"] == "1"
    assert env["CODEGRAPH_MCP_TOOLS"] == "explore,search"


def test_serve_never_watches_or_phones_home() -> None:
    assert {"--mcp", "--no-watch", "--no-telemetry"} <= set(SERVE)


def test_build_refuses_to_overwrite(tmp_path: Path) -> None:
    out = tmp_path / "codegraph.db"
    out.write_bytes(b"x")
    with pytest.raises(FileExistsError):
        build_index(tmp_path, out)
