"""Query sets for the offline recall bench: issue text and logged agent queries.

The issue-text set is always available. The agent-query set comes from the
`explore`/search queries logged by F0 and D on `dev50` in S2-7 (ADDONS §5, design §13.3a);
until those logs exist the set is empty, which the bench reports explicitly.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

# Keys an agent log line may use for its query text. Provisional: S2-7 defines the logger.
_QUERY_KEYS = ("query", "queries", "q", "text", "problem", "search", "pattern")


def issue_query(problem: str) -> str:
    """Issue-text query: the task's problem statement, whitespace-normalised."""
    return " ".join(problem.split())


def agent_queries(logs: Iterable[Path]) -> list[str]:
    """Search/explore queries recorded in agent-run JSONL logs, in file order.

    Tolerates a bare JSON string per line, an object keyed by one of `_QUERY_KEYS`, or
    nested lists of either. Unparseable lines are skipped.
    """
    out: list[str] = []
    for path in logs:
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec: Any = json.loads(line)
            except json.JSONDecodeError:
                continue
            out.extend(_strings(rec))
    return out


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        text = " ".join(value.split())
        return [text] if text else []
    if isinstance(value, list):
        return [s for item in value for s in _strings(item)]
    if isinstance(value, dict):
        hits: list[str] = []
        for key in _QUERY_KEYS:
            if key in value:
                hits.extend(_strings(value[key]))
        return hits
    return []
