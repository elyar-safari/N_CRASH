"""Regression boundaries for independent PySR optimizer evidence."""

import math

import numpy as np
import pytest

mp = pytest.importorskip("mpmath")
from scripts.audit_v4_1_pysr_final import Expression, best_index, comparable, meansquare, preparation, scores


@pytest.mark.parametrize("text, complexity, expected", [
    ("(x - 1.2) * 2.5", 5, 2.0),
    ("abs(x * -0.25) + cos(x)", 7, .5 + math.cos(2)),
    ("exp(x/2)", 4, math.exp(1)),
    ("x + -0.5f0", 3, 1.5),
])
def test_native_symbolic_operator_and_complexity(text, complexity, expected):
    candidate = Expression.parse(text, ("x",))
    assert candidate.complexity == complexity
    assert float(candidate.evaluate([mp.mpf(2)])) == pytest.approx(expected, abs=1e-12)


@pytest.mark.parametrize("text", ["x + y", "x**2", "sqrt(x)", "exp.__call__(x)", "__import__('sys')"])
def test_reference_rejects_unregistered_variables_and_operations(text):
    with pytest.raises(ValueError, match="Unsupported"):
        Expression.parse(text, ("x",))


def test_ordinary_domain_does_not_turn_division_or_overflow_into_a_finite_loss():
    fixture = preparation(np.array([[0.], [100.]]), np.zeros(2))
    assert meansquare(Expression.parse("1/x", ("x",)), fixture) is None
    assert meansquare(Expression.parse("exp(x)", ("x",)), fixture) is None
    assert not comparable(0., None)


def test_frontier_log_scores_best_selection_and_zero_loss_branch():
    rows = [{"complexity": 1, "loss": 4.}, {"complexity": 3, "loss": 1.},
            {"complexity": 6, "loss": 0.}]
    result = scores(rows)
    assert result == [0., math.log(4.) / 2, None]
    assert best_index(rows, result) == 2
    with pytest.raises(ValueError, match="frontier"):
        scores([rows[0], rows[0]])
    with pytest.raises(ValueError, match="frontier"):
        scores([rows[1], dict(rows[2], loss=1.5)])


def test_score_from_positive_full_precision_loss_not_rounded_archive_zero():
    rows = [{"complexity": 3, "loss": 2.7072046}, {"complexity": 5, "loss": 5.3092317e-14}]
    assert scores(rows)[1] == pytest.approx(15.781330378, abs=1e-8)
    assert scores([rows[0], dict(rows[1], loss=0.)])[1] is None
