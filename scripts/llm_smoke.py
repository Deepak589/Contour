"""Live LLM smoke (by hand only, never CI): `just smoke`. Spends a few cents.

Runs a tiny made-up localization task through the LLMClient with two tools, read_file and
submit_locations, for at most MAX_TURNS turns. Prints one JSON record and exits 1 unless the model
submitted parseable locations with non-empty tool-call ids and no error/refusal stop.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from typing import Any

from evalh.core.schemas import Message, ToolSpec
from evalh.infra.llm.client import make_client

MAX_TURNS = 6
FILES = {
    "calc.py": "def add(a, b):\n    return a - b\n\n\ndef mul(a, b):\n    return a * b\n",
    "README.md": "Tiny calculator. add() should return the sum of its arguments.\n",
}
TOOLS = [
    ToolSpec(
        name="read_file",
        description="Read a file from the repository. Files: " + ", ".join(FILES),
        input_schema={
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    ),
    ToolSpec(
        name="submit_locations",
        description="Submit the buggy locations. Call once, at the end.",
        input_schema={
            "type": "object",
            "properties": {
                "locations": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"file": {"type": "string"}, "function": {"type": "string"}},
                        "required": ["file"],
                    },
                }
            },
            "required": ["locations"],
        },
    ),
]
SYSTEM = "You localize bugs. Use read_file to inspect code, then call submit_locations once."
USER = "Bug report: add(2, 3) returns -1 instead of 5. Find the faulty function."


def run_tool(name: str, args: dict[str, Any]) -> str:
    if name == "read_file":
        return FILES.get(str(args.get("path")), f"error: no such file {args.get('path')!r}")
    if name == "submit_locations":
        return "submitted"
    return f"error: unknown tool {name!r}"


async def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--model", default="mistral-small-2603")
    a = p.parse_args()
    key = os.environ.get("MISTRAL_API_KEY")
    if not key:
        sys.exit("MISTRAL_API_KEY not set (just smoke reads it from .env)")
    client = make_client({"provider": "mistral", "id": a.model, "api_key": key})

    history = [Message(role="system", content=SYSTEM), Message(role="user", content=USER)]
    turns: list[dict[str, Any]] = []
    submitted: Any = None
    for _ in range(MAX_TURNS):
        out = await client.complete(history, TOOLS, 512)
        history.append(out.message)
        calls = out.message.tool_calls
        turns.append(
            {
                "stop": out.stop_reason,
                "raw_stop": out.raw_stop_reason,
                "in": out.usage.input_tokens,
                "out": out.usage.output_tokens,
                "secs": round(out.latency_s, 2),
                "calls": [
                    {"name": c.name, "id_ok": bool(c.id), "malformed": "__malformed__" in c.args}
                    for c in calls
                ],
            }
        )
        for c in calls:
            if c.name == "submit_locations":
                submitted = c.args
            history.append(
                Message(
                    role="tool",
                    content=run_tool(c.name, c.args),
                    tool_call_id=c.id,
                    tool_name=c.name,
                )
            )
        if submitted is not None or out.stop_reason != "tool_use":
            break

    locs = submitted.get("locations") if isinstance(submitted, dict) else None
    ok = (
        isinstance(locs, list)
        and bool(locs)
        and all(c["id_ok"] and not c["malformed"] for t in turns for c in t["calls"])
        and not any(t["stop"] in ("error", "refusal") for t in turns)
    )
    print(
        json.dumps(
            {
                "model": a.model,
                "ok": ok,
                "turns": turns,
                "submitted": submitted,
                "hit": isinstance(locs, list)
                and any(isinstance(x, dict) and x.get("file") == "calc.py" for x in locs),
            }
        )
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
