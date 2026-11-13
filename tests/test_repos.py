"""Repo cache tests on a tiny local git repo. No network."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from evalh.plugins.domains.coding.repos import ensure_clone, ensure_tree, resolve, stale_commit

REPO = "acme/widget"


def git(cwd: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def commit(src: Path, files: dict[str, str], msg: str) -> str:
    for name, text in files.items():
        (src / name).parent.mkdir(parents=True, exist_ok=True)
        (src / name).write_text(text)
    git(src, "add", "-A")
    git(src, "commit", "-q", "-m", msg)
    return git(src, "rev-parse", "HEAD")


@pytest.fixture
def upstream(tmp_path: Path) -> tuple[Path, list[str]]:
    """Linear main of 4 commits, then a side branch merged in as commit 5."""
    src = tmp_path / "upstream"
    src.mkdir()
    git(src, "init", "-q", "-b", "main")
    shas = [
        commit(src, {".gitattributes": "docs/* export-ignore\n", "docs/a.md": "doc"}, "c0"),
        commit(src, {"pkg/mod.py": "x = 1\n"}, "c1"),
        commit(src, {"pkg/mod.py": "x = 2\n"}, "c2"),
        commit(src, {"pkg/new.py": "y = 1\n"}, "c3"),
    ]
    git(src, "checkout", "-q", "-b", "side", "HEAD~1")
    commit(src, {"pkg/side.py": "z = 1\n"}, "side")
    git(src, "checkout", "-q", "main")
    git(src, "merge", "-q", "--no-ff", "-m", "merge", "side")
    shas.append(git(src, "rev-parse", "HEAD"))
    return src, shas


def url(src: Path) -> str:
    return f"file://{src}"


def test_tree_is_plain_checkout(tmp_path: Path, upstream: tuple[Path, list[str]]) -> None:
    src, shas = upstream
    cache = tmp_path / "cache"
    tree = ensure_tree(REPO, shas[2], cache, url(src))

    assert tree == cache / "trees" / f"acme__widget-{shas[2][:10]}"
    files = sorted(str(p.relative_to(tree)) for p in tree.rglob("*") if p.is_file())
    assert files == sorted(git(src, "ls-tree", "-r", "--name-only", shas[2]).splitlines())
    assert (tree / "pkg/mod.py").read_text() == "x = 2\n"
    assert (tree / "docs/a.md").exists()  # export-ignore not applied: real checkout, not archive
    assert not (tree / ".git").exists()
    assert list((tree / ".codegraph").iterdir()) == []  # empty index mountpoint
    assert sorted(p.name for p in tree.parent.iterdir()) == [tree.name]  # no staging left


def test_tree_is_idempotent(tmp_path: Path, upstream: tuple[Path, list[str]]) -> None:
    src, shas = upstream
    cache = tmp_path / "cache"
    tree = ensure_tree(REPO, shas[1], cache, url(src))
    marker = tree / "pkg" / "mod.py"
    mtime = marker.stat().st_mtime_ns
    assert ensure_tree(REPO, shas[1][:7], cache, url(src)) == tree  # short SHA, same tree
    assert marker.stat().st_mtime_ns == mtime  # not rebuilt


def test_clone_is_blobless_bare(tmp_path: Path, upstream: tuple[Path, list[str]]) -> None:
    src, _ = upstream
    bare = ensure_clone(REPO, tmp_path / "cache", url(src))
    assert bare.name == "acme__widget.git"
    assert git(bare, "rev-parse", "--is-bare-repository") == "true"
    assert git(bare, "config", "remote.origin.partialclonefilter") == "blob:none"


def test_commit_after_clone_is_fetched(tmp_path: Path, upstream: tuple[Path, list[str]]) -> None:
    src, _ = upstream
    cache = tmp_path / "cache"
    bare = ensure_clone(REPO, cache, url(src))
    later = commit(src, {"pkg/later.py": "w = 1\n"}, "after clone")
    assert resolve(bare, later) == later
    assert (ensure_tree(REPO, later, cache, url(src)) / "pkg/later.py").exists()


def test_stale_commit_follows_first_parent(
    tmp_path: Path, upstream: tuple[Path, list[str]]
) -> None:
    src, shas = upstream
    cache = tmp_path / "cache"
    merge = shas[4]
    assert stale_commit(REPO, merge, 0, cache, url(src)) == merge
    assert stale_commit(REPO, merge, 1, cache, url(src)) == shas[3]  # not the side commit
    assert stale_commit(REPO, merge, 4, cache, url(src)) == shas[0]
    assert stale_commit(REPO, merge, 5, cache, url(src)) is None


def test_shallow_clone_is_refused(tmp_path: Path, upstream: tuple[Path, list[str]]) -> None:
    src, _ = upstream
    bare = tmp_path / "cache" / "repos" / "acme__widget.git"
    bare.parent.mkdir(parents=True)
    git(tmp_path, "clone", "-q", "--bare", "--depth", "1", url(src), str(bare))
    with pytest.raises(RuntimeError, match="shallow"):
        ensure_clone(REPO, tmp_path / "cache", url(src))
