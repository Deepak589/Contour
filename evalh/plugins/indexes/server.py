"""MCP stdio server for the shared tools and variants B–E (§4, S1-6).

One code path, launched once per role inside the tool container:

    python -m evalh.plugins.indexes.server --root /repo --tools grep,read_file   # shared tools
    python -m evalh.plugins.indexes.server --root /repo --tools search_bm25      # B (S2-5)

B–E tools register in `_tools` when they are built. Imports stay at stdlib + `mcp`, because
the runner image installs only those.
"""

from __future__ import annotations

import argparse
import inspect
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from evalh.plugins.indexes.grep_read import RepoTools


def _tools(root: Path) -> dict[str, Callable[..., Any]]:
    repo = RepoTools(root)
    return {"grep": repo.grep, "read_file": repo.read_file}


def make_server(root: Path, names: list[str]) -> MCPServer:
    available = _tools(root)
    unknown = sorted(set(names) - available.keys())
    if unknown:
        raise ValueError(f"unknown tools {unknown}; available: {sorted(available)}")
    server: MCPServer = MCPServer("evalh-tools", log_level="WARNING")
    for name in names:
        fn = available[name]
        desc = inspect.cleandoc(fn.__doc__ or "")
        server.add_tool(fn, name=name, description=desc, structured_output=False)
    return server


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="evalh MCP tool server (stdio)")
    p.add_argument("--root", type=Path, default=Path("/repo"))
    p.add_argument("--tools", required=True, help="comma-separated tool names")
    a = p.parse_args(argv)
    make_server(a.root, [t for t in a.tools.split(",") if t]).run("stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
