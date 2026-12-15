from copy import deepcopy
from itertools import product

import numpy as np

from n_crash.dependence_references import copula_reference, empirical_copula
from n_crash.formula_builder import Formula, safe_equivalence


def test_empirical_copula_independence_grid_and_ties():
    pairs = np.array(list(product(range(4), repeat=2)))
    record = empirical_copula(*pairs.T)
    np.testing.assert_array_equal(record["probabilities"], np.outer(record["grid"], record["grid"]))
    assert record["reference_passed"]
    changed = deepcopy(record)
    changed["counts"][1][1] += 1
    assert not copula_reference(*pairs.T, changed)
    comonotonic = empirical_copula([1, 1, 2, 2], [3, 3, 4, 4])
    assert comonotonic["counts"] == [[2, 2, 2], [2, 2, 2], [2, 2, 4]]
    assert comonotonic["reference_passed"]


def test_equivalent_rational_formulas_preserve_real_domain_holes():
    def equivalent(left, right):
        return safe_equivalence(Formula("Left", left), Formula("Right", right))

    assert equivalent("1/(x^2+1)", "2/(2*x^2+2)")["established"]
    assert equivalent("(x^2-1)/(x-1)", "(2*x^2-2)/(2*x-2)")["established"]
    assert not equivalent("(x^2-1)/(x-1)", "x+1")["established"]
    assert not equivalent("1/(x-x)", "2/(x-x)")["established"]
    assert not equivalent("1/(x^2+1)", "1/(x^2+2)")["established"]
