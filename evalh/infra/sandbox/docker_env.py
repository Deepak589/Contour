"""Tool-container lifecycle (S1-5): `docker run` argv + guaranteed cleanup.

Mount layout (S0-4 frozen route, no upstream patch):
    /repo                          checkout tree, read-only, no .git (validity rule 7)
    /repo/.codegraph               tmpfs, so CodeGraph's lock/WAL writes land in memory
    /repo/.codegraph/codegraph.db  index DB, read-only bind (optional)
    /tmp                           tmpfs scratch
No network. The container is named so it can be force-removed: killing the docker CLI
(e.g. when the MCP client dies) leaves the container running.

The MCP stdio client (S1-6) spawns `argv` itself; this module never talks to the container.
"""

from __future__ import annotations

import asyncio
import re
import subprocess
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

RUNNER_IMAGE = "evalh/runner:s1-5"
_NAME_OK = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


def container_name(run_id: str) -> str:
    if not _NAME_OK.fullmatch(run_id):
        raise ValueError(f"run_id not usable in a container name: {run_id!r}")
    return f"evalh-{run_id}"


def docker_argv(
    run_id: str,
    tree: Path,
    command: Sequence[str],
    *,
    index_db: Path | None = None,
    image: str = RUNNER_IMAGE,
    cpus: float = 2,
    memory: str = "4g",
) -> list[str]:
    if not (tree / ".codegraph").is_dir():
        raise ValueError(f"{tree} has no .codegraph/ mountpoint; build it with repos.ensure_tree")
    argv = ["docker", "run", "-i", "--rm", "--name", container_name(run_id)]
    argv += ["--network", "none", f"--cpus={cpus}", f"--memory={memory}"]
    argv += ["-v", f"{tree.resolve()}:/repo:ro"]
    argv += ["--tmpfs", "/repo/.codegraph", "--tmpfs", "/tmp"]
    if index_db is not None:
        argv += ["-v", f"{index_db.resolve()}:/repo/.codegraph/codegraph.db:ro"]
    return [*argv, image, *command]


def _remove(name: str) -> None:
    # Exit code ignored: "no such container" is the normal case after --rm.
    subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)


@asynccontextmanager
async def tool_container(
    run_id: str,
    tree: Path,
    command: Sequence[str],
    *,
    index_db: Path | None = None,
    image: str = RUNNER_IMAGE,
) -> AsyncIterator[list[str]]:
    """Yield the argv to spawn; `docker rm -f` on exit, including on error and cancel."""
    argv = docker_argv(run_id, tree, command, index_db=index_db, image=image)
    try:
        yield argv
    finally:
        # Shielded thread: a second cancel can't abort the removal half-way.
        await asyncio.shield(asyncio.to_thread(_remove, container_name(run_id)))
