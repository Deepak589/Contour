# S1-5 Repo cache, checkouts, runner image, container lifecycle (owner B, Sprint 1)

Goal (§16 S1-5, WP3): give every run a pinned, read-only checkout of the task's `base_commit` (or stale commit)
and a tool container with no network, read-only mounts and guaranteed cleanup. **Acceptance:** no network;
read-only verified. S1-6 (`McpToolSet`) and S1-7 (F0 adapter) launch their MCP servers through this.

Inputs: design §4 runtime rules, §5 `Environment`, D10; S0-4 findings 4–8 (tmpfs + `:ro` DB route; named
containers + `docker rm -f`); validity rule 7 (`.git` never mounted).

## Proposed choices (check in before coding)
1. **Checkouts are `git archive` trees, not git worktrees.** A worktree has a `.git` file; rule 7 says no `.git`
   in tool containers. Archive trees are what S0-4/S0-5 used. Cached once per `(repo, sha)` at
   `$EVALH_CACHE/trees/<owner>__<name>-<sha10>`, mounted `:ro`, so runs can share them safely. Design §8 says
   "worktrees": note the change in ADDONS.
2. **Bare clones are blobless:** `git clone --bare --filter=blob:none` at `$EVALH_CACHE/repos/<owner>__<name>.git`
   (same layout as the S0-3 census). Full history is needed for stale commits (k = 20 first-parent before
   `base_commit`); blobs are fetched only for archived commits.
3. **One runner image** `evalh/runner:<tag>`, built `FROM evalh/codegraph:f72c9d2` (upstream untouched) plus
   Python 3.12 and ripgrep. Serves F0, A–E and F (D10). Built for arm64 and amd64. evalh code and Python deps for
   the A–E/F servers are added in S1-6, when those servers exist.
4. **Lifecycle = async context manager** in `evalh/infra/sandbox/docker_env.py`: builds the `docker run -i` argv
   (named `evalh-<run_id>`, `--network none`, tree `:ro` at `/repo`, index DB `:ro`, tmpfs `/repo/.codegraph` and
   `/tmp`, CPU/memory limits) and always `docker rm -f` on exit, including on errors and cancel. The MCP stdio
   client (S1-6) runs that argv; no Docker SDK, just the CLI via `asyncio` subprocess.
5. **`Environment` protocol** (design §5) goes in `evalh/core/interfaces.py`, a shared file owned by A (S1-1):
   agree its shape at the Mon Nov 9 interfaces meeting before adding.

## Progress
- **Step 1 done (2026-11-08).** `evalh/plugins/domains/coding/repos.py` + `tests/test_repos.py` (6 tests, local git,
  no network). Checkout uses `read-tree -u` into a separate work tree, not `git archive`: same speed on a blobless
  clone (git 2.54 batches blob fetches, ~1 s for flask), and archive applies `export-ignore`/`export-subst`.
  Real check, django `0cabed9efa`: clone 10 s / 84 MB; tree 4.3 s, 2,818 `.py` files (= GitHub API count), no `.git`;
  stale k=20 `d66137b39b` matches `git rev-list --first-parent`; stale tree 1.9 s; cached call 0.02 s.
  Shallow clones are refused. S0-4/S0-5 cache data moved to `~/evalh-cache/spikes/` (shallow clones and trees with
  `.codegraph/` inside would have been reused under the same names).
- **Step 2 done (2026-11-12).** `docker/runner/Dockerfile`: CodeGraph base + ripgrep + CPython 3.12.14 via pinned
  uv 0.12.5 (bookworm has 3.11 only). No entrypoint. Both images rebuilt multi-arch
  (`--platform linux/arm64,linux/amd64`, containerd store). Checked in `--network none` on both arches:
  Python 3.12.14, ripgrep 13.0.0, codegraph 1.6.2, `uname -m` aarch64 / x86_64.
- **Step 3 done (2026-11-12).** `evalh/infra/sandbox/docker_env.py`: `docker_argv` (S0-4 frozen route) +
  `tool_container` async CM, shielded `docker rm -f` on exit. `tests/test_docker_env.py` 10 tests (argv, bad
  run_id, cleanup on exit/error/cancel; Docker faked). `just check`: 26 pass. Infra-vs-agent failure tagging
  left to the run loop; `Environment` protocol waits for A (`interfaces.py`).
- **Step 4 done (2026-11-12).** `tests/test_docker_acceptance.py` (`-m docker`, excluded by default,
  `just test-docker`, skips without the image): net blocked, `/repo` ro, `/tmp` + `/repo/.codegraph` rw, no `.git`,
  index DB SHA-256 unchanged + no `-wal` after a CodeGraph MCP `codegraph_search`, no `evalh-*` left after an
  error. 3 pass in ~1.5 s. Negative control: dropping `--network none` fails the test (`net=open`).
  **Finding:** Docker can't create the tmpfs mountpoint inside a `:ro` bind, and clean trees have no
  `.codegraph/` (S0-4 trees did). Fix: `ensure_tree` always leaves an empty `.codegraph/` (also on cached trees,
  so every variant sees the same tree); `docker_argv` raises if missing. Agent-facing listing tools (S1-6) should
  hide `.codegraph/` so A-E don't see a CodeGraph hint.
- **Step 5 done (2026-11-13).** `docs/runbook.md`: image builds (multi-arch), cache layout, tool containers,
  `just check` / `test-docker` / `smoke`. Every command run as written.

## Steps
1. `repos.py`: `ensure_clone(repo)`, `ensure_tree(repo, sha)` (archive → temp dir → atomic rename; idempotent),
   `stale_commit(repo, sha, k)` → verify: unit tests on a tiny local git repo (no network): tree matches
   `git ls-tree`, no `.git`, second call is a no-op, stale commit is k first-parent steps back.
2. `docker/runner.Dockerfile` → verify: builds on arm64 and cross-builds amd64; `python3.12 --version`,
   `rg --version`, `codegraph version` = 1.6.2 inside.
3. `docker_env.py` argv builder + context manager → verify: unit tests on argv (no Docker in CI); cleanup runs
   when the body raises or is cancelled (fake runner).
4. Container acceptance test (`pytest -m docker`, skipped without Docker, run by hand) → verify on a real tree:
   - outbound socket fails (no network);
   - write to `/repo` fails; write to `/tmp` and `/repo/.codegraph` works;
   - index DB SHA-256 unchanged after a CodeGraph MCP session (S0-4 acceptance, now through `docker_env`);
   - no `.git` visible in `/repo`;
   - no container named `evalh-*` left after exit, even after an exception.
5. `just check` passes; spike-free notes in `docs/runbook.md` (build image, cache layout) → verify: commands
   in the runbook run as written.

## Out of scope
A–E MCP server and `McpToolSet` (S1-6), F0 adapter (S1-7), index builds for the pool (S2-4), Windows/WSL
run-through (teammate, after merge).

---

