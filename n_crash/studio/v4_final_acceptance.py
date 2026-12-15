"""Native interaction checks for the consolidated Formula Registry release."""

from hashlib import file_digest
import json
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch

from PySide6 import QtCore, QtTest, QtWidgets as Qt

from ..datasets import create_dataset
from ..export_io import open_export
from ..model_provenance import software_identity
from ..registry_eval import FEATURE_VERSION
from ..registry_features import POINT, PROBABILITY
from ..v4_health import verify_database
from .registry_study import RegistryStudy
from .v4_acceptance import seed


def run(window, output, *, extended=False):
    output.mkdir(parents=True, exist_ok=False)
    shots = output / "screenshots"
    shots.mkdir()
    app = Qt.QApplication.instance()
    app.setQuitOnLastWindowClosed(False)
    window.resize(1380, 900)
    desktop = window.v4
    checks, screenshots = [], {}

    def wait(label, condition, timeout=30):
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            app.processEvents()
            if condition():
                checks.append(label)
                return
            sleep(.015)
        raise RuntimeError(f"Timed out waiting for {label}.")

    def click(widget, text):
        app.processEvents()
        button = next(button for button in widget.findChildren(Qt.QPushButton) if button.text() == text)
        assert button.isEnabled() and button.isVisible(), text
        signal = QtTest.QSignalSpy(button.clicked)
        QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
        assert signal.count() == 1, text

    def choose(combo, value):
        index = combo.findData(value)
        assert index >= 0, (combo.accessibleName(), value)
        combo.setCurrentIndex(index)

    def capture(name, widget=window):
        app.processEvents()
        path = shots / f"{name}.png"
        assert widget.grab().save(str(path), "PNG")
        with path.open("rb") as stream:
            screenshots[path.name] = file_digest(stream, "sha256").hexdigest()

    def dialog():
        return next((item for item in desktop.formula.findChildren(Qt.QDialog)
                     if item.isVisible() and item.windowTitle() == "Formula registry"), None)

    try:
        wait("The native application and isolated worker started", lambda: desktop.ready and desktop.process.is_alive())
        frozen = create_dataset(desktop.capture, desktop.research)
        window.open_page("Formula Builder")
        click(desktop.formula, "Browse registry")
        wait("Formula Builder opened its existing Registry dialog", dialog)
        registry = dialog()
        study = registry.findChild(RegistryStudy)
        listing = next(grid for grid in registry.findChildren(Qt.QTableWidget)
                       if grid.accessibleName() == "Matching formula versions")
        listing.clearSelection()
        flags = QtCore.QItemSelectionModel.SelectionFlag.Select | QtCore.QItemSelectionModel.SelectionFlag.Rows
        desired = {"Logarithmic regression", "Logistic regression"}
        for i in range(listing.rowCount()):
            if listing.item(i, 0).text() in desired:
                listing.selectionModel().select(listing.model().index(i, 0), flags)
        tabs = next(tabs for tabs in registry.findChildren(Qt.QTabWidget)
                    if tabs.accessibleName() == "Formula Registry workspaces")
        tabs.setCurrentIndex(1)
        wait("Registry loaded immutable dataset choices", lambda: study.datasets.findData(frozen["id"]) >= 0)
        choose(study.datasets, frozen["id"])
        for widget in study.features.values():
            QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton)
        assert set(study.feature_groups()) == {"multipliers", "calendar", "round"}
        assert "2 supported" in study.selection_status.text()
        capture("01-versioned-registry-inputs", registry)
        click(study, "Run evaluation")
        wait("Worker evaluated the versioned Registry job", lambda: study.archive and study.archive["result"])
        job = study.identifier
        result = study.archive["result"]["calculation"]
        assert result["version"] == FEATURE_VERSION
        point, probability = (study.groups()[name] for name in ("multiplier", "probability"))
        assert point["dataset"]["holdout_sha256"] == probability["dataset"]["holdout_sha256"]
        assert all(row["status"] == "Evaluated" for row in point["candidates"])
        choose(study.domain, "probability")
        wait("Probability evaluation displayed paired historical outcomes", lambda: study.compared and
             study.compared["domain"] == "probability" and study.compared["matched_rounds"] > 0)
        capture("02-probability-holdout", registry)
        click(study, "Open Scientific Verification")
        science = desktop.science
        wait("Scientific Verification opened the exact Registry study", lambda: science.job.currentData() == job)
        click(science, "Verify experiment")
        wait("Independent numerical and partition checks passed", lambda: science.status.text() == "Verification passed.")
        capture("03-independent-verification")
        registry.show()
        click(study, "Open saved evaluation")
        wait("Saved evaluation reopened with its independent receipt", lambda: study.verification and study.verification["passed"])
        target = output / "registry-fitted-evidence.json"
        with patch.object(Qt.QFileDialog, "getSaveFileName", return_value=(str(target), "JSON (*.json)")):
            click(study, "Export fitted evidence")
        wait("Fitted expressions and checksums exported", lambda: study.status.text() == "Fitted evidence exported.")
        assert json.loads(target.read_text(encoding="utf-8"))["result_sha256"] == study.archive["result_sha256"]
        choose(study.domain, "multiplier")
        click(study, "Open in Formula Laboratory")
        wait("Formula Laboratory displayed the original point results and feature contract",
             lambda: (window.research_panel.formulas.result or {}).get("registry_job_id") == job)
        registry.show()
        click(study, "Open research leaderboard")
        board = desktop.rankings
        wait("Leaderboard opened the matched archive", lambda: board.archive and board.study.currentData() == job)
        choose(board.dataset, frozen["id"])
        wait("Leaderboard restored the selected dataset and job", lambda: board.archive and board.study.currentData() == job)
        choose(board.domain, "probability")
        choose(board.metric, "Brier")
        choose(board.version, "offline-research-2")
        choose(board.features, "calendar")
        choose(board.verdict, "Reproducible")
        board.start_date.setText("2025-04-12")
        board.end_date.setText("2025-04-12")
        click(board, "Apply historical filters")
        wait("An Istanbul date outside the scoring cohort excluded all rankings", lambda: "0 shared" in board.status.text())
        local_date = "2025-04-13"
        board.start_date.setText(local_date)
        board.end_date.setText(local_date)
        click(board, "Apply historical filters")
        wait("Version feature dataset metric verification and date filters returned one ranked row",
             lambda: board.grid.rowCount() == 1 and board.last_result["rows"] > 0
             and board.last_result["metric"] == "Brier")
        capture("04-filtered-leaderboard", desktop.ranking_dialog)
        (output / "leaderboard.json").write_text(json.dumps(board.last_result, indent=2), encoding="utf-8")
        desktop.ranking_dialog.close()

        window.open_page("Historical Comparison")
        historical = desktop.historical
        click(historical, "Find historical rounds")
        wait("Historical Comparative workspace displayed intact archived round rows", lambda: len(historical.matches) == 80)
        historical.tabs.setCurrentIndex(3)
        click(historical, "Reload error studies")
        wait("Historical error picker loaded the actual Registry job", lambda: historical.error_job.findData(job) >= 0)
        choose(historical.error_job, job)
        wait("Archived point expression was available for joining", lambda: historical.error_formula.findData(f"{POINT}@1") >= 0)
        choose(historical.error_formula, f"{POINT}@1")
        click(historical, "Match archived formula errors")
        wait("Actual estimates joined exact historical rounds and charted signed error",
             lambda: historical.error_scope and len(historical.errors.records) > 0 and historical.error_chart.figure.series())
        capture("05-matched-formula-errors")
        error_export = output / "historical-formula-errors.json"
        with patch.object(Qt.QFileDialog, "getSaveFileName", return_value=(str(error_export), "JSON (*.json)")):
            click(historical, "Export matched formula errors")
        wait("Joined error coverage and raw UTC export completed",
             lambda: historical.status.text() == f"Exported {len(historical.errors.filtered):,} rows.")
        exported = json.loads(error_export.read_text(encoding="utf-8"))
        assert exported["matched_rows"] == len(exported["rows"]) and exported["historical_rows"] == 80
        historical.tabs.setCurrentIndex(2)
        choose(historical.measurement, "formula_mae")
        click(historical, "Build heatmap from matches")
        wait("Calendar heatmap visualized archived MAE with scored denominators", lambda: len(historical.cells) == 4
             and sum(cell.get("scored", 0) for cell in historical.cells.values()) == exported["matched_rows"])
        capture("06-archived-error-heatmap")
        heatmap_export = output / "historical-error-heatmap.json"
        with patch.object(Qt.QFileDialog, "getSaveFileName", return_value=(str(heatmap_export), "JSON (*.json)")):
            click(historical, "Export heatmap summary")
        wait("Archived error heatmap exported its coverage denominators",
             lambda: historical.status.text() == f"Exported {len(historical.cells):,} populated heatmap cells.")
        exported_heatmap = json.loads(heatmap_export.read_text(encoding="utf-8"))
        assert sum(cell["scored_count"] for cell in exported_heatmap["cells"]) == exported["matched_rows"]
        capture("06a-heatmap-export-complete")
        cancelled_target = output / "cancelled-heatmap.json"
        staged, release = Event(), Event()

        def staged_export(target, payload, *, cancel, **_):
            with open_export(target, "x", encoding="utf-8", cancel=cancel) as stream:
                stream.write('{"cells":')
                stream.flush()
                staged.set()
                if not release.wait(15):
                    raise OSError("Heatmap acceptance gate timed out.")
                json.dump(payload["cells"], stream)
                stream.write("}")

        with patch("n_crash.studio.v4_temporal.write_data", side_effect=staged_export):
            try:
                with patch.object(Qt.QFileDialog, "getSaveFileName", return_value=(str(cancelled_target), "JSON (*.json)")):
                    click(historical, "Export heatmap summary")
                wait("Heatmap export wrote staged bytes with no public filename", staged.is_set)
                assert not cancelled_target.exists()
                click(historical, "Cancel historical work")
            finally:
                release.set()
            wait("Heatmap cancellation discarded staged bytes", lambda: historical.status.text() == "Historical export cancelled.")
        assert not cancelled_target.exists() and not list(output.glob(".ncrash-export-*"))
        capture("06b-heatmap-export-cancelled")
        saved_heatmap = heatmap_export.read_bytes()
        with patch.object(Qt.QFileDialog, "getSaveFileName", return_value=(str(heatmap_export), "JSON (*.json)")):
            click(historical, "Export heatmap summary")
        wait("Repeated export protected the prior result", lambda: historical.status.text() == "Choose a new destination filename.")
        assert heatmap_export.read_bytes() == saved_heatmap
        bad_target = output / "missing-folder" / "heatmap.json"
        with patch.object(Qt.QFileDialog, "getSaveFileName", return_value=(str(bad_target), "JSON (*.json)")):
            click(historical, "Export heatmap summary")
        wait("Failed heatmap export reported the destination problem",
             lambda: "Choose a writable destination" in historical.status.text())
        assert not bad_target.exists()
        with patch.object(Qt.QFileDialog, "getSaveFileName", return_value=(str(cancelled_target), "JSON (*.json)")):
            click(historical, "Export heatmap summary")
        wait("Heatmap retry completed at its unused destination",
             lambda: historical.status.text() == f"Exported {len(historical.cells):,} populated heatmap cells.")
        assert cancelled_target.read_bytes() == saved_heatmap
        extended_evidence = None
        if extended:
            from ..istanbul import istanbul
            from ..registry_eval import WINDOW_VERSION
            from .registry_window import WindowPicker

            historical.tabs.setCurrentIndex(4)
            click(historical, "Analyze selected historical rounds")
            wait("Descriptive diagnostics calculated matched retrospective samples", lambda: historical.diagnostic_receipt)
            diagnostics = historical.diagnostic_receipt["diagnostics"]
            assert diagnostics["rows"] == 80 and diagnostics["distribution"]["reference_agrees"]
            assert all(value.get("reference_agrees", True) for value in diagnostics["correlations"].values())
            assert all(value["dependence"]["independent_reference"]["passed"] for value in
                       diagnostics["correlations"].values() if "dependence" in value)
            assert all(value["dependence"]["robust_covariance"]["independent_reference"]["passed"] for value in
                       diagnostics["correlations"].values() if "dependence" in value)
            capture("07-descriptive-diagnostics")
            target = output / "historical-descriptive.json"
            with patch.object(Qt.QFileDialog, "getSaveFileName", return_value=(str(target), "JSON (*.json)")):
                click(historical, "Export descriptive diagnostics")
            wait("Descriptive diagnostics exported with independent controls", lambda: target.is_file() and
                 historical.status.text() == "Descriptive diagnostics exported.")

            registry.show()
            tabs.setCurrentIndex(1)
            listing.clearSelection()
            needed = {"Huber regression", "Bayesian regression", "Random forest"}
            for i in range(listing.rowCount()):
                if listing.item(i, 0).text() in needed:
                    listing.selectionModel().select(listing.model().index(i, 0), flags)
            assert len(study.selected()) == 3 and "3 supported" in study.selection_status.text()
            click(study, "Evaluation window")
            wait("Registry opened the retrospective window and coverage dialog",
                 lambda: any(item.isVisible() for item in study.findChildren(WindowPicker)))
            picker = next(item for item in study.findChildren(WindowPicker) if item.isVisible())
            first = istanbul(point["holdout_observations"][0]["started"])
            choose(picker.timestamp, "completion")
            picker.first.setText("2025-04-11")
            picker.last.setText(first.date().isoformat())
            picker.dates.setText(f"2025-04-11, {first.date().isoformat()}")
            picker.clock.setText(first.time().isoformat())
            picker.tolerance.setValue(21)
            click(picker, "Preview holdout coverage")
            wait("Window preview reported actual frozen training matching and missing counts",
                 lambda: picker.checked and 2 <= picker.checked["matched_rows"] < picker.checked["locked_holdout"])
            coverage = picker.checked
            capture("08-frozen-window-coverage", picker)
            click(picker, "Apply evaluation window")
            assert study.evaluation_window["timestamp"] == "completion"
            click(study, "Run evaluation")
            wait("Expanded Registry families evaluated the direct clock window", lambda: study.identifier != job
                 and study.archive and study.archive["result"])
            selected_job = study.identifier
            archived = study.archive["result"]["calculation"]
            assert archived["version"] == WINDOW_VERSION and archived["findings"]["evaluation_window"] == coverage
            assert all(row["status"] == "Evaluated" for domain in study.groups().values() for row in domain["candidates"])
            choose(study.domain, "multiplier")
            wait("Advanced point families showed identical scored rows in the Registry",
                 lambda: study.compared and study.compared["domain"] == "multiplier"
                 and study.compared["matched_rounds"] == coverage["matched_rows"])
            capture("09-windowed-fitted-families", registry)
            click(study, "Open Scientific Verification")
            wait("Scientific Verification opened the exact windowed evaluation", lambda: science.job.currentData() == selected_job)
            click(science, "Verify experiment")
            wait("Independent fitted references and window partition checks passed", lambda: science.status.text() == "Verification passed.")
            capture("10-window-independent-verification")
            registry.show()
            click(study, "Open saved evaluation")
            wait("Window configuration and verification reopened from the original archive",
                 lambda: study.verification and study.verification["passed"] and study.window_coverage == coverage)
            target = output / "windowed-fitted-evidence.json"
            with patch.object(Qt.QFileDialog, "getSaveFileName", return_value=(str(target), "JSON (*.json)")):
                click(study, "Export fitted evidence")
            wait("Windowed fitted evidence exported the original result digest",
                 lambda: study.status.text() == "Fitted evidence exported.")
            extended_evidence = {"registry_job": selected_job, "coverage": coverage,
                                 "verification": study.verification["verification_sha256"]}
            from ..registry_eval import RETROSPECTIVE_VERSION

            listing.clearSelection()
            typed = {"model:Arithmetic mean": "Arithmetic mean", "model:Exponential moving average": "Exponential moving average",
                     "model:Damped log trend": "Damped log trend", "model:Exponential regression": "Exponential regression",
                     "historical": "Historical median", "probability:historical-frequency": "Historical frequency"}
            for index in range(listing.rowCount()):
                if listing.item(index, 0).text() in typed.values():
                    previously_selected = {item["key"] for item in study.selected()}
                    cell = listing.model().index(index, 0)
                    listing.selectionModel().select(cell, flags)
                    added = {item["key"] for item in study.selected()} - previously_selected
                    if not added <= typed.keys():
                        deselect = QtCore.QItemSelectionModel.SelectionFlag.Deselect | QtCore.QItemSelectionModel.SelectionFlag.Rows
                        listing.selectionModel().select(cell, deselect)
            assert {item["key"] for item in study.selected()} == typed.keys()
            QtTest.QTest.mouseClick(study.features["round"], QtCore.Qt.MouseButton.LeftButton)
            click(study, "Evaluation window")
            wait("Consolidated study opened locked holdout controls",
                 lambda: any(item.isVisible() for item in study.findChildren(WindowPicker)))
            picker = next(item for item in study.findChildren(WindowPicker) if item.isVisible())
            click(picker, "Use entire locked holdout")
            click(study, "Run evaluation")
            wait("Consolidated fixed, fitted and benchmark methods completed in the isolated worker",
                 lambda: study.identifier not in (job, selected_job) and study.archive and study.archive["result"], timeout=60)
            final_job = study.identifier
            assert study.archive["result"]["calculation"]["version"] == RETROSPECTIVE_VERSION
            rows = [row for domain in study.groups().values() for row in domain["candidates"]]
            assert len(rows) == len(typed) and all(row["status"] == "Evaluated" for row in rows), [
                (row["method"], row["reason"]) for row in rows]
            capture("11-consolidated-methods", registry)
            click(study, "Open Scientific Verification")
            wait("Scientific Verification opened the consolidated method archive", lambda: science.job.currentData() == final_job)
            click(science, "Verify experiment")
            wait("Independent references verified the consolidated method archive",
                 lambda: science.status.text() == "Verification passed.", timeout=60)
            capture("12-consolidated-independent-verification")
            registry.show()
            click(study, "Open saved evaluation")
            wait("Consolidated archive reopened with its verification", lambda: study.verification and study.verification["passed"])
            target = output / "consolidated-fitted-evidence.json"
            with patch.object(Qt.QFileDialog, "getSaveFileName", return_value=(str(target), "JSON (*.json)")):
                click(study, "Export fitted evidence")
            wait("Consolidated settings and fitted models were exported", target.is_file)
            extended_evidence["consolidated"] = {"registry_job": final_job, "methods": sorted(typed.values()),
                                                "verification": study.verification["verification_sha256"],
                                                "result_sha256": study.archive["result_sha256"]}
            tabs.setCurrentIndex(0)
            detail = next(editor for editor in registry.findChildren(Qt.QPlainTextEdit)
                          if editor.accessibleName() == "Formula registry metadata")
            row = next(index for index in range(listing.rowCount()) if listing.item(index, 0).text() == "Round ID AI")
            listing.setCurrentCell(row, 0)
            wait("Registry displayed receipt eligibility and the actual context estimator settings", lambda: all(
                 text in detail.toPlainText() for text in ("verified pre-start local receipt", "maximum_announcement_lead_microseconds",
                                                           "provider round number", "max_leaf_nodes")))
            capture("13-typed-announcement-metadata", registry)
        assert verify_database(desktop.capture) == 13 and verify_database(desktop.research) == 4
        (output / "integration-desktop.json").write_text(json.dumps({"checks": checks, "build": software_identity(),
            "screenshots": screenshots, "registry_job": job, "selected_families": [POINT, PROBABILITY],
            "matched_history": exported["matched_rows"], "historical_denominator": exported["historical_rows"],
            "extended": extended_evidence},
            indent=2), encoding="utf-8")
    finally:
        window.close()
