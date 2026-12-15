from contextlib import closing
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json

import numpy as np
import pytest

from n_crash import registry_eval, registry_sequences, sequence_models
from n_crash.datasets import create_dataset, load_dataset
from n_crash.feed_rounds import LIVE
from n_crash.registry_history import groups, open_study
from n_crash.research_data import split_indices, utc_text
from n_crash.storage import connect, initialize, save_message
from n_crash.v4_verification import verify
from tests.test_final_formula_integration import execute
from tests.test_v4_sequence_replay import causal_rounds, reference_hmm


def sequence_fixture(tmp_path):
    capture = tmp_path / "capture.sqlite3"
    research = tmp_path / "research.sqlite3"
    initialize(capture)
    rng = np.random.default_rng(2718)
    logged, regime = .3, 0
    rows = []
    for index, row in enumerate(causal_rounds()):
        if rng.random() < .1:
            regime = 1 - regime
        logged = max(.01, (.18, 1.48)[regime] + .26 * logged + rng.normal(0., (.07, .20)[regime]))
        rows.append(replace(row, identifier=f"feed-{index + 1}", multiplier=float(np.exp(logged))))
    with closing(connect(capture)) as db, db:
        for session in (1, 2):
            first = utc_text(next(row.start for row in rows if row.session == session))
            db.execute("INSERT INTO capture_sessions VALUES (?,'live',?,NULL,'disposable sequence fixture')", (session, first))
            db.execute("INSERT INTO connections VALUES (?,'sequence',NULL,'local',?,NULL)", (session, first))
        for index, row in enumerate(rows, 1):
            started, completed = utc_text(row.start), utc_text(row.crash)
            db.execute("INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence) "
                       "VALUES (?,?,?,?,?,?,?)", (row.session, row.identifier, started, started, completed, row.multiplier, LIVE))
            payload = json.dumps({"type": 1, "target": "OnCrash", "arguments": [{"l": index, "f": row.multiplier}]})
            event = save_message(db, row.session, "sequence", index, utc_text(row.available), "incoming", payload)
            db.execute("INSERT INTO round_events VALUES (?,?,?)", (row.session, row.identifier, event))
    return capture, research, create_dataset(capture, research)


def options(keys, *, features=(), window=None):
    return registry_eval.Configuration(tuple((key, "2" if key == registry_sequences.SWITCHING else "offline-research-2")
                                             for key in keys), evaluation_version=registry_eval.SEQUENCE_VERSION,
                                       feature_groups=features, evaluation_window=window or {})


def reference_checks(archive, research, rounds):
    return registry_eval.references(archive["result"]["calculation"], rounds, 2., lambda: None, research=research)


def test_immutable_hmm_resets_priors_and_excludes_boundary_receipt(tmp_path, monkeypatch):
    pytest.importorskip("hmmlearn")
    capture, path, dataset = sequence_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
    job, archive = execute(path, registry_eval.METHOD, dataset, options((registry_sequences.HMM_KEY,)))
    candidate, = groups(archive)["probability"]["candidates"]
    assert candidate["status"] == "Evaluated", candidate
    _, rounds = load_dataset(path, dataset["id"])
    holdout = split_indices(rounds)[0]["holdout"]
    state = candidate["parameters"]
    np.testing.assert_allclose(candidate["holdout"]["point_estimates"], reference_hmm(state, rounds, holdout),
                               atol=1e-15, rtol=0)
    settings = candidate["convergence"]["optimization"]["settings"]
    assert settings["implementation"] == "scaling" and settings["n_iter"] == 30
    assert verify(path, job)["passed"]
    assert open_study(path, job)[0]["result_sha256"] == archive["result_sha256"]

    def unexpected_fit(*args, **kwargs):
        pytest.fail("Independent Registry replay refitted a sequence estimator.")

    monkeypatch.setattr(sequence_models, "sequence_predictions", unexpected_fit)
    assert all(row["passed"] for row in reference_checks(archive, path, rounds))
    corrupted = deepcopy(archive)
    row, = groups(corrupted)["probability"]["candidates"]
    row["holdout"]["point_estimates"][0] += .01
    assert any(not item["passed"] for item in reference_checks(corrupted, path, rounds)
               if "numerical reconstruction" in item["check"])
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_switching_keeps_sparse_holdout_and_receipt_of_actual_fit_inputs(tmp_path):
    from n_crash.istanbul import istanbul

    capture, path, dataset = sequence_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
    _, rounds = load_dataset(path, dataset["id"])
    window = {"timestamp": "completion", "clock": istanbul(utc_text(rounds[370].start)).strftime("%H:%M:%S"),
              "tolerance_seconds": 360}
    job, archive = execute(path, registry_eval.METHOD, dataset, options((registry_sequences.SWITCHING,),
                           features=("multipliers",), window=window))
    group = groups(archive)["multiplier"]
    candidate, = group["candidates"]
    assert candidate["status"] == "Evaluated", candidate
    assert len(group["holdout_round_ids"]) < len(split_indices(rounds)[0]["holdout"])
    first_new_session = group["holdout_round_ids"].index(rounds[370].identifier)
    assert candidate["holdout"]["point_estimates"][first_new_session] is None
    assert candidate["holdout"]["protection_flags"][first_new_session] is None
    optimizer = candidate["convergence"]["optimization"]
    assert optimizer["settings"]["method"] == "bfgs" and optimizer["stopping"]["warnflag"] == 0
    assert optimizer["stopping"]["iterations"] is None
    proof = verify(path, job)
    assert proof["passed"], [row for row in proof["references"] if not row["passed"]]
    _, entire = execute(path, registry_eval.METHOD, dataset, options((registry_sequences.SWITCHING,),
                        features=("multipliers",)))
    full_group = groups(entire)["multiplier"]
    other, = full_group["candidates"]
    assert candidate["parameter_sha256"] == other["parameter_sha256"]
    assert optimizer == other["convergence"]["optimization"]
    assert candidate["training_inputs"]["training_windows"] == other["training_inputs"]["training_windows"]
    full = dict(zip(full_group["holdout_round_ids"], other["holdout"]["point_estimates"], strict=True))
    assert candidate["holdout"]["point_estimates"] == [full[identity] for identity in group["holdout_round_ids"]]
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_incompatible_typed_groups_and_switching_iteration_budget_are_reported(tmp_path, monkeypatch):
    from n_crash import adaptive_time

    capture, path, dataset = sequence_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
    _, archive = execute(path, registry_eval.METHOD, dataset, options((registry_sequences.HMM_KEY,
                         registry_sequences.SWITCHING), features=("calendar",)))
    assert all(row["status"] == "Unavailable" for group in groups(archive).values() for row in group["candidates"])
    original = adaptive_time.switching
    monkeypatch.setattr(adaptive_time, "switching", lambda history, target: original(history, target, maxiter=1))
    job, archive = execute(path, registry_eval.METHOD, dataset, options((registry_sequences.SWITCHING,),
                           features=("multipliers",)))
    row, = groups(archive)["multiplier"]["candidates"]
    optimization = row["convergence"]["optimization"]
    assert row["status"] == "Unavailable" and "holdout" not in row
    assert optimization["settings"]["maxiter"] == 1
    assert optimization["stopping"]["status"] == "iteration_limit"
    assert not verify(path, job)["passed"]
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_cpu_neural_models_restore_the_archived_fit_without_refitting(tmp_path, monkeypatch):
    sequence_models.enable_optional_runtime()
    pytest.importorskip("torch")
    capture, path, dataset = sequence_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
    keys = tuple(key for key, name in registry_sequences.MODELS.items() if name in sequence_models.NEURAL_MODELS)
    job, archive = execute(path, registry_eval.METHOD, dataset, options(keys, features=("calendar", "round")))
    candidates = groups(archive)["probability"]["candidates"]
    for row in candidates:
        assert row["status"] == "Evaluated", row["reason"]
        run = row["convergence"]["optimization"]
        assert run["settings"]["device"] == "cpu"
        assert run["stopping"]["status"] == "fixed_epoch_budget" and len(run["stopping"]["epoch_losses"]) == 4
    proof = verify(path, job)
    assert proof["passed"], [row for row in proof["references"] if not row["passed"]]
    _, rounds = load_dataset(path, dataset["id"])

    def unexpected_training(*args, **kwargs):
        pytest.fail("Archived neural replay retrained the network.")

    monkeypatch.setattr(sequence_models, "neural_predictions", unexpected_training)
    checks = reference_checks(archive, path, rounds)
    replayed = [row for row in checks if "numerical reconstruction" in row["check"]]
    assert len(replayed) == len(keys) and all(row["maximum_prediction_difference"] == 0 for row in replayed)
    assert all(row["passed"] for row in checks)
    assert sha256(capture.read_bytes()).hexdigest() == before
