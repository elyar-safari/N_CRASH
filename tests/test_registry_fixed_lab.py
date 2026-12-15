from copy import deepcopy
from hashlib import sha256

from n_crash import formula_library, registry_eval, registry_lab_fixed, registry_rolling
from n_crash.datasets import load_dataset
from n_crash.model_provenance import state_digest
from n_crash.v4_verification import verify
from tests.test_final_formula_integration import execute
from tests.test_registry_calendar import calendar_fixture
from tests.test_registry_tail_means import candidates, scoring_window


def configuration(models=tuple(registry_lab_fixed.METHODS), *, window=None, features=("multipliers", "calendar")):
    return registry_eval.Configuration(tuple((key, "1") for key in models), feature_groups=features,
                                       evaluation_version=registry_eval.FIXED_LAB_VERSION, evaluation_window=window or {})


def test_fixed_lab_uses_registered_coordinates_and_independently_replays_fit(tmp_path):
    capture, path, dataset = calendar_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
    identifier, full = execute(path, registry_eval.METHOD, dataset, configuration())
    window_id, filtered = execute(path, registry_eval.METHOD, dataset, configuration(window=scoring_window()))
    for key, row in candidates(filtered).items():
        original = candidates(full)[key]
        assert row["status"] == "Evaluated", row["reason"]
        assert row["feature_groups"] == list(registry_lab_fixed.required_groups(key))
        assert row["parameter_sha256"] == original["parameter_sha256"]
        assert row["training_inputs"]["prepared_training"] == original["training_inputs"]["prepared_training"]
        assert row["holdout"]["metrics"]["rounds"] == 26
        assert original["holdout"]["metrics"]["rounds"] == 200
        assert row["convergence"]["optimization"]["stopping"]["state_sha256"] == row["parameter_sha256"]
    for job in (identifier, window_id):
        result = verify(path, job)
        assert result["passed"], [check for check in result["references"] if not check["passed"]]
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_fixed_lab_reference_catches_forged_preprocessing_and_fitted_parameters(tmp_path, monkeypatch):
    _, path, dataset = calendar_fixture(tmp_path)
    _, fitted = execute(path, registry_eval.METHOD, dataset, configuration(window=scoring_window()))
    _, rounds = load_dataset(path, dataset["id"])

    def forbidden(*args, **kwargs):
        raise AssertionError("Reconstruction must have independent coordinates and estimator checks.")

    monkeypatch.setattr(formula_library, "replay_matrix", forbidden)
    monkeypatch.setattr(formula_library, "linear_formula", forbidden)

    def checks(archive):
        return registry_eval.references(archive["result"]["calculation"], rounds, 2., lambda: None, research=path)

    assert all(item["passed"] for item in checks(fitted))
    altered = deepcopy(fitted)
    rows = candidates(altered)
    rows["model:Fourier analysis"]["training_inputs"]["prepared_holdout"]["values_sha256"] = "0" * 64
    trend = rows["model:Exponential regression"]
    trend["parameters"]["coefficients"][0] += .1
    trend["parameter_sha256"] = state_digest(trend["parameters"])
    assert {"Fourier analysis independent numerical reconstruction", "Exponential regression frozen optimizer and fit state"} <= {
        item["check"] for item in checks(altered) if not item["passed"]}


def test_fixed_coordinate_jobs_support_prior_windows_and_require_calendar_for_fourier(tmp_path):
    _, path, dataset = calendar_fixture(tmp_path)
    selected = (registry_lab_fixed.FOURIER, registry_lab_fixed.LIKELIHOOD, registry_rolling.ARITHMETIC)
    job, archive = execute(path, registry_eval.METHOD, dataset, configuration(selected, features=("multipliers",)))
    rows = candidates(archive)
    assert rows[registry_lab_fixed.FOURIER]["status"] == "Unavailable"
    assert all(rows[key]["status"] == "Evaluated" for key in selected[1:])
    assert verify(path, job)["passed"]
