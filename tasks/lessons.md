# Lessons

- **Work on `dev-D` directly.** Don't create per-task branches (`s0-4-*` etc.). `dev-D` is B's working branch; PRs go `dev-D` → `main`. (2026-11-04)
- **Extract trees with `git -c core.autocrlf=false archive`.** Git for Windows sets `core.autocrlf=true` system-wide and `git archive` applies it: CRLF trees changed CodeGraph's graph (+60 `references` edges on Django) and every body hash/size. (2026-11-24)
- **Compare tree-sitter nodes with `==`, never `is`.** py-tree-sitter returns a new wrapper object per access. (2026-11-24)
- **Check what a CodeGraph column holds before using it.** `nodes.signature` is only the parameter list (`(self)`), so "signature + docstring" embeddings collapsed 451/1,605 babel symbols to `()`. (2026-11-24)
- **A repo filter is not a dev150 filter.** The census split is repo-level: `test_ids` = every repo *not*
  chosen, and a chosen repo contributes *all* its pool tasks to dev150 (so `repos in both pools = []`).
  dev150 = 46 whole repos / 155 tasks (seed 246); `django/django` has 137 pool tasks but 0 dev150 tasks, and
  no django task is at the one indexed commit `1860f0a3f4` (0/137). Filtering census tasks by `repo` alone
  therefore pulls test-pool tasks into a dev150 measurement — the recall CLI is dev150-only by default and
  refuses when the repo has no dev150 membership. (2026-12-02)
