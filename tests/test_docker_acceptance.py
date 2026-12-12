"""S1-5 acceptance on a real container. Run by hand: `just test-docker` (needs the runner image).

Checks: no network; /repo read-only; /tmp and /repo/.codegraph writable (tmpfs); no .git;
index DB bytes unchanged after a CodeGraph MCP session; no evalh-* container left after an error.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any

import pytest

from evalh.core.errors import InfraError
from evalh.infra.sandbox.docker_env import (
    RUNNER_IMAGE,
    check_exit,
    container_name,
    tool_container,
)
from evalh.plugins.indexes.codegraph_v1 import build_index, open_f0
from evalh.plugins.tools.mcp_toolset import open_toolset

pytestmark = [
    pytest.mark.docker,
    pytest.mark.skipif(
        shutil.which("docker") is None
        or subprocess.run(
            ["docker", "image", "inspect", RUNNER_IMAGE], capture_output=True
        ).returncode,
        reason=f"needs Docker and {RUNNER_IMAGE}",
    ),
]

SRC = """def add(a, b):
    return a + b


class Calc:
    def run(self):
        return add(1, 2)
"""


def rid() -> str:
    return f"t-{uuid.uuid4().hex[:8]}"


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def indexed(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """(tree, index_db): clean tree with no .codegraph/, DB kept outside it like the real cache."""
    root = tmp_path_factory.mktemp("acc")
    tree, idx = root / "tree", root / "idx"
    tree.mkdir()
    idx.mkdir()
    (tree / "calc.py").write_text(SRC)
    subprocess.run(
        ["docker", "run", "--rm", "--network", "none", "-v", f"{tree}:/repo"]
        + [RUNNER_IMAGE, "codegraph", "init", "-y", "/repo"],
        capture_output=True,
        check=True,
    )
    db = idx / "codegraph.db"
    (tree / ".codegraph" / "codegraph.db").rename(db)
    shutil.rmtree(tree / ".codegraph")
    (tree / ".codegraph").mkdir()  # mountpoint, as ensure_tree leaves it
    assert not list(idx.glob("codegraph.db-*")), "index left a WAL/SHM behind"
    return tree, db


async def run(argv: list[str]) -> tuple[int, str]:
    p = await asyncio.create_subprocess_exec(
        *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    out, _ = await p.communicate()
    return p.returncode or 0, out.decode()


PROBE = """
python3.12 -c "import socket; socket.create_connection(('1.1.1.1', 53), 2)" 2>/dev/null \
  && echo net=open || echo net=blocked
touch /repo/x 2>/dev/null && echo repo=rw || echo repo=ro
touch /tmp/x && echo tmp=rw
touch /repo/.codegraph/x && echo cg=rw
test -e /repo/.git && echo git=yes || echo git=no
test -s /repo/.codegraph/codegraph.db && echo db=yes || echo db=no
"""


async def test_isolation(indexed: tuple[Path, Path]) -> None:
    tree, db = indexed
    async with tool_container(rid(), tree, ["sh", "-c", PROBE], index_db=db) as argv:
        code, out = await run(argv)
    assert code == 0, out
    got = dict(line.split("=") for line in out.split() if "=" in line)
    assert got == {
        "net": "blocked",
        "repo": "ro",
        "tmp": "rw",
        "cg": "rw",
        "git": "no",
        "db": "yes",
    }, out
    assert not (tree / "x").exists()


async def test_mcp_session_leaves_index_unchanged(indexed: tuple[Path, Path]) -> None:
    tree, db = indexed
    before = sha(db)
    cmd = ["codegraph", "serve", "--mcp", "--no-watch", "--no-telemetry", "--path", "/repo"]
    async with tool_container(rid(), tree, cmd, index_db=db) as argv:
        p = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        assert p.stdin and p.stdout

        async def call(id_: int | None, method: str, params: dict[str, Any]) -> dict[str, Any]:
            assert p.stdin and p.stdout
            msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params}
            if id_ is not None:
                msg["id"] = id_
            p.stdin.write((json.dumps(msg) + "\n").encode())
            await p.stdin.drain()
            if id_ is None:
                return {}
            while True:
                line = await asyncio.wait_for(p.stdout.readline(), 60)
                assert line, "server closed stdout"
                reply: dict[str, Any] = json.loads(line)
                if reply.get("id") == id_:
                    return reply

        init = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}}
        assert "result" in await call(1, "initialize", init)
        await call(None, "notifications/initialized", {})
        res = await call(
            2, "tools/call", {"name": "codegraph_search", "arguments": {"query": "Calc"}}
        )
        assert not res["result"].get("isError"), res
        assert "Calc" in json.dumps(res["result"])
        p.stdin.close()
        await asyncio.wait_for(p.wait(), 30)
    assert sha(db) == before
    assert not list(db.parent.glob("codegraph.db-*"))


async def test_no_container_left_after_error(indexed: tuple[Path, Path]) -> None:
    tree, _ = indexed
    run_id = rid()
    with pytest.raises(RuntimeError):
        async with tool_container(run_id, tree, ["sleep", "300"]) as argv:
            p = await asyncio.create_subprocess_exec(*argv)
            for _ in range(50):  # wait until docker has created it, so the rm is real
                _, ps = await run(
                    ["docker", "ps", "-q", "--filter", f"name={container_name(run_id)}"]
                )
                if ps.strip():
                    break
                await asyncio.sleep(0.1)
            else:
                pytest.fail("container never started")
            raise RuntimeError("agent crashed")
    await asyncio.wait_for(p.wait(), 30)
    _, ps = await run(["docker", "ps", "-aq", "--filter", f"name={container_name(run_id)}"])
    assert ps.strip() == ""


@pytest.mark.parametrize(
    ("image", "cmd", "infra"),
    [
        ("evalh/no-such-image:x", ["true"], True),  # 125
        (RUNNER_IMAGE, ["no-such-cmd"], True),  # 127
        (RUNNER_IMAGE, ["sh", "-c", "exit 3"], False),  # variant's own failure
    ],
)
async def test_exit_code_tagging(
    indexed: tuple[Path, Path], image: str, cmd: list[str], infra: bool
) -> None:
    tree, _ = indexed
    async with tool_container(rid(), tree, cmd, image=image) as argv:
        code, _ = await run([*argv[:3], "--pull", "never", *argv[3:]])
    if infra:
        with pytest.raises(InfraError):
            check_exit(code)
    else:
        check_exit(code)


SHARED_TOOLS = ["/opt/evalh/venv/bin/python", "-m", "evalh.plugins.indexes.server"]
SHARED_TOOLS += ["--root", "/repo", "--tools", "grep,read_file"]


async def test_shared_tools_server_in_container(indexed: tuple[Path, Path]) -> None:
    """S1-6: the shared grep/read_file server runs in the real image over MCP stdio."""
    tree, db = indexed
    before = sha(db)
    async with tool_container(rid(), tree, SHARED_TOOLS, index_db=db) as argv:
        async with open_toolset([argv]) as ts:
            assert {s.name for s in ts.specs()} == {"grep", "read_file"}
            assert "calc.py:1:def add(a, b):" in await ts.call("grep", {"pattern": "def add"})
            out = await ts.call("read_file", {"path": "calc.py", "start_line": 6})
            assert out.startswith("calc.py lines 6-") and "def run(self):" in out
            # the mounted index is invisible to A–E tools
            assert ".codegraph" not in await ts.call("grep", {"pattern": "SQLite|add"})
            hidden = await ts.call("read_file", {"path": ".codegraph/codegraph.db"})
            assert hidden.startswith("Error:")
    assert sha(db) == before


def _fn(name: str, calls: str = "") -> str:
    body = "".join(f"    x = x + {j}  # {name} {j}\n" for j in range(12))
    return f"def {name}(x):\n{body}{calls}    return x\n\n\n"


# Three files, so dedup can't hit upstream's "never all back-references" fallback,
# and bodies over 8 lines (EXPLORE_DEDUP.MIN_COVERED_LINES).
F0_FILES = {
    "alpha.py": _fn("alpha_load") + _fn("alpha_parse"),
    "beta.py": "from alpha import alpha_parse\n\n\n"
    + _fn("beta_check", "    x = alpha_parse(x)\n")
    + _fn("beta_fix"),
    "gamma.py": "from beta import beta_check\n\n\n" + _fn("gamma_run", "    x = beta_check(x)\n"),
}


@pytest.fixture(scope="module")
def f0_index(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """S1-7: index built by `build_index` with the tree mounted read-only."""
    root = tmp_path_factory.mktemp("f0")
    tree = root / "tree"
    (tree / ".codegraph").mkdir(parents=True)
    for name, src in F0_FILES.items():
        (tree / name).write_text(src)
    os.chmod(tree, 0o555)  # host-side too: build must not write into the tree
    try:
        db = build_index(tree, root / "idx" / "codegraph.db")
    finally:
        os.chmod(tree, 0o755)
    assert sorted(p.name for p in tree.iterdir()) == [".codegraph", *sorted(F0_FILES)]
    assert not any((tree / ".codegraph").iterdir())
    return tree, db


async def test_f0_tool_surface_and_upstream_text(f0_index: tuple[Path, Path]) -> None:
    tree, db = f0_index
    before = sha(db)
    async with open_f0(rid(), tree, db) as ts:
        assert {s.name for s in ts.specs()} == {"codegraph_explore", "read_file"}
        assert ts.instructions and ts.instructions[0].startswith("# Codegraph")
        assert "def alpha_parse" in await ts.call("codegraph_explore", {"query": "alpha_parse"})
        assert "def gamma_run" in await ts.call("read_file", {"path": "gamma.py"})
    assert sha(db) == before
    assert not list(db.parent.glob("codegraph.db-*"))


async def _two_calls(tree: Path, db: Path, dedup: bool) -> tuple[str, str]:
    async with open_f0(rid(), tree, db, dedup=dedup, extra=()) as ts:
        first = await ts.call("codegraph_explore", {"query": "alpha_parse beta_check"})
        second = await ts.call("codegraph_explore", {"query": "gamma_run beta_check alpha_parse"})
        return first, second


async def test_f0_dedup_flag(f0_index: tuple[Path, Path]) -> None:
    tree, db = f0_index
    off1, off2 = await _two_calls(tree, db, dedup=False)
    on1, on2 = await _two_calls(tree, db, dedup=True)
    assert on1 == off1  # first call of a session is never deduped
    assert len(on2) < len(off2)  # repeat source is replaced by a pointer
    assert "Already sent earlier" in on2 and "Already sent earlier" not in off2
