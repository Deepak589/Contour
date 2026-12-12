"""F0: unmodified CodeGraph as an index variant (§4, §13, D14, S1-7).

Pinned at `f72c9d2` (v1.6.2), installed in the runner image. Code, tool list, tool descriptions and
server instructions are used as shipped. The only knobs are upstream's own env vars:

    CODEGRAPH_EXPLORE_DEDUP=1   F0+dedup: opt-in cross-call source suppression (explore-dedup.ts:81)
    CODEGRAPH_MCP_TOOLS         tool allowlist; unset = upstream default, `codegraph_explore` only

F0 runs next to the shared tools server (`read_file`; also `grep` in the additive arm). The harness
merges both into one tool set; `McpToolSet.instructions` carries upstream's server text for the
system prompt.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from collections.abc import AsyncIterator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from evalh.infra.sandbox.docker_env import RUNNER_IMAGE, tool_container
from evalh.plugins.tools.mcp_toolset import McpToolSet, open_toolset

SERVE = ["codegraph", "serve", "--mcp", "--no-watch", "--no-telemetry", "--path", "/repo"]
SHARED = ["/opt/evalh/venv/bin/python", "-m", "evalh.plugins.indexes.server", "--root", "/repo"]


def f0_env(dedup: bool = False, tools: str | None = None) -> dict[str, str]:
    # Direct mode: one process, no daemon socket. Both modes pass the frozen test (S0-4).
    env = {"CODEGRAPH_NO_DAEMON": "1"}
    if dedup:
        env["CODEGRAPH_EXPLORE_DEDUP"] = "1"
    if tools is not None:
        env["CODEGRAPH_MCP_TOOLS"] = tools
    return env


def build_index(tree: Path, out_db: Path, image: str = RUNNER_IMAGE) -> Path:
    """Index `tree` with upstream `codegraph init`; write the DB to `out_db`, outside the tree.

    The tree stays read-only; `init` writes into a scratch dir mounted at `/repo/.codegraph`.
    """
    if out_db.exists():
        raise FileExistsError(out_db)  # an index is per commit; never rebuild one in place
    out_db.parent.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(dir=out_db.parent, prefix=".cg-build-"))
    try:
        cmd = ["docker", "run", "--rm", "--network", "none", "-v", f"{tree.resolve()}:/repo:ro"]
        cmd += ["-v", f"{scratch}:/repo/.codegraph", image, "codegraph", "init", "-y", "/repo"]
        done = subprocess.run(cmd, capture_output=True, text=True, check=False)
        db = scratch / "codegraph.db"
        if done.returncode or not db.is_file():
            raise RuntimeError(f"codegraph init failed ({done.returncode}): {done.stderr[-2000:]}")
        if list(scratch.glob("codegraph.db-*")):
            raise RuntimeError("codegraph init left a WAL/SHM next to the DB")
        db.replace(out_db)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return out_db


@asynccontextmanager
async def open_f0(
    run_id: str,
    tree: Path,
    index_db: Path,
    *,
    dedup: bool = False,
    tools: str | None = None,
    extra: Sequence[str] = ("read_file",),
) -> AsyncIterator[McpToolSet]:
    """F0 (frozen index) plus the shared tools, as one tool set. Containers removed on exit."""
    async with AsyncExitStack() as stack:
        f0 = await stack.enter_async_context(
            tool_container(f"{run_id}-f0", tree, SERVE, index_db=index_db, env=f0_env(dedup, tools))
        )
        argvs = [f0]
        if extra:
            shared = [*SHARED, "--tools", ",".join(extra)]
            argvs.append(
                await stack.enter_async_context(tool_container(f"{run_id}-tools", tree, shared))
            )
        yield await stack.enter_async_context(open_toolset(argvs))
