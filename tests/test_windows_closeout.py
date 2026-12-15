from contextlib import closing
from hashlib import sha256
import json

import numpy as np
import pytest

from n_crash.diagnostics import public_error_detail
from n_crash.exporting import public_message_text, public_schema_fields
from n_crash.feed_model import verified_feed_inputs
from n_crash.feed_rounds import store_round_event
from n_crash.forecast_records import classify_candidate, read_forecast_records
from n_crash.formula_registry import definitions, historical_method
from n_crash.leakage import canonical
from n_crash.research import CATALOG_VERSION, read_run, save_run
from n_crash.research_data import Round, microseconds, utc_text
from n_crash.research_models import fit_predict, logistic
from n_crash.round_context import staged_rounds
from n_crash.storage import connect, initialize, safe_url, save_message


def test_same_message_projection_shields_shared_logs_and_schema_paths():
    canary = "PRIVATE_SYNTHETIC_CREDENTIAL"
    text = json.dumps({"target": "OnCrash", "arguments": [{"l": 42, "f": 2.25, "api_key": canary,
                                                             canary: canary, "note": canary}]})
    exported = public_message_text(text + "\x1e" + canary + "\x1e")
    assert canary not in exported and "2.25" in exported and "OnCrash" in exported
    assert canary not in public_schema_fields(json.dumps(["$.arguments[].f:float", f"$.{canary}:str"]))
    assert canary not in public_error_detail(f"net::ERR_{canary}. Retrying in 5 seconds.")
    assert safe_url(f"https://name:{canary}@example.com:9443/{canary}?token={canary}") == "https://example.com:9443"


def test_announcement_proof_rejects_a_cross_round_link(tmp_path):
    path = tmp_path / "stage.sqlite3"
    initialize(path)
    received = microseconds("2026-01-01T00:00:01+00:00")
    observed = utc_text(received)
    with closing(connect(path)) as db, db:
        db.execute("INSERT INTO capture_sessions VALUES (1,'live',?,NULL,'observing')", (observed,))
        db.execute("INSERT INTO connections VALUES (1,'c','root','ws://localhost',?,NULL)", (observed,))
        message = save_message(db, 1, "c", 1, observed, "incoming",
                               '{"type":1,"target":"OnStage","arguments":[{"l":42}]}')
        store_round_event(db, 1, message, observed, "OnStage", {"l": 42})
        store_round_event(db, 1, message, observed, "OnStage", {"l": 43})
    rounds = [Round(f"feed-{value}", received + 100 * offset, received + 100 * offset + 1,
                    received + 100 * offset + 2, 2., 1) for offset, value in enumerate((42, 43), 1)]
    assert [row.identifier for _, row, _ in staged_rounds(path, rounds)] == ["feed-42"]


def test_legacy_fit_omits_unreproducible_activity_counters(tmp_path):
    path = tmp_path / "telemetry.sqlite3"
    initialize(path)
    received = microseconds("2026-01-01T00:00:00+00:00")
    stage, start, crash = (utc_text(received + dt * 1_000_000) for dt in (1, 2, 3))
    with closing(connect(path)) as db, db:
        db.execute("INSERT INTO capture_sessions VALUES (1,'live',?,NULL,'observing')", (stage,))
        db.execute("INSERT INTO connections VALUES (1,'c','root','ws://localhost',?,NULL)", (stage,))
        for seq, target, time, fields in ((1, "OnStage", stage, {"l": 42}),
                                          (2, "OnStart", start, {"l": 42, "ts": (received + 2_000_000) // 1000}),
                                          (3, "OnCrash", crash, {"l": 42, "f": 2., "ts": (received + 3_000_000) // 1000})):
            payload = json.dumps({"type": 1, "target": target, "arguments": [fields]})
            message = save_message(db, 1, "c", seq, time, "incoming", payload)
            store_round_event(db, 1, message, time, target, fields)
        snapshot = json.dumps({"previous_n": 3, "previous_cashout_updates": 4, "previous_profit_updates": 7})
        db.execute("""INSERT INTO round_forecasts(session_id,round_id,created,started,threshold,probability,method,
                      trained_rounds,actual,feed_context) VALUES (1,'feed-42',?,?,2,.5,'fixture',6,2,?)""",
                   (stage, start, snapshot))
        result = verified_feed_inputs(db, utc_text(received + 4_000_000))
        assert result[0][-1] == (("previous_n", 3),)
        assert db.execute("SELECT feed_context FROM round_forecasts").fetchone()[0] == snapshot


def test_archive_labels_baselines_and_refuses_mismatched_fitted_parameters(tmp_path):
    assert classify_candidate({"live_key": "historical", "status": "Validated"}) == "statistical-baseline"
    assert historical_method("Recent historical rate", probability=True).role == "statistical-baseline"
    assert historical_method("Independent random reference", probability=True).role == "negative-control"
    assert definitions()["clock-minute-mode"].parameters == (("log_bandwidth", .25),)
    path = tmp_path / "archive.sqlite3"
    initialize(path)
    parameters = {"intercept": 2.5}
    digest = sha256(canonical(parameters).encode()).hexdigest()
    dataset = {"sha256": "fixture", "cutoff": "2026-01-01T00:00:00+00:00"}
    base = {"status": "completed", "dataset": dataset,
            "input_verification": {"verified": True, "dataset_sha256": dataset["sha256"]}}
    accepted = save_run(path, {**base, "candidates": [{"parameter_sha256": digest, "parameters": parameters}]},
                        {}, CATALOG_VERSION)
    save_run(path, {**base, "candidates": [{"parameter_sha256": digest, "parameters": {"intercept": 4.5}}]},
             {}, CATALOG_VERSION)
    corrupt, valid = read_forecast_records(path)
    assert corrupt["kind"] == "corrupted" and corrupt["failure_code"] == "invalid-provenance"
    assert valid["record"]["id"] == accepted["id"] and valid["provenance"]["fitted_parameters"] == "recorded"


def test_logistic_probability_replays_from_stored_numeric_state(tmp_path):
    matrix = np.array([[0.], [np.nan], [1.], [2.], [3.], [3.5], [np.nan]])
    labels = np.array([0, 0, 0, 1, 1, 1, 1], dtype=bool)
    receipt = {}
    estimate = fit_predict(logistic, matrix, labels, np.arange(6), np.array([6]), receipt=receipt)[0]
    database = tmp_path / "fits.sqlite3"
    initialize(database)
    cutoff = "2026-01-01T00:00:00+00:00"
    training = sha256(b"deterministic fixture: 0, missing, 1, 2, 3, 3.5").hexdigest()
    config = {"threshold": 2, "seed": 42, "logistic_c": .3}
    archived = save_run(database, {"dataset": {"sha256": training, "cutoff": cutoff},
                                  "fitted_models": {"Logistic regression": receipt},
                                  "feature_definitions": {"feature": "Synthetic scalar input"},
                                  "fitted_inputs": {"training_sha256": training}}, config, "offline-research-2")
    saved = read_run(database, archived["id"])
    provenance = saved["fit_provenance"]
    assert provenance["software"]["source_sha256"] and provenance["runtime"]["packages"]["scikit-learn"]
    assert provenance["formula"] == {"identifier": "offline-research", "version": "2",
                                     "archive_version": "offline-research-2"}
    assert provenance["historical_cutoff"] == cutoff and saved["configuration"] == config
    assert provenance["fitted_inputs"]["training_sha256"] == training
    assert provenance["feature_definitions"]["feature"] == "Synthetic scalar input"
    restored = saved["fitted_models"]["Logistic regression"]
    scaler = restored["standardscaler"]
    fitted = restored["logisticregression"]
    filled = np.array([0., 1.])
    scaled = (filled - np.array(scaler["mean"])) / np.array(scaler["scale"])
    log_odds = float(np.dot(scaled, fitted["coefficients"][0]) + fitted["intercept"][0])
    assert estimate == pytest.approx(1. / (1. + np.exp(-log_odds)), abs=1e-12)


def test_older_completed_archives_show_missing_ui_metadata_without_hiding_results(tmp_path, monkeypatch):
    from PySide6 import QtWidgets
    from n_crash.formula_comparison_ui import TemporalDetails
    from n_crash.research_ui import ResearchPanel

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    path = tmp_path / "older.sqlite3"
    initialize(path)
    panel = ResearchPanel(path)
    try:
        result = {"status": "completed", "dataset": {"rounds": 10},
                  "candidates": [{"id": "old-fit", "method": "Historical method", "status": "Rejected"}],
                  "adaptive_diagnostics": {"regimes": {"description": "Historical"}}}
        panel.adaptive.render(result)
        assert panel.adaptive.temporal.isEnabled()
        assert panel.adaptive.verdict.text() == "Saved historical formula evaluation."
        assert panel.adaptive.table.item(0, 6).toolTip() == "Round count unavailable"
        dialog = TemporalDetails(result)
        assert dialog.findChild(QtWidgets.QTabWidget).count() == 4
        assert "no saved calendar window" in dialog.findChild(QtWidgets.QLabel).text()
        dialog.close()
    finally:
        panel.shutdown()
        panel.close()
        app.processEvents()
