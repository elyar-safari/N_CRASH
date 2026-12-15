from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("sklearn")

from n_crash.benchmark_features import export_training_features
from n_crash.feature_store import materialize
from n_crash.phase2 import VERSION, artifact_probabilities, hash_json, report_text, run_phase2
from n_crash.phase2_models import adversarial_report, explain_model, tune
from n_crash.phase2_statistics import bayesian_gain, conditional_information, conformal_metrics
from n_crash.replay import ReplayClock, load_events, simulate
from n_crash.research import latest_result, list_runs, read_run
from n_crash.research_data import FEATURES, Round, utc_text
from n_crash.research_models import logistic
from n_crash.scientific_verification import STABILITY_CHECKS, classify, compare_reports
from n_crash.storage import connect, initialize, save_message


def test_replay_preserves_receipt_order_and_delays_visibility(tmp_path):
    database = tmp_path / "replay.sqlite3"
    initialize(database)
    at = "2026-11-25T14:00:00.000000+00:00"
    with closing(connect(database)) as db, db:
        session = db.execute("INSERT INTO capture_sessions(source,started,status) VALUES ('live',?,'stopped')", (at,)).lastrowid
        db.execute("INSERT INTO connections VALUES (?,?,NULL,?,?,NULL)", (session, "ws", "wss://fixture.invalid", at))
        for i in range(3):
            save_message(db, session, "ws", i + 1, at, "incoming", f'{{"value":{i}}}', arrival_ns=i * 1_000_000_000)
    selected, events, capped = load_events(database)
    assert (selected, capped) == (session, False)
    assert [event.elapsed_us for event in events] == [0, 1_000_000, 2_000_000]
    assert [event.ordinal for event in events] == [1, 2, 3]
    faulted = simulate(events, delay_every=2, delay_us=2_000_000, outage=(500_000, 1_500_000))
    assert [event.kind for event in faulted] == ["message", "interruption", "resumed", "message", "message"]
    assert [event.ordinal for event in faulted if event.kind == "message"] == [1, 3, 2]
    assert simulate(events, drop_every=2, duplicate_every=3) == [events[0], events[2], events[2]]
    now = [0.]
    clock = ReplayClock(faulted, clock=lambda: now[0])
    assert clock.poll() == []
    clock.resume()
    assert clock.poll() == [events[0]]
    now[0] = 1
    assert [event.kind for event in clock.poll()] == ["interruption"]
    clock.pause()
    now[0] = 100
    assert clock.poll() == []
    clock.set_speed(2)
    clock.resume()
    now[0] += 1
    assert [event.ordinal for event in clock.poll()] == [-1, 3, 2]
    assert clock.finished


def test_conditional_information_bayesian_and_conformal_implementations():
    x = np.tile([0, 0, 1, 1], 100)
    y = np.tile([0, 1, 0, 1], 100)
    strata = np.repeat([0, 1], 200)
    assert conditional_information(x, y, strata) == pytest.approx(0.)
    assert conditional_information(x, x, strata) == pytest.approx(1.)
    rng = np.random.default_rng(42)
    report = bayesian_gain(rng.normal(.03, .01, 2000))
    assert len(report["priors"]) == 3
    assert all(row["probability_positive_given_alternative"] > .99 for row in report["priors"])
    metrics = conformal_metrics(np.arange(1, 11, dtype=float), np.full(4, 1.), np.array([1., 2., 10., 12.]), .2)
    assert metrics["residual_quantile_log"] == 9.
    assert metrics["coverage"] == .75
    assert conformal_metrics(np.ones(1), np.ones(3), np.ones(3), .1)["coverage"] is None


def test_tuning_ignores_future_labels_and_linear_shap_reconstructs():
    rng = np.random.default_rng(2)
    n = 500
    rounds = [Round(str(i), i * 100, i * 100 + 1, i * 100 + 2, 2.5) for i in range(n)]
    x = rng.normal(size=(n, len(FEATURES)))
    x[::7, 1] = np.nan
    labels = x[:, 0] > 0
    train = np.arange(300)
    comparison = labels.copy()
    comparison[300:] = ~comparison[300:]
    args = {"trials": 3, "time_limit": 15}
    first = tune(rounds, x, labels, train, **args)
    second = tune(rounds, x, comparison, train, **args)
    assert first == second
    assert len(first["nested_outer"]) == 3
    model = logistic().fit(x[:300], labels[:300])
    explanation = explain_model(model, x[:300], x[300:], list(FEATURES))
    assert explanation["max_additivity_error"] < 1e-10
    assert np.allclose(artifact_probabilities(explanation["artifact"], x[300:]), model.predict_proba(x[300:])[:, 1])
    x[300:] += 7
    adversary = adversarial_report(rounds, x, train, np.arange(300, n), seed=42)
    assert adversary["auc"] > .98 and adversary["shared_domain_sessions"] == 1


def test_independent_evidence_rejects_overlapping_or_refitted_replications():
    gain = {"brier_improvement": .02, "holm_p": .01, "interval": {"lower": .01}}
    evidence = dict.fromkeys(("combined", *STABILITY_CHECKS), gain)
    run = {"id": "a", "created": "2026-11-25T00:00:00+00:00", "audit": {"passed": True},
           "protocol_sha256": "protocol", "model_id": "original", "uncertainty_check": {"coverage_compatible": True},
           "dataset": {"sha256": "dataset_a", "range_us": [1, 15]}, "evidence": evidence}
    overlap = {**run, "dataset": {"sha256": "dataset_b", "range_us": [10, 20]}}
    replicate = {**run, "id": "b", "created": "2026-11-26T00:00:00+00:00",
                 "dataset": {"sha256": "dataset_c", "range_us": [20, 30]}}
    assert classify(run, overlap) == "Requires further independent validation"
    assert classify(run, {**replicate, "model_id": "refitted"}) == "Requires further independent validation"
    assert classify(run, replicate) == "Reproducible historical statistical relationship"
    assert compare_reports(run, replicate)["eligible_independent_replication"]
    assert classify({"audit": {"passed": False, "issues": ["future"]}}) == "Data leakage detected"
    assert classify({}) == "Insufficient evidence"


def test_saved_end_to_end_run_and_frozen_replication(tmp_path):
    database = tmp_path / "research.sqlite3"
    initialize(database)
    epoch = int(datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp()) * 1_000_000
    with closing(connect(database)) as db, db:
        session = db.execute("INSERT INTO capture_sessions(source,started,status) VALUES ('recorded',?,'complete')",
                             (utc_text(epoch),)).lastrowid
        rounds = []
        for index in range(2400):
            start = epoch + index * 8_000_000
            rounds.append((session, str(index), utc_text(start), utc_text(start), utc_text(start + 2_000_000),
                           1.25 if index % 2 else 4., "fixture"))
        db.executemany("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                      VALUES (?,?,?,?,?,?,?)""", rounds)
    split = epoch + 1200 * 8_000_000
    first = run_phase2(database, recorded_session=session, cutoff=utc_text(split - 1), trials=3)
    assert first["status"] == "completed"
    assert first["artifact_sha256"] == hash_json(first["artifact"])
    assert first["evidence"]["combined"]["interval"]["lower"] > 0
    assert first["synthetic"]["alternating"]["future_leakage_rejected"]
    assert first["synthetic"]["independent"]["contaminated_feature_rejected"]
    assert first["outcome_replay"]["dropped_results"] > 0
    assert "Brier gain" in report_text(first)
    replica = run_phase2(database, recorded_session=session, since=utc_text(split), replica=first, development_only=True)
    assert replica["model_id"] == first["model_id"] and replica["fixed_model_from"] == first["id"]
    assert replica["protocol_sha256"] == first["protocol_sha256"] and "optimization" not in replica
    with pytest.raises(ValueError, match="start after"):
        run_phase2(database, recorded_session=session, since=utc_text(epoch), replica=first)
    assert read_run(database, first["id"])["configuration_sha256"] == first["configuration_sha256"]
    assert latest_result(database) is None
    assert [entry["id"] for entry in list_runs(database, VERSION)] == [replica["id"], first["id"]]

    materialize(database, threshold=first["configuration"]["threshold"], cutoff=first["dataset"]["cutoff"],
                recorded_session=session)
    before_read = sha256(database.read_bytes()).hexdigest()
    target = tmp_path / "phase2-training-lineage.jsonl"
    assert export_training_features(database, first["id"], target) == "verified_training_design"
    records = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
    receipt = records[0]["receipt"]
    assert receipt["columns"] == first["artifact"]["features"]
    assert receipt["direct_fits"] == {name: hash_json(first["fitted_models"][name])
                                      for name in ("classifier", "classifier_solver")}
    assert records[-1]["statuses"] == {"linked": receipt["training_round_count"] * len(receipt["columns"])}
    reuse = tmp_path / "phase2-replica-lineage.jsonl"
    assert export_training_features(database, replica["id"], reuse) == "frozen_model_from_prior_run"
    header, counts = [json.loads(line) for line in reuse.read_text(encoding="utf-8").splitlines()]
    assert header["training_run_id"] == first["id"] and counts["statuses"] == {}
    assert sha256(database.read_bytes()).hexdigest() == before_read
