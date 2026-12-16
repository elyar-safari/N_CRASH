"""Run end-to-end desktop checks using a disposable local fixture."""

from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import file_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import ssl
from statistics import median
import sys
from threading import Event, Thread
from time import monotonic, perf_counter, sleep
from unittest.mock import PropertyMock, patch

from PySide6 import QtCore, QtGui, QtTest, QtWebEngineCore, QtWidgets as Qt

from .. import experiments
from ..datasets import create_dataset, list_datasets
from ..feature_store import materialize
from ..feed_rounds import LIVE
from ..model_provenance import software_identity, state_digest
from ..research import CATALOG_VERSION, FORMULA_VERSION, run_research, save_run
from ..research_data import FEATURES, microseconds, utc_text
from ..storage import connect, save_message, utc
from ..v4_health import list_backups, verify_database
from .shell import V4_WORKSPACES


def entire_diagnostic_visible(widget):
    pixmap = widget.pixmap()
    if not widget.isVisible() or pixmap is None or pixmap.isNull():
        return False
    chart = QtCore.QRect(QtCore.QPoint(), pixmap.deviceIndependentSize().toSize())
    chart.moveCenter(widget.contentsRect().center())
    return (widget.contentsRect().contains(chart)
            and QtGui.QRegion(chart).subtracted(widget.visibleRegion()).isEmpty())

def verify_extreme_values(window, desktop, output, wait, click, capture):
    from ..extreme_values import METHOD

    work = desktop.experiments
    work.tabs.setCurrentIndex(0)
    work.method.setCurrentIndex(work.method.findData(METHOD))
    work.dataset.setCurrentIndex(work.dataset.findData(None))
    work.control.setCurrentIndex(work.control.findData("iid"))
    work.name.setText("Synthetic Pareto tail acceptance")
    work.objective.setText("Verify tail likelihood, chronological blocks and conditional uncertainty")
    work.threshold.setValue(2.)
    work.block_size.setValue(32)
    work.options.setText('{"synthetic_count":6400}')
    wait("Extreme-value method exposes a block size control", lambda: work.block_size.isVisible())
    click(work, "Review draft")

    def dialog():
        return next((item for item in work.findChildren(Qt.QDialog)
                     if item.isVisible() and item.windowTitle() == "Review experiment draft"), None)

    wait("Extreme-value draft shows the threshold and observed-round block length", lambda:
         dialog() and all(any(label.text() == value for label in dialog().findChildren(Qt.QLabel))
                          for value in ("Strict threshold (×)", "Observed rounds per block", "32")))
    capture(output / "extreme-values-draft.png")
    click(dialog(), "Queue reviewed experiment")

    def job():
        return next((row for row in work.rows if row["name"] == "Synthetic Pareto tail acceptance"), None)

    wait("Extreme-value worker archives the actual queued job", lambda: job() and job()["state"] == "completed")
    identifier = job()["id"]
    work.queue.selectRow(next(index for index, row in enumerate(work.rows) if row["id"] == identifier))
    work.plot_kind.setCurrentIndex(work.plot_kind.findData(None))
    click(work, "Open result")
    wait("Extreme-value archive displays fitted tail results and its Hill sensitivity curve", lambda:
         work.open_archive and work.open_archive["result"]["calculation"]["method"] == METHOD
         and len(work.chart.figure.series()) == 1 and work.chart.figure.series()[0].count() == 3
         and "threshold_sensitivity" in work.output.toPlainText())
    capture(output / "extreme-values-result.png")
    work.plot_kind.setCurrentIndex(work.plot_kind.findData("uncertainty"))
    wait("Extreme-value synthetic interval chart identifies its conditional scope", lambda:
         entire_diagnostic_visible(work.diagnostic) and "fixed-threshold synthetic IID Pareto" in work.diagnostic.toolTip())
    capture(output / "extreme-values-uncertainty.png")
    work.plot_kind.setCurrentIndex(work.plot_kind.findData("mean-excess"))
    wait("Extreme-value mean-excess chart renders archived observed and fitted excesses", lambda:
         entire_diagnostic_visible(work.diagnostic) and "strictly higher observed" in work.diagnostic.toolTip())
    capture(output / "extreme-values-mean-excess.png")

    window.open_page("Scientific Verification")
    science = desktop.science
    wait("Extreme-value job is available for independent verification", lambda: science.job.findData(identifier) > 0)
    science.job.setCurrentIndex(science.job.findData(identifier))
    click(science, "Verify experiment")
    wait("Extreme-value independent archive checks pass", lambda: science.status.text() == "Verification passed."
         and json.loads(science.raw_receipt.toPlainText())["checks"]["extreme_value_references"])
    capture(output / "extreme-values-verification.png")

    window.open_page("Experiment Manager")
    target = output / "extreme-values-export.json"
    with patch("n_crash.studio.v4_experiments.export_target", return_value=target):
        click(work, "Export report")
    wait("Extreme-value export preserves the checksummed result and verification receipt", lambda:
         work.status.text() == "Experiment report exported." and target.is_file())
    packet = json.loads(target.read_text(encoding="utf-8"))
    if (packet["id"] != identifier or not packet["verification"]["checks"]["extreme_value_references"]
            or packet["result"]["configuration"]["size"] != 32
            or len(packet["result"]["calculation"]["findings"]["threshold_sensitivity"]) != 3):
        raise RuntimeError("The tail export differs from the verified GUI selection.")


def seed(path):
    from ..storage import initialize

    origin = datetime(2025, 1, 1, 12, tzinfo=timezone.utc)
    days = (0, 2, 100, 102)

    def time(offset):
        return (origin + timedelta(seconds=offset)).isoformat(timespec="microseconds")

    initialize(path)
    with closing(connect(path)) as db, db:
        end = time(days[-1] * 86400 + 600)
        db.execute("INSERT INTO capture_sessions VALUES (1,'live',?,?,'synthetic acceptance fixture')", (time(0), end))
        db.execute("INSERT INTO connections VALUES (1,'fixture',NULL,'http://127.0.0.1/',?,?)", (time(0), end))
        for index in range(1, 81):
            key = f"feed-{index}"
            offset = days[(index - 1) // 20] * 86400 + index * 5
            started = time(offset)
            crashed = time(offset + 1)
            observed = time(offset + 2)
            score = 1 + (index % 17) * .24
            db.execute("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                          VALUES (1,?,?,?,?,?,?)""", (key, started, started, crashed, score, LIVE))
            body = json.dumps({"arguments": [{"l": index, "f": score}]})
            if index == 1:
                message = save_message(db, 1, "fixture", index, observed, "incoming",
                                       json.dumps({"type": 1, "target": "OnCrash", "arguments": [{"l": index, "f": score}]}))
            else:
                message = db.execute("""INSERT INTO raw_messages(session_id,connection,seq,observed,direction,format)
                                        VALUES (1,'fixture',?,?,'incoming','json')""", (index, observed)).lastrowid
                db.execute("INSERT INTO parsed_events VALUES (?,0,'signalr-json','OnCrash',?)", (message, body))
            db.execute("INSERT INTO round_events VALUES (1,?,?)", (key, message))

        for sequence, connection, payload in (
            (1001, "fixture", '{"token":"synthetic-ingress-secret","value":4}'),
            (1001, "fixture", '{"value":10}'),
            (1002, "fixture", "malformed-private-fixture"),
            (1003, "unknown-fixture", "{}"),
        ):
            save_message(db, 1, connection, sequence, time(3), "incoming", payload)

    profile = materialize(path, cutoff=end)["profile"]
    with closing(connect(path)) as db, db:
        db.execute("""UPDATE candidate_features SET input_digest=? WHERE profile=? AND
                      round_id='feed-10' AND name='lag_1'""", ("a" * 64, profile))


def seed_betting_activity(path):
    from ..datasets import DEVELOPMENT_END
    from ..storage import initialize

    initialize(path)
    start = "2025-01-01T10:00:00+00:00"
    with closing(connect(path)) as db, db:
        db.execute("INSERT INTO capture_sessions VALUES (1,'live',?,NULL,'synthetic betting receipts')", (start,))
        db.execute("INSERT INTO connections VALUES (1,'betting-fixture',NULL,'http://127.0.0.1/',?,NULL)", (start,))
        for seq, observed in enumerate((start, "2025-01-02T10:00:00+00:00", "2025-01-04T11:00:00+00:00", DEVELOPMENT_END), 1):
            payload = json.dumps({"type": 1, "target": "OnBets", "arguments": [{"n": seq * 3, "bid": seq * 40}]})
            save_message(db, 1, 'betting-fixture', seq, observed, "incoming", payload)


def verify_betting_activity(desktop, output, wait, capture):
    path = output / "betting-disposable.sqlite3"
    seed_betting_activity(path)
    with path.open("rb") as stream:
        before = file_digest(stream, "sha256").hexdigest()
    activity = desktop.quality.betting_activity
    tabs = desktop.quality.tabs
    nested = activity.report_tabs
    QtTest.QTest.mouseClick(tabs.tabBar(), QtCore.Qt.MouseButton.LeftButton,
                            pos=tabs.tabBar().tabRect(tabs.indexOf(activity)).center())
    wait("Betting Activity opens with export and chart controls disabled before loading", lambda:
         activity.isVisible() and not activity.export_button.isEnabled() and not activity.view.isEnabled())
    explanation = next(label for label in activity.findChildren(Qt.QLabel)
                       if label.accessibleName() == "Betting qualification explanation")
    wait("Betting exposes the raw field names and qualification explanation", lambda:
         explanation.isVisible() and all(word in explanation.text() for word in ("Raw n", "Raw bid", "unverified")))
    button = next(item for item in activity.findChildren(Qt.QPushButton) if item.text() == "Load betting activity")
    with patch.object(desktop, "capture", path):
        QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
        wait("Betting Activity loads three pre-cutoff receipts on the background pool", lambda:
             activity.receipt and activity.receipt["target_counts"]["OnBets"] == 3
             and "0 qualified model rows" in activity.status.text())
    for index in range(activity.view.count()):
        activity.view.setFocus()
        QtTest.QTest.keyClick(activity.view, QtCore.Qt.Key.Key_Home)
        for _ in range(index):
            QtTest.QTest.keyClick(activity.view, QtCore.Qt.Key.Key_Down)
        wait(f"Betting Activity chart displays {activity.view.itemText(index)}", lambda:
             activity.view.currentIndex() == index and activity.chart.figure.series()
             and len(activity.chart.figure.axes()) == 2 and all(axis.isVisible() for axis in activity.chart.figure.axes())
             and all(series.pointsVisible() for series in activity.chart.figure.series()))
    scroll = activity.parentWidget()
    while scroll is not None and not isinstance(scroll, Qt.QScrollArea):
        scroll = scroll.parentWidget()
    if scroll is not None:
        scroll.ensureWidgetVisible(activity.chart_note, 0, 10)
        scroll.horizontalScrollBar().setValue(0)
    capture(output / "betting-distribution.png")
    QtTest.QTest.mouseClick(nested.tabBar(), QtCore.Qt.MouseButton.LeftButton, pos=nested.tabBar().tabRect(1).center())
    wait("Betting Activity coverage shows unsupported amount semantics", lambda:
         activity.fields.isVisible() and any("unverified" in activity.fields.item(row, 2).text()
                                             for row in range(activity.fields.rowCount())))
    capture(output / "betting-coverage.png")
    QtTest.QTest.mouseClick(nested.tabBar(), QtCore.Qt.MouseButton.LeftButton, pos=nested.tabBar().tabRect(2).center())
    wait("Betting Activity receipts tab exposes bounded source provenance", lambda:
         activity.sample.isVisible() and activity.sample.rowCount() == 3 and activity.sample.item(0, 4).text() == "9")
    capture(output / "betting-receipts.png")
    target = output / "betting-evidence.json"
    with patch("n_crash.studio.v4_betting.export_target", return_value=target):
        QtTest.QTest.mouseClick(activity.export_button, QtCore.Qt.MouseButton.LeftButton)
        wait("Betting Activity export matches the displayed report", lambda:
             activity.status.text() == "Betting evidence exported." and target.is_file()
             and json.loads(target.read_text(encoding="utf-8")) == json.loads(json.dumps(activity.receipt)))
        QtTest.QTest.mouseClick(activity.export_button, QtCore.Qt.MouseButton.LeftButton)
        wait("Betting Activity export protects an existing evidence file", lambda:
             activity.status.text() == "Choose a new destination filename."
             and json.loads(target.read_text(encoding="utf-8")) == json.loads(json.dumps(activity.receipt)))
    with path.open("rb") as stream:
        assert file_digest(stream, "sha256").hexdigest() == before
    field = desktop.quality.cutoff
    previous = field.text()
    try:
        field.setText("2025-01-01T10:00:00+00:00")
        with patch.object(desktop, "capture", path):
            QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
            wait("Betting Activity excludes exact-cutoff rows and renders an empty chart", lambda:
                 activity.receipt and activity.receipt["target_counts"]["OnBets"] == 0
                 and not activity.view.isEnabled() and not activity.chart.figure.series())
    finally:
        field.setText(previous)


def verify_historical_comparison(window, output, wait, click, capture):
    window.open_page("Historical Comparison")
    panel = window.v4.historical
    click(panel, "Find historical rounds")
    wait("Historical Comparison opens archived round observations in the new Temporal Analysis route", lambda:
         len(panel.matches) == 80 and panel.results.grid.rowCount() == 80)
    QtTest.QTest.mouseClick(panel.more, QtCore.Qt.MouseButton.LeftButton)
    wait("Historical Comparison exposes optional dates and clock constraints on request", lambda:
         panel.advanced.isVisible() and panel.more.isChecked())
    panel.start_date.setText("2025-02-01")
    panel.end_date.setText("2025-01-01")
    click(panel, "Find historical rounds")
    wait("Historical Comparison explains reversed date bounds before starting work", lambda:
         panel.operation is None and "through date on or after" in panel.status.text())
    panel.start_date.clear()
    panel.end_date.clear()
    panel.more.click()
    snapshot = panel.timeline.input_sha256
    panel.timestamp.setCurrentIndex(panel.timestamp.findData("announcement"))
    click(panel, "Find historical rounds")
    wait("Historical Comparison reports unavailable announcements without substituting another clock", lambda:
         panel.operation is None and len(panel.matches) == 0 and "80 missing selected timestamps" in panel.status.text())
    panel.timestamp.setCurrentIndex(panel.timestamp.findData("receipt"))
    panel.group.setCurrentIndex(panel.group.findData("clock"))
    panel.anchor.setTime(QtCore.QTime(15, 0, 7))
    panel.tolerance.setCurrentIndex(panel.tolerance.findData(0))
    panel.dates.setText("2025-01-01")
    click(panel, "Find historical rounds")
    wait("Historical Comparison matches an exact local receipt and preserves its UTC timestamp", lambda:
         panel.operation is None and len(panel.matches) == 1 and panel.matches[0]["round_id"] == "feed-1"
         and panel.matches[0]["utc_timestamp"] == "2025-01-01T12:00:07.000000+00:00")
    panel.tolerance.setCurrentIndex(panel.tolerance.findData(10))
    panel.nearest.setChecked(True)
    click(panel, "Find historical rounds")
    wait("Historical Comparison selects one nearest round with an exact signed clock difference", lambda:
         panel.operation is None and panel.match_receipt["filters"]["nearest"]
         and len(panel.matches) == 1 and panel.matches[0]["delta_seconds"] == 0)
    panel.group.setCurrentIndex(panel.group.findData("all"))
    panel.dates.clear()
    click(panel, "Find historical rounds")
    wait("Historical Comparison reuses the immutable timeline for changed filters", lambda:
         panel.operation is None and len(panel.matches) == 80 and panel.timeline.input_sha256 == snapshot)
    panel.results.query.setText("feed-80")
    wait("Historical Comparison searches all matches by round key", lambda:
         len(panel.results.visible) == 1 and panel.results.visible[0]["round_id"] == "feed-80")
    panel.results.query.clear()
    panel.results.sort_by(6)
    wait("Historical Comparison sorts multiplier values numerically", lambda:
         [row["multiplier"] for row in panel.results.visible] == sorted(row["multiplier"] for row in panel.matches))
    panel.results.sort_by(5)
    wait("Historical Comparison keeps actual observations visible with optional filters collapsed", lambda:
         not panel.advanced.isVisible() and panel.results.grid.viewport().height() >= 52)
    capture(output / "historical-time-comparison.png")
    for suffix in ("json", "csv"):
        destination = output / f"historical-time-export.{suffix}"
        with patch("n_crash.studio.v4_temporal.export_target", return_value=destination):
            click(panel, "Export historical rounds")
        wait(f"Historical Comparison exports {suffix.upper()} for all matched rows", lambda:
             destination.is_file() and panel.status.text() == "Exported 80 rows.")
        if suffix == "json":
            exported = json.loads(destination.read_text(encoding="utf-8"))
            assert len(exported["rows"]) == 80 and exported["input_sha256"] == snapshot
        else:
            assert destination.read_bytes().startswith(b"\xef\xbb\xbf")

    selection = panel.results.grid.selectionModel()
    for row in (0, 1):
        selection.select(panel.results.grid.model().index(row, 0), QtCore.QItemSelectionModel.SelectionFlag.Select
                         | QtCore.QItemSelectionModel.SelectionFlag.Rows)
    click(panel, "Add selected sequence references")
    wait("Historical sequence view receives both selected round references", lambda:
         panel.tabs.currentIndex() == 1 and len(panel.references) == 2)
    panel.direction.setCurrentIndex(panel.direction.findData("both"))
    click(panel, "Align sequences")
    wait("Historical sequence overlays expose before and after positions and explicit gaps", lambda:
         panel.operation is None and len(panel.sequences.records) == 22
         and any(row["missing"] for row in panel.sequences.records) and bool(panel.overlay.figure.series()))
    capture(output / "historical-round-sequences.png")
    destination = output / "historical-sequence-export.json"
    with patch("n_crash.studio.v4_temporal.export_target", return_value=destination):
        click(panel, "Export sequences")
    wait("Historical sequences export signed positions from the same snapshot", lambda:
         destination.is_file() and panel.status.text() == "Exported 22 rows.")
    panel.tabs.setCurrentIndex(2)
    click(panel, "Build heatmap from matches")
    wait("Historical calendar heatmap shows selected aggregation", lambda:
         panel.operation is None and len(panel.cells) == 4 and panel.calendar_grid.rowCount() == 4)
    panel.open_cell(0, 16)
    wait("Historical calendar heatmap opens twenty underlying individual rounds", lambda:
         len(panel.cell_rows.records) == 20 and panel.cell_receipt["calendar_cell"] == ("2025-01-01", 15))
    capture(output / "historical-calendar-heatmap.png")
    destination = output / "historical-calendar-cell.json"
    with patch("n_crash.studio.v4_temporal.export_target", return_value=destination):
        click(panel, "Export selected calendar cell")
    wait("Historical calendar drill-down exports its aggregation and matched rows", lambda:
         destination.is_file() and panel.status.text() == "Exported 20 rows.")
    click(panel, "Open temporal feature experiment")
    wait("Historical Comparison opens the real temporal ablation experiment configuration", lambda:
         window.shell.current_page == "Experiment Manager"
         and window.v4.experiments.method.currentData() == "temporal-feature-ablation")


def fitted_fixture(path):
    from math import log

    import numpy as np

    from ..bayesian_predictive import holdout_receipt, restore_posterior
    from ..fitted_replay import restore_candidate
    from ..formula_library import LIBRARY, WINDOW, linear_formula

    parameters = {"affine": ("Logarithmic regression", {"variables": ["lag_1"], "response": "raw",
                             "intercept": .5, "coefficients": [2.]}),
                  "arima": ("ARIMA", {"order": [1, 1, 1, 0], "coefficients": [0., 0.]})}
    candidates = [{"id": key, "live_key": f"model:{name}", "formula_version": "1", "parameters": state,
                   "parameter_sha256": state_digest(state),
                   "preprocessing": {"columns": ["lag_1"], "median_fill": [1.]}, "status": "Rejected"}
                  for key, (name, state) in parameters.items()]
    method = next(method for method in LIBRARY if method.kind == "bayes")
    rng = np.random.default_rng(17)
    training = rng.normal(size=(32, len(method.features)))
    response = 2. + .3 * training[:, 0] + rng.normal(0., .05, size=len(training))
    model = linear_formula(training, response, method.features, method.kind)
    posterior_state = model.convergence["posterior"]
    posterior = restore_posterior(posterior_state, model.parameters, method.features, model.convergence)
    query = rng.normal(size=(6, len(method.features)))
    actual = 2. + .3 * query[:, 0]
    raw, _ = model.predict(query, None)
    receipt = holdout_receipt(posterior, posterior_state["sha256"], query, actual, np.arange(len(actual)), raw)
    candidates.append({"id": "bayesian", "live_key": f"model:{method.name}", "formula_version": "1",
                       "parameters": model.parameters, "parameter_sha256": state_digest(model.parameters),
                       "preprocessing": {"columns": list(method.features), "median_fill": np.median(training, axis=0).tolist()},
                       "convergence": model.convergence, "status": "Rejected",
                       "holdout": {"raw_outputs": raw.tolist(), "posterior_predictive": receipt}})
    saved = save_run(path, {"synthetic": True, "candidates": candidates,
                           "holdout_observations": [{"actual": value} for value in actual.tolist()],
                           "dataset": {"sha256": state_digest("synthetic fitted probes"),
                                       "cutoff": "2025-01-02T00:00:00+00:00"}}, {}, FORMULA_VERSION)
    evidence = {"source_run": saved["id"], "fixture": "Synthetic archived coefficients", "candidates": {}}
    for key, expected in {"affine": [2.5, -1.5], "arima": [2., 4.]}.items():
        reconstructed = restore_candidate(path, saved["id"], key)
        values = reconstructed.evaluate([[float("nan")], [-1.]], [[log(2.)] * WINDOW, [log(4.)] * WINDOW],
                                        columns=("lag_1",))
        if values != {"indices": [0, 1], "raw": expected, "points": [max(1., value) for value in expected],
                      "guarded": [False, False]}:
            raise RuntimeError(f"The immutable {key} fixture did not match its analytical values.")
        evidence["source_record_sha256"] = reconstructed.record_sha256
        evidence["candidates"][key] = {"parameter_sha256": reconstructed.parameter_sha256, "evaluated": values}
    return evidence


def benchmark_feature_fixture(path, timing_output):
    from ..feature_store import cached_rows, reference_rows
    from ..formula_lab import synthetic_rounds
    from ..research_data import select_rounds

    samples = synthetic_rounds("independent", 3, 180)
    starts = (samples[0].start + index * 12_000_000 for index in range(len(samples)))
    rounds = [replace(row, start=start, crash=start + 2_000_000, available=start + 3_000_000)
              for row, start in zip(samples, starts, strict=True)]
    first, last = utc_text(rounds[0].start), utc_text(rounds[-1].available)
    with closing(connect(path)) as db, db:
        db.execute("INSERT INTO capture_sessions VALUES (2,'recorded',?,?,'desktop benchmark fixture')", (first, last))
        db.executemany("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                           VALUES (2,?,?,?,?,?,0)""",
                       ((row.identifier, utc_text(row.start), utc_text(row.start), utc_text(row.crash), row.multiplier)
                        for row in rounds))
    run = run_research(path, 2., cutoff=last, recorded_session=2, development_only=True)
    assert run["status"] == "completed"
    archived = materialize(path, threshold=2., cutoff=last, recorded_session=2)
    samples = {"cache_loading_ms": [], "independent_replay_ms": []}
    with closing(connect(path, read_only=True)) as db:
        db.execute("BEGIN")
        cohort, _ = select_rounds(db, last, recorded_session=2)
        for _ in range(3):
            started = perf_counter()
            cached = cached_rows(db, archived["profile"])
            samples["cache_loading_ms"].append((perf_counter() - started) * 1_000.)
            started = perf_counter()
            rebuilt = {row[:3]: row for row in reference_rows(cohort, 2.)}
            samples["independent_replay_ms"].append((perf_counter() - started) * 1_000.)
            if cached != rebuilt or len(cached) != archived["rows"]:
                raise RuntimeError("The cached features differed from independent replay.")
    with timing_output.open("x", encoding="utf-8") as stream:
        json.dump({"scope": "Disposable recorded cohort, materialization and cohort selection excluded from timing",
                   "rounds": len(cohort), "rows": len(cached), "cohort_sha256": archived["dataset_hash"],
                   "rows_sha256": state_digest(list(sorted(cached.values()))), "exact_match": True,
                   "timings": {key: {"samples": values, "median": median(values)} for key, values in samples.items()}},
                  stream, indent=2)
    return run["id"], run["fitted_inputs"]["training_features"]["training_round_count"] * len(FEATURES)


def registry_dataset_fixture(capture, research):
    origin = microseconds("2025-07-01T10:00:00+00:00")
    with closing(connect(capture)) as db, db:
        db.execute("INSERT INTO capture_sessions VALUES (3,'live',?,NULL,'registry desktop fixture')", (utc_text(origin),))
        db.execute("INSERT INTO connections VALUES (3,'registry',NULL,'local',?,NULL)", (utc_text(origin),))
        for ordinal in range(1, 421):
            number = 2000 + ordinal
            key = f"feed-{number}"
            started = origin + ordinal * 12_000_000
            crash, observed = utc_text(started + 1_000_000), utc_text(started + 2_000_000)
            score = 1 + (ordinal % 17) * .19
            db.execute("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                          VALUES (3,?,?,?,?,?,?)""", (key, utc_text(started), utc_text(started), crash, score, LIVE))
            body = json.dumps({"type": 1, "target": "OnCrash", "arguments": [{"l": number, "f": score}]})
            message = save_message(db, 3, "registry", ordinal, observed, "incoming", body)
            db.execute("INSERT INTO round_events VALUES (3,?,?)", (key, message))
    return create_dataset(capture, research)["id"]


def interactive_registry_fixture(window, output, click, wait):
    from .registry_study import RegistryStudy

    desktop = window.v4
    dataset = registry_dataset_fixture(desktop.capture, desktop.research)
    window.open_page("Formula Builder")
    click(desktop.formula, "Browse registry")
    active_registry = lambda: next((item for item in desktop.formula.findChildren(Qt.QDialog)
                                    if item.windowTitle() == "Formula registry" and item.isVisible()), None)
    wait("Interactive registry opened with the existing formula catalog", active_registry)
    dialog = active_registry()
    listing = next(item for item in dialog.findChildren(Qt.QTableWidget)
                   if item.accessibleName() == "Matching formula versions")
    mode = QtCore.QItemSelectionModel.SelectionFlag.Select | QtCore.QItemSelectionModel.SelectionFlag.Rows
    listing.clearSelection()
    for name, family in (("Logarithmic regression", "Point library"), ("Quadratic", "User expression"),
                         ("Logistic regression", "Threshold probability")):
        row = next(i for i in range(listing.rowCount())
                   if listing.item(i, 0).text() == name and listing.item(i, 1).text() == family)
        listing.selectionModel().select(listing.model().index(row, 0), mode)
    study = dialog.findChild(RegistryStudy)
    tabs = next(widget for widget in dialog.findChildren(Qt.QTabWidget)
                if widget.accessibleName() == "Formula Registry workspaces")
    tabs.setCurrentIndex(1)
    evaluation_pane = tabs.currentWidget()
    wait("Registry keeps the catalog and evaluation controls accessible on the desktop", lambda:
         listing.viewport().height() >= 2 * listing.rowHeight(0)
         and dialog.frameGeometry().height() <= dialog.screen().availableGeometry().height()
         and evaluation_pane.widget() is study and study.run_button.isVisible())
    wait("Registry multi-selection and immutable dataset choices are bound", lambda:
         len(study.selected()) == 3 and study.datasets.findData(dataset) >= 0)
    selected_rows = [index.row() for index in listing.selectionModel().selectedRows()]
    unavailable = next(i for i in range(listing.rowCount()) if listing.item(i, 0).text() == "Streak-adjusted median")
    listing.clearSelection()
    listing.selectRow(unavailable)
    availability = next(label for label in dialog.findChildren(Qt.QLabel)
                        if label.accessibleName() == "Selected formula availability")
    wait("Registry explains archival availability on the selected definition",
         lambda: "Archived research definition" in availability.text())
    click(study, "Run evaluation")
    wait("Archive-only definitions explain why new evaluations are unavailable", lambda:
         "no offline evaluator" in study.status.text())
    listing.clearSelection()
    for row in selected_rows:
        listing.selectionModel().select(listing.model().index(row, 0), mode)
    study.datasets.setCurrentIndex(study.datasets.findData(dataset))
    study.threshold.setValue(2.2)
    study.window_minutes.setValue(20)
    study.recent_days.setValue(4)
    study.seed.setValue(23)
    authored = next(item for item in study.selected() if item["family"] == "User expression")
    click(study, "Configure parameters")
    parameters = next(window for window in study.findChildren(Qt.QDialog) if window.windowTitle() == "Configure authored parameters")
    field = next(item for item in parameters.findChildren(Qt.QDoubleSpinBox) if item.accessibleName().endswith(" · a"))
    field.setValue(.75)
    click(parameters, "Apply parameters")
    wait("Registry applies the authored version's typed parameter bounds", lambda:
         study.status.text() == "Formula parameters configured for the next evaluation.")
    click(study, "Create Experiment Manager job")
    wait("Registry created a draft in the existing Experiment Manager", lambda:
         study.archive and study.archive["experiment"]["state"] == "draft")
    draft = study.identifier
    click(study, "Open Experiment Manager")
    wait("Experiment Manager opened the exact registry draft", lambda:
         desktop.experiments.open_archive and desktop.experiments.open_archive["experiment"]["id"] == draft)
    dialog.show()
    click(study, "Cancel evaluation")
    wait("Registry cancels its saved job through the existing scheduler", lambda:
         study.archive and study.archive["experiment"]["state"] == "cancelled")
    click(study, "Run evaluation")
    wait("Registry worker evaluated all selected supported formulas", lambda:
         study.archive and study.archive["experiment"]["state"] == "completed" and study.compared, limit=70)
    identifier = study.identifier
    assert study.archive["result"]["configuration"]["threshold"] == 2.2
    assert study.archive["result"]["configuration"]["window_minutes"] == 20
    assert study.archive["result"]["configuration"]["recent_days"] == 4
    assert study.archive["result"]["configuration"]["seed"] == 23
    authors = next(row for row in study.groups()["multiplier"]["candidates"] if row["live_key"] == authored["key"])
    assert authors["parameters"] == {"a": .75}
    study.unit.setCurrentIndex(study.unit.findData("relative"))
    study.limit.setValue(8.)
    click(study, "Apply tolerance")
    wait("Registry shows matched estimates, actuals, errors and configured tolerance", lambda:
         study.compared and study.compared["unit"] == "relative" and study.compared["limit"] == 8.
         and len(study.compared["profiles"]) == 2 and study.history.rowCount() > 0)
    assert study.history.item(0, 5).text() and study.history.item(0, 6).text()
    if study.page.maximum() > 1:
        study.page.setValue(2)
        wait("Registry pages through matched historical rows", lambda: study.history.rowCount() > 0)
    study.domain.setCurrentIndex(study.domain.findData("probability"))
    wait("Registry presents probabilities separately on the same holdout identities", lambda:
         study.compared and study.compared["domain"] == "probability" and study.compared["matched_rounds"] > 0)
    click(study, "Open in Formula Laboratory")
    wait("Research Lab shows the registry's archived threshold benchmarks", lambda:
         window.research_panel.result and window.research_panel.result["id"] == identifier
         and window.research_panel.models.rowCount() == 1)
    dialog.show()
    window.reload_archive()
    click(study, "Open Formula Comparison")
    wait("Formula Comparison charts probability and event outcomes on a zero-to-one axis", lambda:
         window.replay.probability and window.replay.chart.probability and window.replay.matches.model().rowCount() > 0)
    wait("Background archive refresh preserves the exact registry probability replay", lambda:
         not window.archive_pending and window.replay.probability and window.replay.record.get("registry_job_id") == identifier)
    assert window.replay.tolerance.settings() == {"unit": "relative", "limit": 8.}
    tolerance_units = window.replay.tolerance.unit
    tolerance_units.setCurrentIndex(tolerance_units.findData("absolute"))
    assert window.replay.tolerance.limit.suffix() == ""
    tolerance_units.setCurrentIndex(tolerance_units.findData("relative"))
    window.replay.tolerance.limit.setValue(8.)
    probability_csv = output / "registry-probability-replay.csv"
    with patch.object(Qt.QFileDialog, "getSaveFileName", return_value=(str(probability_csv), "CSV files (*.csv)")):
        click(window.replay, "Export filtered replay CSV")
    assert "observed_event,estimated_probability" in probability_csv.read_text(encoding="utf-8-sig").splitlines()[0]
    original_csv = probability_csv.read_bytes()
    with (patch.object(Qt.QFileDialog, "getSaveFileName", return_value=(str(probability_csv), "CSV files (*.csv)")),
          patch.object(Qt.QMessageBox, "warning") as warning):
        click(window.replay, "Export filtered replay CSV")
    wait("Formula Comparison refuses an existing CSV and preserves its bytes", lambda:
         warning.call_count == 1 and "new destination" in warning.call_args.args[2]
         and probability_csv.read_bytes() == original_csv)
    dialog.show()
    study.domain.setCurrentIndex(study.domain.findData("multiplier"))
    wait("Registry restores multiplier comparisons", lambda: study.compared and study.compared["domain"] == "multiplier")
    click(study, "Open in Formula Laboratory")
    wait("Formula Laboratory reopened the registry fit and its parameters", lambda:
         window.research_panel.formulas.result and window.research_panel.formulas.result["dataset"]["id"] == dataset)
    dialog.show()
    click(study, "Open Formula Comparison")
    wait("Formula Comparison opened the same matched development cohort", lambda:
         (window.replay.record or {}).get("dataset", {}).get("id") == dataset and not window.replay.probability)
    assert window.replay.tolerance.settings() == {"unit": "relative", "limit": 8.}
    click(window.replay, "Residuals and tolerance sensitivity")
    wait("Registry multiplier archives support the existing verified residual diagnostics", lambda:
         desktop.tolerance_window is not None)
    registry_residual = output / "registry-residual-diagnostics.json"
    with patch("n_crash.studio.v4_desktop.export_target", return_value=registry_residual):
        click(desktop.tolerance_window, "Export verified diagnostics")
    wait("Registry residual export reopened and verified the immutable experiment source", registry_residual.is_file)
    residual = json.loads(registry_residual.read_text(encoding="utf-8"))
    assert residual["source_kind"] == "formula_registry" and residual["source_run"] == identifier
    desktop.tolerance_window.close()
    dialog.show()
    click(study, "Open Scientific Verification")
    wait("Scientific Verification selected the exact completed registry job", lambda:
         desktop.science.job.currentData() == identifier)
    click(desktop.science, "Verify experiment")
    wait("Scientific Verification independently checked the registry evaluation", lambda:
         desktop.science.status.text() == "Verification passed.", limit=70)
    dialog.show()
    click(study, "Open saved evaluation")
    wait("Registry reopened the saved job and its scientific receipt", lambda:
         study.verification and study.verification["passed"] and study.compared)
    assert study.fits.toPlainText().find('"verification"') >= 0
    with patch("n_crash.studio.registry_study.export_target", return_value=output / "interactive-registry.json"):
        click(study, "Export matched results")
    wait("Registry exported the configured tolerance and linked scientific receipt", lambda:
         study.status.text() == "Matched registry results exported.")
    exported = json.loads((output / "interactive-registry.json").read_text(encoding="utf-8"))
    assert exported["dataset"]["id"] == dataset and exported["verification"]["passed"]
    assert any(row["parameters"] == {"a": .75} and row["expression"] for row in exported["formulas"])
    screenshot = output / "interactive-formula-registry.png"
    if not dialog.grab().save(str(screenshot), "PNG"):
        raise RuntimeError("Could not capture the Formula Registry historical evaluation.")
    dialog.close()
    with screenshot.open("rb") as stream:
        return {"file": screenshot.name, "sha256": file_digest(stream, "sha256").hexdigest()}


class FixtureHTTP(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def _send(self, body, content_type):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/v1/models":
            self._send(b'{"data":[{"id":"local-fixture"}]}', "application/json")
            return
        self._send(b"""<!doctype html><meta charset=utf-8><title>N_CRASH local browser fixture</title>
            <body style="font: 18px Arial; background:#101826; color:#f8fafc; padding:35px">
            <h1>Local browser verification</h1><p>This page is served by the synthetic test fixture.</p></body>""",
                   "text/html; charset=utf-8")

    def do_POST(self):
        size = int(self.headers["Content-Length"])
        request = json.loads(self.rfile.read(size))
        assert request["model"] == "local-fixture"
        if request.get("stream"):
            body = "Streamed method:bayesian.\n"
            for message in request["messages"]:
                if message["content"].startswith("Approved research evidence\n"):
                    context = json.loads(message["content"].split("\n", 1)[1])
                    body += "\n".join(item["citation"] for item in context["archived_experiments"])
                    body += "\n" + "\n".join(item["citation"] for item in context.get("datasets", ()))
                    if "formula" in context:
                        body += "\n" + context["formula"]["citation"]
                    if "quality" in context:
                        quality = context["quality"]
                        body += f"\n{quality['citation']} reports {quality['counts']['verified']} verified observations."
            payload = json.dumps({"choices": [{"delta": {"content": body}}]})
            self._send(f"data: {payload}\n\ndata: [DONE]\n\n".encode(), "text/event-stream")
            return
        body = {"choices": [{"message": {"content": "Local fixture answered with method:bayesian."}}]}
        self._send(json.dumps(body).encode(), "application/json")


def run(window, output: Path):
    app = Qt.QApplication.instance()
    desktop = window.v4
    app.setQuitOnLastWindowClosed(False)
    output.mkdir(parents=True, exist_ok=False)
    screens = output / "screenshots"
    screens.mkdir()
    checks = []

    def wait(label, condition, limit=25):
        until = monotonic() + limit
        while monotonic() < until:
            app.processEvents()
            if condition():
                checks.append(label)
                return
            sleep(.015)
        raise RuntimeError(f"Timed out: {label}")

    def click(panel, label):
        button = next(item for item in panel.findChildren(Qt.QPushButton) if item.text() == label)
        if not button.isEnabled():
            raise RuntimeError(f"Unavailable control: {label}")
        button.click()

    def capture(target, widget=window):
        app.processEvents()
        if not widget.grab().save(str(target), "PNG"):
            raise RuntimeError(f"Could not capture {target.name}.")
        with target.open("rb") as stream:
            return file_digest(stream, "sha256").hexdigest()

    with ThreadingHTTPServer(("127.0.0.1", 0), FixtureHTTP) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        address = f"http://127.0.0.1:{server.server_port}"
        try:
            wait("Source capture schema and V4 sidecar opened", lambda: desktop.ready)
            details = {}

            def inspect_identity():
                dialog = app.activeModalWidget()
                if not isinstance(dialog, Qt.QDialog):
                    return
                try:
                    details.update((field.accessibleName(), field.text()) for field in dialog.findChildren(Qt.QLineEdit))
                    dialog.grab().save(str(screens / "build-details.png"), "PNG")
                finally:
                    dialog.reject()

            QtCore.QTimer.singleShot(35, inspect_identity)
            window.shell.build_info.click()
            identity = software_identity()
            wait("Build details show the exact source revision and build fingerprint as selectable text", lambda:
                 details.get("Source revision") == (identity.get("revision") or "Unavailable")
                 and details.get("Build fingerprint") == (identity.get("build_sha256") or "Unavailable")
                 and (screens / "build-details.png").is_file())
            desktop.window.set_status("Verification uses isolated synthetic observations and a local inference fixture.")
            window.open_page("Formula Builder")
            original_expression = desktop.formula.expression.toPlainText()
            desktop.formula.expression.setPlainText("(x^2-1)/(x-1)")
            click(desktop.formula, "Evaluate")
            wait("Formula Builder displays the exact excluded point beside both sampled curves", lambda:
                 desktop.formula.last is not None and desktop.formula.last["real_domain"].get("excluded") == "{1}"
                 and desktop.formula.domain.isVisible() and "Excluded  {1}" in desktop.formula.domain.text()
                 and [series[0] for series in desktop.formula.chart.last_plot[0]] == ["Function", "Derivative"])
            desktop.formula.expression.setPlainText(original_expression)
            click(desktop.formula, "Evaluate")
            wait("Formula evaluation and derivative chart", lambda:
                 desktop.formula.last is not None and desktop.formula.last["expression"] == original_expression)
            click(desktop.formula, "Save version")
            wait("Saved formula appears in existing registry", lambda: desktop.formula.saved.count() == 2)
            click(desktop.formula, "Browse registry")
            wait("Formula registry shows mathematical families and metadata", lambda:
                 any(item.windowTitle() == "Formula registry" for item in desktop.formula.findChildren(Qt.QDialog)))
            registry = next(item for item in desktop.formula.findChildren(Qt.QDialog)
                            if item.windowTitle() == "Formula registry")
            query = next(item for item in registry.findChildren(Qt.QLineEdit)
                         if item.placeholderText() == "Search name, family, expression or ID")
            query.setText("Quadratic")
            listing = next(item for item in registry.findChildren(Qt.QTableWidget)
                           if item.accessibleName() == "Matching formula versions")
            wait("Registry search found the exact archived formula", lambda:
                 listing.rowCount() > 0 and any(listing.item(row, 0).text() == "Quadratic"
                                                for row in range(listing.rowCount())))
            authored = next(row for row in range(listing.rowCount()) if listing.item(row, 1).text() == "User expression")
            listing.selectRow(authored)
            detail = next(item for item in registry.findChildren(Qt.QPlainTextEdit)
                          if item.accessibleName() == "Formula registry metadata")
            wait("Registry displays authored input, domain and independent validation status", lambda:
                 all(value in detail.toPlainText() for value in
                     ("input_definitions", "binary64", "user_authored_unvalidated", "exact_definition_available")))
            fitted = fitted_fixture(desktop.capture)
            query.setText("Logarithmic regression")
            built_in = next(row for row in range(listing.rowCount())
                            if listing.item(row, 0).text() == "Logarithmic regression")
            listing.selectRow(built_in)
            archive_id = next(item for item in registry.findChildren(Qt.QLineEdit)
                              if item.placeholderText() == "Archived research run or evaluation ID")
            archive_id.setText(fitted["source_run"])
            click(registry, "Load archived evidence")
            wait("Registry loads the exact version and its archived development verdict", lambda:
                 all(value in detail.toPlainText() for value in
                     (fitted["source_record_sha256"], '"development_verdict": "Rejected"',
                      '"fitted_state": "reconstruction_verified"')))
            query.setText("Bayesian regression")
            bayesian_row = next(row for row in range(listing.rowCount())
                                if listing.item(row, 0).text() == "Bayesian regression")
            listing.selectRow(bayesian_row)
            wait("Registry displays verified Bayesian holdout calibration and prior sensitivity", lambda:
                 all(value in detail.toPlainText() for value in
                     ('"status": "holdout_verified"', '"observed_coverage"', '"conditional_prior_sensitivity"')))
            (output / "bayesian-registry.json").write_text(detail.toPlainText(), encoding="utf-8")
            registry.close()
            desktop.formula.saved.setCurrentIndex(1)
            click(desktop.formula, "Compare with saved version")
            wait("Safe formula comparison established exact equivalence", lambda:
                 '"established": true' in desktop.formula.output.toPlainText())
            original_expression = desktop.formula.expression.toPlainText()
            desktop.formula.expression.setPlainText(f"where_lt(x,0,{original_expression},{original_expression})")
            click(desktop.formula, "Compare with saved version")
            wait("Formula Builder verifies exact piecewise values and boundaries", lambda:
                 "Exact piecewise values" in desktop.formula.output.toPlainText())
            capture(screens / "piecewise-equivalence.png")
            (output / "piecewise-equivalence.json").write_text(desktop.formula.output.toPlainText(), encoding="utf-8")
            desktop.formula.expression.setPlainText(original_expression)

            window.open_page("V4 Data Intelligence")
            click(desktop.quality, "Audit quality")
            wait("Quality audit verified 80 fixture receipts", lambda: desktop.quality.last and
                 desktop.quality.last["quality"]["verified"] == 80)
            wait("Quality decision evidence accounts for every examined round", lambda:
                 desktop.quality.last["decision_evidence"]["round_count"] == desktop.quality.last["rows_examined"]
                 and desktop.quality.last["decision_evidence"]["round_decisions_sha256"] ==
                 state_digest(desktop.quality.last["decision_evidence"]["round_decisions"]))
            click(desktop.quality, "Check storage")
            wait("Storage checks found the expected schema and valid foreign keys", lambda:
                 desktop.quality.storage_report and desktop.quality.storage_report["integrity"] == "ok"
                 and desktop.quality.storage_report["foreign_key_valid"])
            with patch("n_crash.studio.v4_data.export_target", return_value=output / "storage-checks.json"):
                click(desktop.quality, "Export storage checks")
            wait("Read-only storage checks exported", lambda: (output / "storage-checks.json").is_file())
            normalization = desktop.quality.storage_report["ingress_normalization"]
            assert normalization["attempts"] == 5 and normalization["parsed_messages_without_round_links"] == 2
            receipt_target = output / "ingress-normalization.jsonl"
            with patch("n_crash.studio.v4_data.export_target", return_value=receipt_target):
                click(desktop.quality, "Export ingress normalization")
                wait("Ingress normalization export completed", lambda:
                     desktop.quality.status.text() == "Ingress normalization exported.")
            receipt_text = receipt_target.read_text(encoding="utf-8")
            receipts = [json.loads(line) for line in receipt_text.splitlines()]
            assert [row["disposition"] for row in receipts] == ["accepted", "accepted", "duplicate", "accepted", "rejected"]
            assert receipts[0]["message_has_round_link"]
            assert receipts[1]["message_id"] == receipts[2]["message_id"] and not receipts[1]["message_has_round_link"]
            assert "synthetic-ingress-secret" not in receipt_text and "malformed-private-fixture" not in receipt_text
            wait("Quarantined feature shows its recorded and expected digests", lambda:
                 desktop.quality.feature_table.rowCount() == 1 and
                 desktop.quality.feature_table.item(0, 7).text() == "a" * 64 and
                 desktop.quality.feature_table.item(0, 8).text() != "a" * 64 and
                 desktop.quality.feature_table.item(0, 10).text() == "quarantined")
            desktop.quality.tabs.setCurrentWidget(desktop.quality.feature_table.parentWidget())
            evidence = output / "feature-evidence.json"
            with patch("n_crash.studio.v4_data.export_target", return_value=evidence):
                click(desktop.quality, "Export feature evidence")
            wait("Feature evidence JSON exported", lambda: desktop.quality.status.text() == "Feature evidence exported.")
            timeline = desktop.quality.timeline
            desktop.quality.tabs.setCurrentWidget(timeline)
            wait("Daily quality timeline matches the development audit", lambda:
                 timeline.view["totals"]["verified"] == 80 and timeline.view["totals"]["quarantined_features"] == 1
                 and timeline.view["totals"]["gaps_started"] == 3 and len(timeline.chart.figure.series()) == 1)
            timeline.dates[1].setDate(QtCore.QDate(2025, 1, 1))
            click(timeline, "Apply dates")
            wait("Filtered quality timeline opens dated gap and feature evidence", lambda:
                 timeline.view["totals"]["verified"] == 20 and timeline.days.rowCount() == 1 and
                 timeline.evidence.rowCount() >= 2)
            timeline_export = output / "quality-timeline.json"
            with patch("n_crash.studio.v4_data.export_target", return_value=timeline_export):
                click(desktop.quality, "Export timeline")
            wait("Quality timeline exported the selected date range", lambda:
                 desktop.quality.status.text() == "Quality timeline exported." and timeline_export.is_file())
            timeline_screenshot = capture(output / "quality-timeline.png")
            click(desktop.quality, "Freeze dataset")
            wait("Immutable V4 dataset shown in version table", lambda: desktop.quality.versions.rowCount() == 1)
            dataset_id = list_datasets(desktop.research)[0]["id"]
            desktop.quality.tabs.setCurrentWidget(desktop.quality.versions.parentWidget())
            desktop.quality.versions.selectRow(0)
            lineage_target = output / "dataset-lineage.json"
            with patch("n_crash.studio.v4_data.export_target", return_value=lineage_target):
                click(desktop.quality, "Export selected dataset lineage")

            def valid_lineage():
                if desktop.quality.status.text() != "Dataset lineage exported.":
                    return False
                lineage = json.loads(lineage_target.read_text(encoding="utf-8"))
                receipts = lineage["original_ingress"]
                return (lineage["id"] == dataset_id and lineage["status"] == "recorded" and len(receipts) == 80
                        and all("body" not in receipt for receipt in receipts)
                        and lineage["normalization_link_count"] == 1 and lineage["unrecorded_normalization_count"] == 79
                        and receipts[0]["normalization"]["receipt_id"] ==
                        desktop.quality.storage_report["ingress_normalization"]["preview"][-1]["id"])

            wait("Frozen dataset lineage export identifies the 80 original receipts", valid_lineage)
            verify_betting_activity(desktop, output, wait, capture)
            verify_historical_comparison(window, output, wait, click, capture)
            window.open_page("V4 Data Intelligence")

            window.open_page("Experiment Manager")
            work = desktop.experiments
            wait("Historical dataset offered to experiments", lambda: work.dataset.findData(dataset_id) >= 0)
            work.name.setText("Synthetic fixture threshold-rate study")
            work.objective.setText("Independently verify the historical threshold-rate posterior")
            work.thread_limit.setCurrentIndex(work.thread_limit.findData(1))
            work.method.setCurrentIndex(work.method.findData("bayesian"))
            work.dataset.setCurrentIndex(work.dataset.findData(dataset_id))
            work.draws.setValue(40)
            work.options.setText('{"prior":2}')
            click(work, "Review draft")
            wait("Invalid prior shows actionable guidance beside the draft controls", lambda:
                 '{"prior":[2,4]}' in work.status.text() and work.status.isVisible()
                 and work.controls.indexOf(work.status) > work.controls.indexOf(work.actions))
            capture(screens / "draft-prior-guidance.png")
            work.options.clear()
            click(work, "Review draft")
            review_dialog = lambda: next((dialog for dialog in work.findChildren(Qt.QDialog)
                                         if dialog.isVisible() and dialog.windowTitle() == "Review experiment draft"), None)
            wait("Guided draft shows cohort, schedule and registered assumptions before queueing", lambda:
                 review_dialog() and all(any(marker in label.text() for label in review_dialog().findChildren(Qt.QLabel))
                                         for marker in ("Scheduled (Istanbul)", dataset_id[:12], "exchangeable trials")))
            capture(screens / "reviewed-experiment-draft.png")
            click(review_dialog(), "Queue reviewed experiment")
            wait("Spawned research worker archived a result", lambda: bool(work.rows) and
                 work.rows[0]["state"] == "completed")
            if sys.platform == "win32":
                wait("Windows worker reported an active commit limit", lambda: desktop.worker_limit.value > 0)
            identifier = work.rows[0]["id"]
            frozen = experiments.read(desktop.research, identifier)["result"]
            if (frozen["configuration"]["objective"] != work.objective.text()
                    or frozen["resource_allocation"]["numerical_thread_ceiling"] != 1):
                raise RuntimeError("The immutable objective or worker ceiling differs from the selected job.")
            checks.append("Experiment archived the research objective and enforced its numerical thread ceiling")
            work.queue.selectRow(0)
            click(work, "Open result")
            wait("Experiment report and posterior curve displayed", lambda: "result_sha256" in work.output.toPlainText()
                 and len(work.chart.figure.series()) == 1)

            for kind, label in (("violin", "Archived cohort violin plot"),
                                ("correlation", "Archived cohort lag correlation matrix"),
                                ("posterior", "Independent posterior sampling diagnostic")):
                work.plot_kind.setCurrentIndex(work.plot_kind.findData(kind))
                wait(label, lambda: work.diagnostic.isVisible() and work.diagnostic.pixmap() is not None)
            for kind, label, caption, series_count in (
                ("histogram", "Archived multiplier histogram", "80 archived observations", 1),
                ("ecdf", "Archived empirical cumulative distribution", "Uses all 80 observations", 1),
                ("quantile", "Archived normal Q–Q plot", "interquartile reference line", 2),
                ("rolling", "Archived rolling quantiles", "exactly 30 trailing observations", 3),
            ):
                work.plot_kind.setCurrentIndex(work.plot_kind.findData(kind))
                wait(label, lambda: len(work.chart.figure.series()) == series_count and caption in work.status.text())
            work.window_size.setValue(12)
            work.window_size.editingFinished.emit()
            wait("Rolling window change recomputed the archived values", lambda:
                 len(work.chart.figure.series()) == 3 and "exactly 12 trailing observations" in work.status.text())
            series = work.chart.figure.series()[1]
            point = series.at(10)
            inspected = work.chart.inspect_at(work.chart.figure.mapToPosition(point, series))
            wait("Chart crosshair reports the exact stored plotted value", lambda:
                 work.chart.crosshair.isVisible() and "Median" in inspected and repr(point.y()) in inspected)
            work.chart.crosshair.hide()
            chart_evidence = {"rolling-quantiles.png": capture(output / "rolling-quantiles.png")}
            work.plot_kind.setCurrentIndex(work.plot_kind.findData("box"))
            wait("Archived cohort box plot", lambda: work.diagnostic.isVisible() and
                 "Boxes show the middle 50%" in work.diagnostic.toolTip())
            work.plot_kind.setCurrentIndex(work.plot_kind.findData("calendar"))
            wait("Archived historical calendar heatmap", lambda: work.diagnostic.isVisible() and
                 "Calendar page 1 of 2 · 40 observations" in work.diagnostic.toolTip())
            work.calendar_page.setValue(2)
            work.calendar_page.editingFinished.emit()
            wait("Historical calendar opened the earlier date page", lambda: work.diagnostic.isVisible() and
                 "Calendar page 2 of 2 · 40 observations" in work.diagnostic.toolTip())
            chart_evidence["historical-calendar.png"] = capture(output / "historical-calendar.png")
            work.plot_kind.setCurrentIndex(work.plot_kind.findData("uncertainty"))
            wait("Archived uncertainty intervals rendered", lambda: work.diagnostic.isVisible() and
                 "credible interval" in work.diagnostic.toolTip())
            work.plot_kind.setCurrentIndex(work.plot_kind.findData("progress"))
            wait("Immutable numeric experiment progress history rendered", lambda:
                 len(work.chart.figure.series()) == 1 and work.chart.figure.series()[0].name() == "Recorded progress"
                 and "completed" in work.chart.toolTip())
            progress_series = work.chart.figure.series()[0]
            work.draw_result()
            if work.chart.figure.series()[0] is not progress_series:
                raise RuntimeError("An unchanged progress chart was rebuilt.")
            checks.append("Repeated identical chart data retained its existing series")
            click(work, "Chronological diagnostics")
            wait("Archived stationarity and change-point diagnostics", lambda:
                 "chronological_half_divergence_bits" in work.output.toPlainText() and
                 "stationarity" in work.output.toPlainText())
            wait("Chronological CUSUM includes an independent boundary, score and permutation check", lambda:
                 json.loads(work.output.toPlainText()).get("change_point_verification", {}).get("passed"))
            wait("Chronological ADF and KPSS include independent statistics, lags and probability checks", lambda:
                 json.loads(work.output.toPlainText()).get("stationarity_verification", {}).get("passed"))
            wait("Chronological window comparison verifies the peak and leakage fractions", lambda:
                 json.loads(work.output.toPlainText()).get("spectral_window_verification", {}).get("passed"))
            (output / "scientific-fixture.json").write_text(work.output.toPlainText(), encoding="utf-8")
            work.plot_kind.setCurrentIndex(work.plot_kind.findData("calendar"))
            window.open_page("Scientific Verification")
            science = desktop.science
            wait("Completed run offered for independent verification", lambda: science.job.findData(identifier) > 0)
            science.job.setCurrentIndex(science.job.findData(identifier))
            click(science, "Verify experiment")
            wait("Verification receipt passed", lambda: science.status.text() == "Verification passed.")
            wait("Verification shows expected checks and limitations alongside the archived receipt", lambda:
                 "Expected checks" in science.output.toPlainText()
                 and "do not establish future performance" in science.output.toPlainText()
                 and json.loads(science.raw_receipt.toPlainText())["passed"])
            wait("Verification distinguishes observed serial dependence from model assumptions", lambda:
                 "serial" in science.output.toPlainText().lower() and
                 "serial_dependence" in json.loads(science.raw_receipt.toPlainText())["assumption_evidence"])
            click(science, "Run independent references")
            wait("All nine independent numerical comparisons passed", lambda: science.reference_rows.rowCount() == 9)
            click(science, "Run negative controls")
            wait("Five supplementary independent controls passed", lambda:
                 science.status.text() == "5 of 5 numerical checks passed.")

            distribution = experiments.create(desktop.research, "Consolidated statistical verification", "distribution",
                                              dataset=dataset_id, config=experiments.Configuration(draws=20))
            experiments.request(desktop.research, distribution, "queued")
            wait("Frozen distribution result completed", lambda: experiments.read(desktop.research, distribution)["result"] is not None)
            click(science, "Refresh history")
            wait("Frozen distribution result offered for verification", lambda: science.job.findData(distribution) > 0)
            science.job.setCurrentIndex(science.job.findData(distribution))
            click(science, "Verify experiment")
            wait("Archived raw probabilities and both corrections passed independent verification", lambda:
                 science.status.text() == "Verification passed." and
                 json.loads(science.raw_receipt.toPlainText())["checks"]["distribution_archive_references"])
            wait("Gamma and Weibull models pass independent likelihood and probability checks", lambda:
                 json.loads(science.raw_receipt.toPlainText())["checks"]["positive_distribution_references"] and
                 "versioned Gamma and Weibull fits" in science.output.toPlainText())
            wait("Log-Student-t passes independent probability and optimizer references", lambda:
                 json.loads(science.raw_receipt.toPlainText())["checks"]["log_student_t_references"] and
                 "fixed-degree log-Student-t fit" in science.output.toPlainText())
            wait("Log-Gaussian mixture passes numerical references with archived stopping evidence", lambda:
                 json.loads(science.raw_receipt.toPlainText())["checks"]["log_gaussian_mixture_references"] and
                 "log-Gaussian mixture matches" in science.output.toPlainText())
            capture(screens / "profiled-distribution-verification.png")
            for attempt in range(3):
                science.raw_receipt.clear()
                click(science, "Read archived receipt")
                wait(f"Consolidated statistical receipt reopened on attempt {attempt + 1}", lambda:
                     bool(science.raw_receipt.toPlainText())
                     and json.loads(science.raw_receipt.toPlainText()).get("verification_sha256"), limit=5)
            (output / "statistical-verification.json").write_text(science.raw_receipt.toPlainText(), encoding="utf-8")
            correction_row = next(i for i in range(science.reference_rows.rowCount())
                                  if science.reference_rows.index(i, 1).data() == "KS holm")
            science.references.scrollTo(science.reference_rows.index(correction_row, 1))
            science.references.selectRow(correction_row)
            capture(screens / "statistical-verification.png")

            window.open_page("Experiment Manager")
            report = output / "experiment-fixture.pdf"
            with patch("n_crash.studio.v4_experiments.export_target", return_value=report):
                click(work, "Export report")
            wait("Archived experiment report exported as PDF", lambda:
                 work.status.text() == "Experiment report exported." and report.is_file() and
                 report.read_bytes().startswith(b"%PDF-"))

            work.tabs.setCurrentIndex(1)
            click(work, "Refresh")
            wait("The verified distribution is listed in Experiment Manager", lambda: any(
                work.queue.item(index, 0).text() == "Consolidated statistical verification"
                for index in range(work.queue.rowCount())))
            distribution_index = next(index for index in range(work.queue.rowCount())
                                      if work.queue.item(index, 0).text() == "Consolidated statistical verification")
            work.queue.selectRow(distribution_index)
            click(work, "Open result")
            wait("Experiment Manager opens the saved log-Student-t fit", lambda: work.open_archive and
                 work.open_archive["experiment"]["id"] == distribution and "log_student_t_fit" in work.output.toPlainText())
            work.plot_kind.setCurrentIndex(work.plot_kind.findData("ecdf"))
            wait("Historical CDF overlays the archived log-Student-t quantiles", lambda: work.chart.isVisible()
                 and "five archived quantile checkpoints" in work.chart.toolTip())
            capture(screens / "log-student-t-historical-cdf.png")
            with patch.object(Qt.QFileDialog, "getSaveFileName", return_value=(str(output / "log-student-t-report.json"), "JSON (*.json)")):
                click(work, "Export report")
                wait("Log-Student-t parameters and verification exported", lambda: work.status.text() == "Experiment report exported.")
            student_report = json.loads((output / "log-student-t-report.json").read_text(encoding="utf-8"))
            fit_checks = student_report["verification"]["checks"]
            assert fit_checks["log_student_t_references"] and fit_checks["log_gaussian_mixture_references"]

            verify_extreme_values(window, desktop, output, wait, click, capture)

            other = experiments.create(desktop.research, "Synthetic comparison experiment", "simulation",
                                       config=experiments.Configuration(draws=20, size=16))
            experiments.request(desktop.research, other, "queued")
            wait("Second disposable experiment completed", lambda: experiments.read(desktop.research, other)["result"] is not None)
            randomness = experiments.create(desktop.research, "Synthetic randomness assumptions", "randomness",
                                            config=experiments.Configuration(draws=20, synthetic_count=144))
            experiments.request(desktop.research, randomness, "queued")
            wait("Disposable randomness experiment completed", lambda:
                 experiments.read(desktop.research, randomness)["result"] is not None)
            click(work, "Refresh")
            wait("Randomness experiment shown in queue", lambda: any(row["id"] == randomness for row in work.rows))
            work.plot_kind.setCurrentIndex(work.plot_kind.findData(None))
            work.queue.selectRow(next(index for index, row in enumerate(work.rows) if row["id"] == randomness))
            click(work, "Open result")
            wait("Randomness results explain test-specific null hypotheses and limitations", lambda:
                 all(name in work.output.toPlainText() for name in
                     ("test_assumptions", "Dickey–Fuller unit-root Monte Carlo", "Gaussian random walk", "Ljung–Box")))
            randomness_report = output / "randomness-assumptions.json"
            with patch("n_crash.studio.v4_experiments.export_target", return_value=randomness_report):
                click(work, "Export report")
            wait("Randomness export includes the same statistical assumptions", lambda:
                 work.status.text() == "Experiment report exported." and randomness_report.is_file()
                 and len(json.loads(randomness_report.read_text(encoding="utf-8"))["summary"]["test_assumptions"]["tests"]) == 18)
            window.open_page("Scientific Verification")
            wait("Randomness archive offered for verification", lambda: science.job.findData(randomness) > 0)
            science.job.setCurrentIndex(science.job.findData(randomness))
            click(science, "Verify experiment")
            wait("Randomness verification archived all 18 synthetic operating curves", lambda:
                 "Synthetic operating characteristics for 18 named tests" in science.output.toPlainText()
                 and json.loads(science.raw_receipt.toPlainText())["passed"])
            wait("Scientific Verification checked archived PACF and CUSUM", lambda:
                 all(json.loads(science.raw_receipt.toPlainText())["checks"][name]
                     for name in ("archived_pacf", "archived_change_point")))
            click(science, "Read archived receipt")

            def matched_serial_controls():
                if "Independent Gaussian and Laplace controls" not in science.output.toPlainText():
                    return False
                saved = json.loads(science.raw_receipt.toPlainText())
                if not saved.get("verification_sha256"):
                    return False
                generators = saved["randomness_serial_controls"]["generators"]
                return [item["marginal"] for item in generators] == ["Gaussian", "Laplace"] and all(
                    len(item["tests"]) == 13 and item["tests"][0]["iid_rejection"]["rate"] < .15
                    and item["tests"][0]["dependent_rejection"]["rate"] > .9 for item in generators)

            wait("Archived Gaussian and Laplace controls distinguish independent and dependent samples",
                 matched_serial_controls)
            (output / "randomness-verification.json").write_text(science.raw_receipt.toPlainText(), encoding="utf-8")
            information = experiments.create(desktop.research, "Frozen information uncertainty", "information",
                                             dataset=dataset_id, config=experiments.Configuration(draws=20))
            experiments.request(desktop.research, information, "queued")
            wait("Frozen information experiment completed", lambda: experiments.read(desktop.research, information)["result"] is not None)
            click(science, "Refresh history")
            wait("Archived information result offered in Scientific Verification", lambda: science.job.findData(information) > 0)
            science.job.setCurrentIndex(science.job.findData(information))
            click(science, "Verify experiment")

            def historical_information_receipt():
                if "finite-sample uncertainty and binning sensitivity" not in science.output.toPlainText():
                    return False
                saved = json.loads(science.raw_receipt.toPlainText())
                analysis = saved["information_uncertainty"]
                rows = analysis["binning_sensitivity"]
                return (saved["passed"] and saved["checks"]["information_reference_estimates"]
                        and analysis["dataset_id"] == dataset_id and analysis["observations"] == 80
                        and [row["requested_bins"] for row in rows] == [3, 5, 8]
                        and all(len(row["measurements"]) == 7 for row in rows))

            wait("Frozen information verification reconciles all seven estimates and their uncertainty",
                 historical_information_receipt)
            wait("Joint entropy, normalized mutual information, directed KL and sample entropy verified", lambda:
                 "Versioned information measures" in science.output.toPlainText()
                 and json.loads(science.raw_receipt.toPlainText())["information_archived_references"]["extended_metrics"]["passed"])
            capture(screens / "extended-information-verification.png")
            click(science, "Read archived receipt")
            wait("Information uncertainty reopened from its checksummed receipt", lambda:
                 json.loads(science.raw_receipt.toPlainText()).get("verification_sha256") is not None)
            (output / "information-verification.json").write_text(science.raw_receipt.toPlainText(), encoding="utf-8")

            window.open_page("Experiment Manager")
            work.method.setCurrentIndex(work.method.findData("bayesian_bands"))
            work.name.setText("Historical Bayesian multiplier bands acceptance")
            work.draws.setValue(20)
            wait("Bayesian multiplier bands can use a frozen historical cohort", lambda:
                 work.method.currentData() == "bayesian_bands" and work.dataset.findData(dataset_id) >= 0)
            work.dataset.setCurrentIndex(work.dataset.findData(dataset_id))
            click(work, "Create and queue")
            wait("Bayesian multiplier-band study completed on the frozen fixture", lambda:
                 any(row["name"] == "Historical Bayesian multiplier bands acceptance" and row["state"] == "completed"
                     for row in work.rows))
            bands = next(row["id"] for row in work.rows if row["name"] == "Historical Bayesian multiplier bands acceptance")
            window.open_page("Scientific Verification")
            wait("Bayesian multiplier-band result offered for verification", lambda: science.job.findData(bands) > 0)
            science.job.setCurrentIndex(science.job.findData(bands))
            click(science, "Verify experiment")
            wait("Scientific Verification matched the chronological Bayesian predictive counts", lambda:
                 science.reference_rows.rowCount() == 4 and science.status.text() == "Verification passed."
                 and "60 training observations · 20 holdout observations" in science.output.toPlainText())
            click(science, "Read archived receipt")
            wait("Bayesian bands reopened from the checksummed archive", lambda:
                 json.loads(science.raw_receipt.toPlainText()).get("verification_sha256") is not None)
            wait("Bayesian fixed-prior and hierarchical predictive intervals passed independent verification", lambda:
                 all(json.loads(science.raw_receipt.toPlainText())["checks"][name] for name in
                     ("bayesian_band_marginals", "bayesian_band_hierarchy")))
            capture(screens / "bayesian-hierarchy-verification.png")
            (output / "bayesian-bands-verification.json").write_text(science.raw_receipt.toPlainText(), encoding="utf-8")

            window.open_page("Experiment Manager")
            work.tabs.setCurrentIndex(1)
            work.queue.selectRow(next(index for index, row in enumerate(work.rows) if row["id"] == bands))
            click(work, "Open result")
            wait("Reopened the frozen Bayesian bands archive", lambda:
                 work.open_archive and work.open_archive["experiment"]["id"] == bands)
            work.plot_kind.setCurrentIndex(work.plot_kind.findData("hierarchical-uncertainty"))
            wait("Archived Bayesian hierarchy intervals rendered with all axes visible", lambda:
                 entire_diagnostic_visible(work.diagnostic) and "finite concentration hierarchy" in work.diagnostic.toolTip())
            capture(screens / "bayesian-hierarchy-intervals.png")
            standard_size = window.size()
            window.resize(1150, 740)
            wait("Compact desktop retains the full Bayesian interval chart", lambda: entire_diagnostic_visible(work.diagnostic))
            capture(screens / "bayesian-hierarchy-intervals-compact.png")
            window.resize(standard_size)
            work.tabs.setCurrentIndex(0)

            window.open_page("Experiment Manager")
            work.method.setCurrentIndex(work.method.findData("simulation_paired_sign"))
            wait("Exact paired simulation uses synthetic trials", lambda:
                 work.method.currentData() == "simulation_paired_sign" and not work.dataset.isEnabled())
            simulation_title = "Exact paired sign acceptance"
            work.name.setText(simulation_title)
            work.draws.setValue(24)
            work.options.setText('{"size":20}')
            click(work, "Create and queue")
            wait("Paired sign simulation completed through Experiment Manager", lambda:
                 any(row["name"] == simulation_title and row["state"] == "completed" for row in work.rows))
            simulation = next(row["id"] for row in work.rows if row["name"] == simulation_title)
            window.open_page("Scientific Verification")
            wait("Paired sign result offered for independent verification", lambda: science.job.findData(simulation) > 0)
            science.job.setCurrentIndex(science.job.findData(simulation))
            click(science, "Verify experiment")
            wait("Exact paired sign rates and Wilson uncertainty passed independent verification", lambda:
                 science.status.text() == "Verification passed." and science.reference_rows.rowCount() == 12)
            click(science, "Read archived receipt")
            wait("Exact simulation verification reopened from its receipt", lambda:
                 json.loads(science.raw_receipt.toPlainText()).get("verification_sha256") is not None)
            (output / "paired-sign-verification.json").write_text(science.raw_receipt.toPlainText(), encoding="utf-8")

            window.open_page("Experiment Manager")
            work.tabs.setCurrentIndex(0)
            work.method.setCurrentIndex(work.method.findData("historical-interval-coverage"))
            work.name.setText("Historical coverage grid acceptance")
            work.options.setText("{}")
            wait("Historical coverage offers the frozen development cohort and registered grid",
                 lambda: work.dataset.findData(dataset_id) > 0 and work.coverage_grid.isVisible())
            work.dataset.setCurrentIndex(work.dataset.findData(dataset_id))
            work.coverage_grid.setChecked(True)
            wait("The grid preset fixes the block size, seed and draws", lambda:
                 not any(item.isVisible() for item in (work.block_size, work.seed, work.draws)))
            click(work, "Create and queue")
            wait("The background worker archives the historical coverage grid", lambda:
                 any(row["name"] == "Historical coverage grid acceptance" and row["state"] == "completed"
                     for row in work.rows))
            coverage = next(row["id"] for row in work.rows if row["name"] == "Historical coverage grid acceptance")
            window.open_page("Scientific Verification")
            wait("Archived grid appears in Scientific Verification", lambda: science.job.findData(coverage) > 0)
            science.job.setCurrentIndex(science.job.findData(coverage))
            click(science, "Verify experiment")
            wait("The immutable short cohort passes the independent coverage grid checks", lambda:
                 science.status.text() == "Verification passed."
                 and json.loads(science.raw_receipt.toPlainText())["checks"]["historical_coverage_references"])
            capture(screens / "historical-coverage-grid.png")
            (output / "historical-coverage-grid.json").write_text(science.raw_receipt.toPlainText(), encoding="utf-8")
            window.open_page("Experiment Manager")
            work.tabs.setCurrentIndex(0)
            work.method.setCurrentIndex(work.method.findData("synthetic-observation-likelihood"))
            work.name.setText("Synthetic instrument joint likelihood")
            work.seed.setValue(161803)
            work.options.setText('{"synthetic_count":1024}')
            wait("Rounded and censored fitting uses the registered synthetic instruments",
                 lambda: not work.dataset.isEnabled() and not work.control.isEnabled())
            click(work, "Create and queue")
            wait("Joint likelihood worker archives the two instrument fits",
                 lambda: any(row["name"] == "Synthetic instrument joint likelihood" and row["state"] == "completed"
                             for row in work.rows))
            instrument = next(row["id"] for row in work.rows if row["name"] == "Synthetic instrument joint likelihood")
            window.open_page("Scientific Verification")
            wait("Synthetic observation likelihood appears in Scientific Verification",
                 lambda: science.job.findData(instrument) > 0)
            science.job.setCurrentIndex(science.job.findData(instrument))
            click(science, "Verify experiment")
            wait("Independent instrument likelihood, fitting and quantile checks pass", lambda:
                 science.status.text() == "Verification passed." and
                 json.loads(science.raw_receipt.toPlainText())["checks"]["instrument_likelihood_references"])
            capture(screens / "synthetic-observation-likelihood.png")
            (output / "synthetic-instrument-verification.json").write_text(science.raw_receipt.toPlainText(), encoding="utf-8")

            if tail_fixture := os.environ.get("N_CRASH_AUDIT_TAIL_SOURCE"):
                fixture_path = Path(tail_fixture).resolve()
                expected = os.environ.get("N_CRASH_AUDIT_TAIL_SHA256")
                with fixture_path.open("rb") as source:
                    assert expected and file_digest(source, "sha256").hexdigest() == expected
                tail_id = create_dataset(fixture_path, desktop.research)["id"]
                window.open_page("Experiment Manager")
                work.tabs.setCurrentIndex(0)
                work.method.setCurrentIndex(work.method.findData("historical-tail-uncertainty"))
                work.name.setText("Historical tail uncertainty acceptance")
                work.options.setText("{}")
                work.draws.setValue(20)
                work.block_size.setValue(16)
                wait("Historical tail uncertainty selects a frozen cohort", lambda: work.dataset.findData(tail_id) > 0)
                work.dataset.setCurrentIndex(work.dataset.findData(tail_id))
                click(work, "Create and queue")
                wait("Session tail bootstrap completed in the background", lambda:
                     any(row["name"] == "Historical tail uncertainty acceptance" and row["state"] == "completed"
                         for row in work.rows))
                tail_job = next(row["id"] for row in work.rows if row["name"] == "Historical tail uncertainty acceptance")
                window.open_page("Scientific Verification")
                wait("Historical tail result can be verified", lambda: science.job.findData(tail_job) > 0)
                science.job.setCurrentIndex(science.job.findData(tail_job))
                click(science, "Verify experiment")
                wait("Within-session tail intervals and support pass independent verification", lambda:
                     science.status.text() == "Verification passed."
                     and json.loads(science.raw_receipt.toPlainText())["checks"]["tail_uncertainty_references"],
                     limit=60)
                capture(screens / "historical-tail-uncertainty.png")
                (output / "tail-uncertainty-verification.json").write_text(science.raw_receipt.toPlainText(), encoding="utf-8")
                with fixture_path.open("rb") as source:
                    assert file_digest(source, "sha256").hexdigest() == expected

            studies = (
                ("parametric-copula", "Historical parametric copula", dataset_id, "parametric_copula_references"),
                ("parametric-copula", "Synthetic parametric copula", None, "parametric_copula_references"),
                ("hierarchical-bayes-sampling", "Hierarchical Bayesian sampling", None, "hierarchical_sampling_references"),
                ("temporal-recurrence", "Temporal recurrence and seasonality", None, "temporal_recurrence_references"),
                ("synthetic-instrument-model-selection", "Synthetic instrument model comparison", None,
                 "instrument_selection_references"),
            )
            manager_receipts = {}
            for method, title, chosen, check in studies:
                if chosen:
                    window.open_page("Historical Comparison")
                    desktop.historical.tabs.setCurrentIndex(4)
                    click(desktop.historical, "Open copula experiment")
                    wait("Historical Comparison opens the registered copula method",
                         lambda: work.method.currentData() == "parametric-copula")
                else:
                    window.open_page("Experiment Manager")
                work.tabs.setCurrentIndex(0)
                work.method.setCurrentIndex(work.method.findData(method))
                work.name.setText(title)
                work.draws.setValue(20)
                work.block_size.setValue(16 if chosen or method == "temporal-recurrence" else 8)
                work.options.setText('{"synthetic_count":400}' if method == "synthetic-instrument-model-selection" else
                                     '{"synthetic_count":128}' if method in ("parametric-copula", "temporal-recurrence") else "{}")
                if chosen:
                    wait(f"{title} offers the frozen development cohort", lambda: work.dataset.findData(chosen) > 0)
                work.dataset.setCurrentIndex(work.dataset.findData(chosen))
                click(work, "Create and queue")
                wait(f"{title} completed in the worker", lambda:
                     any(row["name"] == title and row["state"] == "completed" for row in work.rows), limit=90)
                job = next(row["id"] for row in work.rows if row["name"] == title)
                window.open_page("Scientific Verification")
                wait(f"{title} appears in Scientific Verification", lambda: science.job.findData(job) > 0)
                science.job.setCurrentIndex(science.job.findData(job))
                click(science, "Verify experiment")
                wait(f"{title} passed independent verification", lambda:
                     science.status.text() == "Verification passed." and
                     json.loads(science.raw_receipt.toPlainText())["checks"].get(check), limit=120)
                slug = title.lower().replace(" ", "-")
                capture(screens / f"{slug}-verification.png")
                window.open_page("Experiment Manager")
                work.tabs.setCurrentIndex(1)
                work.plot_kind.setCurrentIndex(0)
                work.queue.selectRow(next(index for index, row in enumerate(work.rows) if row["id"] == job))
                click(work, "Open result")
                wait(f"{title} reopened with an archived chart", lambda:
                     work.open_archive and work.open_archive["experiment"]["id"] == job and work.chart.isVisible())
                capture(screens / f"{slug}-result.png")
                archive_file = output / f"{slug}-archive.json"
                with patch("n_crash.studio.v4_experiments.export_target", return_value=archive_file):
                    click(work, "Export report")
                    wait(f"{title} exported its independent receipt", lambda:
                         archive_file.is_file() and work.status.text() == "Experiment report exported.")
                assert json.loads(archive_file.read_bytes())["verification"]["checks"][check]
                manager_receipts[title] = {"experiment": job, "check": check, "archive": archive_file.name}

            (output / "advanced-math-native.json").write_text(json.dumps(manager_receipts, indent=2), encoding="utf-8")

            window.open_page("AI Assistant")
            desktop.ai.setCurrentIndex(1)
            assistant = desktop.ai.endpoint
            assistant.url.setText(address + "/v1")
            assistant.model.setText("local-fixture")
            click(assistant, "Test connection")
            wait("Disabled AI does not make a request", lambda: assistant.status.text() == "AI Assistant is disabled.")
            assistant.enabled.setChecked(True)
            assistant.model.clear()
            click(assistant, "Discover models")
            wait("Assistant discovered the exact loopback model without a model ID", lambda:
                 assistant.request is None and assistant.model.text() == "local-fixture")
            assistant.question.setPlainText("Explain the assumptions of the beta-binomial model.")
            click(assistant, "Ask")
            wait("Optional local AI request and answer", lambda: "method:bayesian" in assistant.output.toPlainText())
            assistant.stream.setChecked(True)
            assistant.include_quality.setChecked(True)
            wait("AI Assistant offered both archived experiments", lambda:
                 assistant.experiment.findData(identifier) > 0 and assistant.comparison.findData(other) > 0)
            assistant.experiment.setCurrentIndex(assistant.experiment.findData(identifier))
            assistant.comparison.setCurrentIndex(assistant.comparison.findData(other))
            assistant.formula_context.setCurrentIndex(assistant.formula_context.findData("stat:historical-median"))
            click(assistant, "Ask")
            wait("Loopback inference streamed bounded research context", lambda:
                 assistant.request is None and all(text in assistant.output.toPlainText() for text in (
                     "Streamed method:bayesian", f"experiment:{identifier}", f"experiment:{other}")))
            wait("Assistant cited the selected formula, dataset and quality audit", lambda:
                 all(marker in assistant.output.toPlainText() for marker in
                     ("formula:", f"dataset:{dataset_id}", "quality:active-audit reports 80 verified observations")))
            assistant.enabled.setChecked(False)
            click(assistant, "Summarize local evidence")
            wait("Local assistant summary cites checked results and quality with inference disabled", lambda:
                 all(marker in assistant.output.toPlainText() for marker in (
                     "independent verification receipt passed", f"experiment:{identifier}", "80 verified",
                     "quality:active-audit")) and "Streamed" not in assistant.output.toPlainText())
            assistant.enabled.setChecked(True)

            from .. import ai_research
            from ..research_providers import ProviderError, REPLY_FIELDS, Response, claude_credential_target
            from .v4_ai_research import ResearchCenter

            provider_prompts = []

            class SyntheticProvider:
                def __init__(self, provider, profile, *, model, memory_mib, on_memory):
                    self.provider = provider
                    assert memory_mib == 1024
                    assert callable(on_memory)

                def submit(self, prompt, deadline, cancel):
                    provider_prompts.append(json.loads(prompt))
                    reply = dict.fromkeys(REPLY_FIELDS, "Synthetic acceptance fixture.")
                    reply["expression"] = "2*x+3" if self.provider == "codex" else "2*x+4"
                    evidence = provider_prompts[-1]["evidence"]
                    calls = ()
                    if "interactive_tools" in evidence:
                        from io import StringIO
                        from ..research_mcp import serve

                        entry = evidence["tool_results"][0]
                        arguments = {"input_sha256": entry["sha256"], "arguments": entry["payload"]["request"]["arguments"]}
                        requests = (("initialize", {"protocolVersion": "2025-06-18"}), ("tools/list", {}),
                                    ("tools/call", {"name": entry["payload"]["request"]["tool"], "arguments": arguments}))
                        wire = "".join(json.dumps(dict(jsonrpc="2.0", id=index, method=name, params=params))+"\n"
                                       for index, (name, params) in enumerate(requests, 1))
                        returned, journal = StringIO(), StringIO()
                        serve(StringIO(wire), returned, evidence["tool_results"], journal)
                        assert json.loads(returned.getvalue().splitlines()[-1])["result"]["structuredContent"] == entry
                        calls = tuple(json.loads(line) for line in journal.getvalue().splitlines())
                    return Response(reply, {"input_tokens": 21, "output_tokens": 12}, .01, tool_calls=calls)

            click(assistant, "Open AI Research Center")
            center = desktop.ai.findChild(ResearchCenter)
            wait("Codex research opens from the optional endpoint workspace", lambda: center and center.isVisible())
            assert center.advanced_panel.isHidden()
            center.advanced.setChecked(True)
            from ..provider_resources import read_memory

            assert center.memory_preset.currentData() == 1536
            center.memory_preset.setCurrentIndex(center.memory_preset.findData(1024))
            click(center, "Save provider memory limit")
            wait("AI provider memory preset saved separately and visible in resource controls",
                 lambda: read_memory(center.memory_path) == 1024 and
                 "Saved limit 1,024 MiB" in center.memory_label.text())
            click(center, "Copy Codex login command")
            assert center.codex_home.isReadOnly() and center.codex_home.text() in Qt.QApplication.clipboard().text()
            click(center, "Prepare Codex connection test")
            wait("Codex connection test previews one call and waits for approval", lambda:
                 center.prepared and not center.start_button.isEnabled() and
                 json.loads(center.output.toPlainText())["provider_order"] == ["codex"])
            click(center, "Prepare Claude connection test")
            wait("Claude connection test previews one call and waits for approval", lambda:
                 center.prepared and not center.start_button.isEnabled() and
                 json.loads(center.output.toPlainText())["provider_order"] == ["claude"])
            if sys.platform == "win32":
                from ..ai_assistant import delete_key, load_key

                target = claude_credential_target(center.profile)
                try:
                    center.claude_key.setText("disposable-acceptance-key")
                    click(center, "Save Claude key")
                    wait("Claude credential is stored only in the disposable Windows profile target", lambda:
                         center.status.text() == "Claude API key saved in Windows Credential Manager."
                         and not center.claude_key.text() and load_key(target) == "disposable-acceptance-key")
                    click(center, "Remove Claude key")
                    wait("Removing the Claude credential clears the disposable Windows profile target", lambda:
                         center.status.text() == "Claude API key removed." and load_key(target) is None)
                finally:
                    delete_key(target)
            center.mode.setCurrentIndex(center.mode.findData("independent"))
            center.calls.setValue(2)
            center.tool_items["mathematical_specification"].setCheckState(QtCore.Qt.CheckState.Checked)
            center.tool_items["numerical_stability"].setCheckState(QtCore.Qt.CheckState.Checked)
            center.interactive_tools.setChecked(True)
            click(center, "Refresh approved material choices")
            wait("Verified development coverage becomes selectable as an aggregate",
                 lambda: center.historical_material.findData(coverage) > 0)
            center.historical_material.setCurrentIndex(center.historical_material.findData(coverage))

            click(center, "Prepare research")
            wait("Research preview waits for explicit approval", lambda: center.prepared and not center.start_button.isEnabled()
                 and "outbound_evidence" in center.output.toPlainText())
            center.approval.setChecked(True)
            center.title.setText("Revised synthetic acceptance review")
            assert not center.approval.isChecked() and not center.start_button.isEnabled()
            click(center, "Prepare research")
            wait("Research settings changes require a new outbound preview", lambda: center.prepared and
                 "Revised synthetic acceptance review" in center.output.toPlainText())
            center.approval.setChecked(True)
            with patch.object(ai_research, "CliProvider", SyntheticProvider):
                click(center, "Start approved preview")
                wait("Independent mock provider review records both reports and a resolved disagreement", lambda:
                     center.status.text() == "Research session completed." and "resolved_by_reference" in center.output.toPlainText())
            assert [prompt["previous_report"] for prompt in provider_prompts] == [None, None]
            assert all(len(prompt["evidence"]["tool_results"]) == 2 for prompt in provider_prompts)
            assert all(prompt["evidence"]["historical_summary"]["method"] == "historical-interval-coverage"
                       for prompt in provider_prompts)
            assert all(coverage not in json.dumps(prompt) for prompt in provider_prompts)

            research_report = json.loads(center.output.toPlainText())
            assert research_report["disagreements"][0]["resolved_by_reference"]
            assert all(len(row["tool_calls"]) == 1 and row["execution"] == "local fixture" for row in research_report["reports"])
            assert [row["verification"]["status"] for row in research_report["reports"]] == ["verified", "rejected"]
            click(center, "Open research session")
            wait("Structured research can be reopened from its saved session", lambda:
                 center.status.text() == "Archived research and independent references opened.")
            capture(screens / "ai-research-center.png", center.window())
            click(center, "Verify archived claims")
            wait("The desktop independently reconstructs both archived provider claims", lambda:
                 center.status.text() == "Independently reconstructed."
                 and len(json.loads(center.output.toPlainText())["findings"]) == 2)
            capture(screens / "ai-archived-claim-verification.png", center.window())
            with patch("n_crash.studio.v4_ai_research.export_target", return_value=output / "mock-ai-research-report.json"):
                click(center, "Export research report")
                wait("Structured research and independent verification exported", lambda:
                     center.status.text() == "Research report exported.")

            from .v4_ai_research import MobilePublication
            from ..mobile_reports import listing

            click(center, "Mobile reports…")
            mobile = center.findChild(MobilePublication)
            wait("Mobile publication opens with an empty publication list", lambda:
                 mobile and mobile.isVisible() and not mobile.busy and mobile.published.count() == 1)
            assert not mobile.publish_button.isEnabled()
            click(mobile, "Preview mobile report")
            wait("Mobile preview shows its digest and requires separate approval", lambda:
                 bool(mobile.digest) and not mobile.publish_button.isEnabled())
            projection = json.loads(mobile.output.toPlainText())
            assert projection["approval_sha256"] == mobile.digest
            assert "historical_summary" not in mobile.output.toPlainText()
            assert listing(mobile.state, 1, 2**63 - 1)["items"] == []
            assert projection["report"]["disagreements"] == [{"left": 1, "right": 2, "resolved": True}]
            capture(screens / "mobile-publication-preview.png", mobile.window())
            altered = json.loads((output / "mock-ai-research-report.json").read_bytes())
            altered["task"]["name"] = "Changed after preview"
            mobile.approval.setChecked(True)
            with patch.object(ai_research, "read", return_value=altered):
                click(mobile, "Publish approved report")
                wait("Mobile publication rejects an archive changed after approval", lambda:
                     "approve its exact SHA-256" in mobile.status.text() and not mobile.publish_button.isEnabled())
            click(mobile, "Preview mobile report")
            wait("Mobile publication can preview again without sending provider data", lambda: bool(mobile.digest))
            mobile.approval.setChecked(True)
            click(mobile, "Publish approved report")
            public_id = projection["report"]["id"]
            wait("Approved projection appears in the local publication list", lambda:
                 mobile.status.text() == "Approved mobile report published." and mobile.published.currentData() == public_id)
            assert listing(mobile.state, 1, 2**63 - 1)["items"] == [projection["report"]]
            capture(screens / "mobile-publication-approved.png", mobile.window())
            mobile.window().close()
            wait("The mobile publication dialog closes", lambda: center.findChild(MobilePublication) is None)
            click(center, "Mobile reports…")
            mobile = center.findChild(MobilePublication)
            wait("Published report reopens from the shared mobile store", lambda:
                 mobile and mobile.published.findData(public_id) > 0)
            mobile.published.setCurrentIndex(mobile.published.findData(public_id))
            click(mobile, "Withdraw selected report")
            wait("Withdrawal removes the report and leaves the source archive available", lambda:
                 mobile.status.text() == "Mobile report withdrawn." and mobile.published.findData(public_id) < 0)
            assert listing(mobile.state, 1, 2**63 - 1)["items"] == []
            assert ai_research.read(center.path, research_report["id"]) == research_report
            assert len(provider_prompts) == 2
            (output / "mobile-publication-acceptance.json").write_text(json.dumps({"projection": projection,
                "approval_mismatch_rejected": True, "published_and_reopened": True, "withdrawn": True,
                "archive_unchanged": True, "publication_provider_requests": 0}, indent=2), encoding="utf-8")
            mobile.window().close()

            from .v4_source_review import SourceReview
            from ..storage import ROOT

            click(center, "Local source review")
            panel = center.findChild(SourceReview)
            wait("Local source review opens from Research Center", lambda: panel and panel.isVisible())
            with patch.object(Qt.QFileDialog, "getOpenFileNames",
                              return_value=([str(ROOT / "n_crash/research_review.py")], "Python files (*.py)")):
                click(panel, "Select source files")
            panel.title_field.setText("Disposable mathematical review")
            panel.proposed.setPlainText("Check the derivative at the registered quadratic coordinate.")
            panel.justification.setPlainText("The derivative of ax^2+bx+c is 2ax+b.")
            panel.tests.setPlainText("Reject a changed derivative result.")
            click(panel, "Prepare proposal")
            wait("Source proposal binds checkpoint, rollback and tracked blob", lambda:
                 panel.artifact and panel.artifact["status"] == "awaiting_independent_review")
            panel.tabs.setCurrentIndex(0)
            panel.reviewer.setText("Synthetic Reviewer")
            panel.findings.setPlainText("The test covers the declared analytical derivative.")
            click(panel, "Record independent review")
            wait("Local technical review binds the exact proposal", lambda:
                 panel.artifact["status"] == "awaiting_human_decision" and not panel.approve_button.isEnabled())
            panel.tabs.setCurrentIndex(0)
            panel.approver.setText("Synthetic Approver")
            panel.confirm.setChecked(True)
            click(panel, "Record approval")
            wait("Separate local approval binds the displayed review", lambda:
                 panel.artifact["status"] == "approved_proposal")
            capture(screens / "local-source-review.png", panel.window())
            with patch("n_crash.studio.v4_source_review.export_target", return_value=output / "local-source-review.json"):
                click(panel, "Export review artifact")
                wait("Source review artifact exports the separate attestations", lambda:
                     panel.status.text() == "Source review artifact exported.")
            panel.window().close()
            with patch.object(Qt.QFileDialog, "getOpenFileName",
                              return_value=(str(output / "local-source-review.json"), "JSON (*.json)")):
                click(center, "Import approved review")
            wait("Approved review attestation becomes selectable", lambda:
                 center.review_material.currentData() and "available for preview" in center.status.text())
            center.title.setText("Source review material permission")
            click(center, "Prepare research")
            wait("Prepared preview binds the source review attestation without sending it", lambda:
                 center.prepared and not center.start_button.isEnabled() and "approved_source_review" in center.output.toPlainText())
            packet = json.loads(center.output.toPlainText())
            projected = packet["outbound_evidence"]["approved_source_review"]
            assert projected["files_reviewed"] == 1 and "Synthetic Reviewer" not in json.dumps(projected)
            (output / "source-review-material-preview.json").write_text(json.dumps(projected, indent=2), encoding="utf-8")
            capture(screens / "approved-source-review-material.png", center.window())
            center.review_material.setCurrentIndex(0)
            center.interactive_tools.setChecked(False)

            provider_entered = Event()

            class CancellableProvider(SyntheticProvider):
                def submit(self, prompt, deadline, cancel):
                    provider_entered.set()
                    if cancel.wait(10):
                        raise ProviderError("cancelled", "Synthetic acceptance cancellation.")
                    raise ProviderError("timed_out", "The acceptance cancellation request did not arrive.")

            center.title.setText("Cancellable synthetic review")
            click(center, "Prepare research")
            wait("Second research preview is ready for separate approval", lambda: center.prepared is not None)
            center.approval.setChecked(True)
            with patch.object(ai_research, "CliProvider", CancellableProvider):
                click(center, "Start approved preview")
                wait("The mock research worker reached provider execution", provider_entered.is_set)
                click(center, "Cancel research")
                wait("Cancel research records a terminal state in the archive", lambda:
                     center.status.text() == "Research session cancelled." and not center.cancel_button.isEnabled())
            window.open_page("Dashboard")

            window.open_page("System Health")
            desktop.system.tabs.setCurrentIndex(1)
            wait("Measured system health available", lambda: bool(desktop.last_health))
            if sys.platform == "win32":
                wait("Health distinguished private commit from resident memory", lambda:
                     (desktop.last_health.get("worker_limit_status_mib") or 0) > 0 and
                     bool((desktop.last_health["worker"] or {}).get("private_commit_bytes")))
            desktop.system.views.setCurrentWidget(desktop.system.memory_chart)
            wait("Measured resource history separates application and worker RSS", lambda:
                 {series.name() for series in desktop.system.memory_chart.figure.series()} >= {"Application", "Research worker"})
            desktop.system.views.setCurrentWidget(desktop.system.measurements)
            click(desktop.system, "Check database")
            wait("Desktop database integrity action passed", lambda: "foreign keys passed" in desktop.system.status.text())
            click(desktop.system, "Back up now")
            wait("Desktop backup with verified manifest available", lambda: bool(list_backups(desktop.backups)))
            from ..storage import SCHEMA_VERSION
            assert verify_database(desktop.capture) == SCHEMA_VERSION
            with closing(connect(desktop.capture)) as database, database:
                database.execute("INSERT INTO application_errors(observed,detail) VALUES (?,?)",
                                 (utc(), "test-only confidential error"))
            desktop.sample()
            window.open_page("Dashboard")
            sections = desktop.dashboard_sections
            wait("Dashboard separates observation evidence, registry and protocol status", lambda:
                 "Latest completed receipt" in sections["Observation status"].text() and
                 all(value in sections["Research status"].text()
                     for value in ("Registry ", "1 authored", "Exclusive cutoff", "verified 80")))
            wait("Dashboard binds verified backup and a sanitized recent error", lambda:
                 "Verified backup " in sections["System status"].text()
                 and "private diagnostic detail withheld" in sections["System status"].text()
                 and "test-only" not in sections["System status"].text())
            window.embedded_browser.renderer_failure.emit("renderer-killed")
            window.open_page("System Health")
            desktop.system.views.setCurrentIndex(desktop.system.views.indexOf(desktop.system.failures.parentWidget()))
            wait("System Health shows the sanitized renderer event from the browser bridge", lambda:
                 desktop.system.failures.isVisible() and any(desktop.system.failures.item(index, 2).text() == "renderer-killed"
                 for index in range(desktop.system.failures.rowCount()))
                 and "test-only" not in desktop.system.telemetry.toPlainText())
            capture(screens / "sanitized-failure-history.png")
            window.open_page("Dashboard")
            with patch.object(type(window), "chrome_controls", new_callable=PropertyMock) as controls:
                for mode, phase, expected in (
                    ("waiting", "waiting", "Waiting for the Crash tab to pair"),
                    ("connected", "reconnecting", "Game connection reopening"),
                    ("connected", "receiving", "Game feed active"),
                ):
                    controls.return_value.snapshot.return_value = (mode, phase, None, None)
                    window.update_chrome_controls()
                    if expected not in sections["Observation status"].text():
                        raise RuntimeError("Dashboard Chrome status did not follow the local control transition.")
            checks.append("Dashboard follows Chrome pairing, reconnect and active status transitions")

            window.embedded_browser.address.setText(address)
            window.open_page("Built-in Browser")
            wait("Built-in browser loaded the local fixture", lambda: window.embedded_browser.navigation == "Loaded")
            origin = datetime(2025, 1, 1, 12, tzinfo=timezone.utc)
            observations = [{"round_id": f"synthetic-comparison-{i}", "actual": 10.,
                             "started": (origin + timedelta(days=i // 9, seconds=10 * i)).isoformat()} for i in range(18)]
            archive = save_run(desktop.capture, {"status": "completed", "synthetic": True,
                               "dataset": {"sha256": state_digest(observations), "cutoff": "2025-01-03T00:00:00+00:00"},
                               "holdout_observations": observations,
                               "candidates": [{"id": "constant", "method": "Synthetic reference",
                                               "holdout": {"point_estimates": [10.] * 18}},
                                              {"id": "tailed", "method": "Synthetic tail",
                                               "holdout": {"point_estimates": [1.] + [11.] * 16 + [100_010.]}}]},
                               {}, CATALOG_VERSION)
            window.open_database_replay(archive["id"])
            wait("Formula Comparison opened an immutable synthetic replay", lambda:
                 (window.replay.record or {}).get("id") == archive["id"] and len(window.replay.filtered) == 18)
            for item_index in range(window.replay.visible.count()):
                window.replay.visible.item(item_index).setCheckState(QtCore.Qt.CheckState.Checked)
            click(window.replay, "Residuals and tolerance sensitivity")
            wait("Formula Comparison rendered residual histograms and uncertainty", lambda:
                 desktop.tolerance_window is not None and any(
                     table.accessibleName() == "Matched uncertainty intervals" and table.rowCount() == 2
                     for table in desktop.tolerance_window.findChildren(Qt.QTableWidget)))
            comparison_target = output / "matched-comparison.json"
            dialog = desktop.tolerance_window
            diagnostic_tabs = dialog.findChild(Qt.QTabWidget)
            original_tab = diagnostic_tabs.currentIndex()
            diagnostic_tabs.setCurrentIndex(next(index for index in range(diagnostic_tabs.count())
                                                if diagnostic_tabs.tabText(index) == "Historical coverage"))
            controls = {widget.accessibleName(): widget for widget in dialog.findChildren(Qt.QComboBox)}
            dimension = controls["Historical coverage dimension"]
            selected_slice = controls["Historical coverage slice"]
            scope = next(widget for widget in dialog.findChildren(Qt.QLabel)
                         if widget.accessibleName() == "Historical coverage cohort and exclusions")
            wait("Formula Comparison shows matched Istanbul date coverage", lambda:
                 selected_slice.count() == 2 and "9 matched of 9 archived" in scope.text())
            dimension.setCurrentIndex(dimension.findData("multiplier"))
            wait("Formula Comparison shows coverage and exclusions in the multiplier slice", lambda:
                 selected_slice.currentText() == "10× and above" and "18 matched of 18 archived" in scope.text()
                 and "Missing matched forecast 0" in scope.text())
            historical_coverage_image = output / "matched-history-coverage.png"
            if not dialog.grab().save(str(historical_coverage_image), "PNG"):
                raise RuntimeError("Could not capture historical coverage.")
            with historical_coverage_image.open("rb") as stream:
                historical_coverage_hash = file_digest(stream, "sha256").hexdigest()
            diagnostic_tabs.setCurrentIndex(original_tab)
            with patch("n_crash.studio.v4_desktop.export_target", return_value=comparison_target):
                click(dialog, "Export verified diagnostics")
            wait("Immutable Formula Comparison diagnostics exported and replay-verified", lambda:
                 window.status.text() == "Verified matched diagnostics exported." and comparison_target.is_file())
            comparison_screenshot = output / "matched-comparison.png"
            if not dialog.grab().save(str(comparison_screenshot), "PNG"):
                raise RuntimeError("Could not capture Formula Comparison diagnostics.")
            with comparison_screenshot.open("rb") as stream:
                comparison_image_hash = file_digest(stream, "sha256").hexdigest()
            dialog.close()
            (output / "fitted-reconstruction.json").write_text(json.dumps(fitted, indent=2), encoding="utf-8")
            checks.append("Immutable fitted coefficients reproduced two analytical point models")

            feature_timing = output / "feature-read-replay-timing.json"
            run_id, expected_features = benchmark_feature_fixture(desktop.capture, feature_timing)
            wait("Matched stored feature loading and independent replay were timed separately", feature_timing.is_file)
            window.open_page("V4 Data Intelligence")
            feature_export = output / "benchmark-training-features.jsonl"
            with (patch.object(Qt.QInputDialog, "getText", return_value=(run_id, True)),
                  patch("n_crash.studio.v4_data.export_target", return_value=feature_export)):
                click(desktop.quality, "Export fit training features")
                wait("Benchmark training features exported from immutable fit and cache receipts", lambda:
                     desktop.quality.status.text() == "Fit training feature lineage exported.")
            archived_features = feature_export.read_bytes().splitlines(keepends=True)
            assert json.loads(archived_features[0])["run_id"] == run_id
            assert json.loads(archived_features[-1])["statuses"] == {"linked": expected_features}

            window.open_page("Formula Builder")
            wait("Formula Builder offers the frozen development dataset", lambda: desktop.formula.dataset.findData(dataset_id) >= 0)
            desktop.formula.dataset.setCurrentIndex(desktop.formula.dataset.findData(dataset_id))
            desktop.formula.saved.setCurrentIndex(1)
            click(desktop.formula, "Verify saved formula on dataset")
            wait("Saved expression independently evaluated on the frozen dataset", lambda:
                 '"evaluation_archive_id"' in desktop.formula.output.toPlainText())
            evaluated = json.loads(desktop.formula.output.toPlainText())["evaluation_archive_id"]
            click(desktop.formula, "Browse registry")
            wait("Registry reopened for archived fit and expression evidence", lambda:
                 any(item.windowTitle() == "Formula registry" for item in desktop.formula.findChildren(Qt.QDialog)))
            dialog = next(item for item in desktop.formula.findChildren(Qt.QDialog) if item.windowTitle() == "Formula registry")
            fields = {item.placeholderText(): item for item in dialog.findChildren(Qt.QLineEdit)}
            search, record = fields["Search name, family, expression or ID"], fields["Archived research run or evaluation ID"]
            detail = next(item for item in dialog.findChildren(Qt.QPlainTextEdit)
                          if item.accessibleName() == "Formula registry metadata")
            listing = next(item for item in dialog.findChildren(Qt.QTableWidget)
                           if item.accessibleName() == "Matching formula versions")
            search.setText("Logistic regression")
            listing.selectRow(next(row for row in range(listing.rowCount())
                                   if listing.item(row, 0).text() == "Logistic regression"
                                   and listing.item(row, 1).text() == "Threshold probability"))
            wait("Registry displays native benchmark settings and causal input requirements", lambda:
                 all(marker in detail.toPlainText() for marker in (
                     '"name": "max_iter"', '"default": 200', '"unit": "iterations"',
                     '"observation_requirements"', '"minimum_verified_rounds": 160', '"optional_inputs"')))
            record.setText(run_id)
            click(dialog, "Load archived evidence")
            wait("Registry reopened threshold holdout metrics and reproduced the selected probabilities", lambda:
                 all(marker in detail.toPlainText() for marker in (
                     '"identity": "exact"', '"archive_trace_verified": true', '"max_absolute_difference": 0.0')))
            (output / "benchmark-registry.json").write_text(detail.toPlainText(), encoding="utf-8")
            search.setText("Quadratic")
            listing.selectRow(next(row for row in range(listing.rowCount())
                                   if listing.item(row, 0).text() == "Quadratic" and listing.item(row, 1).text() == "User expression"))
            record.setText(evaluated)
            click(dialog, "Load archived evidence")
            wait("Registry links the authored verdict to the exact saved version and dataset", lambda:
                 all(marker in detail.toPlainText() for marker in (
                     '"identity": "exact"', '"development_verdict": "sampled_evaluation_verified"', dataset_id)))
            (output / "authored-registry.json").write_text(detail.toPlainText(), encoding="utf-8")
            dialog.close()
            registry_screenshot = interactive_registry_fixture(window, output, click, wait)

            window.open_page("Research Lab")
            research = window.research_panel
            research.tabs.setCurrentWidget(research.benchmark_page)
            wait("Sequence compute choice is visible outside advanced options", research.sequence_device.isVisible)
            research.sequence_device.setFocus()
            QtTest.QTest.keyClick(research.sequence_device, QtCore.Qt.Key.Key_Home)
            QtTest.QTest.keyClick(research.sequence_device, QtCore.Qt.Key.Key_Down)
            wait("Sequence device control requests CPU", lambda:
                 research.sequence_device.currentData() == "cpu" and "requests CPU" in research.sequence_status.text())
            QtTest.QTest.keyClick(research.sequence_device, QtCore.Qt.Key.Key_End)
            wait("Sequence device control explains CUDA, CPU fallback and Hidden Markov CPU", lambda:
                 research.sequence_device.currentData() == "cuda"
                 and "CPU fallback" in research.sequence_status.text() and "Hidden Markov" in research.sequence_status.text())
            if os.environ.get("N_CRASH_AUDIT_HOST_CUDA") == "1":
                click(research, "Run offline benchmark")
                wait("Native benchmark completed with measured CUDA allocation and actual model devices", lambda:
                     research.result and research.result.get("sequence_models", {}).get("cuda_allocator", {}).get(
                         "peak_allocated_bytes", 0) > 0 and "PyTorch peak allocation" in research.sequence_status.text()
                     and research.run_button.isEnabled(), limit=95)
                receipt = research.result["sequence_models"]
                (output / "native-cuda-receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
            capture(screens / "sequence-compute.png")
            research.sequence_device.setCurrentIndex(0)
            research.tabs.setCurrentWidget(research.registry_view)

            window.open_page("Experiment Manager")
            monte_carlo = experiments.create(desktop.research, "Synthetic Monte Carlo archive layout", "simulation",
                                             config=experiments.Configuration(seed=841, draws=24))
            experiments.request(desktop.research, monte_carlo, "queued")
            wait("Monte Carlo layout fixture completed in the packaged worker", lambda:
                 any(row["id"] == monte_carlo and row["state"] == "completed" for row in work.rows))
            work.tabs.setCurrentIndex(1)
            work.plot_kind.setCurrentIndex(work.plot_kind.findData(None))
            work.queue.selectRow(next(index for index, row in enumerate(work.rows) if row["id"] == monte_carlo))
            click(work, "Open result")
            wait("Saved Monte Carlo report opens without an empty chart", lambda:
                 work.open_archive and work.open_archive["experiment"]["id"] == monte_carlo
                 and work.chart.isHidden() and work.output.isVisible()
                 and work.open_archive["result_sha256"] in work.output.toPlainText())
            chart_evidence["monte-carlo-saved-result.png"] = capture(output / "monte-carlo-saved-result.png")
            work.plot_kind.setCurrentIndex(work.plot_kind.findData("progress"))
            wait("Monte Carlo progress still displays its recorded measurements", lambda:
                 work.chart.isVisible() and any(series.name() == "Recorded progress" for series in work.chart.figure.series()))
            chart_evidence["monte-carlo-progress.png"] = capture(output / "monte-carlo-progress.png")
            work.plot_kind.setCurrentIndex(work.plot_kind.findData(None))

            images, compact = [], []
            for size, dimensions, target, destination in (
                    ("standard", (1320, 830), images, screens), ("compact", (1024, 660), compact, output / "compact")):
                destination.mkdir(exist_ok=True)
                window.resize(*dimensions)
                for index, (name, (primary, advanced)) in enumerate(V4_WORKSPACES.items()):
                    nav = window.shell.nav
                    item = nav.item(index)
                    nav.scrollToItem(item)
                    app.processEvents()
                    position = nav.visualItemRect(item).center()
                    assert nav.viewport().rect().contains(position), (size, name)
                    QtTest.QTest.mouseClick(nav.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=position)
                    wait(f"{size.title()} sidebar opens {name}", lambda: window.shell.nav.currentRow() == index)
                    for key, label in (*primary, *advanced):
                        window.open_page(key)
                        wait(f"{size.title()} {name} opens {label or key}", lambda key=key:
                             window.shell.current_page == key and window.shell.surfaces[key].isVisible())
                    window.open_page(primary[0][0])
                    if name == "Mathematics":
                        window.open_page("V4 Data Intelligence")
                        surface = window.shell.surfaces["V4 Data Intelligence"]
                        audit = next(button for button in desktop.quality.findChildren(Qt.QPushButton)
                                     if button.text() == "Audit quality")
                        assert surface.viewport().rect().contains(audit.mapTo(surface.viewport(), audit.rect().center()))
                        assert surface.horizontalScrollBar().maximum() == 0
                    assert (window.width(), window.height()) == dimensions
                    screenshot = destination / f"{index + 1:02d}-{name.lower().replace(' ', '-')}.png"
                    target.append({"workspace": name, "file": screenshot.name, "sha256": capture(screenshot),
                                   "width": window.width(), "height": window.height()})
            receipt = {"fixture": "local synthetic observations", "build": software_identity(), "checks": checks,
                       "screenshots": images, "compact_screenshots": compact,
                       "result": experiments.read(desktop.research, identifier)["result_sha256"],
                       "database_schema": 13, "chart_evidence": chart_evidence,
                       "timeline_screenshot": timeline_screenshot, "comparison_screenshot": comparison_image_hash,
                       "historical_coverage_screenshot": historical_coverage_hash, "registry_screenshot": registry_screenshot,
                       "loaded_runtime": {"python": sys.version.split()[0], "openssl": ssl.OPENSSL_VERSION,
                                          "sqlite": sqlite3.sqlite_version, "qt": QtCore.qVersion(),
                                          "webengine": QtWebEngineCore.qWebEngineVersion(),
                                          "chromium": QtWebEngineCore.qWebEngineChromiumVersion()}}
            if sys.platform == "win32":
                receipt["worker_commit"] = {"limit_mib": desktop.last_health["worker_limit_status_mib"],
                                            "private_bytes": desktop.last_health["worker"]["private_commit_bytes"],
                                            "rss_bytes": desktop.last_health["worker"]["rss_bytes"]}
            (output / "desktop.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
            return receipt
        finally:
            server.shutdown()
            thread.join(timeout=5)
