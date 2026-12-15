from dataclasses import replace

import pytest

from n_crash.formula_builder import Formula, Parameter, inspect, minimize, spline_preview
from n_crash.formula_registry import definitions, registry, save_user_formula, user_formula_versions


def test_ordinary_and_protected_semantics_and_numerical_derivative():
    formula = Formula("Rational", "a/x", parameters=(Parameter("a", .1, 5, 3),))
    result = inspect(formula, [-2, 0, 2])
    assert result["values"] == [-1.5, None, 1.5]
    assert result["derivative"][::2] == pytest.approx([-.75, -.75])
    assert result["guarded"] == [False, True, False]
    assert result["candidate_singularities"] == ["0"]
    assert result["real_domain"] == {"status": "exact", "window": "[-2, 2]",
                                     "feasible": "[-2, 0) ∪ (0, 2]", "excluded": "{0}"}
    protected = inspect(replace(formula, mode="protected"), [-2, 0, 2])
    assert protected["values"] == [-1.5, 1, 1.5]
    assert protected["real_domain"]["status"] == "protected"
    with pytest.raises(ValueError, match="range"):
        inspect(formula, [-1, 1], parameters={"a": 9})


def test_polynomial_and_piecewise_and_restricted_expression_grammar():
    result = inspect(Formula("Polynomial", "(x+2)*(x-2)"), [-2, 0, 2])
    assert result["values"] == [0, -4, 0]
    assert result["derivative"] == pytest.approx([-4, 0, 4], abs=1e-8)
    assert result["integral"] == r"\frac{x^{3}}{3} - 4 x"
    assert inspect(Formula("Piecewise", "where_lt(x,0,-x,tanh(x))"), [-2, 0, 2])["values"] == (
        pytest.approx([2., 0., .9640275801]))
    assert inspect(Formula("Kink", "abs(x)"), [-2, 0, 2])["unstable"] == [False, True, False]
    for expression in ("x.__class__", "x[0]", "(lambda: x)()", "open(x)", "[x for x in x]"):
        with pytest.raises(ValueError):
            inspect(Formula("Restricted", expression), [-1, 1])


def test_versioned_formula_registry_preserves_catalog_and_prior_versions(tmp_path):
    research = tmp_path / "research.sqlite3"
    formula = Formula("Line", "x+1")
    identifier, version = save_user_formula(research, formula)
    assert version == 1
    assert save_user_formula(research, replace(formula, expression="x+2"), identifier) == (identifier, 2)
    assert save_user_formula(research, formula)[0] != identifier
    archived = {version: formula for key, version, formula in user_formula_versions(research) if key == identifier}
    assert archived[1].expression == "x+1"
    assert archived[2].expression == "x+2"
    catalog = registry(research)
    assert definitions().keys() <= catalog.keys()
    assert catalog[identifier].version == "2"


def test_local_minimizer_and_spline_match_closed_form_quadratic():
    formula = Formula("Quadratic", "(x-1.7)^2+3")
    minimum = minimize(formula, -5, 5)
    assert minimum["x"] == pytest.approx(1.7, abs=1e-6)
    assert minimum["value"] == pytest.approx(3.)
    approximation = spline_preview(formula, -5, 5)
    assert approximation["maximum_sampled_error"] < 1e-12
    assert approximation["derivative"][200] == pytest.approx(-3.4)


@pytest.mark.parametrize("expression, feasible, excluded", [
    ("sqrt((x-1)*(x+2)) + log1p(x) + asin(x/3)", "[1, 3]", "[-4, 1) ∪ (3, 4]"),
    ("where_lt(x,0,log(-x),sqrt(x))", "[-4, 4]", "∅"),
    ("where_lt(x,0,log(-x),log(x))", "[-4, 0) ∪ (0, 4]", "{0}"),
    ("x^(-0.5)", "(0, 4]", "[-4, 0]"),
    ("(x^2-1)/(x-1)", "[-4, 1) ∪ (1, 4]", "{1}"),
    ("1/(x^5-x)", "[-4, -1) ∪ (-1, 0) ∪ (0, 1) ∪ (1, 4]", "{-1, 0, 1}"),
])
def test_exact_real_intervals_include_unsampled_boundaries(expression, feasible, excluded):
    result = inspect(Formula("Domain fixture", expression), [-4, -.7, 2.3, 4])
    assert result["real_domain"] == {"status": "exact", "window": "[-4, 4]", "feasible": feasible,
                                     "excluded": excluded}


def test_periodic_exclusions_remain_exact_and_large_windows_are_bounded():
    result = inspect(Formula("Tangent", "tan(2*x-1)"), [-100000, 0, 100000])
    assert result["real_domain"]["status"] == "exact"
    assert "ImageSet" in result["real_domain"]["excluded"] and "pi" in result["real_domain"]["excluded"]
    irregular = inspect(Formula("Transcendental", "sqrt(sin(x))"), [-4, 0, 4])
    assert irregular["real_domain"]["status"] == "unavailable"
    assert len(irregular["values"]) == 3


def test_registry_preserves_versions_and_only_establishes_safe_equivalence(tmp_path):
    from n_crash.formula_builder import Formula, Parameter, safe_equivalence
    from n_crash.formula_registry import registry_records, save_user_formula, search_registry

    path = tmp_path / "research.sqlite3"
    parameters = (Parameter("a", 0, 3, 2),)
    first = Formula("Exact polynomial", "a*(x+1)^2", parameters=parameters)
    second = Formula("Expanded polynomial", "a*x^2 + 2*a*x + a", parameters=parameters)
    identity, _ = save_user_formula(path, first)
    save_user_formula(path, second, identity)
    entries = registry_records(path)
    matches = search_registry(entries, "polynomial", "User expression")
    assert [item["version"] for item in matches] == [2, 1]
    assert matches[0]["parameter_definitions"] == [{"name": "a", "minimum": 0, "maximum": 3, "value": 2}]
    assert matches[0]["parameter_settings"] == [{"name": "a", "minimum": 0, "maximum": 3, "value": 2,
                                                 "type": "float64", "unit": "declared expression coefficient",
                                                 "default": 2, "lower": 0, "upper": 3, "role": "configured",
                                                 "user_editable": True}]
    assert matches[0]["complexity"] > 0 and matches[0]["provenance"]["structural_sha256"]
    assert safe_equivalence(first, second)["established"]
    assert not safe_equivalence(Formula("Has a hole", "x/x"), Formula("Constant", "1"))["established"]
    assert not safe_equivalence(Formula("Protected", "x/x", mode="protected"),
                                Formula("Constant", "1", mode="protected"))["established"]
