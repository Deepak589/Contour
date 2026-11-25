# Lessons

- **Work on `dev-D` directly.** Don't create per-task branches (`s0-4-*` etc.). `dev-D` is B's working branch; PRs go `dev-D` → `main`. (2026-11-04)
- **Extract trees with `git -c core.autocrlf=false archive`.** Git for Windows sets `core.autocrlf=true` system-wide and `git archive` applies it: CRLF trees changed CodeGraph's graph (+60 `references` edges on Django) and every body hash/size. (2026-11-24)
- **Compare tree-sitter nodes with `==`, never `is`.** py-tree-sitter returns a new wrapper object per access. (2026-11-24)
- **Check what a CodeGraph column holds before using it.** `nodes.signature` is only the parameter list (`(self)`), so "signature + docstring" embeddings collapsed 451/1,605 babel symbols to `()`. (2026-11-24)
