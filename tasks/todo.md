# S1-7 F0 adapter (owner B, 2026-12-12)

Goal (§16 S1-7): F0 = unmodified CodeGraph `f72c9d2` (v1.6.2): build, launch, dedup flag, upstream text.
Acceptance: one real task via MCP. Branch `s1-7` (from `s1-6b`).

## Steps
1. `docker_env`: `env=` → `-e K=V` (sorted, before the image) → verify: unit test.
2. `plugins/indexes/codegraph_v1.py`: `build_index(tree, out_db)` (upstream `codegraph init`, tree `:ro`, DB written
   outside the tree, refuses overwrite); `open_f0(run_id, tree, db, dedup=, tools=, extra=("read_file",))` = F0
   container + shared-tools container → one `McpToolSet`. Direct mode (`CODEGRAPH_NO_DAEMON=1`). Defaults = upstream
   defaults: no dedup, no `CODEGRAPH_MCP_TOOLS` (→ `codegraph_explore` only) → verify: unit tests.
3. Docker tests (toy, 3 files): tools = {`codegraph_explore`, `read_file`}; upstream instructions passed through;
   DB SHA unchanged, no WAL; build leaves the tree untouched; dedup on → repeat call shorter + "Already sent
   earlier" → verify: `just test-docker`.
4. Real task, no LLM → verify: numbers below.
5. `just check` + `just test-docker` → verify: green.

## Results (2026-12-12, Mac arm64)
Steps 1–5 done. `just check` 119 passed; `just test-docker` 9 passed (runner image rebuilt, same tag `s1-6`).

Real task `python-attrs__attrs-1253` (dev150 repo, not in `test_ids`), tree `python-attrs__attrs-82a14627fd`
(51 `.py`). Index: 1.1 s, 5.0 MB at `$EVALH_CACHE/indexes/codegraph_v1/<tree>/codegraph.db`. Query 1 = issue text
(`issue_query`), query 2 = gold symbol names, then `read_file` on the gold file.

| | tools | instructions | explore 1 | explore 2 | gold file / symbol in explore 1 | DB unchanged |
|---|---|---|---|---|---|---|
| F0 | explore, read_file | 6,718 ch | 16,835 ch | 13,545 ch | ✓ / ✓ | ✓ |
| F0+dedup | same | same | 16,835 ch | **14,102 ch** (pointer shown) | ✓ / ✓ | ✓ |

Findings:
- Upstream server instructions alone are 6,718 chars (~1.7K tokens) in every F0 prompt. Logged as prompt overhead (§12).
- **Dedup made the repeat call 4% longer here**: pointer text cost more than the source it replaced. On the toy it
  saved 32%. F0+dedup is not automatically cheaper than F0; S2-7 measures it.
- Dedup never fires if every file in a reply was already sent: upstream restores the top file
  (`suppressedFallback`, `tools.ts`), so a one-file repo shows no dedup.

## Deferred
- `check_exit` on server exit (MCP SDK hides the code) — with A's runner.
- Record `dedup` / `CODEGRAPH_MCP_TOOLS` in the run config hash — A's `RunConfig`. Flag to A.
- Full agent run on this task (G0.5) — needs A's loop (S1-2).
- Index path convention `indexes/codegraph_v1/<tree>/` — formalise in S2-4.

---

# S1-6 Tool layer (owner B, 2026-12-02)

Goal (§16 S1-6): `McpToolSet` + decorators; A–E server skeleton; `grep_read`. Acceptance: contract tests.
Decision (user, 2026-12-02): **one shared tools server** (`grep` + `read_file`) runs next to every variant's
index server; the harness merges both servers' tools. A = shared server only. Same `read_file` code everywhere (rule 6).

## Steps
1. `core/interfaces.py`: add `ToolSet` protocol (`specs()`, `call()`), as §5 → verify: mypy. **Shared file: flag to A.**
2. `plugins/indexes/grep_read.py`: `RepoTools(root)`: `grep` (ripgrep, 100 matches, 300 chars/line, sorted, `.codegraph`
   hidden) and `read_file` (numbered, ≤ 300 lines, no escape from root, `.codegraph` blocked) → verify: unit tests.
3. `plugins/indexes/server.py`: MCP stdio server, `--root`, `--tools grep,read_file` (B–E tools register here later)
   → verify: lists valid schemas.
4. `plugins/tools/mcp_toolset.py`: `open_toolset(argvs)` → `McpToolSet` over N stdio servers; duplicate tool name →
   error; keeps server `instructions` (needed for F0 in S1-7) → verify: contract test with 2 local servers.
5. `plugins/tools/decorators.py`: `OutputCap` only → verify: unit test.
6. Runner image: add `mcp` (pinned from `uv.lock`) + `evalh` code; tag `evalh/runner:s1-6` → verify: docker test runs the
   shared server in a real container (no network, read-only).
7. `just check` + `just test-docker` → verify: green.

## Results (2026-12-02)
Steps 1–7 done. `just check` 69 passed; `just test-docker` 7 passed. Image `evalh/runner:s1-6` (arm64 + amd64,
both start the server). Found and fixed: the MCP SDK wraps errors raised inside a session in an ExceptionGroup,
which would hide `InfraError` from the runner; `open_toolset` unwraps single errors (test added).

## Deferred
- `BudgetGuard`, `RecordingTool`: need A's `Budget` / `Trajectory` (S1-1). Add when they exist.
- Calling `check_exit` on server exit: the MCP SDK hides the process exit code. Revisit with S1-7.

- S3-1 side DB: my version (branch `s3-1`, `6c182ff`) dropped on 2026-12-12 in favour of the one already on
  `dev-D` (`multires_v2/`). Points to raise with A (L2 overlap, cap parameter, decorators) noted separately.

---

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


---

# new_arch: Variant F offline core (S3-1..S3-3, pulled forward)

Branch `new_arch` (worktree `C:\Projects\new_arch`), merges back into `dev-D`. Offline only: **no F agent runs before
G1** (CLAUDE.md rule 1), no live API calls. Python under `evalh/plugins/indexes/multires_v2/` (§8).
**Owner: A for every step** (decided 2026-11-24; differs from §16, which gives S3-1..S3-3 to B).

## Step 0: plan sign-off (blocking)
0. A and B sign off `ADDONS.md` §4 + §5 → apply to `EVAL_HARNESS_DESIGN.md` §1a, §9, §13, §16 in one commit
   → verify: every section that references a changed one is updated (CLAUDE.md style rule 5); `just check` passes.

## Steps
1. Read-only DB access: open `codegraph.db` with `mode=ro&immutable=1`; load nodes, edges, confidence → verify: Django
   counts 62,854 / 194,344 match S0-5; DB SHA-256 unchanged.
2. Side DB (S3-1): stable IDs `hash(file, kind, qualified_name, ordinal)`, body hashes, L1 skeletons, L2 chunks, char
   sizes, per file `content_hash` cache → verify: ID-stability test (insert blank lines above a symbol → same ID; rename
   → new ID); Hypothesis property: chunks cover each body exactly once.
3. Graph + PPR (S3-3): CSR from Python's 7 edge kinds, τ groups, ρ reverse edges, dangling mass → `s0_norm`, global
   `π_g`, hub lift, `rel` ∈ (0, 1] → verify: π sums to 1; ρ = 1 with equal τ matches undirected PPR; duplicate-graph
   test; p95 < 500 ms on home-assistant (S0-5 baseline 351 ms).
4. Seeds (S3-2): FTS5 over split identifiers + signature + docstring + string literals; exact ranker with co-location
   boost; pinned seeds from paths and `path:line`; RRF k = 60 → verify: unit tests on a toy repo; an issue quoting an
   error string finds the raising function via literals.
4a. Dense prototype (pulled forward from S3-5): `uv add sentence-transformers` (§14 stack); `BAAI/bge-m3` at a pinned
   revision, dense only; embed signature + docstring per symbol; per-repo SQLite cache keyed by content hash; NumPy
   memmap + exact cosine (`indexes/common/vectors.py`) → verify: cache hit on second build; top-1 of a symbol's own
   text is itself; build time and empty-text share measured on one small repo on CPU. Full `dev150` build stays on GPU.
5. Path prior: fixed 0.5 test/low-value, 0.3 generated, off when the query mentions tests → verify: unit test on
   path patterns copied from F0 (`tools.ts:1350`, `:4747`).
6. Offline recall harness for S3-4 inputs: recall@20 per (issue text, logged agent queries); F0 recall-ceiling
   approximation → verify: runs on Django `dev150` tasks only; no `test_core` task touched.

## Open questions
- Step 0 sign-off still pending. Steps 1–2 and 4a don't depend on §4/§5, so they can start first.
- Steps 4 (exact ranker, pinned seeds) and 5 (path prior) implement the ADDONS §5 items 2–3 *drafts*; revisit
  if the sign-off changes them.

## Progress (2026-11-24, Windows dev box, amd64 Docker)
Decided: tree-sitter in main deps; sentence-transformers in optional group `dense`; graph maths NumPy (S0-5),
reopened by the step 3 numbers below. Trees must be extracted with `git -c core.autocrlf=false archive`
(see lessons.md); all numbers below are on LF trees unless marked.
1. Done. `evalh/plugins/indexes/common/codegraph_db.py`. Django `1860f0a3f4` LF: 62,854 / 194,344 ✓ (= S0-5);
   SHA unchanged, no -wal/-shm ✓. A CRLF tree gave 194,404 (+60 `references`).
2. Done. `multires_v2/{ids,levels,sidedb}.py`. Tests: ID stability, cache hit, Hypothesis tiling. Django: 47,355
   symbols, 64,363 chunks, 17 s cold / 3 s cached, identical rows. CodeGraph `start_line` = `def` line (no
   decorators); L1 adds decorators back.
3. Code + tests done (`centrality.py`, `spread.py`). **p95 target not met on this box:**
   | repo | NumPy bincount p95 | SciPy CSR p95 |
   |---|---|---|
   | Django (62,854 / 194,344) | 267 ms | 89 ms |
   | home-assistant `a02e81ce94` (424,117 / 1,228,971) | **2,363 ms** | **870 ms** |
   S0-5 (Mac, NumPy): 103 / 351 ms. Per HA iteration: matvec 9.0 ms + elementwise 8.8 ms, ~38 iterations.
   **Decided (2026-12-02): keep NumPy bincount** (`centrality.py`, no SciPy dep) **and scope `p95 < 500 ms`
   to the canonical dev machine, macOS Apple Silicon** (CLAUDE.md "Dev machine: macOS"). Measured p95 on the
   chosen backend/machine (S0-5, `docs/spikes/s0-5.md:79-82`): Django `1860f0a3f4` (62,854 / 194,344) = **103 ms**;
   home-assistant `376e7e9618` (410,968 / 1,186,571) = **351 ms** — both PASS. The Windows amd64 box is a build/dev
   machine only, not the perf reference: it misses on both backends (table above; HA `a02e81ce94` (424,117 /
   1,228,971) = 2,363 ms NumPy / 870 ms SciPy). SciPy CSR is 2.7–3.0× faster but still > 500 ms there; adopt it only
   if a Windows-hosted run becomes required. **Unverified:** home-assistant `a02e81ce94` was never timed on the Mac
   (the S0-5 HA index is `376e7e9618`); put that on dev-D as a follow-up measurement if the exact commit matters.
4. Done (`seeds.py`). Django (CRLF tree): error-string query → `QuerySet::bulk_create` s0 #1 (BM25 #2 behind its
   test). Seeds 130–175 ms per query.
4a. Done (`common/vectors.py`, `multires_v2/dense.py`), BGE-M3 rev `5617a9f`. Text = qualified name + signature
   + docstring. babel `63c168eee4` LF, CPU (8 threads): 1,605 rows, empty share 2.2% (36, mostly classes),
   cold 372 s = 4.3 texts/s, warm 0.05 s, self top-1 50/50, query 243 ms. Django extrapolates to ~3 h CPU → GPU.
5. Done (`prior.py`). Patterns copied from F0 with `file:line`.
6. Step 6 / S3-4 prep — offline recall bench. Code: `evalh/plugins/indexes/recall/{__init__,queries,bench}.py`
   (F recall@20 through the multires_v2 pipeline; F0 pool-ceiling approximation = ≤8 lexical entry points +
   BFS depth 3, `contains` excluded, cap 200; ADDONS §5.5), CLI `scripts/s0_4_recall.py`, tests
   `tests/test_recall_bench.py` (6, on `tests/cg_fixture.py`). `just check` equivalent green at HEAD:
   ruff + `ruff format --check` + mypy (25 files) + **55 passed**.
   Bench on the only built index (Django `1860f0a3f4`, 62,854 / 194,344, db sha256 `cb5e225d…`):
   - dev150 slice `pytest-dev/pytest` (16 tasks, 27 gold symbols) → recall@20 **0.0** (macro and micro),
     F0 any-gold rate **0.0**, mean F0 pool **200**. Gold symbols are pytest symbols and do not exist in a
     Django graph, so both are degenerate; they do show the pipeline and the ceiling walk running.
   - `--repo django/django` under the dev150-only default → **refused** ("dev150 has no django/django tasks").
   **Blocker (contract):** step 6's "Django `dev150` tasks ONLY" is unsatisfiable. The census split is
   *repo-level*: dev150 = 46 repos × all their pool tasks (155), `test_ids` = every other repo. `django/django`
   has 137 pool tasks and **0** dev150 tasks (DEV_MAX_REPO_TASKS=25 caps repos; dev repos are whole-repo), and
   **0/137** django tasks sit at the one indexed commit `1860f0a3f4`. Every built index (django `1860f0a3f4`,
   home-assistant `376e7e9618`/`a02e81ce94`, babel `63c168eee4`) is a test-pool repo. So S3-4 cannot produce a
   study number until either (a) an index is built for a dev150 repo (`pytest-dev/pytest`, `falconry/falcon`,
   `python-attrs/attrs`, …), or (b) the split is changed so Django tasks enter dev150. The CLI defaults to
   dev150-only and refuses rather than silently substituting test-pool tasks; `--all-tasks` is the explicit
   diagnostic opt-out (label it, never fit on it). Agent-query set is empty (no S2-7 logs yet) and reported so.
7. Merge-ready checkpoint (2026-12-02, **done**). Rebased onto `origin/dev-D` (`bd05550`, `pull --rebase`); one conflict in
   `tasks/todo.md` (B's new S1-5 section vs this branch's rewrite) resolved by keeping **both** documents — nothing
   dropped. `new_arch` is now 0 behind / 5 ahead of `origin/dev-D`. Checks on this Windows box: ruff ✓,
   `ruff format --check` ✓, mypy ✓ (31 files), pytest **82 passed, 1 failed, 6 deselected**. Re-run at HEAD in the
   canonical environment (Linux, `python:3.12-slim`, `uv sync --locked`, container venv): ruff ✓, format ✓ (50 files),
   mypy ✓ (31 files), pytest **83 passed, 6 deselected** — `just check` is **green at HEAD**; the one local failure
   does not reproduce. That failure is dev-D's
   `tests/test_repos.py::test_tree_is_plain_checkout`: `tests/test_repos.py:66` compares `str(p.relative_to(tree))`
   (backslashes on Windows) with `git ls-tree` (forward slashes). Behind it is a real dev-D defect:
   `ensure_tree` (`evalh/plugins/domains/coding/repos.py:91-99`) runs `read-tree -u` without
   `-c core.autocrlf=false`, so with `core.autocrlf=true` (system config here) trees come out CRLF — probe: LF blob
   `b"x = 1\n"` → tree `b'x = 1\r\n'`. That is the lessons.md validity trap (CRLF changes CodeGraph's graph: +60
   `references` on Django, and every body hash/size). Both are pre-existing on dev-D (only `3314ffb` touched those
   files) and invisible to CI (`ubuntu-latest`). Flagged, not fixed (B's S1-5) — both are **Windows-host only**:
   on Linux `core.autocrlf` is unset, so the tree is LF and the path separator is `/`. Don't build Windows-hosted
   `dev150` indexes until LF is pinned (`-c core.autocrlf=false`). Nothing pushed; merge waits on an explicit
   user go-ahead.
8. Approved merge: Track R Step-0 deltas + R1 anchor routing (2026-12-02, code done, analysis first).
   Owner B has **no index implementation on any branch**: `evalh/plugins/indexes/` holds 16 files here and 0 on
   `dev-D`, `main`, `codeindexing`, `evalharness`. His artefact is the uncommitted proposal
   `docs/index_research_plan.md` (Track R: history-calibrated, anchor-routed retrieval), which builds on this branch.
   "Both approaches" therefore compared as this branch's F core vs his written plan; the good parts merged as
   extensions (`yes let's go with the recommended merge`):
   - `recall/bench.py`: ranker sweep — `RANKERS = ("f", "bm25", "lexical")` (bm25 = node-text BM25, lexical =
     CodeGraph-style entry points, both "no F index" baselines), `Bench.rank(ranker, …)`, and `RecallRow` gains
     `ranker`, `recall_hits_5`/`recall_at_5` (k=5), `ttfg_chars` (L1 chars delivered to the first gold node — side-DB
     `l1_chars`, else the checkout via `levels.skeleton`) and `elapsed_ms`. `load_index(db, side, source_root)`.
   - `scripts/s0_4_recall.py`: `--source-root` (default inferred from `<tree>/.codegraph/codegraph.db`) and
     `--no-baselines`; the summary groups query_set → ranker with macro/micro recall@5 and @20, ttfg, F0-ceiling
     stats, p50/p95 ms (nearest-rank) and `l1_source`/`rankers` provenance. `n_selected` counts tasks, not rows.
   - `multires_v2/anchors.py` (R1, proposal-gated): typed anchors (`frame`/`quoted`/`ident`/`path`/`prose`) each get
     their own ranker lists and a weighted RRF (`DEFAULT_ANCHOR_WEIGHTS` = unfitted placeholders, to be fitted on
     dev150 only at gate R-G). Exactness guarantee: a query with no typed anchor returns `seeds.seeds` unchanged,
     so R1 can only act where it has evidence. Stays out of studied runs until R-G and an ADDONS.md proposal.
   Tests: `tests/test_recall_bench.py` +4 (side-DB L1, ttfg sums, rank dispatch/unknown ranker, ranker+ttfg row) and
   new `tests/test_anchor_seeds.py` (parse kinds, fallback equality with `sd.seeds`, frame pinning, Hypothesis
   property at unit weights). Checks at HEAD: ruff ✓, `ruff format --check` ✓ (52 files), mypy ✓ (32 files), pytest
   **91 passed, 1 failed, 6 deselected** — the single failure is dev-D's Windows-only `tests/test_repos.py:66`
   (item 7), unchanged by this work. Re-run in the canonical Linux container (`python:3.12-slim`, `uv sync
   --locked`) at HEAD `58cf08a`: ruff ✓, `ruff format --check` ✓ (52 files), mypy ✓ (32 files), pytest
   **92 passed, 6 deselected** — `just check` is green at the merged HEAD and the Windows-only failure does not
   reproduce.
   Diagnostic run (only built index: Django `1860f0a3f4`, db sha256 `cb5e225d…`; dev150 slice
   `pytest-dev/pytest`, 16 tasks / 27 gold, label `…-warm`): **f / bm25 / lexical all recall@20 0.0**, macro and
   micro, F0 any-gold rate 0.0, mean F0 pool 200.0 — pytest gold symbols are absent from a Django graph, so this is
   machinery only. p50 2.4 / 2.6 / 2.1 s and p95 7.6 / 4.6 / 7.1 s are **not** study latencies: this Windows box is a
   build host only, and with no side DB the seed path runs the pure-Python `lexical_entry` over 62,854 nodes on
   every query, which dominates the timing. S0-5 stays the performance reference.
   Deferred (need sign-off, rule 8, or gate R-G): R2 co-change edges, R3 fix-proneness bias, R4 history-supervised
   fitting, R5 precise scip call edges, R6 cross-encoder reranker. Open: whether to fix B's dev-D Windows
   CRLF/path-separator defects here or hand them to B.

---

# S0-5 Schema spike (owner B, due G0 2026-11-06)

Goal (§16 S0-5): read CodeGraph's DB from Python; edge metadata; PPR latency on the largest graph; confirm or drop
the §13.0 open items. G0 needs "PPR latency acceptable" (target p95 < 500 ms per query). Decides option A (Python service).

Output: `scripts/s0_5_schema.py` (stdlib sqlite3 + numpy) + `docs/spikes/s0-5.md`. Proposed design edits → `ADDONS.md` §4.

## Early probe (Django `1860f0a3f4`)
- Open read-only needs `file:...?immutable=1` (plain `-readonly` fails on the pristine copy: no `-shm`).
- Python graph has **7** edge kinds (contains, calls, instantiates, imports, references, extends, decorates), not 13.
- `metadata.confidence` present on 135,334 / 194,344 edges; values 0.4–0.95 (not 0.6–0.95); absent → 1.

## Progress (2026-11-05)
Steps 1–7 done; results in `docs/spikes/s0-5.md`, proposed edits in `ADDONS.md` §4. Largest graph measured:
home-assistant/core, PPR p95 351 ms (PASS). azure-sdk-for-python index failed (likely memory); proposed size cap.

## Steps
1. Read DB from Python via `sqlite3` URI `mode=ro&immutable=1` → verify: node/edge counts match S0-4 (62,854 / 194,344); DB SHA-256 unchanged after.
2. Schema notes: nodes/edges/files columns F needs (id, kind, file, line range, qualified name, signature, docstring); FTS table coverage → verify: table in `s0-5.md` with `schema.sql:line` at `f72c9d2`.
3. Edge metadata: kinds, confidence distribution per kind, other metadata keys; check where confidence is set in source → verify: per-kind table + `file:line` refs.
4. Pick largest graphs: list pool repos (HF `repo` column only), index the 3 likely-largest (e.g. sympy, scikit-learn, matplotlib; adjust after listing) in the Node 22 container → verify: node/edge counts per repo; largest named.
5. PPR timing: numpy power iteration (bincount matvec), α = 0.25, τ/ρ/confidence weights, tol 1e-6; global PageRank once; 100 random seed sets of 50 nodes → verify: p50/p95/max ms and iterations on the largest graph; π sums to 1.
6. §13.0 open items: dedup "8-call memory" (`explore-dedup.ts`), confidence range, Linux-kernel index time → verify: each confirmed with `file:line` or dropped.
7. Write `docs/spikes/s0-5.md` + `ADDONS.md` §4 (proposed, needs A's sign-off) → verify: `just check` passes; numbers reproducible by the script.

## Decisions to confirm
- Add `numpy` as direct dep (`uv add numpy`; already installed via `datasets`). No scipy — bincount matvec is enough.
- Local `~/codegraph` clone is checked out at `a0174cee`; read source at `f72c9d2` via `git show`, don't change the checkout.

---

# S0-3 Dataset census (owner A, due G0 2026-11-06)

Goal (§16 S0-3): show whether the pool supports a repo-disjoint `dev150` + `test_core` (750 Python tasks, 100 post-cutoff), or switch to the `holdout_repos` fallback at G0.

Output: `scripts/s0_3_census.py` (counts only) + `docs/spikes/s0-3.md`. No task text, patches or issue bodies are committed (licensing, CLAUDE.md). Raw data stays in the Hugging Face cache.

## Probe results so far (2026-11-04, metadata only)

| Source | Rows | Python-only patches | Repos | `created_at` range | License on card |
|---|---|---|---|---|---|
| `czlll/SWE-bench_Lite` | 274 | 274 | 12 (django 102, sympy 66) | 2012-09 .. 2023-07 | none listed |
| `czlll/Loc-Bench_V1` | 560 | 475 | 165 | 2015-11 .. 2025-02 (epoch ms) | none listed |
| `SWE-bench-Live/SWE-bench-Live` `full` | 1,888 | 1,291 | 223 | 2021-07 .. **2025-09-02** | MIT |
| `SWE-bench-Live/MultiLang` | 1,077 | 0 (8 other languages) | | up to 2026-07 | |

- Instance-ID overlap: Lite∩Loc 0, Lite∩Live 0, Loc∩Live 5. Union 2,716 rows.
- Python pool before filters: about 2,035 tasks. **Size is not the problem.**
- **Risk: post-cutoff.** The newest public Python task is 2025-09-02. The Sonnet 5.5 and Haiku 5.5 training cutoffs aren't in the local API docs. If either is later, no public dataset has post-cutoff Python tasks.

## Progress (2026-11-05)

All 9 steps done. Results in `docs/spikes/s0-3.md`. Post-cutoff came back 0, so option (a) was
sized (1,364 candidate PRs in the 20 largest repos) and proposed in `ADDONS.md` §3. Collecting the tasks is not started.

## Steps

1. Model cutoffs → verify: Sonnet 5.5 and Haiku 5.5 cutoffs taken from Anthropic's models overview page, with URL and date, in `s0-3.md`.
2. Loader + normaliser for the 3 sources (one row schema; `created_at` to UTC; Python-only filter; dedupe the 5 shared IDs) → verify: row counts match the table above.
3. Gold from `edit_functions` / `added_functions` (czlll) and from the patch (Live) → verify: on Lite + Loc, patch-derived gold files equal the `edit_functions` files for ≥ 95% of tasks; differences listed by ID.
4. Mechanical tags: `multi_hop`, `paraphrase`, `explicit_path`, `repo_size` (needs node counts from the S2-4 index build, so marked pending) → verify: tag counts per source; 10 random tasks checked by hand.
5. Post-cutoff supply: count Python tasks after each model's cutoff → verify: number per model. If < 100, write up option (a) below with an effort estimate.
6. Repo-disjoint split feasibility: greedy assignment of whole repos to `dev150` with stratification on `multi_hop` and source; remainder is the test pool → verify: dev150 = 150 ± 5, test pool ≥ 500 benchmark tasks, no repo in both.
7. Stale eligibility (gold file changed in the 20 first-parent commits before `base_commit`) on a sample of 10 repos, via bare clones under `EVALH_CACHE` → verify: eligible share per repo; extrapolated count; full count deferred to S2-4.
8. Licenses: record what each dataset card and each sampled repo license says → verify: table in `s0-3.md`; anything unclear is marked "do not redistribute".
9. Write `docs/spikes/s0-3.md` with the census table, the G0 recommendation and any design-doc edits proposed (in `ADDONS.md`, not applied) → verify: `just check` passes; every number is reproducible by `uv run python scripts/s0_3_census.py`.

## Post-cutoff options if step 5 comes back < 100

- **(a) Mine our own (recommended):** localization needs only issue text, base commit and the merged patch, not a test harness. Collect Python issue → PR pairs merged after the cutoff from the repos already in the pool, using the GitHub API. Estimate: about 2 pd extra, a GitHub token, and a filter for linked issues and source-only patches.
- **(b) Hand-made only:** the planned ~30 tasks. Too few for a slice (< 30 is descriptive only).
- **(c) Drop the post-cutoff slice:** rely on the memory-probe gate alone. Weakest; contamination becomes a stated limitation.
