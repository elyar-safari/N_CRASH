from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import json
from sqlite3 import IntegrityError
import sys
from threading import Event

import numpy as np
import pytest
from sklearn.exceptions import ConvergenceWarning
from sklearn.metrics import roc_auc_score

from n_crash import phase2_models, research_models
from n_crash.benchmark_replay import forest_kernel, imputer, logistic_pipeline
from n_crash.model_provenance import numeric_input_identity
from n_crash.phase2 import VERSION, artifact_probabilities, main, run_phase2
from n_crash.phase2_optimizer import read_phase2_optimization
from n_crash.research import read_run, save_run
from n_crash.research_control import ResearchCancelled
from n_crash.research_data import FEATURES, load_rounds, make_features, split_indices, utc_text
from n_crash.storage import connect, initialize


@pytest.fixture
def capture(tmp_path):
    database = tmp_path / "phase2.sqlite3"
    initialize(database)
    epoch = 1_704_067_200_000_000
    stop = epoch + 640 * 8_000_000
    with closing(connect(database)) as db, db:
        session = db.execute("""INSERT INTO capture_sessions(source,started,status)
                                VALUES ('recorded',?,'complete')""", (utc_text(epoch),)).lastrowid
        db.executemany("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                          VALUES (?,?,?,?,?,?,?)""",
                       [(session, str(i), utc_text(start), utc_text(start), utc_text(start + 2_000_000),
                         1.25 if i % 2 else 4., "synthetic optimizer fixture")
                        for i, start in enumerate(range(epoch, stop, 8_000_000))])
    return database, {"recorded_session": session, "cutoff": utc_text(stop), "trials": 3, "time_limit": 1.}


def fingerprint(path):
    return sha256(path.read_bytes()).hexdigest()


def archive_variant(database, original, edit):
    result = deepcopy(original)
    identifier = result.pop("id")
    for key in ("created", "version", "fit_provenance"):
        result.pop(key)
    config = result.pop("configuration")
    edit(result)
    saved = save_run(database, result, config, VERSION)
    assert saved["id"] != identifier
    assert read_run(database, saved["id"]) == saved
    return saved["id"]


def verify_fixture(database, run_id, mode, *, legacy_id=None, replay=None):
    before = fingerprint(database)
    evidence = read_phase2_optimization(database, run_id)
    legacy = read_phase2_optimization(database, legacy_id) if legacy_id else None
    after = fingerprint(database)
    assert before == after
    report = {"mode": mode, "fixture_sha256_before": before, "fixture_sha256_after": after,
              "optimizers": evidence, "legacy": legacy, "independent_replay": replay}
    database.with_name("phase2-optimizer-evidence.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return evidence, legacy


@pytest.mark.parametrize("optimizer", ["bounded", "optuna"])
def test_normal_phase2_archives_fit_and_search_evidence(capture, monkeypatch, capsys, optimizer):
    if optimizer == "optuna":
        pytest.importorskip("optuna")
    database, options = capture
    # Control the deadline so the expected completed search is independent of host speed.
    monkeypatch.setattr(phase2_models, "monotonic", lambda: 0.)
    run = run_phase2(database, optimizer=optimizer, **options)
    assert run["status"] == "completed"

    def downgrade(result):
        del result["optimization"]["receipt"]
        del result["fitted_models"]["classifier_solver"]
        result["adversarial"]["fit_diagnostic"]["fitted"]["extratreesclassifier"]["optimization"]["settings"]["training_rows"] = None

    legacy_id = archive_variant(database, run, downgrade)

    def contradict_search(result):
        result["optimization"]["receipt"]["stopping"]["scopes"]["final_training_search"]["stop_reason"] = "patience"

    def contradict_forest(result):
        forest = result["adversarial"]["fit_diagnostic"]["fitted"]["extratreesclassifier"]
        forest["optimization"]["settings"]["effective"]["random_state"] += 1

    for mutate, message in ((contradict_search, "stopping reason"), (contradict_forest, "forest settings")):
        identifier = archive_variant(database, run, mutate)
        with pytest.raises(ValueError, match=message):
            read_phase2_optimization(database, identifier)
    with closing(connect(database)) as db, pytest.raises(IntegrityError, match="append-only"):
        db.execute("UPDATE research_runs SET digest=digest WHERE id=?", (run["id"],))

    archived = read_run(database, run["id"])
    assert archived["artifact_sha256"] == run["artifact_sha256"]
    assert read_run(database, legacy_id)["artifact_sha256"] == run["artifact_sha256"]
    rounds, _ = load_rounds(database, options["cutoff"], recorded_session=options["recorded_session"])
    groups, _ = split_indices(rounds)
    matrix, _ = make_features(rounds, 2.)
    train, holdout = [np.array(groups[key]) for key in ("train", "holdout")]
    columns = [tuple(FEATURES).index(feature) for feature in archived["artifact"]["features"]]
    classifier = archived["fitted_models"]["classifier_solver"]
    # The existing Phase 2 artifact evaluator promotes capture features to float64.
    inputs = matrix[holdout][:, columns].astype(np.float64)
    replay = logistic_pipeline(classifier, len(columns))(inputs)
    predicted = artifact_probabilities(archived["artifact"], matrix[holdout])
    np.testing.assert_allclose(replay, predicted, rtol=0, atol=1e-12)
    score = [domain[int(.65 * len(domain)):] for domain in (train, holdout)]
    fit = [domain[:int(.65 * len(domain))] for domain in (train, holdout)]
    diagnostic = archived["adversarial"]["fit_diagnostic"]
    forest = diagnostic["fitted"]
    prepare, width = imputer(forest["simpleimputer"], len(FEATURES))
    assert diagnostic["fit_inputs"] == {
        "feature_order": list(FEATURES),
        "prepared_matrix": numeric_input_identity(prepare(matrix[np.concatenate(fit)]).astype(np.float32)),
        "collection_period": numeric_input_identity(np.repeat([0, 1], [len(domain) for domain in fit])),
    }
    restored = forest_kernel(forest["extratreesclassifier"], width)(prepare(matrix[np.concatenate(score)]))
    auc = roc_auc_score(np.repeat([0, 1], [len(domain) for domain in score]), restored)
    assert auc == pytest.approx(archived["adversarial"]["auc"], abs=1e-12)
    report, legacy = verify_fixture(database, run["id"], optimizer, legacy_id=legacy_id,
                                    replay={"classifier_max_difference": float(np.max(np.abs(replay - predicted))),
                                            "forest_auc_max_difference": abs(auc - archived["adversarial"]["auc"])})
    assert report["search"]["stopping"]["status"] == "completed"
    assert report["search"]["stopping"]["scopes"]["final_training_search"]["stop_reason"] == "candidate_limit"
    assert report["classifier"]["stopping"]["status"] == "completed_without_convergence_warning"
    assert report["adversarial_forest"]["stopping"]["status"] == "fixed_round_budget"
    assert not report["adversarial_forest"]["stopping"]["objective_history_available"]
    assert legacy["classifier"]["status"] == "unavailable" and legacy["adversarial_forest"]["status"] == "legacy_partial"
    before = fingerprint(database)
    monkeypatch.setattr(sys, "argv", ["phase2", "--database", str(database), "--optimization-run", run["id"]])
    main()
    assert json.loads(capsys.readouterr().out) == report
    assert fingerprint(database) == before


def test_time_and_solver_budgets_stop_phase2_with_verifiable_evidence(capture, monkeypatch):
    database, options = capture
    now = [0.]
    predict = phase2_models.fit_predict
    factory = research_models.logistic
    monkeypatch.setattr(phase2_models, "monotonic", lambda: now[0])

    def advance(*args, **kwargs):
        values = predict(*args, **kwargs)
        now[0] = 2.
        return values

    def one_iteration(c):
        return factory(c).set_params(logisticregression__max_iter=1)

    monkeypatch.setattr(phase2_models, "fit_predict", advance)
    monkeypatch.setattr(phase2_models, "logistic", one_iteration)
    monkeypatch.setattr(research_models, "logistic", one_iteration)
    with pytest.warns(ConvergenceWarning):
        run = run_phase2(database, **options)
    check, _ = verify_fixture(database, run["id"], "budget_exhausted")
    stopping = check["search"]["stopping"]
    assert stopping["status"] == "time_limit"
    assert stopping["scopes"]["inner_1"]["trials_completed"] == 1
    final = stopping["scopes"]["final_training_search"]
    assert final["stop_reason"] == "time_limit" and final["trials_completed"] == 0
    assert run["optimization"]["chosen_c"] == phase2_models.CANDIDATES[0]
    solver = check["classifier"]["stopping"]
    assert solver["status"] == "iteration_limit" and solver["iterations"] == [1]
    assert solver["convergence_warnings"]


def test_cancelled_search_preserves_completed_and_interrupted_trial_counts(capture, monkeypatch):
    database, options = capture
    cancel = Event()
    predict = phase2_models.fit_predict
    calls = []
    monkeypatch.setattr(phase2_models, "monotonic", lambda: 0.)

    def interrupt(*args, **kwargs):
        values = predict(*args, **kwargs)
        calls.append(1)
        if len(calls) == 3:
            cancel.set()
        return values

    monkeypatch.setattr(phase2_models, "fit_predict", interrupt)
    with pytest.raises(ResearchCancelled) as stopped:
        run_phase2(database, cancel=cancel, **options)
    run_id = stopped.value.run_id
    saved = read_run(database, run_id)
    assert saved["status"] == "cancelled" and saved["optimization"]["chosen_c"] is None
    assert "artifact" not in saved and "fitted_models" not in saved
    assert saved["fit_provenance"]["fitted_state"]["location"] == "optimization"
    evidence, _ = verify_fixture(database, run_id, "cancelled")
    search = evidence["search"]["stopping"]
    assert search["status"] == "cancelled" and search["cancelled_at"] == "inner_1"
    stage, = search["scopes"].values()
    assert stage["trials_completed"] == 1 and stage["interrupted_trial"]["folds_completed"] == 1
    assert len(stage["objectives"]) == 1 and not search["time_limit_reached"]
