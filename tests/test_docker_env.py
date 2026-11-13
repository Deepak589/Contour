"""docker_env argv + cleanup tests. No Docker: `docker rm` is faked."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from evalh.infra.sandbox import docker_env
from evalh.infra.sandbox.docker_env import docker_argv, tool_container

CMD = ["codegraph", "serve", "--mcp"]


@pytest.fixture(autouse=True)
def mountpoint(tmp_path: Path) -> None:
    (tmp_path / ".codegraph").mkdir()  # as repos.ensure_tree leaves it


def pairs(argv: list[str]) -> set[tuple[str, str]]:
    return set(zip(argv, argv[1:], strict=False))


def test_argv_isolation(tmp_path: Path) -> None:
    db = tmp_path / "codegraph.db"
    argv = docker_argv("r1", tmp_path, CMD, index_db=db)
    p = pairs(argv)
    assert ("--network", "none") in p
    assert ("--name", "evalh-r1") in p
    assert ("-v", f"{tmp_path.resolve()}:/repo:ro") in p
    assert ("-v", f"{db.resolve()}:/repo/.codegraph/codegraph.db:ro") in p
    assert ("--tmpfs", "/repo/.codegraph") in p and ("--tmpfs", "/tmp") in p
    # tmpfs must come before the DB bind nested inside it; command goes last, after the image.
    assert argv.index("/repo/.codegraph") < argv.index(
        f"{db.resolve()}:/repo/.codegraph/codegraph.db:ro"
    )
    assert argv[-4:] == [docker_env.RUNNER_IMAGE, *CMD]


def test_no_index_db(tmp_path: Path) -> None:
    assert not any("codegraph.db" in a for a in docker_argv("r1", tmp_path, CMD))


def test_missing_mountpoint(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="mountpoint"):
        docker_argv("r1", tmp_path / ".codegraph", CMD)


@pytest.mark.parametrize("bad", ["", "-x", "a b", "a/b", "../x"])
def test_bad_run_id(tmp_path: Path, bad: str) -> None:
    with pytest.raises(ValueError):
        docker_argv(bad, tmp_path, CMD)


@pytest.fixture
def removed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    monkeypatch.setattr(docker_env, "_remove", calls.append)
    return calls


async def test_cleanup_on_normal_exit(tmp_path: Path, removed: list[str]) -> None:
    async with tool_container("ok", tmp_path, CMD) as argv:
        assert argv[0] == "docker"
    assert removed == ["evalh-ok"]


async def test_cleanup_on_error(tmp_path: Path, removed: list[str]) -> None:
    with pytest.raises(RuntimeError):
        async with tool_container("err", tmp_path, CMD):
            raise RuntimeError("boom")
    assert removed == ["evalh-err"]


async def test_cleanup_on_cancel(tmp_path: Path, removed: list[str]) -> None:
    entered = asyncio.Event()

    async def body() -> None:
        async with tool_container("cx", tmp_path, CMD):
            entered.set()
            await asyncio.sleep(3600)

    task = asyncio.create_task(body())
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert removed == ["evalh-cx"]
