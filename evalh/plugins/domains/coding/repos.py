"""Repo cache: blobless bare clones and read-only checkout trees (S1-5).

Layout under $EVALH_CACHE (default ~/evalh-cache):
    repos/<owner>__<name>.git          bare, --filter=blob:none (full history, blobs on demand)
    trees/<owner>__<name>-<sha10>      plain checkout of one commit, no .git (validity rule 7)

Trees are built once per commit and shared read-only across runs. They are a real checkout
(`read-tree -u`), not `git archive`, so .gitattributes export-ignore/export-subst don't apply.
Creation goes through a temp dir and a rename, so concurrent workers never see a partial tree.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def cache_dir() -> Path:
    return Path(os.environ.get("EVALH_CACHE", Path.home() / "evalh-cache"))


def _slug(repo: str) -> str:
    return repo.lower().replace("/", "__")


def _git(bare: Path, *args: str, env: dict[str, str] | None = None) -> str:
    res = subprocess.run(
        ["git", f"--git-dir={bare}", *args],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, **(env or {})},
    )
    return res.stdout.strip()


def _publish(staged: Path, final: Path) -> None:
    """Rename staged into place; if another worker won the race, drop ours."""
    try:
        staged.rename(final)
    except OSError:
        if not final.exists():
            raise
        shutil.rmtree(staged, ignore_errors=True)


def ensure_clone(repo: str, cache: Path | None = None, url: str | None = None) -> Path:
    """Blobless bare clone of `owner/name`; cloned on first use."""
    bare = (cache or cache_dir()) / "repos" / f"{_slug(repo)}.git"
    if bare.exists():
        if _git(bare, "rev-parse", "--is-shallow-repository") == "true":
            raise RuntimeError(f"{bare} is shallow (no history for stale commits); delete it")
        return bare
    bare.parent.mkdir(parents=True, exist_ok=True)
    staged = Path(tempfile.mkdtemp(dir=bare.parent, prefix=f"{bare.name}.tmp"))
    subprocess.run(
        ["git", "clone", "-q", "--bare", "--filter=blob:none"]
        + [url or f"https://github.com/{repo}.git", str(staged)],
        capture_output=True,
        check=True,
    )
    _publish(staged, bare)
    return bare


def resolve(bare: Path, sha: str) -> str:
    """Full SHA of a commit, fetching it if the clone predates it."""
    try:
        return _git(bare, "rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}")
    except subprocess.CalledProcessError:
        _git(bare, "fetch", "-q", "origin", sha)
        return _git(bare, "rev-parse", "--verify", f"{sha}^{{commit}}")


def ensure_tree(repo: str, sha: str, cache: Path | None = None, url: str | None = None) -> Path:
    """Checkout of `sha` with no .git; built on first use."""
    root = cache or cache_dir()
    bare = ensure_clone(repo, root, url)
    full = resolve(bare, sha)
    tree = root / "trees" / f"{_slug(repo)}-{full[:10]}"
    if not tree.exists():
        tree.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(dir=tree.parent, prefix=f"{tree.name}.tmp"))
        try:
            work = staging / "tree"
            work.mkdir()
            # Separate index + work tree: nothing git-related is written into the tree.
            _git(
                bare,
                f"--work-tree={work}",
                "read-tree",
                "-u",
                "--reset",
                full,
                env={"GIT_INDEX_FILE": str(staging / "index")},
            )
            _publish(work, tree)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    # Empty mountpoint for the index tmpfs (docker_env): Docker can't create it inside a :ro bind.
    # Made for every tree, also ones cached earlier, so all variants see the same tree.
    (tree / ".codegraph").mkdir(exist_ok=True)
    return tree


def stale_commit(
    repo: str, sha: str, k: int, cache: Path | None = None, url: str | None = None
) -> str | None:
    """Commit k first-parent steps before `sha` (stale-index arm); None if history is shorter."""
    bare = ensure_clone(repo, cache, url)
    full = resolve(bare, sha)
    out = _git(bare, "rev-list", "--first-parent", f"--skip={k}", "--max-count=1", full)
    return out or None
