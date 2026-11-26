"""Fixed path prior on relevance (ADDONS §5 item 3 draft, not yet signed off): F0's own values,
0.5 for test/low-value paths and 0.3 for generated ones (`src/mcp/tools.ts:515,522`), compounding
as F0's `rankPenalty` does (`tools.ts:5123-5128`). The test/low-value factor is off when the query
mentions tests (`tools.ts:5151`). Patterns: the Python-relevant subset of F0's rules at `f72c9d2`.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from functools import cache

import numpy as np

from evalh.plugins.indexes.multires_v2.centrality import Vec

LOW_VALUE, GENERATED = 0.5, 0.3

# `src/search/query-utils.ts:468-511` (readsAsTestPath), Python-relevant patterns.
_TEST_NAME = re.compile(r"^test[_.]|[._-](test|tests|unittest|unittests|spec|specs)\.[a-z0-9]+$")
_TEST_DIR = re.compile(
    r"(?:^|/)(?:tests?|__tests__|specs?|testlib|testing|e2e)/"
    r"|(?:^|/)(?:[\w.]+[-_]test(?:s|ing)?|testdata|testutils?|test[-_]utils?|fakes?|mocks?"
    r"|__mocks__|stubs)/"
    r"|(?:^|/)(?:unittests|[\w.]+[-_]unittests?)/"
)
# `query-utils.ts:521-537` (matchesNonProductionDir): only the layout above a `src/` counts.
_NON_PROD = re.compile(r"(?:^|/)(?:integration|samples?|examples?|fixtures?|benchmarks?|demos?)/")
# `tools.ts:1350-1358` (isLowValue) extras.
_LOW_EXTRA = re.compile(r"(?:^|/)__test__/|\bicons?\b|\bi18n\b")
# `src/extraction/generated-detection.ts:69-70`.
_GENERATED = re.compile(r"_pb2(_grpc)?\.py$|_pb2\.pyi$")
# `tools.ts:5151` (queryMentionsTests).
_MENTIONS_TESTS = re.compile(r"\b(test|tests|testing|spec|verify|verifies)\b", re.IGNORECASE)


@cache  # many nodes share a file: HA has 424k nodes but 21k paths
def is_low_value(path: str) -> bool:
    lower = path.lower()
    name = lower.rsplit("/", 1)[-1]
    src = lower.find("/src/")
    scope = lower[: src + 1] if src >= 0 else ("" if lower.startswith("src/") else lower)
    return bool(
        _TEST_NAME.search(name)
        or _TEST_DIR.search(lower)
        or _NON_PROD.search(scope)
        or _LOW_EXTRA.search(lower)
    )


@cache
def is_generated(path: str, flagged: bool) -> bool:
    """`flagged` is CodeGraph's `files.generated` verdict (filename or banner)."""
    return flagged or _GENERATED.search(path) is not None


def path_prior(paths: Sequence[str], generated: Sequence[bool], query: str) -> Vec:
    """Per-node multiplier on lift, aligned with the node list."""
    tests_ok = _MENTIONS_TESTS.search(query) is not None
    return np.array(
        [
            (GENERATED if is_generated(p, g) else 1.0)
            * (1.0 if tests_ok or not is_low_value(p) else LOW_VALUE)
            for p, g in zip(paths, generated, strict=True)
        ]
    )
