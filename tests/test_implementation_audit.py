from contextlib import closing
from datetime import datetime, timezone
import json
import sqlite3
from threading import Event

import pytest

from n_crash.exporting import export
from n_crash.feed_rounds import store_cdp_rounds
from n_crash.phase2 import run_phase2
from n_crash.research import run_research
from n_crash.research_control import ResearchCancelled
from n_crash.research_diagnostics import event_timing
from n_crash.storage import SCHEMA, SCHEMA_VERSION, connect, initialize, inspect_database, save_message


def test_schema_eleven_detects_integrity_and_refuses_replace(tmp_path):
    path = tmp_path / "historical.sqlite3"
    initialize(path)
    with closing(connect(path)) as db, db:
        db.execute("DROP VIEW capture_rounds")
        for table in ("relay_delivery_anomalies", "relay_deliveries", "relay_streams", "prediction_scores",
                      "predictions", "round_occurrence_evidence", "round_occurrences"):
            db.execute(f"DROP TABLE {table}")
        db.execute("DROP TABLE candidate_features")
        db.execute("DROP TABLE feature_materializations")
        db.execute(next(sql for sql in SCHEMA.split(";") if "CREATE TABLE candidate_features(" in sql))
        for table in ("reveal_rounds", "round_stages", "capture_watermarks", "capture_receipts"):
            db.execute(f"DROP TABLE {table}")
        for index in ("rounds_by_identifier", "rounds_by_session_started", "rounds_by_first_seen"):
            db.execute(f"DROP INDEX {index}")
        db.execute("DROP TRIGGER research_runs_keep_existing")
        db.execute("PRAGMA user_version=10")
        db.execute("INSERT INTO research_runs VALUES ('id','now','hash','cutoff','old','{}','original','digest')")
    initialize(path)
    assert inspect_database(path) == {
        "ok": True, "integrity": ["ok"], "foreign_key_violations": [], "schema_version": SCHEMA_VERSION, "journal_mode": "wal",
    }
    copies = list((tmp_path / "backups").glob(f"*-before-v{SCHEMA_VERSION}-*.sqlite3"))
    assert len(copies) == 1 and inspect_database(copies[0])["schema_version"] == 10
    with closing(connect(path)) as db:
        assert len(db.execute("PRAGMA index_list(rounds)").fetchall()) >= 2
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            db.execute("INSERT OR REPLACE INTO research_runs VALUES ('id','now','hash','cutoff','old','{}','changed','digest')")
        assert db.execute("SELECT output FROM research_runs").fetchone()[0] == "original"


def test_newer_schema_refusal_preserves_database_and_journal_mode(tmp_path):
    path = tmp_path / "future.sqlite3"
    with closing(connect(path)) as db, db:
        db.execute("CREATE TABLE newer_format(value TEXT)")
        db.execute("INSERT INTO newer_format VALUES ('unmodified')")
        db.execute("PRAGMA user_version=999")
    with pytest.raises(RuntimeError, match="Unsupported SQLite schema version 999"):
        initialize(path)
    with closing(connect(path)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        assert db.execute("PRAGMA user_version").fetchone()[0] == 999
        assert db.execute("SELECT value FROM newer_format").fetchone()[0] == "unmodified"


def test_cdp_round_projection_and_timing_anomalies(tmp_path):
    path = tmp_path / "events.sqlite3"
    initialize(path)
    millis = 1794918578908
    receive = datetime.fromtimestamp(millis / 1000 + 35, timezone.utc).isoformat()
    with closing(connect(path)) as db, db:
        db.execute("INSERT INTO capture_sessions VALUES (1,'live',?,NULL,'observing')", (receive,))
        db.execute("INSERT INTO connections VALUES (1,'c','f','wss://fixture.invalid',?,NULL)", (receive,))
        for ordinal, name, clock in ((1, "OnCrash", millis), (3, "OnStart", millis - 1500)):
            body = json.dumps({"type": 1, "target": name, "arguments": [{"l": 42, "f": 2.6, "ts": clock}]})
            message = save_message(db, 1, "c", ordinal, receive, "incoming", body)
            store_cdp_rounds(db, 1, message, receive)
        round_row = db.execute("SELECT started,crashed,multiplier FROM rounds").fetchone()
        assert round_row[0] < round_row[1] and round_row[2] == 2.6
        timing = event_timing(db)
        assert timing["starts_after_received_crash"] == 1
        assert timing["receipt_more_than_30_seconds_after_server"] == 2


def test_parquet_export_round_trips_live_filters(tmp_path):
    parquet = pytest.importorskip("pyarrow.parquet")
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    receive = "2026-11-25T15:00:00.000000+00:00"
    with closing(connect(path)) as db, db:
        db.execute("INSERT INTO capture_sessions VALUES (1,'live',?,NULL,'observing')", (receive,))
        db.execute("INSERT INTO connections VALUES (1,'c','f','wss://fixture.invalid',?,NULL)", (receive,))
        save_message(db, 1, "c", 1, receive, "incoming", '{"type":1,"target":"Fixture","arguments":[]}')
        save_message(db, 1, "c", 2, receive, "incoming", '{"type":1,"target":"OnStage","arguments":[]}')
    destination = tmp_path / "messages.parquet"
    export(path, destination, ("", "", "Fixture", "Fixture", "", ""))
    rows = parquet.read_table(destination).to_pylist()
    assert len(rows) == 1 and rows[0]["id"] == 1 and rows[0]["event"] == "[withheld]"
    public = tmp_path / "known-events.parquet"
    export(path, public, ("", "", "OnStage", "OnStage", "", ""))
    approved, = parquet.read_table(public).to_pylist()
    assert approved["id"] == 2 and approved["event"] == "OnStage"
    with pytest.raises(FileExistsError):
        export(path, destination, ("",) * 6)
    assert parquet.read_table(destination).to_pylist() == rows


def test_cancelled_research_does_not_commit_a_result(tmp_path):
    pytest.importorskip("sklearn")
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    cancel = Event()
    cancel.set()
    for study in (run_research, run_phase2):
        with pytest.raises(ResearchCancelled):
            study(path, 2., cancel=cancel)
    with closing(connect(path)) as db:
        assert db.execute("SELECT count(*) FROM research_runs").fetchone()[0] == 0


def test_statistical_inventory_outputs_and_metrics():
    np = pytest.importorskip("numpy")
    pytest.importorskip("sklearn")
    from n_crash.research_models import quality
    from n_crash.research_statistics import adjusted_pvalues, statistical_report

    rng = np.random.default_rng(3)
    values = np.r_[np.exp(rng.exponential(.25, 1024)), np.exp(rng.exponential(1.5, 1024))]
    report = statistical_report(values, 2., draws=99)
    tests = report["tests"]
    assert len(report["acf"]) == len(report["pacf"]) == 10
    assert 0 < report["threshold_entropy_bits"] <= 1 and 0 < report["permutation_entropy_normalized"] <= 1
    assert set(tests) >= {"Ljung–Box", "Runs", "Lag-1 mutual information permutation",
                          "Kolmogorov–Smirnov between halves", "Anderson–Darling between halves",
                          "CUSUM change point permutation", "Dickey–Fuller unit-root Monte Carlo"}
    assert tests["Kolmogorov–Smirnov between halves"]["holm_p"] < .05
    assert tests["Anderson–Darling between halves"]["effect"] > 0
    assert len(report["rolling_distribution"]) > 1
    assert 0 < report["approximate_80_percent_detectable_correlation"] < .1
    assert adjusted_pvalues({"a": .01, "b": .04, "c": .06}, fdr=True)["a"] == pytest.approx(.03)
    metrics = quality(np.array([False, True, False, True]), np.array([.2, .8, .1, .9]))
    assert metrics["brier"] == pytest.approx(.025)
    assert metrics["roc_auc"] == metrics["precision"] == metrics["recall"] == metrics["f1"] == 1.
    assert metrics["ece"] == pytest.approx(.15) and metrics["log_loss"] > 0
    assert all(interval["observed_interval"] for interval in metrics["reliability"])


def test_audit_dashboard_lists_evidence_and_uses_applicable_denominator(tmp_path):
    from PySide6 import QtWidgets
    from n_crash.audit_view import AuditView

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["audit", "-platform", "offscreen"])
    path = tmp_path / "matrix.json"
    features = [{"id": str(i), "feature": str(i), "status": status, "test_result": "evidence"}
                for i, status in enumerate(("VERIFIED", "PARTIAL", "NOT_APPLICABLE", "BLOCKED"))]
    path.write_text(json.dumps({"audited_at": "test", "features": features,
                                "test_coverage": {"display": "80%"}}), encoding="utf-8")
    view = AuditView(path)
    view.load()
    assert "33.3% verified" in view.summary.text() and "80%" in view.summary.text()
    assert view.table.rowCount() == 4
    view.filter.setCurrentText("BLOCKED")
    assert view.table.rowCount() == 1 and "evidence" in view.detail.toPlainText()
    view.close()


def test_optuna_backend_keeps_the_saved_chronological_folds():
    np = pytest.importorskip("numpy")
    optuna = pytest.importorskip("optuna")
    from n_crash.phase2_models import tune
    from n_crash.research_data import Round

    size = 500
    rounds = [Round(str(i), i * 10, i * 10 + 1, i * 10 + 2, 2.5) for i in range(size)]
    series = np.random.default_rng(42).normal(size=(size, 3))
    labels = series[:, 0] > 0
    train = np.arange(300)
    result = tune(rounds, series, labels, train, trials=3, time_limit=20, optimizer="optuna")
    assert result["optimizer_version"] == optuna.__version__
    assert result["optimizer"] == "optuna" and len(result["nested_outer"]) == 3
    assert 0 < len(result["trials"]) <= 12


@pytest.mark.parametrize("name,module", (("CatBoost", "catboost"), ("LightGBM", "lightgbm"), ("XGBoost", "xgboost")))
def test_optional_tree_fits_the_shared_training_pipeline(name, module):
    np = pytest.importorskip("numpy")
    pytest.importorskip(module)
    from n_crash.research_models import factories, fit_predict

    inputs = np.random.default_rng(42).normal(size=(300, 3))
    labels = inputs[:, 0] > 0
    factory, unavailable = factories(42, True)
    assert name not in unavailable
    scores = fit_predict(factory[name], inputs, labels, np.arange(200), np.arange(200, 300), impute=True)
    assert scores.shape == (100,) and np.isfinite(scores).all()
    assert np.mean((scores - labels[200:]) ** 2) < .15

