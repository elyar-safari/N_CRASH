from concurrent.futures import Future
from contextlib import closing
from dataclasses import replace
import json
import sqlite3
from types import SimpleNamespace

import numpy as np
import pytest

from n_crash.adaptive_time import TIME_COLUMNS, TIME_LIBRARY, fit_time_method
from n_crash.diagnostics import Timings, calculation_failure
from n_crash.exporting import sanitized_record
from n_crash.forecast_records import read_evaluation_records
from n_crash.formula_catalog import replay_quick_formulas
from n_crash.formula_expression import compare_expressions, parse, structural_hash
from n_crash.formula_lab import Configuration, Control, experiment, synthetic_rounds
from n_crash.formula_reference import spline_reference, verify_preview
from n_crash.formula_registry import definitions, historical_method
from n_crash.live_formula_models import LiveModels, SOURCE_VERSIONS
from n_crash.point_tolerance import matched_replay, point_metrics
from n_crash.research_data import Round, microseconds
from n_crash.storage import connect, initialize
from n_crash.temporal_diagnostics import weekly_report


def test_safe_symbolic_identity_distinguishes_polynomial_and_protected_domains():
    probes = np.array([[-3.], [0.], [.0002], [1.], [5.]])
    columns = ("x",)
    first = parse("x*(2+3)", columns)
    second = parse("5*x", columns)
    assert structural_hash(first) == structural_hash(second)
    result = compare_expressions(parse("x+x", columns), parse("2*x", columns), probes, columns)
    assert not result["structural_match"]
    assert result["algebraic_polynomial_equality"] and result["finite_domain_agreement"]
    result = compare_expressions(parse("div(x,0.0002)", columns, gplearn=True),
                                 parse("x/0.0002", columns), probes, columns)
    assert not result["structural_match"] and not result["finite_domain_agreement"]
    assert result["algebraic_polynomial_equality"] is None


def test_registry_and_legacy_probability_provenance_are_versioned(tmp_path):
    registry = definitions()
    assert len(registry) >= 60 and all(entry.implementation for entry in registry.values())
    assert historical_method("  Historical MEDIAN ").baseline
    assert historical_method("Unmapped  Model").key == historical_method(" unmapped model ").key
    path = tmp_path / "fixture.sqlite3"
    initialize(path)
    with closing(connect(path)) as db, db:
        db.execute("INSERT INTO capture_sessions VALUES (1,'recorded','synthetic',NULL,'ended')")
        db.execute("""INSERT INTO round_forecasts(session_id,round_id,created,threshold,probability,method,
                        trained_rounds,estimated_multiplier,baseline_multiplier,multiplier_method)
                      VALUES(1,'sample','2026-01-01T00:00:00+00:00',7,.25,'Historical frequency',
                             40,2.5,2.5,'Unknown archived calculation')""")
    record, = read_evaluation_records(path)
    assert record["kind"] == "legacy-estimate" and record["formula_key"].startswith("legacy:point:")
    assert record["probability"]["formula_key"] == "probability:historical-frequency"
    assert record["provenance"]["training"] == "not independently established"


def test_weekly_report_uses_istanbul_iso_week_and_explicit_missing_dates():
    starts = [microseconds(value) for value in ("2020-12-31T22:00:00+00:00", "2021-01-03T21:00:00+00:00",
                                                "2021-01-10T21:00:00+00:00")]
    rounds = [Round(str(i), start, start+1, start+2, score) for i, (start, score) in
              enumerate(zip(starts, [2, 6, 10]))]
    view = weekly_report(rounds)
    assert [week["week"] for week in view["weeks"]] == ["2020-W53", "2021-W01", "2021-W02"]
    assert view["weeks"][0]["weekdays"][4]["median"] == 2
    assert view["weeks"][1]["median_change"] == 4
    assert view["weeks"][1]["weekdays"][0]["five_interval"][1] == 1
    assert view["days_without_observations"] == 8


def test_spline_archive_reproduces_piecewise_evaluation_and_boundary_extrapolation():
    method = next(method for method in TIME_LIBRARY if method.kind == "splines")
    columns = [TIME_COLUMNS.index(name) for name in method.features]
    samples = np.linspace(-1, 1, 120)
    x = np.zeros((len(samples), len(TIME_COLUMNS)))
    x[:, columns] = samples[:, None] * np.linspace(1., 2., len(columns))
    expected = np.exp(.8 + .15*samples + .15*np.maximum(samples, 0)**2)
    fit = fit_time_method(method, x, np.empty((len(x), 0)), expected)
    test = np.r_[x[:1]*100, x[::13], x[-1:]*100]
    values, _ = fit.predict(test, np.empty((len(test), 0)))
    verification = spline_reference(test[:, columns], fit.parameters)
    np.testing.assert_allclose(verification, values, rtol=1e-12)
    assert verification[0] == pytest.approx(verification[1])
    poisoned = dict(fit.parameters, intercept=fit.parameters["intercept"] + 1)
    assert not np.allclose(spline_reference(test[:, columns], poisoned), values)


def test_desktop_reference_rejects_changed_cutoff_values_and_duplicate_rounds():
    rounds = synthetic_rounds("known", 4, 60)
    scores = replay_quick_formulas(rounds, lambda: None)
    assert verify_preview(rounds, scores, lambda: None)["rows_checked"] == 60
    scores[-1, 0] = 9000
    with pytest.raises(ValueError, match="independent"):
        verify_preview(rounds, scores, lambda: None)
    with pytest.raises(ValueError, match="duplicate"):
        verify_preview([rounds[0], *rounds[:-1]], scores, lambda: None)


def test_invalid_estimator_keeps_other_candidates_and_never_exports_exception_text(monkeypatch):
    from n_crash import formula_lab

    name = "Arithmetic mean"
    fit = formula_lab.fit_method

    def inject(method, *args):
        if method.name == name:
            raise KeyError("private-canary-unexpected-estimator")
        return fit(method, *args)

    monkeypatch.setattr(formula_lab, "fit_method", inject)
    config = Configuration(methods=(name, "Geometric mean"), candidates=30, finalists=1, seconds=75)
    result = experiment(synthetic_rounds("known", 57, 440), config, Control(config.seconds))
    failed = next(row for row in result["candidates"] if row["method"] == name)
    assert failed["status"] == "Unavailable"
    assert "private-canary" not in json.dumps(result)
    assert any(row.get("holdout") for row in result["candidates"] if row["method"] == "Geometric mean")
    record = {"holdout_observations": [{"round_id": "a", "actual": 2}],
              "candidates": [{"id": "bad", "status": "Invalid", "holdout": {"point_estimates": [3]}}]}
    assert matched_replay(record) == ((), {})


def test_fitted_bank_drops_worker_result_if_causal_context_changes(tmp_path):
    models = LiveModels(tmp_path / "fixture.sqlite3")
    row = Round("x", 0, 1, 2, 4.)
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE research_runs(id,digest,model_version,created,cutoff)")
        models.pending_bindings = (None,) * len(SOURCE_VERSIONS)
        models.future = Future()
        models.future.set_result(SimpleNamespace(fit_context=(row,), cutoff=3))
        try:
            models.refresh(db, {"x": replace(row, available=4)}, ((row.start, "x"),), 2, 10)
            assert models.bank is None
        finally:
            models.close()


def test_canaries_are_removed_from_unknown_hosts_keys_and_exception_text():
    canary = "privateCanary957"
    row = {"url": f"https://{canary}.invalid/path", "frame": canary, "event": canary,
           "parsed": json.dumps({canary: 123, "target": canary, "score": 3}),
           "payload": "not json: " + canary}
    assert canary.casefold() not in json.dumps(sanitized_record(row)).casefold()
    assert canary not in calculation_failure(ValueError(canary)).detail
    timings = Timings()
    timings.queue("desktop", 1)
    with pytest.raises(ValueError):
        with timings.measure("query"):
            raise ValueError(canary)
    assert timings.snapshot()["timings"]["query"]["samples"] == 1
    assert canary not in json.dumps(timings.snapshot())


def test_manual_absolute_and_relative_threshold_examples():
    reference = point_metrics([2, 4, 8], [2.05, 4.40, 9.0], unit="absolute", limit=.05)
    assert reference["within_selected_pct"] == pytest.approx(100/3)
    assert reference["absolute_pct"]["1.0"] == 100
    relative = point_metrics([2, 4, 8], [2.05, 4.40, 9.0], unit="relative", limit=10)
    assert relative["within_selected_pct"] == pytest.approx(200/3)


def test_single_class_classifier_never_reports_a_baseline_as_a_fitted_model():
    from n_crash.diagnostics import InsufficientData
    from n_crash.research_models import benchmark, fit_predict, logistic

    with pytest.raises(InsufficientData):
        fit_predict(logistic, np.zeros((4, 1)), np.zeros(4, dtype=bool), [0, 1, 2], [3])
    outcomes = [replace(row, multiplier=1.1) for row in synthetic_rounds("known", 57, 320)]
    result = benchmark(outcomes, 2.)
    assert result["failure_code"] == "insufficient-data"
    assert result["statistical_baseline"]["method"] == "Historical frequency"
    assert "models" not in result
