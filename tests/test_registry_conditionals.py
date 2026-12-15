from copy import deepcopy
from hashlib import sha256

import numpy as np

from n_crash import formula_library, registry_conditionals, registry_eval, registry_point_sequences
from n_crash.datasets import load_dataset
from n_crash.model_provenance import state_digest
from n_crash.optimizer_evidence import receipt
from n_crash.registry_history import groups, open_study
from n_crash.research_data import Round, microseconds, split_indices
from n_crash.v4_verification import verify
from tests.test_final_formula_integration import execute
from tests.test_registry_calendar import calendar_fixture
from tests.test_registry_calendar_level import scoring_window


def configuration(*, window=None, features=("multipliers",), threshold=2., version=registry_eval.CONDITIONAL_VERSION):
    return registry_eval.Configuration(tuple((key, "1") for key in registry_conditionals.MODELS), threshold=threshold,
                                       evaluation_version=version, feature_groups=features, evaluation_window=window or {})


def records(archive):
    return {row["method"]: row for row in groups(archive)["multiplier"]["candidates"]}


def test_conditional_fits_and_holdout_replay_on_immutable_fixtures(tmp_path):
    capture, path, dataset = calendar_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
    window_job, archived = execute(path, registry_eval.METHOD, dataset, configuration(window=scoring_window()))
    full_job, full = execute(path, registry_eval.METHOD, dataset, configuration(threshold=3.7))
    _, rounds = load_dataset(path, dataset["id"])
    subset = groups(archived)["multiplier"]["holdout_round_ids"]
    full_group = groups(full)["multiplier"]
    full_ids = full_group["holdout_round_ids"]
    assert len(subset) == 8 and len(full_ids) == 200
    assert not set(subset).intersection(rounds[i].identifier for i in split_indices(rounds)[0]["train"])
    full_rows = records(full)
    for name, row in records(archived).items():
        assert row["status"] == "Evaluated", row["reason"]
        assert row["feature_contract"]["version"] == registry_conditionals.CONTRACT_VERSION
        baseline = full_rows[name]
        assert row["parameter_sha256"] == baseline["parameter_sha256"]
        assert row["convergence"] == baseline["convergence"]
        inputs = row["training_inputs"]
        assert inputs["train"] == baseline["training_inputs"]["train"]
        estimates = dict(zip(full_ids, baseline["holdout"]["point_estimates"], strict=True))
        assert row["holdout"]["point_estimates"] == [estimates[key] for key in subset]
        assert row["holdout"]["metrics"]["rounds"] == 6
        fit = row["convergence"]["optimization"]
        assert fit["stopping"]["status"] == "closed_form_group_statistics"
        if name == "Markov chain":
            assert inputs["train"]["shape"] == [608, 1]
            assert row["parameters"]["buckets"] == [2, 5, 10]
            assert row["parameters"]["conditional_medians"][-1] is None
            assert baseline["holdout"]["metrics"]["rounds"] == 110
            np.testing.assert_allclose(np.sum(row["parameters"]["transition"], axis=1), 1.)
        else:
            assert inputs["train"]["shape"] == [608, 3]
            assert fit["settings"]["threshold"] == 2.
            assert sum(row["parameters"]["counts"]) == fit["settings"]["matched_rows"]
            assert baseline["holdout"]["metrics"]["rounds"] == 198
    for job in (window_job, full_job):
        proof = verify(path, job)
        assert proof["passed"], [item for item in proof["references"] if not item["passed"]]
        assert len([item for item in proof["references"] if "frozen group state" in item["check"] and item["passed"]]) == 2
    assert open_study(path, window_job)[0]["result_sha256"] == archived["result_sha256"]
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_groups_handle_fixed_thresholds_strict_receipts_and_session_resets():
    markov = registry_conditionals.MODELS["model:Markov chain"]
    streak = registry_conditionals.MODELS["model:Streak-conditioned median"]
    assert [registry_conditionals.group_for(markov, np.log([value])) for value in (1.5, 2., 5., 10., 10.1)] == [0, 0, 1, 2, 3]
    start = microseconds("2025-06-01T06:00:00+00:00")
    rows = []
    for index, value in enumerate((1.5, 1.2, 2., 1.5, 1.4, 1.3, 1.7)):
        stamp = start + index * 12_000_000
        available = stamp + (12_000_000 if index == 0 else 2_000_000)
        rows.append(Round(f"feed-{index}", stamp, stamp + 1_000_000, available, value, 1 if index < 5 else 2))
    history = registry_point_sequences.reference_history(rows, lambda: None)
    np.testing.assert_array_equal(history, registry_point_sequences.fit_history(rows, 2., lambda: None))
    assert [registry_conditionals.group_for(streak, past) for past in history] == [None, None, 2, 0, 1, None, 1]


def test_independent_group_replay_detects_resealed_states_inputs_and_predictions(tmp_path, monkeypatch):
    _, path, dataset = calendar_fixture(tmp_path)
    _, archive = execute(path, registry_eval.METHOD, dataset, configuration(window=scoring_window()))
    _, rounds = load_dataset(path, dataset["id"])

    def unexpected_fit(*args, **kwargs):
        raise AssertionError("Independent replay called the production grouping fitter or feature builder.")

    monkeypatch.setattr(formula_library, "fit_method", unexpected_fit)
    monkeypatch.setattr(formula_library, "replay_matrix", unexpected_fit)
    monkeypatch.setattr(formula_library, "streak_bucket", unexpected_fit)

    def check(result):
        return registry_eval.references(result["result"]["calculation"], rounds, 2., lambda: None, research=path)

    assert all(item["passed"] for item in check(archive))
    changed = deepcopy(archive)
    candidates = records(changed)
    markov = candidates["Markov chain"]
    markov["parameters"]["transition"][0] = [.25] * 4
    markov["parameter_sha256"] = state_digest(markov["parameters"])
    optimizer = markov["convergence"]["optimization"]
    stopping = dict(optimizer["stopping"], state_sha256=markov["parameter_sha256"])
    markov["convergence"]["optimization"] = receipt(optimizer["kind"], optimizer["settings"], stopping)
    streak = candidates["Streak-conditioned median"]
    optimizer = streak["convergence"]["optimization"]
    optimizer["settings"]["transformed_fit_inputs"]["prior_groups"]["values_sha256"] = "0" * 64
    streak["convergence"]["optimization"] = receipt(optimizer["kind"], optimizer["settings"], optimizer["stopping"])
    points = streak["holdout"]["point_estimates"]
    index = next(i for i, value in enumerate(points) if value is not None)
    points[index] += .2
    failures = {item["check"] for item in check(changed) if not item["passed"]}
    assert {"Markov chain frozen group state and training inputs",
            "Streak-conditioned median frozen group state and training inputs",
            "Streak-conditioned median independent numerical reconstruction"} <= failures


def test_conditional_group_compatibility_and_v10_replay(tmp_path):
    _, path, dataset = calendar_fixture(tmp_path)
    _, rejected = execute(path, registry_eval.METHOD, dataset, configuration(features=("calendar",)))
    assert all(row["status"] == "Unavailable" and "requires Prior multipliers" in row["reason"]
               for row in records(rejected).values())
    _, earlier = execute(path, registry_eval.METHOD, dataset, configuration(version=registry_eval.CALENDAR_LEVEL_VERSION))
    assert all(row["status"] == "Unavailable" and "original fixed input" in row["reason"]
               for row in records(earlier).values())


def test_constant_fixture_rejects_single_markov_bucket_and_keeps_streak_scores(tmp_path):
    capture, path, dataset = calendar_fixture(tmp_path, constant_multiplier=2.)
    before = sha256(capture.read_bytes()).hexdigest()
    job, archive = execute(path, registry_eval.METHOD, dataset, configuration())
    markov, streak = (records(archive)[name] for name in ("Markov chain", "Streak-conditioned median"))
    assert markov["status"] == "Unavailable" and "Fewer than two occupied outcome states" in markov["reason"]
    assert streak["parameters"]["group_medians"] == [2., None, None, None]
    assert streak["holdout"]["metrics"]["rounds"] == 198
    assert verify(path, job)["passed"]
    assert sha256(capture.read_bytes()).hexdigest() == before
