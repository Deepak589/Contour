"""`ToolSet` wrappers (§3 Decorator, §5 composition). S1-6 ships `OutputCap` only.

`BudgetGuard` and `RecordingTool` wait for A's `Budget` and `Trajectory` types (S1-1).
"""

from __future__ import annotations

from typing import Any

from evalh.core.interfaces import ToolSet
from evalh.core.schemas import ToolSpec


class OutputCap:
    """Cut tool output at `max_chars`, with a note saying how much was cut.

    Set `max_chars` above F0's largest explore tier (24k chars, `tools.ts:368`) so unmodified
    CodeGraph output is never cut; it is a backstop for runaway output, not a budget.
    """

    def __init__(self, inner: ToolSet, max_chars: int) -> None:
        self.inner = inner
        self.max_chars = max_chars

    def specs(self) -> list[ToolSpec]:
        return self.inner.specs()

    async def call(self, name: str, args: dict[str, Any]) -> str:
        out = await self.inner.call(name, args)
        if len(out) <= self.max_chars:
            return out
        cut = len(out) - self.max_chars
        return out[: self.max_chars] + f"\n[output truncated: {cut} more characters]"
