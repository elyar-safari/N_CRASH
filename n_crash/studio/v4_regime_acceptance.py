"""Native acceptance of the regime worker, charts, verification and approval preview."""

from contextlib import closing
import json
from statistics import quantiles
from time import monotonic, sleep
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtWidgets as Qt

from .. import experiments
from ..datasets import create_dataset
from ..feed_rounds import LIVE
from ..historical_regimes import METHOD
from ..research_data import microseconds, utc_text
from ..storage import connect, initialize, save_message
from ..v4_verification import receipt


ORIGIN = microseconds("2026-11-25T14:30:00+03:00")
WINDOWS = tuple(tuple(utc_text(ORIGIN + index * 4_000_000) for index in ends)
                for ends in ((0, 256), (256, 512)))


def seed(capture, control="shift"):
    initialize(capture)
    rng = np.random.default_rng(2016)
    values = rng.exponential(.35, 512)
    if control != "iid":
        values[256:] += .8
    with closing(connect(capture)) as db, db:
        for session in (1, 2) if control == "sessions" else (1,):
            start = utc_text(ORIGIN)
            db.execute("INSERT INTO capture_sessions VALUES (?,'live',?,NULL,'disposable regime fixture')", (session, start))
            db.execute("INSERT INTO connections VALUES (?,'regime',NULL,'local',?,NULL)", (session, start))
        for index, multiplier in enumerate(np.exp(values)):
            if control == "missing" and index == 300:
                continue
            multiplier = round(float(multiplier), 8)
            session = 2 if index >= 256 and control == "sessions" else 1
            stamp = ORIGIN + index * 4_000_000
            delay = 4_000_000 if control == "late" and index == 255 else 2_000_000
            start, end, observed = map(utc_text, (stamp, stamp + 1_000_000, stamp + delay))
            feed, key = index + 1000, f"feed-{index + 1000}"
            db.execute("INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence) "
                       "VALUES (?,?,?,?,?,?,?)", (session, key, start, start, end, multiplier, LIVE))
            payload = json.dumps({"type": 1, "target": "OnCrash", "arguments": [{"l": feed, "f": multiplier}]})
            event = save_message(db, session, "regime", index + 1, observed, "incoming", payload)
            db.execute("INSERT INTO round_events VALUES (?,?,?)", (session, key, event))


def run(window, output):
    from threading import Event

    from .. import ai_research
    from ..research_providers import REPLY_FIELDS, Response
    from .v4_ai_research import ResearchCenter

    app, desktop = Qt.QApplication.instance(), window.v4
    output.mkdir(parents=True, exist_ok=False)
    checks, intervals = [], []
    last = monotonic()

    def sample():
        nonlocal last
        now = monotonic()
        intervals.append(1000 * (now - last))
        last = now

    timer = QtCore.QTimer()
    timer.setTimerType(QtCore.Qt.TimerType.PreciseTimer)
    timer.timeout.connect(sample)
    timer.start(20)

    def wait(label, ready, timeout=35):
        until = monotonic() + timeout
        while monotonic() < until:
            app.processEvents()
            if ready():
                checks.append(label)
                return
            sleep(.006)
        raise RuntimeError(f"Timed out: {label}")

    def click(panel, label):
        button = next(item for item in panel.findChildren(Qt.QPushButton) if item.text() == label)
        if not button.isEnabled():
            raise RuntimeError(f"Unavailable control: {label}")
        button.click()

    def screenshot(name):
        app.processEvents()
        if not window.grab().save(str(output / name), "PNG"):
            raise RuntimeError(f"Failed to save {name}.")

    wait("Disposable capture and worker initialized", lambda: desktop.ready)
    manifest = create_dataset(desktop.capture, desktop.research)
    panel = desktop.experiments
    window.open_page("Experiment Manager")
    click(panel, "Configure historical regime comparison")
    click(panel, "Refresh")
    wait("Frozen dataset and four typed window fields are available",
         lambda: panel.dataset.findData(manifest["id"]) >= 0 and all(field.isVisible() for field in panel.regime_windows)
         and "Bayesian alarm" in panel.regime_guidance.text() and panel.regime_guidance.isVisible())
    panel.dataset.setCurrentIndex(panel.dataset.findData(manifest["id"]))
    panel.name.setText("Adaptive research native acceptance")
    panel.draws.setValue(99)
    panel.threshold.setValue(3.)
    for field, value in zip(panel.regime_windows, (item for bounds in WINDOWS for item in bounds), strict=True):
        field.setText(value)
    click(panel, "Review draft")
    dialog_name = "Queue reviewed experiment"
    wait("Draft review displays the two boundaries and requires queuing",
         lambda: any(button.text() == dialog_name and button.isVisible()
                     for button in panel.findChildren(Qt.QPushButton)))
    click(panel, dialog_name)
    wait("Isolated worker archives the completed experiment",
         lambda: any(item["state"] == "completed" for item in experiments.jobs(desktop.research)))
    job, = experiments.jobs(desktop.research)
    identifier = job["id"]
    click(panel, "Refresh")
    wait("Completed job appears in native results", lambda: panel.queue.model().rowCount() == 1 and
         panel.queue.model().index(0, 2).data() == "completed")
    panel.queue.selectRow(0)
    click(panel, "Open result")
    wait("Two comparative ECDFs open from the archive",
         lambda: panel.open_archive and len(panel.chart.figure.series()) == 2)
    wait("Archived detector and multiplicity limitations are visible before interpretation",
         lambda: panel.regime_warning.isVisible() and "exploratory" in panel.regime_warning.text()
         and "Holm" in panel.regime_warning.text() and not panel.regime_ai.isEnabled())
    screenshot("regime-distribution.png")
    click(panel, "Collection quality and evidence")
    wait("Collection quality shows session boundaries and the missing-data limitation",
         lambda: (item := panel.findChild(Qt.QDialog, "regimeEvidenceDialog")) is not None and item.isVisible()
         and "Historical missing-round counts are unknown" in item.findChild(Qt.QTabWidget).widget(0).toPlainText()
         and "Matched complete pairs" in item.findChild(Qt.QTabWidget).widget(0).toPlainText())
    evidence = panel.findChild(Qt.QDialog, "regimeEvidenceDialog")
    evidence_tabs = evidence.findChild(Qt.QTabWidget)
    assert "Last receipt" in evidence_tabs.widget(0).toPlainText()
    assert "184/192" in evidence_tabs.widget(1).toPlainText() and "0/768 planted detections" in evidence_tabs.widget(1).toPlainText()
    assert "No passing independent receipt available" in evidence_tabs.widget(2).toPlainText()
    assert evidence.grab().save(str(output / "regime-collection-quality.png"), "PNG")
    evidence.close()
    click(panel, "Istanbul timeline")
    wait("Istanbul timeline includes exploratory detector markers",
         lambda: panel.chart.uses_dates and len(panel.chart.figure.series()) > 2)
    screenshot("regime-timeline.png")
    click(panel, "Scientific Verification")
    science = desktop.science
    wait("Regime result opens directly in Scientific Verification", lambda: science.job.currentData() == identifier)
    click(science, "Verify experiment")
    wait("Independent replay completes", lambda: "Verification passed" in science.output.toPlainText())
    verification = receipt(desktop.research, identifier)
    assert verification["checks"]["historical_regime_references"]
    screenshot("regime-verification.png")
    window.open_page("Experiment Manager")
    panel.queue.selectRow(0)
    export_target = output / "regime-report.json"
    with patch.object(Qt.QFileDialog, "getSaveFileName", return_value=(str(export_target), "JSON (*.json)")):
        click(panel, "Export report")
        wait("Native report export finishes", lambda: panel.status.text() == "Experiment report exported.")
    def local_provider(name, profile, *, model):
        class Fixture:
            def submit(self, prompt, remaining, cancel):
                report = dict.fromkeys(REPLY_FIELDS, "Local fixture. Historical relationships remain unverified.")
                return Response(dict(report, expression=""), {}, 0.)

        return Fixture()

    archive_path = desktop.home / "ai-research.sqlite3"
    archived_task = ai_research.Task("Archived local regime interpretation", "codex", "linear", max_calls=1,
                                    historical_experiment=identifier)
    related = ai_research.create(archive_path, archived_task, research_path=desktop.research)
    archived = ai_research.read(archive_path, related)
    ai_research.start(archive_path, related, ai_research.approval_fingerprint(archived_task, archived["evidence"]),
                      Event(), desktop.home, provider_factory=local_provider, research_path=desktop.research)
    click(panel, "Open result")
    wait("Verified frozen aggregate becomes available from the result", lambda: panel.regime_ai.isEnabled())
    click(panel, "Collection quality and evidence")
    wait("Reconstructed measurements and archived AI explanations have separate evidence labels",
         lambda: (item := panel.findChild(Qt.QDialog, "regimeEvidenceDialog")) is not None and item.isVisible()
         and "Independently reconstructed" in item.findChild(Qt.QTabWidget).widget(2).toPlainText()
         and "hypotheses remain untested" in item.findChild(Qt.QTabWidget).widget(2).toPlainText())
    evidence = panel.findChild(Qt.QDialog, "regimeEvidenceDialog")
    evidence.findChild(Qt.QTabWidget).setCurrentIndex(2)
    assert evidence.grab().save(str(output / "regime-verification-boundaries.png"), "PNG")
    evidence.close()
    click(panel, "Review verified aggregate with Codex")
    center = desktop.ai.findChild(ResearchCenter)
    wait("AI Research Center opened", lambda: center is not None and center.isVisible())
    wait("The exact aggregate and related interpretation are selected with one Codex call",
         lambda: center.historical_material.currentData() == identifier and center.archive.currentData() == related
         and center.calls.value() == 1 and center.selected_tools() == ({"tool": "statistical_assumptions", "arguments": {}},))
    click(center, "Open research session")
    wait("Related interpretation opens with its unverified claim status",
         lambda: "Archived research and independent references opened" in center.status.text()
         and json.loads(center.output.toPlainText())["reports"][0]["verification"]["status"] == "unverified")
    click(center, "Verify archived claims")
    wait("Passing archive checks preserve the unverified AI label",
         lambda: "AI hypotheses remain unverified" in center.status.text()
         and json.loads(center.output.toPlainText())["status"] == "independently_reconstructed")
    click(center, "Prepare research")
    wait("Historical material has an outbound preview with Start disabled",
         lambda: center.prepared and not center.start_button.isEnabled() and
         "historical-regime-comparison" in center.output.toPlainText())
    preview = json.loads(center.output.toPlainText())
    assert preview["prepared"]["require_tool_call"] and preview["exact_outbound_prompt"]["provider"] == "codex"
    assert preview["response_schema"]["type"] == "object"
    (output / "regime-approval-preview.json").write_text(json.dumps(preview, indent=2), encoding="utf-8")
    screenshot("regime-preview.png")
    center.title.setText("A changed title invalidates preview approval")
    wait("Configuration changes invalidate the approval", lambda: not center.prepared and not center.start_button.isEnabled())
    window.open_page("Experiment Manager")

    click(panel, "Collection quality and evidence")
    wait("Verified regime exposes conditional dataset qualification",
         lambda: (item := panel.findChild(Qt.QDialog, "regimeEvidenceDialog")) is not None and item.isVisible()
         and "Eligible under declared assumptions" in item.findChild(Qt.QTabWidget).widget(3).toPlainText())
    evidence = panel.findChild(Qt.QDialog, "regimeEvidenceDialog")
    evidence.findChild(Qt.QTabWidget).setCurrentIndex(3)
    assert evidence.grab().save(str(output / "regime-dataset-qualification.png"), "PNG")
    evidence.close()

    quality_task = ai_research.Task("Archived local collection review", "codex", "linear", max_calls=1,
                                   quality_dataset=manifest["id"])
    quality_session = ai_research.create(archive_path, quality_task, research_path=desktop.research)
    saved_quality = ai_research.read(archive_path, quality_session)
    ai_research.start(archive_path, quality_session, ai_research.approval_fingerprint(quality_task, saved_quality["evidence"]),
                      Event(), desktop.home, provider_factory=local_provider, research_path=desktop.research)
    window.open_page("V4 Data Intelligence")
    data = desktop.quality
    data.refresh()
    wait("Data Intelligence lists the frozen dataset", lambda: data.versions.rowCount() == 1)
    for tab in range(data.tabs.count()):
        if data.tabs.tabText(tab) == "Dataset versions":
            data.tabs.setCurrentIndex(tab)
            break
    data.versions.selectRow(0)
    click(data, "Inspect selected dataset qualification")
    wait("Dataset qualification shows validity, timestamp links, and unknown completeness",
         lambda: (item := data.findChild(Qt.QDialog, "datasetQualificationDialog")) is not None and item.isVisible()
         and all(text in item.findChild(Qt.QPlainTextEdit).toPlainText()
                 for text in ("Descriptive only", "Capture completeness unknown", "Original local receipt links · 512", quality_session)))
    detail = data.findChild(Qt.QDialog, "datasetQualificationDialog")
    assert detail.grab().save(str(output / "dataset-qualification.png"), "PNG")
    export_target = output / "dataset-qualification.json"
    with patch.object(Qt.QFileDialog, "getSaveFileName", return_value=(str(export_target), "JSON (*.json)")):
        click(detail, "Export qualification")
        wait("Qualification export preserves the immutable dataset and report digest", lambda: export_target.is_file()
             and "Qualification exported" in data.status.text())
    report = json.loads(export_target.read_text(encoding="utf-8"))
    assert report["snapshot"]["id"] == manifest["id"] and report["coverage"]["missing_round_count"] is None
    click(detail, "Review quality with Codex")
    center = desktop.ai.findChild(ResearchCenter)
    wait("Quality review selects one Codex call and its linked archive",
         lambda: center is not None and center.isVisible() and center.archive.currentData() == quality_session
         and center.quality_material.currentData() == manifest["id"] and center.calls.value() == 1)
    click(center, "Open research session")
    wait("Archived quality interpretation reopens with its unverified status",
         lambda: "AI hypotheses remain unverified" in center.status.text()
         and json.loads(center.output.toPlainText())["id"] == quality_session)
    click(center, "Verify archived claims")
    wait("Quality archive integrity cannot promote an AI claim",
         lambda: "AI hypotheses remain unverified" in center.status.text()
         and json.loads(center.output.toPlainText())["status"] == "independently_reconstructed")
    click(center, "Prepare research")
    wait("Data-quality preview is bounded and Start awaits explicit approval",
         lambda: center.prepared and not center.start_button.isEnabled()
         and "dataset-quality-qualification" in center.output.toPlainText())
    quality_preview = json.loads(center.output.toPlainText())
    assert "fixture" not in quality_preview["outbound_evidence"]
    assert quality_preview["outbound_evidence"]["historical_summary"]["qualification_sha256"] == report["qualification_sha256"]
    (output / "quality-approval-preview.json").write_text(json.dumps(quality_preview, indent=2), encoding="utf-8")
    window.open_page("Research Coordinator")
    coordinator = desktop.coordinator
    wait("Unified coordinator opens with frozen dataset selection",
         lambda: coordinator.isVisible() and coordinator.dataset.findData(manifest["id"]) >= 0)
    coordinator.dataset.setCurrentIndex(coordinator.dataset.findData(manifest["id"]))
    wait("Coordinator shows qualification, matched-design prerequisites and unknown completeness",
         lambda: coordinator.activity is not None and "Capture completeness unknown" in coordinator.quality_output.toPlainText()
         and "Choose two windows" in coordinator.method_status.text())
    screenshot("coordinator-qualification.png")
    click(coordinator, "Configure selected method")
    wait("Coordinator routes the selected cohort and method to existing Experiment Manager controls",
         lambda: window.shell.current_page == "Experiment Manager" and panel.dataset.currentData() == manifest["id"]
         and panel.method.currentData() == METHOD)
    click(panel, "Review draft")
    wait("Existing draft review shows registered collection feasibility",
         lambda: any("Structurally eligible" in item.text() and item.isVisible() for item in panel.findChildren(Qt.QLabel)))
    for dialog in panel.findChildren(Qt.QDialog):
        if dialog.isVisible() and dialog.windowTitle() == "Review experiment draft":
            dialog.close()
    window.open_page("Research Coordinator")
    wait("Coordinator reloads existing verified study and archives", lambda: coordinator.activity is not None
         and coordinator.study.findData(identifier) >= 0 and coordinator.review.findData(quality_session) >= 0)
    coordinator.workspace.setCurrentIndex(1)
    coordinator.study.setCurrentIndex(coordinator.study.findData(identifier))
    wait("Study detail shows independent mathematical receipt and local resources",
         lambda: "Mathematical calculation independently verified" in coordinator.study_output.toPlainText()
         and "Numerical elapsed seconds" in coordinator.study_output.toPlainText())
    click(coordinator, "Scientific Verification")
    wait("Coordinator opens the linked scientific verification workspace",
         lambda: window.shell.current_page == "Scientific Verification" and desktop.science.job.currentData() == identifier)
    window.open_page("Research Coordinator")
    coordinator.workspace.setCurrentIndex(3)
    coordinator.review.setCurrentIndex(coordinator.review.findData(quality_session))
    wait("Codex archive shows unverified findings and provider usage",
         lambda: "scientific hypotheses are unverified" in coordinator.review_output.toPlainText()
         and "Provider usage" in coordinator.review_output.toPlainText())
    click(coordinator, "Draft hypothesis from report")
    wait("Archived AI report opens an editable hypothesis with provenance",
         lambda: (modal := coordinator.findChild(Qt.QDialog, "historyHypothesisDialog")) is not None and modal.isVisible())
    modal = coordinator.findChild(Qt.QDialog, "historyHypothesisDialog")
    for field in modal.findChildren(Qt.QLineEdit):
        if field.accessibleName() == "Research question":
            field.setText("Does the retained median differ in an independent study?")
        elif field.accessibleName() == "Proposed relationship":
            field.setText("Difference in median log multiplier")
    modal.findChild(Qt.QDialogButtonBox).button(Qt.QDialogButtonBox.StandardButton.Save).click()
    wait("Selected hypothesis is archived as proposed with the linked AI session",
         lambda: "Proposed · unverified" in coordinator.hypothesis_output.toPlainText()
         and quality_session in coordinator.hypothesis_output.toPlainText())
    coordinator.workspace.setCurrentIndex(2)
    screenshot("coordinator-hypothesis.png")
    with patch.object(Qt.QInputDialog, "getText", return_value=("No independent test yet.", True)):
        click(coordinator, "Record rejection")
        wait("Rejection persists as a new immutable assessment", lambda: "Recorded investigator decision" in coordinator.hypothesis_output.toPlainText())
    coordinator.workspace.setCurrentIndex(3)
    click(coordinator, "Review dataset quality with Codex")
    center = desktop.ai.findChild(ResearchCenter)
    wait("Coordinator selects the existing approval workflow", lambda: center is not None and center.isVisible()
         and center.propose_hypotheses and center.quality_material.currentData() == manifest["id"])
    click(center, "Prepare research")
    wait("Hypothesis request is bounded and the external start awaits approval",
         lambda: center.prepared and not center.start_button.isEnabled() and "hypothesis_request" in center.output.toPlainText())
    (output / "coordinator-approval-preview.json").write_text(center.output.toPlainText(), encoding="utf-8")
    window.open_page("Research Coordinator")
    plan_checks(window, manifest, output, wait, click, screenshot)
    from .shell import V4_WORKSPACES

    assert [window.nav.item(index).text() for index in range(window.nav.count())] == list(V4_WORKSPACES)
    for index, (name, (primary, advanced)) in enumerate(V4_WORKSPACES.items()):
        window.nav.setCurrentRow(index)
        for key, _ in (*primary, *advanced):
            window.open_page(key)
            wait(f"{name} opens {key}", lambda key=key:
                 window.shell.current_page == key and window.shell.surfaces[key].isVisible())
        window.open_page(primary[0][0])
        screenshot(f"workspace-{index + 1:02d}.png")
    timer.stop()
    p95 = quantiles(intervals, n=100)[94]
    assert p95 < 100, p95
    (output / "native-regime-acceptance.json").write_text(json.dumps({
        "checks": checks, "heartbeat_ms_p95": p95, "heartbeat_samples": len(intervals),
        "report_sha256": panel.open_archive["result_sha256"], "dataset_sha256": manifest["fingerprint"],
        "verification_sha256": verification["verification_sha256"], "provider_attempts": 0,
    }, indent=2), encoding="utf-8")


def plan_checks(window, manifest, output, wait, click, screenshot):
    import psutil

    from .. import ai_research
    from ..v4_health import Resources, save_resource_profile
    from .v4_ai_research import ResearchCenter

    desktop = window.v4
    panel = desktop.coordinator.plans
    dataset = manifest["id"]
    plans = desktop.coordinator.workspace
    for method, name in (("bayesian", "Bayesian planned control"), (METHOD, "Regime planned control")):
        experiments.create(desktop.research, name, method, dataset=dataset, config=experiments.Configuration(
            size=8, threshold=3., draws=99, regime_windows=WINDOWS if method == METHOD else None))
    plans.setCurrentWidget(panel)
    wait("Research plans lists the current cohort's two available study drafts", lambda: len(panel.drafts) == 2)

    def save_plan(title):
        def fill():
            dialog = next(item for item in panel.findChildren(Qt.QDialog, "preregisterResearchPlan") if item.isVisible())
            objective, limits = dialog.findChildren(Qt.QLineEdit)[:2]
            objective.setText(title)
            limits.setText("Disposable retrospective control with declared model assumptions")
            listing = dialog.findChild(Qt.QListWidget)
            for index in range(listing.count()):
                listing.item(index).setCheckState(QtCore.Qt.CheckState.Checked)
            dialog.findChild(Qt.QDialogButtonBox).button(Qt.QDialogButtonBox.StandardButton.Save).click()

        QtCore.QTimer.singleShot(30, fill)
        click(panel, "New plan…")
        wait("Native plan form records a fixed specification before execution",
             lambda: panel.current and panel.current["state"] == "draft"
             and panel.current["specification"]["objective"] == title)

    save_plan("Disposable desktop research plan")
    original = desktop.resource_path.read_bytes() if desktop.resource_path.exists() else None
    total = psutil.virtual_memory().total // 2**20
    save_resource_profile(desktop.resource_path, Resources(1, total, 32))
    try:
        click(panel, "Start")
        wait("Start activates the plan on the current cohort", lambda: panel.current and panel.current["state"] == "active")
        click(panel, "Pause")
        wait("Pause persists and preserves pending studies", lambda: panel.current and panel.current["state"] == "paused"
             and all(row["state"] in ("draft", "paused") for row in panel.current["studies"]))
    finally:
        if original is not None:
            desktop.resource_path.write_bytes(original)
        else:
            desktop.resource_path.unlink(missing_ok=True)
    click(panel, "Resume")
    wait("Resume runs both studies and archives both independent receipts",
         lambda: panel.current and panel.current["state"] == "finished"
         and all(row["calculation_verified"] for row in panel.current["studies"]), timeout=80)
    review = next(item for item in panel.findChildren(Qt.QPushButton) if item.text() == "Review with Codex…")
    position = review.mapTo(window, QtCore.QPoint(0, 0))
    with patch.object(panel, "show_selected", wraps=panel.show_selected) as displayed:
        panel.refresh()
        assert panel.status.text() == "" and review.mapTo(window, QtCore.QPoint(0, 0)) == position
        wait("Plan refresh updates saved results without moving the action buttons",
             lambda: displayed.called and review.mapTo(window, QtCore.QPoint(0, 0)) == position)
    plan = panel.current
    screenshot("research-plan-completed.png")
    panel.study.setCurrentIndex(panel.study.findData(plan["studies"][0]["experiment"]))
    click(panel, "Verification receipt")
    wait("Plan study opens its existing Scientific Verification workspace",
         lambda: desktop.science.job.currentData() == plan["studies"][0]["experiment"])
    window.open_page("Research Coordinator")
    target = output / "research-plan-summary.json"
    with patch.object(Qt.QFileDialog, "getSaveFileName", return_value=(str(target), "JSON (*.json)")):
        click(panel, "Export summary…")
        wait("Plan summary export includes the registered configuration and verified outcomes", target.is_file)
    exported = json.loads(target.read_bytes())
    assert exported["sha256"] == plan["sha256"] and exported["studies"] == plan["studies"]
    click(panel, "Review with Codex…")
    center = desktop.ai.findChild(ResearchCenter)
    wait("Plan aggregate opens in the existing Codex approval center",
         lambda: center is not None and center.isVisible() and center.plan_material.currentData() == plan["id"])
    required = {"tool": ai_research.PLAN_REVIEW_TOOL, "arguments": {}}
    wait("Completed-plan review shows the required MCP tool and locks incompatible controls",
         lambda: center.plan_scope.isVisible() and "Arguments {}" in center.plan_scope.text()
         and not center.optional_context.isVisible() and not center.mode.isEnabled()
         and not center.calls.isEnabled() and not center.iterations.isEnabled()
         and center.interactive_tools.isChecked() and center.selected_tools() == (required,))
    center.tool_items["formula_registry"].setCheckState(QtCore.Qt.CheckState.Checked)
    click(center, "Prepare research")
    wait("A conflicting serialized tool produces the completed-plan tool-specific error",
         lambda: "Select only Statistical assumptions" in center.status.text() and center.prepared is None)
    center.select_plan(plan["id"])
    wait("Reopening the same completed plan restores its exact required configuration",
         lambda: center.plan_material.currentData() == plan["id"] and center.selected_tools() == (required,)
         and center.calls.value() == center.iterations.value() == 1 and center.seconds.value() == 120)
    click(center, "Prepare research")
    wait("Exact plan preview is available and awaits explicit approval",
         lambda: center.prepared and not center.start_button.isEnabled() and "completed-research-plan" in center.output.toPlainText())
    prepared = json.loads(center.output.toPlainText())
    assert prepared["prepared"]["tool_requests"] == [required]
    assert prepared["prepared"]["require_tool_call"] and prepared["prepared"]["interactive_tools"]
    (output / "research-plan-preview.json").write_text(center.output.toPlainText(), encoding="utf-8")
    assert not ai_research.read(center.path, center.prepared[0])["reports"]
    center.approval.click()
    wait("Explicit checkbox approval enables Start and revocation disables it",
         lambda: center.approval.isChecked() and center.start_button.isEnabled())
    center.approval.click()
    assert not center.start_button.isEnabled()
    center.approval.click()
    center.seconds.setValue(121)
    assert center.prepared is None and not center.approval.isChecked() and not center.start_button.isEnabled()
    window.open_page("Research Coordinator")
    for threshold in (4., 5.):
        experiments.create(desktop.research, f"Cancel control {threshold}", "bayesian", dataset=dataset,
                           config=experiments.Configuration(threshold=threshold))
    click(panel, "Refresh")
    wait("A separate cancellation control exposes the newly saved drafts", lambda: len(panel.drafts) == 2)
    save_plan("Disposable cancellation plan")
    click(panel, "Cancel")
    wait("Cancellation leaves both unstarted plan studies with durable cancelled outcomes", lambda: panel.current
         and panel.current["state"] == "cancelled" and all(row["state"] == "cancelled" for row in panel.current["studies"]))
