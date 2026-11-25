import numpy as np
import pytest

from evalh.plugins.indexes.common.codegraph_db import Edges
from evalh.plugins.indexes.multires_v2 import centrality as c
from evalh.plugins.indexes.multires_v2 import prior, spread


@pytest.mark.parametrize(
    ("path", "low"),
    [
        ("tests/schema/tests.py", True),  # repo-root tests/ (Django layout)
        ("pkg/tests/test_query.py", True),
        ("pkg/query_test.py", True),
        ("test_utils.py", True),
        ("django/test/utils.py", True),  # F0 also flags Django's own test package
        ("pkg/testdata/x.py", True),
        ("pkg/mocks/db.py", True),
        ("docs/examples/demo.py", True),
        ("lib/i18n/strings.py", True),
        ("django/db/models/query.py", False),
        ("pkg/latest.py", False),  # "test" inside a word
        ("pkg/contest/rules.py", False),
        ("proj/src/examples/app.py", False),  # only the layout above src/ counts
    ],
)
def test_low_value_patterns(path: str, low: bool) -> None:
    assert prior.is_low_value(path) is low


def test_prior_values_and_test_query() -> None:
    paths = ["pkg/core.py", "tests/test_core.py", "pkg/api_pb2.py", "pkg/gen.py", "tests/x_pb2.py"]
    gen = [False, False, False, True, False]
    np.testing.assert_allclose(
        prior.path_prior(paths, gen, "crash in core"), [1, 0.5, 0.3, 0.3, 0.15]
    )
    # Query about tests: low-value factor off, generated stays.
    np.testing.assert_allclose(
        prior.path_prior(paths, gen, "the tests fail"), [1, 1, 0.3, 0.3, 0.3]
    )


def test_rel_with_prior_stays_in_unit_range() -> None:
    e = Edges(
        np.array([0, 1], dtype=np.int32),
        np.array([1, 2], dtype=np.int32),
        np.array([1, 1], dtype=np.int8),
        np.array([1.0, 1.0]),
    )
    g = c.transition(3, e, dict.fromkeys(c.FITTED, 1.0), 1.0)
    pi_g = c.global_pagerank(g)
    plain = spread.rel(g, pi_g, {0: 1.0}, 0.0)
    damped = spread.rel(g, pi_g, {0: 1.0}, 0.0, prior=np.array([0.5, 1.0, 1.0]))
    assert damped.max() == 1 and damped[0] / damped[1] == pytest.approx(0.5 * plain[0] / plain[1])
