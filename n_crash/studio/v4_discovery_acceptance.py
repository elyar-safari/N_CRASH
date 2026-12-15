"""Exercise the packaged Qt discovery controls with a disposable capture and sidecar."""

import json
from hashlib import file_digest
import os
from pathlib import Path
from time import monotonic, perf_counter, sleep
from traceback import format_exc
from unittest.mock import patch

from PySide6 import QtCore, QtTest, QtWidgets as Qt

from ..automatic_discovery import BACKENDS, FIXTURES, KNOWN, backend_info
from ..datasets import create_dataset
from ..experiments import read
from ..model_provenance import software_identity
from ..v4_health import verify_database
from .v4_acceptance import seed


def run(window, output):
    from ..discovery_archive import records

    output.mkdir(parents=True, exist_ok=False)
    screenshots = output / "screenshots"
    screenshots.mkdir()
    app = Qt.QApplication.instance()
    app.setQuitOnLastWindowClosed(False)
    window.resize(1420, 900)
    desktop, checks, frames, cases, images = window.v4, [], [], {}, {}
    panel = desktop.discovery
    mark = perf_counter()
    timer = QtCore.QTimer(window, interval=25, timerType=QtCore.Qt.TimerType.PreciseTimer)

    def heartbeat():
        nonlocal mark
        now = perf_counter()
        frames.append((now - mark) * 1000.)
        mark = now

    def wait(label, condition, limit=55):
        deadline = monotonic() + limit
        while monotonic() < deadline:
            app.processEvents()
            if condition():
                checks.append(label)
                return
            sleep(.012)
        raise RuntimeError(f"Timed out waiting for {label}. {panel.status.text()} · {panel.summary.text()}")

    def capture(name):
        app.processEvents()
        path = screenshots / (name + ".png")
        assert window.grab().save(str(path), "PNG")
        with path.open("rb") as stream:
            images[path.name] = file_digest(stream, "sha256").hexdigest()

    def click(button):
        app.processEvents()
        QtTest.QTest.qWait(25)
        assert button.isEnabled() and button.isVisible(), button.text()
        signal = QtTest.QSignalSpy(button.clicked)
        QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
        assert signal.count() == 1, (button.text(), button.geometry())

    def select(combo, value):
        index = combo.findData(value)
        assert index >= 0, (combo.accessibleName(), value)
        combo.setCurrentIndex(index)

    def begin(fixture):
        select(panel.fixture, fixture)
        previous = panel.identifier
        click(panel.start_button)
        wait(f"{fixture} queued from the desktop", lambda: panel.identifier and panel.identifier != previous)

    def result(name, expected, limit=55):
        wait(f"{name} reached its terminal result", lambda: not panel.active and panel.findings
             and panel.findings["status"] == expected and panel.start_button.isEnabled(), limit)
        assert panel.identifier == panel.archive["experiment"]["id"]
        receipt = panel.archive["result"]
        assert any(row["detail"].startswith("Validating") for row in panel.archive["events"])
        cases[name] = dict(result=receipt, result_sha256=panel.archive["result_sha256"],
                           events=panel.archive["events"], state=panel.last_state)

    try:
        wait("Research sidecar and isolated Windows worker started", lambda: desktop.ready and desktop.process.is_alive())
        dataset = create_dataset(desktop.capture, desktop.research)
        window.open_page("Research Lab")
        click(window.research_panel.registry_view.configure_discovery)
        wait("Registry opened Automatic Discovery inside Research Lab",
             lambda: window.research_panel.tabs.currentWidget() is panel and panel.start_button.isEnabled())
        capture("01-configuration")
        timer.timeout.connect(heartbeat)
        mark = perf_counter()
        timer.start()
        for name in FIXTURES:
            begin(name)
            result(name, "completed" if name in KNOWN else "no_supported_relationship")
            if name not in KNOWN:
                assert not any(item["supported"] for item in panel.findings["candidates"])
                if name == "random":
                    capture("06-no-supported-relationship")
                continue
            top = panel.selected()
            assert top["mae"] < 1e-8 and top["supported"] and panel.history.rowCount() > 0
            panel.tabs.setCurrentWidget(panel.detail)
            assert '"coefficients"' in panel.detail.toPlainText()
            if name == "linear":
                capture("02-expression-and-fit")
                panel.tabs.setCurrentIndex(1)
                capture("03-matched-holdout")
            click(panel.verify_button)
            wait(f"{name} independently reproduced on its frozen holdout", lambda: panel.verification
                 and panel.verification["passed"] and panel.register_button.isEnabled())
            assert panel.verification["references"][0]["synthetic_equivalence_within_1e_8"]
            assert panel.verification["references"][0]["sympy"]["passed"]
            assert "Reproduced" in panel.verification_status.text()
            cases[name]["verification"] = panel.verification
            if name == "linear":
                capture("04-independent-verification")
                click(panel.register_button)
                wait("Candidate registered and available for archive reopening", lambda: panel.saved.count() > 1)
                panel.saved.setCurrentIndex(1)
                click(panel.open_button)
                wait("Archived candidate reopened with exact expression identity", lambda: not panel.busy
                     and panel.selected()["identity"] == top["identity"])
                archive = records(desktop.research)[0]
                assert archive["scientific_verdict"] == "Unvalidated research candidate"
                path = output / "exported-discovery-report.json"
                with patch.object(Qt.QFileDialog, "getSaveFileName", return_value=(str(path), "JSON (*.json)")):
                    click(panel.export_button)
                wait("Export used the selected immutable result and verification", lambda: "exported" in panel.status.text())
                exported = json.loads(path.read_text(encoding="utf-8"))
                assert exported["result_sha256"] == panel.archive["result_sha256"] and exported["verification"]["passed"]
                capture("05-candidate-reopened-and-exported")

        select(panel.engine, "PySR")
        assert all(phrase in panel.backend_summary.text() for phrase in
                   ("Synthetic fixtures only", "2,560 MiB", "2,048 MiB", "JuliaCall"))
        select(panel.mode, "historical")
        assert "Synthetic fixtures only" in panel.backend_summary.text()
        select(panel.mode, "synthetic")
        checks.append("PySR displays its dataset restrictions, dependencies and Windows memory budget")
        begin("linear")
        result("unavailable", "failed")
        assert panel.findings["backend"]["name"] == "PySR" and panel.findings["attempted"] == 0
        panel.tabs.setCurrentWidget(panel.diagnostics)
        capture("07-unavailable-backend")

        profile_file = os.environ.get("N_CRASH_AUDIT_PYSR_PROFILE")
        if profile_file:
            from ..pysr_source import FIELDS, RESEARCH_LIMIT
            from ..v4_health import Resources, save_resource_profile

            profile = json.loads(Path(profile_file).read_text(encoding="utf-8"))
            save_resource_profile(desktop.resource_path, Resources(1, RESEARCH_LIMIT, 128))
            wait("Research worker applied the explicit PySR budget",
                 lambda: desktop.worker_limit.value == RESEARCH_LIMIT)

            def enter_profile():
                dialog = app.activeModalWidget()
                assert isinstance(dialog, Qt.QDialog) and dialog.windowTitle() == "PySR source runtime"
                inputs = dialog.findChildren(Qt.QLineEdit)
                assert len(inputs) == len(FIELDS)
                for name, widget in zip(FIELDS, inputs, strict=True):
                    widget.setText(";".join(profile[name]) if name == "packages" else profile[name])
                buttons = dialog.findChild(Qt.QDialogButtonBox)
                click(buttons.button(Qt.QDialogButtonBox.StandardButton.Save))

            QtCore.QTimer.singleShot(50, enter_profile)
            click(panel.pysr_profile_button)
            checks.append("The local source configuration dialog saved the selected interpreter and Julia paths")
            assert "Available for initialization" in panel.engine.toolTip()
            assert "Saved local runtime profile" in panel.backend_summary.text()
            panel.seconds.setValue(4)
            begin("linear")
            result("pysr_timeout", "failed")
            assert panel.findings["backend"]["status"] == "time_limit"
            panel.seconds.setValue(120)
            begin("linear")
            wait("PySR completed the job-bound startup gate and initialized Julia",
                 lambda: panel.active and panel.archive and any(row["detail"] == "Initializing local Julia"
                                                                for row in panel.archive["events"]))
            click(panel.cancel_button)
            wait("Active PySR calculation released its lease after cancellation",
                 lambda: panel.last_state == "cancelled" and panel.start_button.isEnabled())
            stopped = read(desktop.research, panel.identifier)
            assert stopped["result"] is None and stopped["experiment"]["owner"] is None
            cases["pysr_cancelled"] = stopped
            begin("linear")
            result("pysr_linear", "completed", 130)
            backend = panel.findings["backend"]
            assert backend["job_limit_applied"] and backend["worker"]["environment"]["offline"]
            assert backend["peak_job_commit_bytes"] > 0
            assert panel.selected()["mae"] <= 1e-8
            click(panel.verify_button)
            wait("SymPy independently reconstructed all accepted PySR holdout evidence",
                 lambda: panel.verification and panel.verification["passed"])
            assert all(row["sympy"]["passed"] for row in panel.verification["references"])
            cases["pysr_linear"]["verification"] = panel.verification
            panel.tabs.setCurrentWidget(panel.independent)
            capture("13-pysr-independent-reference")
            begin("random")
            result("pysr_random", "no_supported_relationship", 130)
            assert not any(item["supported"] for item in panel.findings["candidates"])
            capture("14-pysr-independent-random-control")

        select(panel.engine, "gplearn")
        panel.seconds.setValue(1)
        begin("linear")
        result("adapter_budget", "failed")
        assert panel.findings["backend"]["status"] == "insufficient_budget"
        panel.seconds.setValue(30)
        begin("linear")
        wait("gplearn adapter search progress arrived from the worker", lambda: panel.active and panel.archive
             and any(row["detail"].startswith("Searching with the local gplearn") for row in panel.archive["events"]))
        capture("08-worker-searching")
        click(panel.cancel_button)
        wait("Active gplearn calculation acknowledged cancellation", lambda: panel.last_state == "cancelled"
             and panel.start_button.isEnabled())
        cancelled = read(desktop.research, panel.identifier)
        assert cancelled["result"] is None and cancelled["experiment"]["owner"] is None
        capture("09-cancelled")

        begin("linear")
        wait("Following cancellation the same backend returned actual worker output", lambda: not panel.active
             and panel.findings is not None)
        assert panel.findings["backend"]["status"] in ("worker_completed", "empty_candidates")
        assert panel.findings["backend"]["worker"]["version"]
        cases["gplearn"] = dict(result=panel.archive["result"], events=panel.archive["events"])

        select(panel.mode, "historical")
        select(panel.engine, "Native")
        select(panel.dataset, dataset["id"])
        panel.groups["calendar"].setChecked(True)
        panel.groups["round"].setChecked(True)
        assert not panel.betting.isEnabled()
        panel.budget.setValue(80)
        click(panel.start_button)
        wait("Immutable historical discovery used combined feature groups and released inputs", lambda:
             panel.findings and panel.archive["result"]["dataset"].get("id") == dataset["id"] and not panel.active)
        assert panel.archive["result"]["dataset"]["fingerprint"] == dataset["fingerprint"]
        assert all(row["latest_prior_receipt_us"] < row["start_us"] for row in panel.findings["observations"])
        assert len(panel.findings["inputs"]["columns"]) == 29
        capture("10-immutable-historical-study")
        cases["historical"] = dict(result=panel.archive["result"], events=panel.archive["events"])

        window.open_page("Formula Builder")
        browse = next(button for button in desktop.formula.findChildren(Qt.QPushButton) if button.text() == "Browse registry")
        click(browse)
        wait("Saved research candidate reopened through Formula Registry", lambda: any(dialog.isVisible() and
             dialog.windowTitle() == "Formula registry" for dialog in window.findChildren(Qt.QDialog)))
        dialog = next(item for item in window.findChildren(Qt.QDialog) if item.isVisible() and
                      item.windowTitle() == "Formula registry")
        registry = dialog.findChild(Qt.QTableWidget, "Matching formula versions")
        if registry is None:
            registry = next(grid for grid in dialog.findChildren(Qt.QTableWidget)
                            if grid.accessibleName() == "Matching formula versions")
        row = next(i for i in range(registry.rowCount()) if registry.item(i, 1).text() == "Discovered research candidate")
        registry.selectRow(row)
        assert "Unvalidated" in registry.item(row, 3).text()
        assert dialog.grab().save(str(screenshots / "11-registry-candidate.png"), "PNG")
        with (screenshots / "11-registry-candidate.png").open("rb") as stream:
            images["11-registry-candidate.png"] = file_digest(stream, "sha256").hexdigest()
        click(next(button for button in dialog.findChildren(Qt.QPushButton)
                   if button.text() == "Open discovery candidate evidence"))
        wait("Registry evidence route resolved the original discovery experiment",
             lambda: not panel.busy and panel.identifier == archive["experiment"] and panel.selected() and
             panel.selected()["identity"] == archive["identity"])
        historical = desktop.historical
        window.open_page("Historical Comparison")

        def historical_button(name):
            return next(button for button in historical.findChildren(Qt.QPushButton) if button.text() == name)

        click(historical_button("Find historical rounds"))
        wait("Historical Comparison retrieved the disposable archived round rows", lambda: len(historical.matches) == 80)
        historical.tabs.setCurrentIndex(2)
        click(historical_button("Build heatmap from matches"))
        wait("Calendar heatmap displayed all matching Istanbul date groups", lambda: len(historical.cells) == 4)
        target = output / "calendar-heatmap-summary.json"
        with patch.object(Qt.QFileDialog, "getSaveFileName", return_value=(str(target), "JSON (*.json)")):
            click(historical_button("Export heatmap summary"))
        wait("Complete calendar heatmap summary exported through the desktop control",
             lambda: historical.status.text() == "Exported 4 populated heatmap cells.")
        rows = json.loads(target.read_text(encoding="utf-8"))
        assert rows["timezone"] == "Europe/Istanbul" and sum(row["observation_count"] for row in rows["cells"]) == 80
        capture("12-calendar-heatmap-export")
        timer.stop()
        samples = sorted(frames)
        performance = {"interval_ms": 25, "samples": len(samples), "p95_ms": samples[int(.95 * (len(samples) - 1))],
                       "max_ms": max(samples), "workload": "All native fixture searches and verification, gplearn launch, "
                       "active cancellation and retry, immutable historical study, registry and report interactions.",
                       "build": software_identity(), "windows_worker_limit_mib": desktop.worker_limit.value}
        assert performance["p95_ms"] < 100.
        assert verify_database(desktop.capture) >= 13 and verify_database(desktop.research) == 4
        for name, value in (("discovery-desktop.json", {"checks": checks, "build": software_identity(), "cases": cases,
                                                       "cancelled": cancelled, "screenshots": images,
                                                       "backends": [backend_info(name) for name in BACKENDS]}),
                            ("FRESH_PERFORMANCE_BENCHMARK.json", performance)):
            (output / name).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    except Exception:
        (output / "discovery-failure.json").write_text(
            json.dumps({"completed_checks": checks, "traceback": format_exc()}, indent=2), encoding="utf-8")
        raise
    finally:
        timer.stop()
        window.close()
