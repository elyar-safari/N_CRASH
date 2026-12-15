from contextlib import closing
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from sqlite3 import IntegrityError
import subprocess
import sys

import numpy as np
import pytest
from threadpoolctl import threadpool_limits

from n_crash import research_models
from n_crash.benchmark_features import export_training_features
from n_crash.benchmark_replay import BOOSTERS, FORESTS, PROBABILITY_TOLERANCE, restore_benchmark
from n_crash.datasets import DEVELOPMENT_END
from n_crash.feature_store import materialize
from n_crash.formula_lab import synthetic_rounds
from n_crash.formula_registry import registry_archive_evidence
from n_crash.model_provenance import state_digest
from n_crash.research import run_research, save_run
from n_crash.research_data import FEATURES, fingerprint, make_features, split_indices, utc_text
from n_crash.storage import connect, initialize


def benchmark_rounds():
    source = synthetic_rounds("known", 19, 420)
    rows = []
    for i, row in enumerate(source):
        start = source[0].start + i * 15_000_000
        rows.append(replace(row, start=start, crash=start + 2_000_000, available=start + 3_000_000,
                            session=1 + (i == 380)))
    return rows


def save_benchmark(fixture, rounds, result):
    return save_run(fixture, {**result, "dataset": {"rounds": len(rounds), "sha256": fingerprint(rounds),
                    "cutoff": utc_text(rounds[-1].available)}}, {"seed": 42, "threshold": 2.}, research_models.MODEL_VERSION)


def test_logistic_probabilities_and_calibration_from_immutable_benchmark(tmp_path, monkeypatch):
    monkeypatch.setattr(research_models, "factories", lambda *_: ({"Logistic regression": research_models.logistic}, []))
    rounds = benchmark_rounds()
    with threadpool_limits(limits=1):
        result = research_models.benchmark(rounds, 2.)
    fixture = tmp_path / "benchmark.sqlite3"
    initialize(fixture)
    archive = save_benchmark(fixture, rounds, result)
    legacy = {key: value for key, value in result.items() if key != "holdout_replay"}
    old = save_benchmark(fixture, rounds, legacy)
    changed = deepcopy(result)
    changed["holdout_replay"]["probabilities"]["Logistic regression"][0] = .123456789
    mismatched = save_benchmark(fixture, rounds, changed)
    with closing(connect(fixture)) as db, pytest.raises(IntegrityError, match="append-only"):
        db.execute("UPDATE research_runs SET digest=digest WHERE id=?", (archive["id"],))
    before = sha256(fixture.read_bytes()).hexdigest()

    partition = split_indices(rounds)[0]
    matrix = make_features(rounds, 2.)[0]
    scored = matrix[partition["holdout"]]
    train = partition["train"]
    labels = np.array([row.multiplier >= 2. for row in rounds])
    with threadpool_limits(limits=1):
        expected = research_models.logistic().fit(matrix[train], labels[train]).predict_proba(scored)[:, 1]
    contains_missing = np.isnan(scored).any()
    assert contains_missing and len(scored) == 76
    model = restore_benchmark(fixture, archive["id"], "Logistic regression")
    replay = model.replay_holdout(rounds)
    np.testing.assert_array_equal(replay["probabilities"], expected)
    assert replay["archive_trace_verified"] and replay["max_absolute_difference"] == 0.
    np.testing.assert_array_equal(model.evaluate(scored, columns=FEATURES), expected)
    legacy_replay = restore_benchmark(fixture, old["id"], model.model).replay_holdout(rounds)
    assert not legacy_replay["archive_trace_verified"] and legacy_replay["max_absolute_difference"] is None
    np.testing.assert_array_equal(legacy_replay["probabilities"], expected)
    with pytest.raises(ValueError, match="differ from the archived benchmark"):
        restore_benchmark(fixture, mismatched["id"], model.model).replay_holdout(rounds)
    with pytest.raises(ValueError, match="probe cohort"):
        model.replay_holdout(rounds[:-1])
    with pytest.raises(ValueError, match="preprocessing order"):
        model.evaluate(scored, columns=tuple(reversed(FEATURES)))

    evidence = {"run_id": archive["id"], "record_sha256": model.record_sha256, "holdout_rounds": len(scored),
                "fixture_sha256_before": before, "legacy_trace_available": legacy_replay["archive_trace_verified"],
                "models": {model.model: {"state_sha256": model.state_sha256, **replay}}}
    for name in ("Platt calibration", "Isotonic calibration"):
        restored = restore_benchmark(fixture, archive["id"], name)
        values = restored.replay_holdout(rounds)
        assert values["archive_trace_verified"]
        evidence["models"][name] = {"source": result["fitted_models"][name]["source"],
                                    "state_sha256": restored.state_sha256, **values}
    evidence["fixture_sha256_after"] = sha256(fixture.read_bytes()).hexdigest()
    assert evidence["fixture_sha256_after"] == before
    (tmp_path / "logistic-replay.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")


def test_tree_and_combined_models_from_immutable_benchmark(tmp_path):
    rounds = benchmark_rounds()
    with threadpool_limits(limits=1):
        result = research_models.benchmark(rounds, 2., optional=True)
    fixture = tmp_path / "benchmark.sqlite3"
    initialize(fixture)
    archive = save_benchmark(fixture, rounds, result)
    before = sha256(fixture.read_bytes()).hexdigest()
    names = {*FORESTS, *BOOSTERS} - set(result["unavailable_optional_models"])
    assert names <= result["fitted_models"].keys(), result["model_failures"]
    assert {"Simple average", "Weighted average", "Stacked logistic regression"} <= result["fitted_models"].keys()
    names.update(("Simple average", "Weighted average", "Stacked logistic regression", "Platt calibration", "Isotonic calibration"))
    evidence = {"run_id": archive["id"], "holdout_rounds": 76, "fixture_sha256_before": before,
                "unavailable_optional_models": result["unavailable_optional_models"], "models": {}}
    for name in sorted(names):
        state = restore_benchmark(fixture, archive["id"], name)
        replay = state.replay_holdout(rounds)
        assert replay["archive_trace_verified"] and len(replay["probabilities"]) == 76
        expected = result["holdout_replay"]["probabilities"][name]
        np.testing.assert_allclose(replay["probabilities"], expected, rtol=0., atol=PROBABILITY_TOLERANCE)
        evidence["record_sha256"] = state.record_sha256
        evidence["models"][name] = {"state_sha256": state.state_sha256, **replay}
    evidence["fixture_sha256_after"] = sha256(fixture.read_bytes()).hexdigest()
    assert evidence["fixture_sha256_after"] == before
    (tmp_path / "tree-replay.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")


def test_archived_tree_split_and_invalid_topology(tmp_path):
    fixture = tmp_path / "benchmark.sqlite3"
    initialize(fixture)
    tree = {"left": [1, -1, -1], "right": [2, -1, -1], "feature": [0, -2, -2], "threshold": [1., -2., -2.],
            "missing_goes_left": [1, 0, 0], "value": [[[2, 4]], [[2, 1]], [[0, 3]]]}
    model_name = "Random forest"
    forest = {"classes": [False, True], "trees": [tree]}
    result = {"status": "completed", "threshold": 2., "preprocessing": {"columns": ["lag_1", "removed"]},
              "fitted_models": {model_name: {"simpleimputer": {"fill": [0., None], "missing_indicators": [1]},
                                             FORESTS[model_name]: forest}}}
    rows = benchmark_rounds()
    archived = save_benchmark(fixture, rows, result)
    model = restore_benchmark(fixture, archived["id"], model_name)
    result_at_split = model.evaluate([[1. + 1.e-9, np.nan], [1. + 1.e-5, 0.], [np.nan, np.nan]], columns=("lag_1", "removed"))
    np.testing.assert_array_equal(result_at_split, [1 / 3, 1., 1 / 3])
    tree["left"][0] = 0
    corrupted = save_benchmark(fixture, rows, result)
    with pytest.raises(ValueError, match="invalid topology"):
        restore_benchmark(fixture, corrupted["id"], model_name)


def test_replay_capture_uses_original_recorded_session_and_time_window(tmp_path):
    fixture = tmp_path / "benchmark.sqlite3"
    initialize(fixture)
    rows = benchmark_rounds()
    first, last = utc_text(rows[0].start), utc_text(rows[-1].available)
    with closing(connect(fixture)) as db, db:
        for session in (1, 2):
            db.execute("INSERT INTO capture_sessions VALUES (?,'recorded',?,?,'synthetic benchmark')", (session, first, last))
        db.executemany("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                          VALUES (?,?,?,?,?,?,?)""",
                       ((session, row.identifier, utc_text(row.start), utc_text(row.start), utc_text(row.crash),
                         row.multiplier, 0) for session in (1, 2) for row in rows))
    since, cutoff = utc_text(rows[20].start), utc_text(rows[-20].available)
    with threadpool_limits(limits=1):
        archive = run_research(fixture, 2., cutoff=cutoff, since=since, recorded_session=2)
    assert archive["status"] == "completed", archive.get("reason")
    assert archive["dataset"]["rounds"] == 381
    before = sha256(fixture.read_bytes()).hexdigest()
    for name in ("Logistic regression", *FORESTS):
        fitted = restore_benchmark(fixture, archive["id"], name)
        replay = fitted.replay_capture(fixture)
        assert replay["archive_trace_verified"] and replay["round_ids"] == archive["holdout_replay"]["round_ids"]
    command = subprocess.run([sys.executable, "-m", "n_crash.research", "--database", str(fixture),
                              "--replay-benchmark", archive["id"], "Logistic regression"],
                             check=True, capture_output=True, text=True, timeout=30)
    checked = json.loads(command.stdout)
    assert checked["archive_trace_verified"] and checked["max_absolute_difference"] == 0.
    assert checked["round_ids"] == archive["holdout_replay"]["round_ids"]
    after = sha256(fixture.read_bytes()).hexdigest()
    assert after == before
    evidence = {"recorded_session": 2, "cutoff": cutoff, "since": since, "source_cohort_rounds": 381,
                "fixture_sha256_before": before, "fixture_sha256_after": after, **checked}
    (tmp_path / "capture-replay.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")


def test_benchmark_training_export_links_verified_rows_and_keeps_legacy_explicit(tmp_path, monkeypatch):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    rounds = benchmark_rounds()
    first, last = utc_text(rounds[0].start), utc_text(rounds[-1].available)
    with closing(connect(path)) as db, db:
        db.execute("INSERT INTO capture_sessions VALUES (1,'recorded',?,?,'benchmark lineage fixture')", (first, last))
        db.executemany("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                          VALUES (1,?,?,?,?,?,0)""",
                       ((r.identifier, utc_text(r.start), utc_text(r.start), utc_text(r.crash), r.multiplier) for r in rounds))
    monkeypatch.setattr(research_models, "factories", lambda *_: ({"Logistic regression": research_models.logistic}, []))
    with threadpool_limits(limits=1):
        run = run_research(path, 2., cutoff=last, recorded_session=1, development_only=True)
    assert run["status"] == "completed"
    expected_rows = run["fitted_inputs"]["training_features"]["training_round_count"] * len(FEATURES)
    profile = materialize(path, threshold=2., cutoff=last, recorded_session=1)["profile"]
    with closing(connect(path)) as db, db:
        mismatched = db.execute("""UPDATE candidate_features SET input_digest=?
                                  WHERE profile=? AND round_id='known-5' AND name='lag_1'
                                  RETURNING id""", ("a" * 64, profile)).fetchone()[0]
        db.execute("DELETE FROM candidate_features WHERE profile=? AND round_id='known-6' AND name='lag_1'", (profile,))
    result = {key: deepcopy(value) for key, value in run.items()
              if key not in {"id", "configuration", "created", "version", "fit_provenance"}}
    settings = run["configuration"]
    tampered = deepcopy(result)
    tampered["fitted_inputs"]["training_features"]["matrix_sha256"] = "a" * 64
    damaged = save_run(path, tampered, settings, run["version"])
    del result["fitted_inputs"]["training_features"]
    old = save_run(path, result, settings, run["version"])
    version_one = save_run(path, result, settings, "offline-research-1")
    sealed = save_run(path, dict(result, dataset=dict(run["dataset"], cutoff="2026-11-28T00:00:00+00:00")),
                      settings, run["version"])
    original = sha256(path.read_bytes()).hexdigest()

    report = tmp_path / "training.jsonl"
    assert export_training_features(path, run["id"], report) == "verified_training_design"
    lines = report.read_bytes().splitlines(keepends=True)
    header, *rows, totals = [json.loads(line) for line in lines]
    assert header["cutoff"] < DEVELOPMENT_END and header["feature_profile"] == profile
    assert header["receipt"] == run["fitted_inputs"]["training_features"]
    assert header["receipt"]["direct_fits"] == {"Logistic regression": state_digest(run["fitted_models"]["Logistic regression"])}
    assert len(rows) == expected_rows
    assert totals["features_sha256"] == sha256(b"".join(lines[1:-1])).hexdigest()
    assert totals["statuses"] == {"linked": expected_rows - 2, "cache_mismatch": 1, "cache_unavailable": 1}
    difference = next(row for row in rows if row["status"] == "cache_mismatch")
    assert difference["cache_row_id"] == mismatched and difference["mismatches"] == ["input_digest"]
    missing = next(row for row in rows if row["status"] == "cache_unavailable")
    assert missing["round_id"] == "known-6" and missing["cache_row_id"] is None
    assert all("value" not in row and "multiplier" not in row for row in rows)

    legacy = tmp_path / "legacy.jsonl"
    assert export_training_features(path, old["id"], legacy) == "legacy_feature_receipt_unavailable"
    assert len(legacy.read_bytes().splitlines()) == 2
    key = "probability:logistic-regression"
    registry = registry_archive_evidence(path, run["id"], selected_key=key)
    model = next(item for item in registry["links"] if item["key"] == key)
    assert model["identity"] == "exact" and model["version"] == run["version"]
    assert model["holdout_metrics"] == run["models"]["Logistic regression"]["holdout"]
    assert model["fitted_state"] == "reconstruction_verified"
    assert model["holdout_replay"]["archive_trace_verified"] and model["holdout_replay"]["max_absolute_difference"] == 0.
    old_registry = registry_archive_evidence(path, version_one["id"], selected_key=key)
    assert next(item for item in old_registry["links"] if item["key"] == key) == {
        "key": key, "version": "offline-research-1", "identity": "unverified_legacy_or_version"}
    invalid = tmp_path / "invalid.jsonl"
    with pytest.raises(ValueError, match="archived training receipt"):
        export_training_features(path, damaged["id"], invalid)
    with pytest.raises(ValueError, match="preregistered"):
        export_training_features(path, sealed["id"], invalid)
    with pytest.raises(ValueError, match="preregistered"):
        registry_archive_evidence(path, sealed["id"], selected_key=key)
    assert not invalid.exists() and sha256(path.read_bytes()).hexdigest() == original


def test_float32_booster_endpoint_log_loss_is_finite():
    labels = np.array([True, False])
    extreme = np.array([0., 1.], dtype=np.float32)
    metrics = research_models.quality(labels, extreme)
    assert metrics["log_loss"] == pytest.approx(-np.log(1.e-8))
