from concurrent.futures import Future
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace

from PySide6 import QtCore, QtGui, QtWidgets as Qt
from shiboken6 import isValid

from n_crash import experiments, gui
from n_crash.studio.shell import RESEARCH_ROUTES, ROUTES
from n_crash.studio.v4_desktop import ResearchDesktop
from n_crash.studio.v4_widgets import Plot


def test_experiment_draft_prior_error_is_visible_and_correctable(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(gui, "DATA", tmp_path)
    monkeypatch.setattr(gui, "DATABASE", tmp_path / "capture.sqlite3")
    monkeypatch.setattr(ResearchDesktop, "start_worker", lambda _: None)
    app = Qt.QApplication.instance() or Qt.QApplication([])
    window = gui.Window(v4=True)

    def wait(predicate):
        until = monotonic() + 8
        while monotonic() < until:
            app.processEvents()
            value = predicate()
            if value:
                return value
            sleep(.01)
        raise AssertionError("Experiment Manager did not reach the expected state.")

    def click(parent, title):
        next(button for button in parent.findChildren(Qt.QPushButton) if button.text() == title).click()

    try:
        window.show()
        wait(lambda: window.v4.ready)
        window.open_page("Experiment Manager")
        panel = window.v4.experiments
        panel.method.setCurrentIndex(panel.method.findData("bayesian"))
        panel.name.setText("Disposable prior validation")
        panel.options.setText('{"prior":2}')
        click(panel, "Review draft")
        message = wait(lambda: panel.status.text() if panel.status.text() != "Working…" else None)
        assert message.startswith("Set prior to two numbers") and '{"prior":[2,4]}' in message
        assert panel.controls.indexOf(panel.status) > panel.controls.indexOf(panel.actions)
        assert panel.status.isVisible() and panel.tabs.currentIndex() == 0
        assert not experiments.jobs(window.v4.research)

        panel.options.setText('{"prior":[2,4]}')
        click(panel, "Review draft")
        dialog = wait(lambda: next((item for item in panel.findChildren(Qt.QDialog)
                                    if item.windowTitle() == "Review experiment draft" and item.isVisible()), None))
        click(dialog, "Save reviewed draft")
        wait(lambda: panel.status.text().startswith("Saved experiment"))
        assert panel.tabs.currentIndex() == 1 and panel.results.indexOf(panel.status) == 0
        job, = experiments.jobs(window.v4.research)
        assert job["state"] == "draft"
    finally:
        window.close()


def test_experiment_saved_report_hides_empty_chart_and_keeps_measured_progress(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(gui, "DATA", tmp_path)
    monkeypatch.setattr(gui, "DATABASE", tmp_path / "capture.sqlite3")
    monkeypatch.setattr(ResearchDesktop, "start_worker", lambda _: None)
    app = Qt.QApplication.instance() or Qt.QApplication([])
    window = gui.Window(v4=True)
    try:
        window.show()
        until = monotonic() + 8
        while not window.v4.ready and monotonic() < until:
            app.processEvents()
            sleep(.01)
        assert window.v4.ready
        window.open_page("Experiment Manager")
        panel = window.v4.experiments
        panel.tabs.setCurrentIndex(1)
        assert panel.chart.isHidden()

        research = window.v4.research
        identifier = experiments.create(research, "Monte Carlo result", "simulation",
                                        config=experiments.Configuration(draws=24))
        experiments.request(research, identifier, "queued")
        assert experiments.run_one(research) == identifier
        archive = experiments.read(research, identifier)
        panel.result(archive)
        assert archive["result_sha256"] in panel.output.toPlainText()
        assert panel.output.isVisible() and panel.chart.isHidden()

        panel.plot_kind.setCurrentIndex(panel.plot_kind.findData("progress"))
        assert panel.chart.isVisible()
        assert panel.chart.figure.series()[0].name() == "Recorded progress"

        panel.plot_kind.setCurrentIndex(panel.plot_kind.findData(None))
        assert panel.chart.isHidden()
        assert archive["result_sha256"] in panel.output.toPlainText()
    finally:
        window.close()


def test_workspace_completion_ignores_closed_dialog(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = Qt.QApplication.instance() or Qt.QApplication([])
    dialog = Qt.QDialog()
    dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.status = Qt.QLabel("Working…", dialog)
    callbacks = []

    def submit(_action, finish):
        callbacks.append(finish)
        return True

    desktop = SimpleNamespace(closing=Event(), workspace_tasks=SimpleNamespace(submit=submit))
    completed = []
    for _ in range(3):
        assert ResearchDesktop.submit(desktop, dialog, lambda: "loaded", completed.append)

    future = Future()
    future.set_result("loaded")
    callbacks[0](future)
    assert completed == ["loaded"] and dialog.status.text() == ""

    dialog.close()
    app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
    assert not isValid(dialog.status)
    callbacks[1](future)
    failed = Future()
    failed.set_exception(ValueError("fixture error"))
    callbacks[2](failed)
    assert completed == ["loaded"]


def test_active_v4_window_constructs_all_workspaces_and_scales_plots(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(gui, "DATA", tmp_path)
    monkeypatch.setattr(gui, "DATABASE", tmp_path / "capture.sqlite3")
    monkeypatch.setattr(ResearchDesktop, "start_worker", lambda _: None)
    app = Qt.QApplication.instance() or Qt.QApplication([])
    window = gui.Window(v4=True)
    try:
        window.show()
        until = monotonic() + 10
        while not window.v4.ready and monotonic() < until:
            app.processEvents()
            sleep(.01)
        assert window.v4.ready
        assert [window.nav.item(i).text() for i in range(window.nav.count())] == [
            "Dashboard", "Live Monitor", "Round History", "Mathematics", "Codex AI", "Verification", "Settings"]
        legacy = {key for group in (ROUTES, RESEARCH_ROUTES) for views in group.values() for key, _ in views}
        assert set(window.shell.routes) == legacy | {"Historical Comparison", "Time Research", "Round Explorer", "Round Comparison", "Round ID Research"}
        assert window.v4.ai.center is None and window.v4.ai.endpoint is None
        for name in window.shell.routes:
            window.open_page(name)
            assert window.shell.current_page == name and window.shell.surfaces[name].isVisible()
            if name in window.v4.views:
                assert window.v4.views[name].isVisible()
        window.open_page("V4 Data Intelligence")
        scroll = window.shell.surfaces["V4 Data Intelligence"].verticalScrollBar()
        window.resize(1024, 660)
        app.processEvents()
        assert scroll.maximum() > 0
        scroll.setValue(scroll.maximum())
        window.open_page("Research Lab")
        window.open_page("V4 Data Intelligence")
        assert scroll.value() == 0
        center = window.v4.ai.center
        assert center is not None and window.v4.ai.endpoint is None
        assert center.advanced_panel.isHidden()
        assert center.selected_tools() == ({"tool": "mathematical_specification", "arguments": {"fixture": "linear"}},)
        assert center.mode.currentData() == "codex" and center.calls.value() == center.iterations.value() == 1
        assert not center.start_button.isEnabled()
        graph = Plot("Range")
        graph.draw([("x", [-5, 0, 5], [4, 13, 25])], "Input", "Result")
        x_axis, = graph.figure.axes(QtCore.Qt.Orientation.Horizontal)
        y_axis, = graph.figure.axes(QtCore.Qt.Orientation.Vertical)
        assert (x_axis.min(), x_axis.max()) == (-5, 5)
        assert (y_axis.min(), y_axis.max()) == (4, 25)
    finally:
        window.close()


def test_round_explorer_applies_separate_date_and_time_inputs(monkeypatch):
    from n_crash.studio import v4_round_explorer

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = Qt.QApplication.instance() or Qt.QApplication([])
    requested = []

    def history(_capture, **options):
        requested.append(options)
        return {"first": options["start"], "last": options["end"], "rows": [], "page": options["page"],
                "next": 1 if not options["page"] else None, "as_of": "2026-12-15T00:00:00+00:00"}

    service = SimpleNamespace(cancel=None, cancel_work=lambda: None,
                              work=lambda operation, done, _message, **_kwargs: done(operation(None)))
    monkeypatch.setattr(v4_round_explorer, "history", history)
    dialog = v4_round_explorer.RoundExplorer(SimpleNamespace(time_research=service, capture=None))
    try:
        dialog.resize(1100, 760)
        dialog.show()
        app.processEvents()
        start_date, start_time = dialog.first
        end_date, end_time = dialog.last
        collapsed_height = dialog.records.height()
        assert not dialog.filters.isVisible()
        assert dialog.sort_field.isVisible() and dialog.sort_direction.isVisible() and dialog.apply_button.isVisible()
        dialog.filter_toggle.click()
        app.processEvents()
        assert dialog.filter_toggle.text() == "Hide filters"
        assert all(field.isVisible() for field in (start_date, start_time, end_date, end_time))
        assert start_date.calendarPopup() and end_date.calendarPopup()
        assert dialog.records.height() < collapsed_height
        dialog.quick.setCurrentIndex(dialog.quick.findData("today"))
        start_date.setDate(QtCore.QDate(2026, 12, 13))
        assert dialog.quick.currentData() == ""
        dialog.quick.setCurrentIndex(dialog.quick.findData("yesterday"))
        start_time.setTime(QtCore.QTime(23, 59, 55, 856))
        assert dialog.quick.currentData() == ""
        end_date.setDate(QtCore.QDate(2026, 12, 14))
        end_time.setTime(QtCore.QTime(0, 0, 34, 123))
        dialog.filter_toggle.click()
        assert dialog.filter_toggle.text() == "Show filters" and not dialog.filters.isVisible()
        assert not requested
        dialog.apply_button.click()
        assert requested[-1]["start"] == "2026-12-13T23:59:55.856000"
        assert requested[-1]["end"] == "2026-12-14T00:00:34.123000"
        dialog.filter_toggle.click()
        assert dialog.filters.isVisible()
        assert start_time.text() == "23:59:55.856" and end_time.text() == "00:00:34.123"
        dialog.shift(-1)
        assert requested[-1]["end"] == "2026-12-13T23:59:55.856000"
        assert end_date.date() == QtCore.QDate(2026, 12, 13)
        assert end_time.time() == QtCore.QTime(23, 59, 55, 856)
        assert dialog.sort_direction.currentText() == "Newest first"
        dialog.sort_direction.setCurrentIndex(dialog.sort_direction.findData(False))
        dialog.sort_direction.activated.emit(dialog.sort_direction.currentIndex())
        assert requested[-1]["order"] == "start" and not requested[-1]["descending"]
        assert requested[-1]["page"] == 0 and requested[-1]["as_of"] == dialog.result["as_of"]
        assert requested[-1]["end"] == "2026-12-13T23:59:55.856000"
        dialog.records.horizontalHeader().sectionClicked.emit(5)
        assert dialog.sort_field.currentText() == "Final score"
        assert dialog.sort_direction.currentText() == "Highest first"
        assert requested[-1]["order"] == "score" and requested[-1]["descending"]
        dialog.next.click()
        assert requested[-1]["page"] == 1 and requested[-1]["as_of"] == dialog.result["as_of"]
        assert dialog.previous.isEnabled()
        dialog.identifier.setText("1234")
        dialog.minimum.setText("1.5")
        dialog.maximum.setText("3.5")
        n = len(requested)
        dialog.previous.click()
        dialog.records.horizontalHeader().sectionClicked.emit(0)
        assert len(requested) == n and "Apply" in dialog.status.text()
        dialog.apply_button.click()
        assert requested[-1]["page"] == 0 and requested[-1]["as_of"] is None
        assert requested[-1]["order"] == "id" and requested[-1]["identifier"] == "1234"
        assert (requested[-1]["minimum"], requested[-1]["maximum"]) == (1.5, 3.5)
        dialog.next.click()
        assert requested[-1]["identifier"] == "1234" and requested[-1]["page"] == 1
        next(b for b in dialog.findChildren(Qt.QPushButton) if b.text() == "Refresh").click()
        assert requested[-1]["identifier"] == "1234" and requested[-1]["as_of"] is None
        assert requested[-1]["page"] == 0
        dialog.reset()
        assert requested[-1]["quick"] == "24h" and requested[-1]["identifier"] == ""
        assert dialog.sort_field.currentText() == "Start time" and dialog.sort_direction.currentText() == "Newest first"
    finally:
        dialog.close()


def test_time_research_switches_to_december_without_extending_development_dates(monkeypatch, tmp_path):
    from n_crash.studio.v4_time_research import TimeResearch

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = Qt.QApplication.instance() or Qt.QApplication([])
    panel = TimeResearch(SimpleNamespace(capture=tmp_path / "capture.sqlite3"))
    try:
        panel.show()
        app.processEvents()
        protected = QtCore.QDate(2026, 11, 27)
        december = QtCore.QDate(2026, 12, 10)
        assert panel.date_source.currentData() == "development"
        assert panel.last.maximumDate() == protected
        assert "Later captured dates" in panel.date_source_note.text()

        panel.date_source.setCurrentIndex(panel.date_source.findData("captured"))
        assert panel.tabs.currentWidget() is panel.captured_tab
        assert not panel.last.isVisible() and panel.captured_first.isVisible()
        panel.captured_first.setDate(december)
        assert panel.captured_first.date() == december

        panel.date_source.setCurrentIndex(panel.date_source.findData("development"))
        assert panel.tabs.currentIndex() == 0
        assert panel.last.isVisible() and panel.last.maximumDate() == protected

        panel.tabs.setCurrentWidget(panel.captured_tab)
        assert panel.date_source.currentData() == "captured"
        assert panel.captured_first.date() == december
    finally:
        panel.close()


def test_full_uncertainty_plot_remains_visible_at_both_window_sizes(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(gui, "DATA", tmp_path)
    monkeypatch.setattr(gui, "DATABASE", tmp_path / "capture.sqlite3")
    monkeypatch.setattr(ResearchDesktop, "start_worker", lambda _: None)
    app = Qt.QApplication.instance() or Qt.QApplication([])
    window = gui.Window(v4=True)

    def wait(predicate):
        until = monotonic() + 10
        while monotonic() < until:
            app.processEvents()
            if predicate():
                return
            sleep(.01)
        raise AssertionError("The complete uncertainty chart did not fit in the viewport.")

    def chart_fits():
        pixmap = panel.diagnostic.pixmap()
        if pixmap is None or pixmap.isNull() or not panel.diagnostic.isVisible():
            return False
        chart = QtCore.QRect(QtCore.QPoint(), pixmap.size())
        chart.moveCenter(panel.diagnostic.contentsRect().center())
        return (panel.diagnostic.contentsRect().contains(chart)
                and QtGui.QRegion(chart).subtracted(panel.diagnostic.visibleRegion()).isEmpty()
                and panel.diagnostic.geometry().bottom() < panel.output.geometry().top())

    try:
        window.resize(1322, 862)
        window.show()
        wait(lambda: window.v4.ready)
        window.open_page("Experiment Manager")
        panel = window.v4.experiments
        panel.tabs.setCurrentIndex(1)
        config = experiments.Configuration(draws=20, synthetic_count=192)
        research = window.v4.research
        identifier = experiments.create(research, "Bayesian chart layout fixture", "bayesian_bands", config=config)
        experiments.request(research, identifier, "queued")
        assert experiments.run_one(research) == identifier
        panel.result(experiments.read(research, identifier))
        panel.plot_kind.setCurrentIndex(panel.plot_kind.findData("hierarchical-uncertainty"))
        wait(chart_fits)
        assert panel.output.isVisible() and "hierarchical_prediction" in panel.output.toPlainText()
        window.resize(1150, 740)
        wait(chart_fits)
        panel.diagnostic.setMaximumWidth(250)
        wait(lambda: chart_fits() and panel.diagnostic.pixmap().width() <= 250)
        assert panel.output.isVisible() and "finite concentration hierarchy" in panel.diagnostic.toolTip()
    finally:
        window.close()


def test_delayed_chrome_disconnect_cannot_replace_verified_capture(monkeypatch, tmp_path):
    from n_crash.capture_controls import CaptureControls

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(gui, "DATA", tmp_path)
    monkeypatch.setattr(gui, "DATABASE", tmp_path / "capture.sqlite3")
    monkeypatch.setattr(ResearchDesktop, "start_worker", lambda _: None)
    app = Qt.QApplication.instance() or Qt.QApplication([])
    window = gui.Window(v4=True)
    try:
        controls = CaptureControls()
        controls.connection("connected", "Chrome capture heartbeat verified.",
                            seen="2026-12-10T16:00:00+00:00", has_pairing=True,
                            extension="online", tab="eligible", attachment="attached")
        window.capture_worker = SimpleNamespace(controls=controls, active=True, running=False, stop=Event())
        window.update_chrome_controls()
        app.processEvents()
        assert window.capture_state.text() == "Waiting for feed"

        window.show_capture_status("Chrome tab disconnected. The saved pairing remains available.")
        window.update_chrome_controls()

        assert window.capture_state.text() == "Waiting for feed"
        assert "disconnected" not in window.status.text().lower()
        assert "Pairing: Authenticated" in window.chrome_status.text()
        assert "Extension: Connected" in window.chrome_status.text()
        assert "Browser tab: Detected" in window.chrome_status.text()

        window.capture_generation = 2
        window.show_current_capture_status(1, "Capture stopped")
        assert window.capture_state.text() == "Waiting for feed"
        window.capture_badge("Awaiting tab", "waiting")
        window.update_chrome_controls()
        assert window.capture_state.text() == "Waiting for feed"

        controls.connection("waiting_tab", "Chrome found no eligible Crash tab.",
                            tab="missing", attachment="detached")
        window.update_chrome_controls()
        assert window.capture_state.text() == "Waiting for browser tab"
        assert "Pairing: Authenticated" in window.chrome_status.text()
        assert "Browser tab: Not detected" in window.chrome_status.text()
        assert not window.new_pairing_code.isVisible()
    finally:
        window.close()


def test_round_comparison_keeps_advanced_inputs_readable_in_short_window(monkeypatch):
    from n_crash.studio.theme import STUDIO_STYLE
    from n_crash.studio.v4_round_comparison import RoundComparison

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = Qt.QApplication.instance() or Qt.QApplication([])
    comparison = RoundComparison(SimpleNamespace(cancel_work=lambda: None))
    comparison.setStyleSheet(STUDIO_STYLE)
    try:
        comparison.show()
        assert comparison.preset.currentData() == 7
        comparison.advanced.setChecked(True)
        comparison.mode.setCurrentIndex(comparison.mode.findData("reference"))
        comparison.preset.setCurrentIndex(comparison.preset.findData(-1))
        comparison.tolerance.setCurrentIndex(comparison.tolerance.findData(-1))
        app.processEvents()
        comparison.resize(700, 360)
        app.processEvents()
        assert comparison.size() == QtCore.QSize(700, 360)

        area = comparison.scroll_area
        viewport = area.viewport()
        fields = (comparison.mode, comparison.reference_day, comparison.at, comparison.reference_id,
                  comparison.tolerance, comparison.custom, comparison.preset, comparison.first,
                  comparison.last, comparison.extra, comparison.identifier, comparison.minimum,
                  comparison.maximum, comparison.weekday)
        assert area.verticalScrollBar().maximum() > 0
        for field in fields:
            assert field.isVisible()
            assert field.height() >= field.minimumSizeHint().height()
            center = field.mapTo(area.widget(), field.rect().center())
            area.ensureVisible(center.x(), center.y(), field.width() // 2 + 2, field.height() // 2 + 2)
            app.processEvents()
            corner = field.mapTo(viewport, QtCore.QPoint())
            assert viewport.rect().contains(QtCore.QRect(corner, field.size())), field

        assert comparison.rect().contains(comparison.run_button.geometry())
        assert comparison.run_button.geometry().top() >= area.geometry().bottom()
        comparison.toggle_filters()
        comparison.toggle_filters()
        assert area.verticalScrollBar().value() == 0
    finally:
        comparison.close()
