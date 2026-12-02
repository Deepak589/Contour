"""`McpToolSet`: the harness side of MCP (S1-6). Implements `ToolSet` over N stdio servers.

Every run opens the shared tools server (`grep`, `read_file`) plus its variant's index server
(none for A); the agent sees one merged tool list. Tool names must be unique across servers.
Server `instructions` are kept: F0 injects upstream's into the system prompt (§1a, S1-7).

A server that crashes or times out raises out of `call`: that is an agent failure (§4).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

from mcp import ClientSession, types
from mcp.client.stdio import StdioServerParameters, stdio_client

from evalh.core.schemas import ToolSpec

CALL_TIMEOUT_S = 120.0


class McpToolSet:
    def __init__(
        self, routes: dict[str, ClientSession], specs: list[ToolSpec], instructions: list[str]
    ) -> None:
        self._routes = routes
        self._specs = specs
        self.instructions = instructions

    def specs(self) -> list[ToolSpec]:
        return list(self._specs)

    async def call(self, name: str, args: dict[str, Any]) -> str:
        session = self._routes.get(name)
        if session is None:
            return f"Error: unknown tool {name!r}"
        res = await session.call_tool(name, args, read_timeout_seconds=CALL_TIMEOUT_S)
        if not isinstance(res, types.CallToolResult):
            raise RuntimeError(f"{name}: unexpected MCP result {type(res).__name__}")
        text = "\n".join(
            c.text if isinstance(c, types.TextContent) else f"[{c.type} content omitted]"
            for c in res.content
        )
        return f"Error: {text}" if res.is_error and not text.startswith("Error") else text


async def _list_all(session: ClientSession) -> list[types.Tool]:
    tools: list[types.Tool] = []
    cursor: str | None = None
    while True:
        params = types.PaginatedRequestParams(cursor=cursor) if cursor else None
        page = await session.list_tools(params=params)
        tools += page.tools
        cursor = page.next_cursor
        if not cursor:
            return tools


def _single(eg: BaseExceptionGroup[BaseException]) -> BaseException | None:
    """The one leaf exception in a (nested) group, or None if there are several."""
    while len(eg.exceptions) == 1:
        inner = eg.exceptions[0]
        if not isinstance(inner, BaseExceptionGroup):
            return inner
        eg = inner
    return None


@asynccontextmanager
async def open_toolset(argvs: Sequence[Sequence[str]]) -> AsyncIterator[McpToolSet]:
    """Spawn each argv as a stdio MCP server; yield one merged `McpToolSet`; close all on exit.

    The MCP SDK's task groups wrap any error raised inside a session, including errors from the
    caller's `async with` body, in an ExceptionGroup. A single error is unwrapped here, so callers
    can still `except InfraError` (§4 failure classes).
    """
    try:
        async with _open(argvs) as ts:
            yield ts
    except BaseExceptionGroup as eg:
        leaf = _single(eg)
        if leaf is None:
            raise
        raise leaf from eg


@asynccontextmanager
async def _open(argvs: Sequence[Sequence[str]]) -> AsyncIterator[McpToolSet]:
    async with AsyncExitStack() as stack:
        routes: dict[str, ClientSession] = {}
        specs: list[ToolSpec] = []
        instructions: list[str] = []
        for argv in argvs:
            params = StdioServerParameters(command=argv[0], args=list(argv[1:]))
            read, write = await stack.enter_async_context(stdio_client(params))
            session = await stack.enter_async_context(ClientSession(read, write))
            init = await session.initialize()
            if init.instructions:
                instructions.append(init.instructions)
            for t in await _list_all(session):
                if t.name in routes:
                    raise ValueError(f"tool {t.name!r} offered by two servers")
                routes[t.name] = session
                specs.append(ToolSpec(name=t.name, description=t.description or "",
                                      input_schema=t.input_schema))  # fmt: skip
        yield McpToolSet(routes, specs, instructions)
