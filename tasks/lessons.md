# Lessons

- **Work on `dev-D` directly.** Don't create per-task branches (`s0-4-*` etc.). `dev-D` is B's working branch; PRs go `dev-D` → `main`. (2026-11-04)
- **Extract trees with `git -c core.autocrlf=false archive`.** Git for Windows sets `core.autocrlf=true` system-wide and `git archive` applies it: CRLF trees changed CodeGraph's graph (+60 `references` edges on Django) and every body hash/size. (2026-11-24)
- **Compare tree-sitter nodes with `==`, never `is`.** py-tree-sitter returns a new wrapper object per access. (2026-11-24)
- **Check what a CodeGraph column holds before using it.** `nodes.signature` is only the parameter list (`(self)`), so "signature + docstring" embeddings collapsed 451/1,605 babel symbols to `()`. (2026-11-24)
- **`p95 < 500 ms` PPR is a macOS (Apple Silicon) target; keep the NumPy bincount backend.** SciPy CSR is 2.7–3.0× faster (Django 267→89 ms; home-assistant 2,363→870 ms) but still misses 500 ms on the Windows amd64 box, where NumPy is 3.6–6.7× slower than the Mac. On the reference machine NumPy already passes: Django 103 ms, home-assistant 351 ms (`docs/spikes/s0-5.md:79-82`). Don't add a SciPy dep just to chase a machine that isn't the reference; revisit only if a Windows-hosted run becomes required. (2026-12-02)
