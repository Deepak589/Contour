# Add-ons (deferred improvements)

Improvements to `EVAL_HARNESS_DESIGN.md` that are agreed but not applied yet.

---

## 1. LaTeX rendering for §13 formulas

**Status:** deferred.
**What it does:** display only — the math does not change. GitHub and VS Code markdown preview render `$$…$$` as typeset math (real fractions, subscripts, Σ).
**Do it when:** the doc feeds a paper/report or is shared on GitHub. Until then, plain-text formulas stay easier to read in the raw `.md`.
**Cost:** raw source gets harder to read; some viewers show the raw `$$…$$`.

### Ready-to-paste replacements (§13.2–13.3, synced with the merged plan)

**Seed fusion (RRF)**
$$
s_0(v) = \sum_{r \in \{\text{bm25},\,\text{dense},\,\text{exact}\}} \frac{1}{k + \text{rank}_r(v)}, \qquad k = 60
$$

**Edge weights and transition**
$$
w(u \to v) = \tau_{\text{kind}(e)} \cdot c(e), \qquad w(v \to u) = \rho \cdot \tau_{\text{kind}(e)} \cdot c(e), \qquad P(u \to v) = \frac{w(u,v)}{\sum_x w(u,x)}
$$

**Personalized PageRank (fixed α)**
$$
\pi_s = \alpha \, \hat{s}_0 + (1 - \alpha)\, P^{\top} \pi_s, \qquad \alpha = 0.25
$$

**Hub correction, normalized per query**
$$
h(v) = \max\bigl(N \cdot \pi_g(v),\ 1\bigr), \qquad
\text{lift}(v) = \frac{\pi_s(v)}{h(v)^{\beta}}, \qquad
\text{rel}(v) = \frac{\text{lift}(v)}{\max_u \text{lift}(u)}
$$

**Value of each step up the ladder**
$$
v(u, \text{handle}) = \text{rel}(u) \cdot g_h, \qquad
v(u, L_1) = \text{rel}(u) \cdot \max\bigl(g_1 - g_{\text{held}}(u),\ 0\bigr)
$$
$$
v(\text{chunk}) = \text{rel}(u) \cdot \bigl(1 - \max(g_1, g_{\text{held}}(u))\bigr) \cdot \text{share}(\text{chunk}), \qquad
\text{share}(\text{chunk}) = \frac{1 + q}{\sum (1 + q)}
$$

**Objective (heuristic)**
$$
\max \sum \bigl[ v - \lambda \, c \bigr]
\quad \text{s.t.} \quad \sum c \le B
$$

**Greedy solver stop rule**
$$
\text{take items in descending } \frac{\Delta v}{\Delta c}, \text{ stop at the first with } \frac{\Delta v}{\Delta c} < \lambda, \text{ skip any that would exceed } B
$$

### How to apply
Replace each backtick formula in §13.2–13.3 with the matching block above. Keep the prose around them unchanged.

---

## 2. S0-4 results: frozen-index route, Node version, F0 tool surface

**Status:** proposed by B, needs A's sign-off. Evidence: `docs/spikes/s0-4.md`.
**Why:** S0-4 showed three places in the design doc are now wrong, and one decision is missing.

### Edits

1. **§4 Frozen index (line 232).** Replace the "one-line patch / `src/mcp/index.ts:146-149` fallback" text with:
   > **Frozen index:** mount the checkout `:ro`, put a tmpfs over `.codegraph/`, and bind-mount `codegraph.db` `:ro` on top.
   > Catch-up `sync()` fails harmlessly (`attempt to write a readonly database`) and the server keeps serving the frozen index.
   > No upstream patch. A plain `:ro` mount fails: upstream writes `.codegraph/writer.pid.*.tmp` first (EROFS), so the
   > `index.ts:146-149` fallback is never reached. **Acceptance test:** the DB's SHA-256 is unchanged after a run (passed in S0-4).
2. **§16 G0 (line 932).** "If frozen F0 fails: apply the patch route or drop F0 from the stale arm" → frozen F0 passed
   without a patch. Keep the patch only as a contingency.
3. **Node version (§4 CodeGraph notes, Compute, CLAUDE.md).** "Node 22" → **Node ≥ 22.13, < 25**. On 22.12, `node:sqlite`
   is still flag-gated and `init` fails. The image pins `node:22.23-bookworm-slim`.
4. **S1-5 container lifecycle.** Give each tool container a `--name` and `docker rm -f` it on exit. Killing the
   `docker run` client leaves the container running, and in S0-4 a leftover one wrote into the next run's index.

### New decision (needed before G1)

**F0 tool surface.** At `f72c9d2`, `tools/list` shows only `codegraph_explore` (`src/mcp/tools.ts:2034`, `DEFAULT_MCP_TOOLS`).
The other tools still work when called and can be listed with `CODEGRAPH_MCP_TOOLS`. Each explore call returns about 21–25K characters
(roughly 6K tokens). Options:
- **Upstream default (explore only):** F0 as users actually get it.
- **Full set:** a stronger baseline, but a configuration upstream doesn't ship.
Pick one, add a row to the §0 decision table, and record `CODEGRAPH_MCP_TOOLS` in the run config hash.

### How to apply
Edit the lines above in `EVAL_HARNESS_DESIGN.md`. Check that every section mentioning the patch route or "Node 22" still agrees.

---

## 3. S0-3 results: post-cutoff source, dataset facts, gold

**Status:** proposed by A, signed off by B 2026-11-05 (with a note for S2-2, below). Evidence: `docs/spikes/s0-3.md`, `scripts/s0_3_census.py`.
**Why:** the census showed the post-cutoff plan can't work as written, and a few dataset facts in §1a are wrong.

### Edits

1. **§1a Datasets, SWE-bench-Live row.** "1,319 tasks / 93 repos in the initial paper" → `full` split: 1,888 tasks, 223 repos,
   MIT. Its Python tasks end on **2025-09-02**, so it is a benchmark pool, **not** a post-cutoff source.
   `SWE-bench-Live/MultiLang` has 2026 tasks but no Python, so it is out of v1.
2. **§1a post-cutoff slice.** Both models' training data cutoff is **Jun 2026** (models overview, read 2026-11-05), so
   no public dataset has post-cutoff Python tasks. Replace the source with **self-collected tasks**: Python issue → merged PR pairs
   from pool repos, merged on or after 2026-07-01, gold from the patch. Localization needs no test harness, so this is cheap.
   GitHub search shows 1,364 merged PRs linked to issues in the 20 largest pool repos since 2026-07-01 (upper bound;
   language, source-only and linked-issue quality filters still apply). Add as an S1/S2 task, about 2 pd, owner A.
3. **§1a Datasets, Loc-Bench row.** All 560 tasks edit at least one pre-existing `.py` file; 467 touch only `.py` files.
   The earlier "about 85 non-Python" note was wrong.
4. **§1a Tags / stratification.** SWE-bench Lite has **no** `multi_hop` tasks (it is single-file by construction).
   `multi_hop` comes from Loc-Bench and SWE-bench-Live; about 30% of the pool overall.
5. **§16 S2-1 gold.** Patch-derived gold files equal `edit_functions` files on 95.4% of the 834 czlll tasks; the other 4.6%
   are patches that also touch `.py` files outside any function. Rule: **gold files come from the patch**; function gold
   comes from `edit_functions` where present and from base-commit parsing (S2-1) for SWE-bench-Live.
6. **§0 / §14 API rules.** The models overview lists default effort as Sonnet 5.5 `high`, Haiku 5.5 `medium`. This
   confirms D1 (defaults differ, so effort is set explicitly).

### How to apply
Edit §1a, §16 S2 and the readiness facts in §17. Update `CLAUDE.md` rule 8 only if the split rule changes.

### B's note for S2-2 (not a blocker for these edits)
The S0-3 feasibility split only lets repos with ≤ 25 tasks into `dev150` (`DEV_MAX_REPO_TASKS`), so every repo with many tasks
(conan, django, matplotlib, …, also big codebases) lands in `test_core`. F's parameters are fitted on `dev150`, and graph features such as
PageRank scale with repo size, so F would be fitted on small graphs and tested on large ones. When S2-2 freezes the real
split, stratify `dev150` by repo size (e.g. node-count bands from S2-4) instead of excluding large repos, or report a
`repo_size` slice so a size mismatch is visible.

---

## 4. S0-5 results: DB access, Python edge kinds, confidence, PPR latency

**Status:** proposed by B, needs A's sign-off. Evidence: `docs/spikes/s0-5.md`, `scripts/s0_5_schema.py`.
**Why:** S0-5 confirmed option A (Python service over `codegraph.db`) and found two §13 facts that are wrong for Python.

### Edits

1. **§13.0 "Not yet verified" note.** Dedup's 8-call memory is confirmed (`src/mcp/explore-session-state.ts:137`).
   Confidence range is **0.4–0.95**, not 0.6–0.95, and is a per-resolver label rather than a calibrated probability
   (`src/resolution/name-matcher.ts:6444`, `:25369`). Drop the Linux-kernel index time (v1 is Python only).
2. **§13.2 τ table.** Add: Python graphs use 7 of the 13 kinds (`contains`, `calls`, `instantiates`, `imports`,
   `references`, `extends`, `decorates`). For Python, hierarchy = `extends`; type use = `instantiates` + `decorates`;
   reference = `imports` + `references`. Keep the `c(e) = 1` ablation; most edges are 0.9.
3. **§13.1 Index.** F opens `codegraph.db` with `sqlite3` URI `mode=ro&immutable=1`. It works on the S0-4 frozen
   `:ro` bind mount and leaves the SHA-256 unchanged.
4. **§16 G0 / §17.** "PPR latency acceptable": met. Whole-graph PPR p95 351 ms on home-assistant/core (411k nodes,
   1.19M edges), 99–170 ms on django, sympy and transformers. numpy only, one thread.
5. **§1a pool filter / S2-2.** Exclude repos that CodeGraph can't index on the study machine or whose graph exceeds
   about 1.5M edges. Today that is azure-sdk-for-python (3 Python tasks): `init` failed after 425 s on an 8 GB Docker VM,
   and its partial graph already gives PPR p95 457 ms. Same filter for both arms, applied before the split.

### How to apply
Edit §13.0, §13.1, §13.2, §1a (pool filter) and the G0 readiness facts in §17. No change to `CLAUDE.md`.

---

## 5. Variant F readiness review against CodeGraph source

**Status:** proposed 2026-11-24, needs sign-off from A and B. Evidence: CodeGraph source at `f72c9d2` (line refs below).
**Why:** before S3 builds F, check §13 against what F0's `codegraph_explore` actually does, so F beats the real
baseline and not a simplified one. Items 1–4 change the study's validity or F's design; 5–8 are smaller.

### What F0's explore does (summary)
- **Candidate pool is small.** At most 8 entry points from lexical search (`src/context/index.ts:1114-1116`), BFS depth 3,
  about 25 nodes per entry, 200 nodes total (`src/mcp/tools.ts:4552-4557`, `src/context/index.ts:1223`). Glue
  callers/callees are added only from files already in the pool, cap 60 (`tools.ts:4662-4684`).
- **RWR is a tiebreak, not the ranker.** Undirected, α = 0.25, fixed 25 iterations, over the pool only, `contains`
  excluded (`tools.ts:4354-4393`). Mass is summed per **file** (`tools.ts:5247-5254`). Files sort by a fixed key
  order: pinned path → named symbol → corroborated (≥ 2 terms) → graph mass → term hits → penalties
  (`tools.ts:5372-5424`).
- **Most of explore's code handles agent-written queries:** file paths pinned (`tools.ts:4443-4467`), `path:line`
  anchors resolved to the enclosing callable (`tools.ts:4587-4607`), every named symbol seeded via the exact-name
  index (`tools.ts:4808-4815`), and an English-stopword guard for bare words (`tools.ts:4768-4781`).
- **Test, generated and i18n files are penalised or hard-excluded** unless the query mentions tests
  (`tools.ts:1350-1358`, `5123-5128`, `5135-5158`).
- Output tiers are 13k / 18k / 24k / 24k characters by file count (`tools.ts:317-410`), as §13.0 says.

### Edits

1. **§13.3a Stage 1 fit: fit on agent queries too, not only issue text.** In the agent loop the model writes the
   query: short symbol bags, paths, stack-trace lines. F0 is tuned for exactly those shapes. Fitting τ, ρ, β on issue
   text alone fits a query distribution F never sees at run time. Use issue text **plus** the `explore`/search queries
   logged by F0 and D on `dev50` in S2-7 (`dev50` ⊂ `dev150`, so rule 8 holds). Report recall on each query set.
2. **§13.2 Seeds: define the "exact" ranker and add pinned seeds.** The exact ranker matches query identifier tokens to
   `name` / `qualified_name` (case-sensitive first, then case-insensitive), with a co-location boost when 2+ named
   symbols share a file (as `src/context/index.ts:554-574`). Paths and `path:line` anchors in the query become
   **pinned** seeds: the file's or enclosing symbol's handle is always selected, the same way the top-3 floor is.
   Without this, F loses the stack-trace case that F0 handles directly, and §13.7's "lexical blind spot" gets worse.
3. **§13.2 / §13.3 Path prior for tests and generated code.** PPR spreads mass into test files, because tests call
   everything. Gold is source code: SWE-bench keeps test edits in a separate `test_patch` (Loc-Bench unverified). Add a fixed multiplicative prior on `rel`, using
   F0's own values: 0.5 for test/low-value paths, 0.3 for generated (`tools.ts:515,522`). Off if the query mentions
   tests. Fixed, not fitted, so it stays at 9 fitted values. Add `F − prior` to the §13.5 ablations only if budget allows.
4. **§1a Outcomes: the signature-line exposure rule favours F.** F's L1 skeleton contains the signature line, so one
   skeleton counts as exposure, while F0 mostly shows bodies. D8 rejects handles as exposure for this reason, but the
   signature line lets most of that bias back in. Keep the rule (it's variant-neutral as written), but make H6's
   secondary check explicit: report H6 on `T_body` as a pre-registered sensitivity analysis. If F wins on `T_loc` but
   not on `T_body`, the report must say the gain comes from skeletons.
5. **§9 / S3-4: add an F0 recall-ceiling diagnostic.** For each `dev150` task, record whether any gold symbol is in F0's
   200-node pool at all. F's whole-graph PPR removes that ceiling; this shows whether F wins on recall or on packing.
   Reproduced in Python from the same DB (lexical entry points + BFS), labelled as an approximation of F0.
6. **§13.2 τ for `contains`.** F0 leaves `contains` out of its walk. In Django it is 30% of edges (59,010 / 194,344,
   `docs/spikes/s0-5.md`), and reversed it links every method to all its siblings. Let the Stage 1 search range for
   τ_contains include 0.
7. **§13.0 table row "RWR … undirected, restart 0.25".** Add: "fixed 25 iterations, no convergence check, file-level
   mass sum" (`tools.ts:4380-4393`, `5247-5254`). File-level summing favours large files; F scores symbols. This is a
   difference to name in the report, not a defect to fix.
8. **§13.2 Dense seeds: risk note.** Only 75% of Django symbols have a signature and 22% a docstring
   (`docs/spikes/s0-5.md`). Embedding signature + docstring alone may add little. Keep the design (the `F − hybrid`
   ablation measures it), but log the share of symbols with empty dense text per repo in `IndexBuildRecord`.

### How to apply
Edit §1a Outcomes (item 4), §9 (items 4, 5), §13.0 (7), §13.2 (2, 3, 6, 8), §13.3a (1), §13.5 (3, optional) and
S3-2 / S3-4 acceptance in §16 (2, 5). Apply together with §4, since both touch §13.0 and §13.2. No change to `CLAUDE.md`.
