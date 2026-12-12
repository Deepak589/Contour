"""S1-6: grep/read_file, the MCP server, McpToolSet over two servers, OutputCap. No Docker."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

from evalh.core.errors import InfraError
from evalh.core.interfaces import ToolSet
from evalh.core.schemas import ToolSpec
from evalh.plugins.indexes.grep_read import MAX_LINES, MAX_MATCHES, RepoTools
from evalh.plugins.indexes.server import make_server
from evalh.plugins.tools.decorators import OutputCap
from evalh.plugins.tools.mcp_toolset import McpToolSet, open_toolset

needs_rg = pytest.mark.skipif(shutil.which("rg") is None, reason="needs ripgrep")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "m.py").write_text("def add(a, b):\n    return a + b\n")
    (tmp_path / "big.py").write_text("".join(f"x{i} = {i}\n" for i in range(1, 501)))
    (tmp_path / "blob.bin").write_bytes(b"\0\1\2add")
    (tmp_path / ".codegraph").mkdir()
    (tmp_path / ".codegraph" / "notes.txt").write_text("add add add\n")
    (tmp_path.parent / "outside.py").write_text("add = 1\n")
    (tmp_path / "link.py").symlink_to(tmp_path.parent / "outside.py")
    return tmp_path


# -- read_file --


def test_read_file_numbers_lines(repo: Path) -> None:
    out = RepoTools(repo).read_file("pkg/m.py")
    assert out == "pkg/m.py lines 1-2 of 2\n1\tdef add(a, b):\n2\t    return a + b"


def test_read_file_caps_lines_and_says_where_to_continue(repo: Path) -> None:
    out = RepoTools(repo).read_file("big.py", start_line=101)
    lines = out.splitlines()
    assert (
        lines[0]
        == f"big.py lines 101-{100 + MAX_LINES} of 500 (more: start_line={101 + MAX_LINES})"
    )
    assert len(lines) == 1 + MAX_LINES and lines[1] == "101\tx101 = 101"
    assert RepoTools(repo).read_file("big.py", 499, 9999).endswith("500\tx500 = 500")


@pytest.mark.parametrize(
    ("path", "start", "msg"),
    [
        ("../outside.py", 1, "outside the repository"),
        ("/etc/hosts", 1, "outside the repository"),
        ("link.py", 1, "outside the repository"),  # symlink escaping the root
        (".codegraph/notes.txt", 1, "no such file or directory"),
        ("nope.py", 1, "no such file"),
        ("pkg", 1, "no such file"),
        ("blob.bin", 1, "binary file"),
        ("pkg/m.py", 9, "past the end"),
    ],
)
def test_read_file_errors(repo: Path, path: str, start: int, msg: str) -> None:
    out = RepoTools(repo).read_file(path, start_line=start)
    assert out.startswith("Error:") and msg in out


# -- grep --


@needs_rg
def test_grep_hides_codegraph_and_formats(repo: Path) -> None:
    out = RepoTools(repo).grep("add")
    assert "pkg/m.py:1:def add(a, b):" in out
    assert ".codegraph" not in out


@needs_rg
def test_grep_caps_matches(repo: Path) -> None:
    out = RepoTools(repo).grep(r"^x\d+", path="big.py").splitlines()
    assert len(out) == MAX_MATCHES + 1 and out[-1].startswith(f"[more than {MAX_MATCHES} matches")


@needs_rg
def test_grep_cuts_long_lines(repo: Path) -> None:
    (repo / "long.py").write_text("needle = '" + "a" * 1000 + "'\n")
    out = RepoTools(repo).grep("needle", path="long.py")
    assert len(out) < 400 and "omitted" in out


@needs_rg
@pytest.mark.parametrize(
    ("pattern", "path", "expect"),
    [
        ("zzz_absent", ".", "No matches."),
        ("(", ".", "Error:"),
        ("add", "../", "Error:"),
        ("add", ".codegraph", "Error:"),
    ],
)
def test_grep_edge_cases(repo: Path, pattern: str, path: str, expect: str) -> None:
    assert RepoTools(repo).grep(pattern, path=path).startswith(expect)


# -- server + McpToolSet contract --


def test_server_rejects_unknown_tool(repo: Path) -> None:
    with pytest.raises(ValueError, match="unknown tools"):
        make_server(repo, ["grep", "search_bm25"])


def server(repo: Path, tools: str) -> list[str]:
    return [
        sys.executable,
        "-m",
        "evalh.plugins.indexes.server",
        "--root",
        str(repo),
        "--tools",
        tools,
    ]


@needs_rg
async def test_toolset_merges_two_servers(repo: Path) -> None:
    async with open_toolset([server(repo, "grep"), server(repo, "read_file")]) as ts:
        check_toolset(ts)
        specs = {s.name: s for s in ts.specs()}
        assert set(specs) == {"grep", "read_file"}
        for s in specs.values():  # contract: valid object schemas, clean descriptions
            assert s.input_schema["type"] == "object" and s.input_schema["properties"]
            assert s.description and "\n    " not in s.description
        assert specs["read_file"].input_schema["required"] == ["path"]
        assert "pkg/m.py:1:" in await ts.call("grep", {"pattern": "add"})
        assert (await ts.call("read_file", {"path": "pkg/m.py"})).startswith("pkg/m.py lines 1-2")
        assert (await ts.call("read_file", {})).startswith("Error")  # schema violation
        assert (await ts.call("nope", {})).startswith("Error: unknown tool")


async def test_duplicate_tool_names_rejected(repo: Path) -> None:
    with pytest.raises(ValueError, match="offered by two servers"):
        async with open_toolset([server(repo, "read_file"), server(repo, "read_file")]):
            pass


async def test_body_errors_are_not_wrapped(repo: Path) -> None:
    """The runner tags failures with `except InfraError`; an ExceptionGroup would hide it."""
    with pytest.raises(InfraError, match="api down"):
        async with open_toolset([server(repo, "read_file")]):
            raise InfraError("api down")


def check_toolset(ts: ToolSet) -> None:
    """Type-level contract: McpToolSet and every wrapper satisfy ToolSet."""
    assert callable(ts.specs) and callable(ts.call)


# -- OutputCap --


class Echo:
    def specs(self) -> list[ToolSpec]:
        return [ToolSpec(name="echo", description="d", input_schema={"type": "object"})]

    async def call(self, name: str, args: dict[str, Any]) -> str:
        return str(args["text"])


async def test_output_cap() -> None:
    capped: ToolSet = OutputCap(Echo(), max_chars=5)
    assert await capped.call("echo", {"text": "abc"}) == "abc"
    assert await capped.call("echo", {"text": "abcdefgh"}) == (
        "abcde\n[output truncated: 3 more characters]"
    )
    assert capped.specs() == Echo().specs()
    _: type[ToolSet] = McpToolSet  # McpToolSet satisfies the protocol (mypy checks this)
