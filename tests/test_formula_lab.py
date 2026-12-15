from dataclasses import replace
from importlib.util import find_spec
from threading import Event, Thread
from time import monotonic

import pytest

if not all(find_spec(name) for name in ("numpy", "scipy", "sklearn", "threadpoolctl")):
    pytest.skip("Formula research dependencies are optional.", allow_module_level=True)

import numpy as np

from n_crash.formula_expression import complexity, evaluate, notation, parse
from n_crash.formula_lab import (
    CHECKPOINT, Configuration, Control, FormulaTimeout, NO_FORMULA, VERSION,
    experiment, imputation, latest_formula_run, run_formula_lab, synthetic_rounds,
)
from n_crash.formula_library import COLUMNS, LIBRARY, fit_method, replay_matrix
from n_crash.research import list_runs, read_run, save_run
from n_crash.research_control import ResearchCancelled
from n_crash.research_data import fingerprint, split_indices, utc_text
from n_crash.storage import initialize


def configuration(**settings):
    return replace(Configuration(engine="Native", candidates=34, finalists=3, seconds=60, workers=1,
                                 methods=("Arithmetic mean", "Fourier analysis", "Lognormal distribution fit")),
                   **settings)


def test_operator_grammar_math_and_protection():
    features = np.array([[4., 2.], [9., 0.]])
    columns = ("past", "weight")
    tree = parse("sqrt(past) + div(past, weight) - min(1, abs(-2))", columns)
    result, protected = evaluate(tree, features, columns)
    assert result.tolist() == [3., 3.]
    assert protected.tolist() == [False, True]
    assert complexity(tree) == 13
    assert "sqrt(past)" in notation(tree)
    operation = "cos(0) + sin(0) + log(exp(2)) + max(3, past^2) + sub(past, weight)"
    result, protected = evaluate(parse(operation, columns), features, columns)
    assert result.tolist() == pytest.approx([21., 93.])
    assert not protected.any()
    for forbidden in ("outcome", "lead_1 + past", "__import__('os')", "past[0]", "stats.mean(past)", "1e999"):
        with pytest.raises(ValueError):
            parse(forbidden, columns)
    with pytest.raises(ValueError, match="non-finite"):
        evaluate(parse("past", columns), np.array([[np.nan, 0.]]), columns)
    chained = parse("exp(200) * 100 + pow(0, -1) + log(0)", columns)
    clipped, guarded = evaluate(chained, features, columns)
    assert np.isfinite(clipped).all() and guarded.all()


def test_receipt_cutoffs_session_isolation_and_known_calculations():
    rows = synthetic_rounds("known", 19, 11)
    rows[0] = replace(rows[0], multiplier=2.)
    rows[1] = replace(rows[1], multiplier=8., available=rows[2].start)
    rows[2] = replace(rows[2], multiplier=4.)
    rows[4] = replace(rows[4], session=2)
    matrix, history, times = replay_matrix(rows, 2., lambda: None)
    col = COLUMNS.index
    assert matrix[2, col("arithmetic_8")] == 2.
    assert times[2] == rows[0].available
    assert matrix[3, col("arithmetic_8")] == pytest.approx((2 + 4 + 8) / 3)
    assert matrix[3, col("geometric_8")] == pytest.approx(4.)
    assert matrix[3, col("harmonic_8")] == pytest.approx(3 / (.5 + .125 + .25))
    assert matrix[3, col("variance_8")] == pytest.approx(np.var([2., 8., 4.]))
    assert matrix[3, col("weighted_8")] == pytest.approx((2 + 2 * 8 + 3 * 4) / 6)
    assert matrix[3, col("exponential_8")] == pytest.approx(np.average([2, 8, 4], weights=[.49, .7, 1.]))
    assert np.isnan(history[4]).all()
    assert all(time is None or time < row.start for time, row in zip(times, rows))
    assert np.isfinite(matrix[4, col("hour_sin")])
    with pytest.raises(ValueError, match="infinity"):
        imputation(np.array([[np.inf]]))


def test_final_holdout_cannot_change_search_parameters_calibration_or_imputation():
    rows = synthetic_rounds("known", 19, 540)
    config = configuration()
    boundary = int(.82 * len(rows))
    attacked = rows[:boundary] + [replace(row, multiplier=1e4 + i) for i, row in enumerate(rows[boundary:])]
    trial_a = experiment(rows, config, Control(config.seconds))
    trial_b = experiment(attacked, config, Control(config.seconds))
    assert trial_a["dataset"]["sha256"] != trial_b["dataset"]["sha256"]
    assert trial_a["checkpoint"]["freeze_sha256"] == trial_b["checkpoint"]["freeze_sha256"]
    assert trial_a["checkpoint"]["imputation"] == trial_b["checkpoint"]["imputation"]
    assert trial_a["checkpoint"]["search"] == trial_b["checkpoint"]["search"]
    assert trial_a["checkpoint"]["frozen_candidates"] == trial_b["checkpoint"]["frozen_candidates"]
    assert [row.get("validation") for row in trial_a["candidates"]] == [
        row.get("validation") for row in trial_b["candidates"]]
    assert trial_a["candidates"][1]["holdout"]["metrics"] != trial_b["candidates"][1]["holdout"]["metrics"]
    discovered_only = experiment(rows, config, Control(config.seconds), include_holdout=False)
    assert discovered_only["status"] == "frozen"
    assert discovered_only["holdout_observations"] == []
    assert not any("holdout" in candidate for candidate in discovered_only["candidates"])


def test_synthetic_signal_recovery_and_constant_output():
    config = configuration(methods=Configuration().methods)
    rows = synthetic_rounds("known", 42)
    result = experiment(rows, config, Control(config.seconds))
    by_id = {row["id"]: row for row in result["candidates"]}
    recovered = [by_id[key] for key in result["validated"] if by_id[key]["method"].startswith("Symbolic")]
    assert any("hour_sin" in row["expression"] and "MAE" in row["validated_targets"] for row in recovered)
    assert recovered[0]["holdout"]["point_test"]["ci95"][0] > 0
    constant = next(row for row in result["candidates"] if row["method"] == "Lognormal distribution fit")
    assert constant["holdout"]["numerical"]["constant_raw"]
    assert len(set(constant["holdout"]["raw_outputs"])) == 1
    assert constant["holdout"]["probability_test"]["gain"] == pytest.approx(0)
    assert len(recovered[0]["expanding_replay"]) == 3


@pytest.mark.parametrize("seed", [11, 37, 123])
def test_independent_random_controls_do_not_promote_formulas(seed):
    config = configuration(seed=seed)
    result = experiment(synthetic_rounds("iid", seed), config, Control(config.seconds))
    assert result["message"] == NO_FORMULA
    assert not result["validated"]


@pytest.mark.parametrize("kind", ["ARIMA", "SARIMA", "Markov chain", "Hidden Markov model"])
def test_sequence_models_fit_and_forecast_in_replay(kind):
    if kind == "Hidden Markov model" and not find_spec("hmmlearn"):
        pytest.skip("Optional HMM backend unavailable.")
    rounds = synthetic_rounds("known", 42, 540)
    x, history, _ = replay_matrix(rounds, 2., lambda: None)
    method = next(method for method in LIBRARY if method.name == kind)
    y = np.array([row.multiplier for row in rounds[:300]])
    model = fit_method(method, x[:300], history[:300], y, 42)
    raw, guarded = model.predict(x[300:], history[300:])
    assert len(raw) == len(guarded) == 240
    assert np.isfinite(raw).all() and not guarded.any()
    assert model.parameters


@pytest.mark.parametrize("optimizer", ["Evolutionary symbolic", "Random", "Grid", "Differential evolution",
                                       "Bayesian", "Optuna"])
def test_optimizer_budget(optimizer):
    if optimizer in ("Bayesian", "Optuna") and not find_spec("optuna"):
        pytest.skip("Optional Optuna backend unavailable.")
    config = configuration(optimizer=optimizer, methods=())
    result = experiment(synthetic_rounds("known", 42, 420), config, Control(config.seconds), include_holdout=False)
    search = result["checkpoint"]["search"]
    assert 30 <= search["eligible"] <= search["attempted"] <= config.candidates
    assert len(result["candidates"]) == config.finalists


def test_persist_resume_reproduce_and_preserve_previous_records(tmp_path, monkeypatch):
    from n_crash import formula_lab

    path = tmp_path / "capture.sqlite3"
    initialize(path)
    rows = synthetic_rounds("known", 42, 450)
    monkeypatch.setattr(formula_lab, "load_rounds", lambda *_: (rows, {}))
    config = configuration()
    first = run_formula_lab(path, config)
    assert first["status"] == "completed"
    saved = read_run(path, first["checkpoint_id"])
    assert saved["version"] == CHECKPOINT and saved["stage"] == "frozen"
    assert "holdout_round_ids" not in saved and "raw_outputs" not in str(saved)
    again = run_formula_lab(path, config, resume_id=saved["id"])
    assert first["checkpoint"]["freeze_sha256"] == again["checkpoint"]["freeze_sha256"]
    assert first["candidates"] == again["candidates"]
    assert first["id"] != again["id"]
    assert len(list_runs(path, VERSION)) == 2
    assert latest_formula_run(path)["id"] == again["id"]
    stored = read_run(path, first["id"])
    assert stored["dataset"] == first["dataset"]
    assert stored["holdout_observations"] == first["holdout_observations"] == again["holdout_observations"]
    assert [row["round_id"] for row in stored["holdout_observations"]] == stored["holdout_round_ids"]
    holdout = stored["candidates"][0]["holdout"]
    observed = np.array([row["actual"] for row in stored["holdout_observations"]])
    estimate = np.maximum(1., holdout["raw_outputs"])
    actual_gain = np.mean(np.abs(observed - stored["baseline"]["holdout"]["point"]) - np.abs(observed - estimate))
    assert actual_gain == pytest.approx(holdout["point_test"]["gain"])
    with pytest.raises(ValueError, match="options or dependency"):
        run_formula_lab(path, replace(config, seed=17), resume_id=saved["id"])
    rows[-1] = replace(rows[-1], multiplier=8.)
    with pytest.raises(ValueError, match="cohort changed"):
        run_formula_lab(path, config, resume_id=saved["id"])


def test_original_outcomes_are_recovered_for_legacy_runs_only_on_matching_cohort(tmp_path, monkeypatch):
    from n_crash import formula_lab

    path = tmp_path / "capture.sqlite3"
    initialize(path)
    rounds = synthetic_rounds("known", 42, 450)
    indices = split_indices(rounds)[0]["holdout"]
    cutoff = utc_text(rounds[-1].available)
    legacy = {"dataset": {"cutoff": cutoff, "sha256": fingerprint(rounds), "rounds": len(rounds)},
              "holdout_round_ids": [rounds[index].identifier for index in indices]}
    saved = save_run(path, legacy, {}, VERSION)
    monkeypatch.setattr(formula_lab, "load_rounds", lambda *_: (rounds, {}))
    result = latest_formula_run(path)
    assert result["id"] == saved["id"]
    assert result["holdout_observations"][0]["actual"] == rounds[indices[0]].multiplier
    assert "holdout_observations" not in read_run(path, saved["id"])
    rounds[-1] = replace(rounds[-1], multiplier=100.)
    mismatch = latest_formula_run(path)
    assert "holdout_observations" not in mismatch
    assert "no longer match" in mismatch["comparison_unavailable"]


def test_control_cancels_cooperatively_and_excludes_paused_time():
    paused = Event()
    control = Control(5, lambda _: paused.set())
    control.pause.set()
    worker = Thread(target=control.check)
    worker.start()
    assert paused.wait(2)
    assert worker.is_alive()
    control.pause.clear()
    worker.join(2)
    assert not worker.is_alive() and control.paused > 0
    control.cancel.set()
    with pytest.raises(ResearchCancelled):
        control.check()
    with pytest.raises(FormulaTimeout):
        Control(5, started=monotonic() - 6).check()
