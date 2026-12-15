from copy import deepcopy
from hashlib import sha256
from math import log
from time import sleep

import pytest

from n_crash import experiments, formula_library, registry_eval, registry_point_sequences
from n_crash.datasets import load_dataset
from n_crash.istanbul import istanbul
from n_crash.optimizer_evidence import receipt
from n_crash.registry_history import groups, open_study
from n_crash.research_data import split_indices, utc_text
from n_crash.v4_verification import verify
from tests.test_final_formula_integration import execute
from tests.test_registry_sequence_contracts import sequence_fixture


def configuration(keys=None, *, groups=("multipliers",), window=None, version=registry_eval.POINT_SEQUENCE_VERSION):
    return registry_eval.Configuration(tuple((key, "1") for key in (keys or registry_point_sequences.MODELS)),
                                       evaluation_version=version, feature_groups=groups, evaluation_window=window or {})


def records(archive):
    return {row["method"]: row for row in groups(archive)["multiplier"]["candidates"]}


def window_at(rounds, position):
    instant = istanbul(utc_text(rounds[position].start)).strftime("%H:%M:%S")
    return {"timestamp": "completion", "clock": instant, "tolerance_seconds": 360}


def test_point_models_replay_immutable_window_with_fixed_training_and_optimizer_receipts(tmp_path):
    pytest.importorskip("hmmlearn")
    capture, path, dataset = sequence_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
    _, rounds = load_dataset(path, dataset["id"])
    assert rounds[386].available == rounds[387].start
    released = registry_point_sequences.reference_history(rounds, lambda: None)
    assert released[387, -1] == pytest.approx(log(rounds[385].multiplier))
    assert released[388, -2] == pytest.approx(log(rounds[386].multiplier))
    job, archive = execute(path, registry_eval.METHOD, dataset, configuration(window=window_at(rounds, 370)))
    _, entire = execute(path, registry_eval.METHOD, dataset, configuration())
    subset = groups(archive)["multiplier"]["holdout_round_ids"]
    full = groups(entire)["multiplier"]["holdout_round_ids"]
    assert 2 < len(subset) < len(full) == len(split_indices(rounds)[0]["holdout"])
    assert not set(subset).intersection(rounds[i].identifier for i in split_indices(rounds)[0]["train"])
    reset = subset.index(rounds[370].identifier)
    previous = records(entire)
    for model, row in records(archive).items():
        assert row["status"] == "Evaluated", row["reason"]
        assert row["feature_contract"]["version"] == registry_point_sequences.CONTRACT_VERSION
        assert row["parameter_sha256"] == previous[model]["parameter_sha256"]
        opt = row["convergence"]["optimization"]
        assert opt == previous[model]["convergence"]["optimization"]
        actual = row["holdout"]["point_estimates"]
        assert actual[reset] is None and row["holdout"]["protection_flags"][reset] is None
        other = dict(zip(full, previous[model]["holdout"]["point_estimates"], strict=True))
        assert actual == [other[identity] for identity in subset]
        assert row["training_inputs"]["fit_arrays"] == opt["settings"]["transformed_fit_inputs"]
        if model in ("ARIMA", "SARIMA"):
            assert opt["settings"]["seasonal_period"] == (8 if model == "SARIMA" else 0)
            assert opt["stopping"]["final_cost"] < opt["stopping"]["initial_cost"]
            assert actual[reset + 11] is None and actual[reset + 12] is not None
        else:
            assert opt["settings"]["segment_length"] == 2 and opt["stopping"]["status"] == "tolerance_met"
            assert actual[reset + 1] is not None
    proof = verify(path, job)
    assert proof["passed"], [row for row in proof["references"] if not row["passed"]]
    assert len([row for row in proof["references"] if "optimizer evidence" in row["check"] and row["passed"]]) == 3
    assert open_study(path, job)[0]["result_sha256"] == archive["result_sha256"]
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_point_references_detect_receipt_and_holdout_tampering_without_fitting(tmp_path, monkeypatch):
    pytest.importorskip("hmmlearn")
    capture, path, dataset = sequence_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
    _, archive = execute(path, registry_eval.METHOD, dataset, configuration())
    _, rounds = load_dataset(path, dataset["id"])

    def unexpected_fit(*args, **kwargs):
        pytest.fail("Independent replay attempted to refit a point sequence model.")

    monkeypatch.setattr(formula_library, "fit_method", unexpected_fit)

    def check(result):
        return registry_eval.references(result["result"]["calculation"], rounds, 2., lambda: None, research=path)

    assert all(row["passed"] for row in check(archive))
    tampered = deepcopy(archive)
    rows = records(tampered)
    arima = rows["ARIMA"]["convergence"]
    opt = arima["optimization"]
    wrong_cost = opt["stopping"]["final_cost"] * .95
    arima["optimization"] = receipt(opt["kind"], opt["settings"], dict(opt["stopping"], final_cost=wrong_cost))
    hmm = rows["Hidden Markov model"]["convergence"]
    opt = hmm["optimization"]
    opt["settings"]["transformed_fit_inputs"]["packed_symbols"]["values_sha256"] = "0" * 64
    hmm["optimization"] = receipt(opt["kind"], opt["settings"], opt["stopping"])
    rows["SARIMA"]["holdout"]["point_estimates"][0] += .25
    failures = {row["check"] for row in check(tampered) if not row["passed"]}
    assert {"ARIMA optimizer evidence and transformed training inputs",
            "Hidden Markov model optimizer evidence and transformed training inputs",
            "SARIMA independent numerical reconstruction"} <= failures
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_budget_exhaustion_preserves_point_optimizer_receipts_without_scoring(tmp_path, monkeypatch):
    pytest.importorskip("hmmlearn")
    capture, path, dataset = sequence_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
    original = formula_library.arima_fit

    def bounded(history, y, period, *, diagnostics=None):
        return original(history, y, period, diagnostics=diagnostics, max_evaluations=1)

    monkeypatch.setattr(formula_library, "arima_fit", bounded)
    monkeypatch.setitem(formula_library.POINT_HMM_OPTIONS, "n_iter", 1)
    job, archive = execute(path, registry_eval.METHOD, dataset, configuration())
    for model, row in records(archive).items():
        assert row["status"] == "Unavailable" and "holdout" not in row
        opt = row["convergence"]["optimization"]
        assert opt["settings"]["transformed_fit_inputs"]
        if model == "Hidden Markov model":
            assert opt["stopping"]["status"] == "iteration_limit" and opt["stopping"]["state_sha256"] is None
        else:
            assert opt["stopping"]["status"] == "evaluation_limit" and opt["stopping"]["evaluations"] == 1
    assert not verify(path, job)["passed"]
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_point_hmm_worker_cancels_at_the_first_completed_em_iteration(tmp_path, monkeypatch):
    pytest.importorskip("hmmlearn")
    from hmmlearn.hmm import CategoricalHMM

    capture, path, dataset = sequence_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
    config = configuration(("model:Hidden Markov model",))
    job = experiments.create(path, "Cancel point HMM", registry_eval.METHOD, dataset=dataset["id"], config=config)
    experiments.request(path, job, "queued")
    native_mstep = CategoricalHMM._do_mstep
    completed_iterations = []

    def request_cancel(model, statistics):
        native_mstep(model, statistics)
        completed_iterations.append(model.monitor_.iter + 1)
        if len(completed_iterations) == 1:
            experiments.request(path, job, "cancelling")
            sleep(.45)  # Allow the worker's normal database polling interval to elapse.

    monkeypatch.setattr(CategoricalHMM, "_do_mstep", request_cancel)
    assert experiments.run_one(path) == job
    result = experiments.read(path, job)
    assert completed_iterations == [1]
    assert result["experiment"]["state"] == "cancelled" and result["result"] is None
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_calendar_groups_are_incompatible_and_v5_keeps_original_contract(tmp_path):
    _, path, dataset = sequence_fixture(tmp_path)
    _, rejected = execute(path, registry_eval.METHOD, dataset, configuration(groups=("calendar", "multipliers")))
    assert all(row["status"] == "Unavailable" and "Prior multipliers alone" in row["reason"]
               for row in records(rejected).values())
    _, earlier = execute(path, registry_eval.METHOD, dataset, configuration(version=registry_eval.SEQUENCE_VERSION))
    assert all(row["status"] == "Unavailable" and "original fixed input" in row["reason"]
               for row in records(earlier).values())
