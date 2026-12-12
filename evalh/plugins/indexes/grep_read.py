"""Variant A tools, shared by every variant: `grep` and `read_file` (§1a, §7 `tool_limits`).

Runs inside the tool container on the read-only checkout. `.codegraph/` is hidden from both tools,
so A–E can't see that a CodeGraph index exists (and can't read it as text).
Errors are returned as text starting with "Error:", so the agent can recover.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

MAX_MATCHES = 100
MAX_LINE_CHARS = 300
MAX_LINES = 300
GREP_TIMEOUT_S = 30
_HIDDEN = ".codegraph"


class RepoTools:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def _resolve(self, path: str) -> Path | str:
        """Absolute path inside the root, or an error message."""
        p = (self.root / path).resolve()
        if not p.is_relative_to(self.root):
            return f"Error: {path!r} is outside the repository"
        rel = p.relative_to(self.root)
        if rel.parts[:1] == (_HIDDEN,):
            return f"Error: no such file or directory: {path}"
        return p

    def grep(self, pattern: str, path: str = ".") -> str:
        """Search file contents with a regular expression (ripgrep syntax).

        Returns up to 100 matches as `path:line:text`, sorted by path. Long lines are cut at
        300 characters. `path` limits the search to one file or directory.
        """
        target = self._resolve(path)
        if isinstance(target, str):
            return target
        cmd = ["rg", "--line-number", "--no-heading", "--color=never", "--sort=path"]
        cmd += [f"--max-columns={MAX_LINE_CHARS}", "--max-columns-preview", f"--glob=!{_HIDDEN}"]
        cmd += ["-e", pattern]
        if target != self.root:
            cmd += ["--", str(target.relative_to(self.root))]
        proc = subprocess.Popen(
            cmd, cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            errors="replace",
        )  # fmt: skip
        assert proc.stdout is not None and proc.stderr is not None
        lines: list[str] = []
        try:
            for line in proc.stdout:  # stream: stop early instead of reading every match
                lines.append(line.rstrip("\n"))
                if len(lines) > MAX_MATCHES:
                    break
        finally:
            proc.kill()
            err = proc.stderr.read()
            code = proc.wait(timeout=GREP_TIMEOUT_S)
        if len(lines) > MAX_MATCHES:
            return "\n".join(lines[:MAX_MATCHES]) + (
                f"\n[more than {MAX_MATCHES} matches; showing the first {MAX_MATCHES}."
                " Narrow the pattern or path.]"
            )
        if lines:
            return "\n".join(lines)
        if code == 1 or (code != 0 and not err.strip()):
            return "No matches."
        return "Error: " + (err.strip().splitlines() or ["grep failed"])[-1]

    def read_file(self, path: str, start_line: int = 1, end_line: int | None = None) -> str:
        """Read lines of a file, with line numbers. At most 300 lines per call.

        `start_line` and `end_line` are 1-based and inclusive. Read further with a later start_line.
        """
        p = self._resolve(path)
        if isinstance(p, str):
            return p
        if not p.is_file():
            return f"Error: no such file: {path}"
        data = p.read_bytes()
        if b"\0" in data[:8192]:
            return f"Error: {path} is a binary file"
        lines = data.decode("utf-8", errors="replace").splitlines()
        n = len(lines)
        start = max(start_line, 1)
        if start > n:
            return f"Error: start_line {start} is past the end of {path} ({n} lines)"
        end = min(end_line or n, start + MAX_LINES - 1, n)
        if end < start:
            return f"Error: end_line {end_line} is before start_line {start}"
        body = "\n".join(f"{i}\t{lines[i - 1]}" for i in range(start, end + 1))
        more = f" (more: start_line={end + 1})" if end < n else ""
        return f"{path} lines {start}-{end} of {n}{more}\n{body}"
