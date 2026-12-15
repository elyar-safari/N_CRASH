import pytest

from n_crash.point_tolerance import sensitivity


def test_shared_cohort_tolerance_and_wilson_agree_with_reference():
    actual = (2., 3., 4., 5.)
    estimates = {"first": (2., 3.25, 3.5, 6.), "second": (2.5, 3.5, 4.5, 5.5)}
    result = sensitivity(actual, estimates, unit="absolute", limit=.5)
    first = result["formulas"]["first"]
    assert first["residuals"] == [0, .25, -.5, 1]
    at_half = next(row for row in first["coverage"] if row["tolerance"] == .5)
    assert at_half["within"] == 3 and at_half["n"] == 4
    assert at_half["coverage"] == .75
    assert at_half["wilson_95"] == pytest.approx([.30063605, .95441394], abs=1e-7)
    relative = sensitivity(actual, estimates, unit="relative", limit=10)
    assert next(row for row in relative["formulas"]["first"]["coverage"] if row["tolerance"] == 10)["within"] == 2
    assert estimates["first"] == (2., 3.25, 3.5, 6.)
