"""Offline recall bench (design §13.2 / S3-4): F recall@20 and the F0 pool ceiling.

Runs entirely on local SQLite (a CodeGraph index plus, optionally, its F side DB).
No network, no live API.
"""

from evalh.plugins.indexes.recall.bench import (
    DEFAULT_BETA,
    DEFAULT_RHO,
    DEFAULT_TAU,
    F0_DEPTH,
    F0_ENTRY,
    F0_POOL_CAP,
    TOP,
    Bench,
    Index,
    RecallRow,
    f0_pool,
    lexical_entry,
    load_index,
    recall_at_k,
    run_task,
)
from evalh.plugins.indexes.recall.queries import agent_queries, issue_query

__all__ = [
    "DEFAULT_BETA",
    "DEFAULT_RHO",
    "DEFAULT_TAU",
    "F0_DEPTH",
    "F0_ENTRY",
    "F0_POOL_CAP",
    "TOP",
    "Bench",
    "Index",
    "RecallRow",
    "agent_queries",
    "f0_pool",
    "issue_query",
    "lexical_entry",
    "load_index",
    "recall_at_k",
    "run_task",
]
