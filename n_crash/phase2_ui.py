"""Phase 2 views embedded in Research Lab."""

from pathlib import Path

from PySide6 import QtCore, QtWidgets as Qt

from .diagnostics import calculation_failure
from .exporting import PUBLIC_VALUES, public_message_text
from .phase2 import VERSION, report_text, run_phase2
from .replay import ReplayClock, load_events, simulate
from .research import list_runs, read_run
from .research_data import utc_text
from .scientific_verification import compare_reports


class Phase2View(Qt.QWidget):
    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.result = None
        layout = Qt.QVBoxLayout(self)
        run_controls = Qt.QHBoxLayout()
        self.run_button = Qt.QPushButton("Run Phase 2")
        self.run_button.setProperty("role", "primary")
        self.optuna = Qt.QCheckBox("Use optional Optuna optimizer")
        run_controls.addWidget(self.run_button)
        run_controls.addWidget(self.optuna)
        run_controls.addStretch()
        layout.addLayout(run_controls)

        controls = Qt.QHBoxLayout()
        self.history = Qt.QComboBox()
        self.history.setAccessibleName("Saved experiment")
        refresh = Qt.QPushButton("Refresh history")
        load = Qt.QPushButton("Load")
        compare = Qt.QPushButton("Compare runs")
        compare.setToolTip("Compare the saved selection with the currently open run.")
        replicate = Qt.QPushButton("Replicate run")
        replicate.setToolTip("Evaluate the open run's model on a later period.")
        export = Qt.QPushButton("Export report")
        for widget in (refresh, self.history, load, compare, replicate, export):
            controls.addWidget(widget, 1 if widget is self.history else 0)
        layout.addLayout(controls)
        self.run_button.clicked.connect(self.run)
        refresh.clicked.connect(self.refresh)
        load.clicked.connect(self.load)
        compare.clicked.connect(self.compare)
        replicate.clicked.connect(self.replicate)
        export.clicked.connect(self.export)
        self.busy_buttons = (self.run_button, refresh, load, compare, replicate, export)
        tabs = Qt.QTabWidget()
        tabs.setDocumentMode(True)
        tabs.tabBar().setDrawBase(False)
        self.summary = panel.text_box()
        tabs.addTab(self.summary, "Scientific verification")
        self.details = panel.text_box()
        tabs.addTab(self.details, "Statistical research")
        explanation = Qt.QWidget()
        explanation_layout = Qt.QVBoxLayout(explanation)
        label = Qt.QLabel("SHAP explains this model's log odds. Feature importance does not establish causation or future predictability.")
        label.setWordWrap(True)
        explanation_layout.addWidget(label)
        self.table = Qt.QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(("Feature", "Mean |SHAP|", "Permutation loss", "Removal gain", "Holm p"))
        self.table.setEditTriggers(Qt.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(Qt.QHeaderView.ResizeMode.Stretch)
        explanation_layout.addWidget(self.table)
        self.explanation = panel.text_box()
        explanation_layout.addWidget(self.explanation)
        tabs.addTab(explanation, "Explainable AI")
        layout.addWidget(tabs)

    def run(self):
        threshold = self.panel.threshold.value()
        optimizer = "optuna" if self.optuna.isChecked() else "bounded"
        self.panel.submit(lambda: run_phase2(self.panel.path, threshold, optimizer=optimizer,
                                            cancel=self.panel.cancel_event,
                                            development_only=self.panel.development_only), self.render, cancellable=True)

    def refresh(self):
        self.panel.submit(lambda: list_runs(self.panel.path, VERSION), self.populate)

    def populate(self, runs):
        selected = self.history.currentData()
        self.history.clear()
        for run in runs:
            self.history.addItem(f'{run["created"][:19]} UTC · {run["id"][:8]}', run["id"])
        index = self.history.findData(selected)
        if index >= 0:
            self.history.setCurrentIndex(index)
        self.panel.status.setText(f"{len(runs)} saved Phase 2 experiments")

    def load(self):
        identifier = self.history.currentData()
        if identifier:
            self.panel.submit(lambda: read_run(self.panel.path, identifier), self.render)

    def compare(self):
        identifier = self.history.currentData()
        if not (identifier and self.result and self.result["id"] != identifier):
            self.panel.status.setText("Open one run and select another to compare.")
            return
        opened = self.result
        self.panel.submit(lambda: compare_reports(opened, read_run(self.panel.path, identifier)), self.render_comparison)

    def replicate(self):
        opened = self.result
        if not opened or opened["status"] != "completed":
            self.panel.status.setText("Open a completed Phase 2 run first.")
            return
        start, accepted = Qt.QInputDialog.getText(
            self, "Replicate experiment", "Start of a new period (ISO 8601 UTC)",
            text=utc_text(opened["dataset"]["range_us"][1] + 1),
        )
        if accepted and start.strip():
            self.panel.submit(lambda: run_phase2(
                self.panel.path, since=start.strip(), replica=opened,
                recorded_session=opened["configuration"]["recorded_session"],
                cancel=self.panel.cancel_event, development_only=self.panel.development_only,
            ), self.render, cancellable=True)

    def render_comparison(self, comparison):
        self.panel.render_json(self.summary, comparison)
        self.panel.status.setText("Compared two Phase 2 experiments.")

    def export(self):
        if self.result is None:
            return
        filename, _ = Qt.QFileDialog.getSaveFileName(self, "Export experiment", "phase2-experiment.md", "Markdown (*.md)")
        if not filename:
            return
        try:
            Path(filename).write_text(report_text(self.result), encoding="utf-8")
        except OSError as error:
            self.panel.status.setText(calculation_failure(error).detail)
            return
        self.panel.status.setText("Exported the Phase 2 experiment report.")

    def render(self, result):
        if result is None:
            self.panel.status.setText("The Phase 2 experiment was not found.")
            return
        self.result = result
        if self.history.findData(result["id"]) < 0:
            self.history.insertItem(0, f'{result["created"][:19]} UTC · {result["id"][:8]}', result["id"])
        self.summary.setPlainText(report_text(result))
        self.panel.status.setText(f'{result["classification"]} · {result["seconds"]:.1f} seconds')
        keys = ("dataset", "audit", "configuration", "optimization", "signal", "bayesian", "conformal",
                "adversarial", "synthetic", "outcome_replay")
        self.panel.render_json(self.details, {key: result[key] for key in keys if key in result})
        study = result.get("feature_study", {})
        shap = result.get("shap", {}).get("mean_absolute_shap", {})
        features = study.get("permutation_importance", {})
        self.table.setRowCount(len(features))
        for i, name in enumerate(sorted(features, key=lambda key: shap.get(key, 0), reverse=True)):
            values = features[name]
            ablation = study["ablation"][name]
            row = [name, f"{shap[name]:.6f}" if name in shap else "—", f"{sum(values) / len(values):+.6f}",
                   f'{ablation["brier_improvement"]:+.6f}', f'{ablation["holm_p"]:.4f}']
            for j, value in enumerate(row):
                self.table.setItem(i, j, Qt.QTableWidgetItem(value))
        self.panel.render_json(self.explanation, {key: result[key] for key in (
            "feature_study", "shap", "metrics", "evidence", "uncertainty_check",
        ) if key in result})


class ReplayView(Qt.QWidget):
    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.clock = None
        self.total = 0
        self.description = ""
        layout = Qt.QVBoxLayout(self)
        form = Qt.QGridLayout()
        self.session = Qt.QSpinBox(specialValueText="Latest")
        self.session.setRange(0, 2_000_000_000)
        self.speed = Qt.QDoubleSpinBox()
        self.speed.setRange(.01, 1000)
        self.speed.setValue(20)
        self.speed.setSuffix("×")
        self.speed.valueChanged.connect(self.set_speed)
        self.drop = Qt.QSpinBox(specialValueText="Off")
        self.delay = Qt.QSpinBox(specialValueText="Off")
        self.delay_seconds = Qt.QSpinBox()
        self.delay_seconds.setValue(5)
        self.outage_start = Qt.QSpinBox()
        self.outage_length = Qt.QSpinBox(specialValueText="Off")
        for field in (self.drop, self.delay, self.delay_seconds, self.outage_start, self.outage_length):
            field.setMaximum(100_000)
        for index, (title, field) in enumerate((
            ("Capture session", self.session), ("Speed", self.speed), ("Drop every Nth", self.drop),
            ("Delay every Nth", self.delay), ("Delay (s)", self.delay_seconds),
            ("Outage starts (s)", self.outage_start), ("Outage duration (s)", self.outage_length),
        )):
            label = Qt.QLabel(title)
            label.setBuddy(field)
            field.setAccessibleName(title)
            form.addWidget(label, index // 4 * 2, index % 4)
            form.addWidget(field, index // 4 * 2 + 1, index % 4)
        layout.addLayout(form)
        actions = Qt.QHBoxLayout()
        self.load_button = Qt.QPushButton("Load replay")
        self.pause_button = Qt.QPushButton("Pause")
        self.resume_button = Qt.QPushButton("Resume")
        self.load_button.clicked.connect(self.load)
        self.pause_button.clicked.connect(self.pause)
        self.resume_button.clicked.connect(self.resume)
        for button in (self.load_button, self.pause_button, self.resume_button):
            actions.addWidget(button)
        actions.addStretch()
        layout.addLayout(actions)
        self.status = Qt.QLabel("Load a saved capture session.")
        layout.addWidget(self.status)
        self.log = panel.text_box()
        self.log.document().setMaximumBlockCount(500)
        layout.addWidget(self.log)
        self.timer = QtCore.QTimer(self, interval=40)
        self.timer.timeout.connect(self.poll)
        self.pause_button.setEnabled(False)
        self.resume_button.setEnabled(False)

    def load(self):
        session, drop, delay = self.session.value() or None, self.drop.value(), self.delay.value()
        length, start = self.outage_length.value(), self.outage_start.value()
        delay_us = self.delay_seconds.value() * 1_000_000
        outage = (start * 1_000_000, (start + length) * 1_000_000) if length else None

        def prepare():
            selected, events, capped = load_events(self.panel.path, session)
            return selected, simulate(events, drop_every=drop, delay_every=delay, delay_us=delay_us, outage=outage), capped

        self.panel.submit(prepare, self.loaded)

    def loaded(self, result):
        session, events, capped = result
        self.pause()
        self.clock = ReplayClock(events)
        self.total = len(events)
        self.description = f"Session {session} · " + ("first 50,000 stored messages · " if capped else "")
        self.log.clear()
        self.set_speed(self.speed.value())
        self.update_status()
        self.panel.status.setText("Replay loaded." if events else "No stored messages for this session.")
        self.resume_button.setEnabled(bool(events))

    def set_speed(self, speed):
        if self.clock:
            self.clock.set_speed(speed)

    def resume(self):
        if self.clock and not self.clock.finished:
            self.clock.resume()
            self.timer.start()
            self.pause_button.setEnabled(True)
            self.resume_button.setEnabled(False)

    def pause(self):
        if self.clock:
            self.clock.pause()
        self.timer.stop()
        self.pause_button.setEnabled(False)
        self.resume_button.setEnabled(bool(self.clock and not self.clock.finished))

    def update_status(self):
        self.status.setText(f"{self.description}{self.clock.position:,}/{self.total:,} events · "
                            f"{self.clock.elapsed_us / 1_000_000:.2f} simulated seconds")

    def poll(self):
        lines = []
        for event in self.clock.poll():
            prefix = f"{event.elapsed_us / 1_000_000:,.3f} s"
            direction = event.direction if event.direction in PUBLIC_VALUES["direction"] else "[withheld]"
            payload = public_message_text(event.payload) or ""
            detail = f"#{event.ordinal} {direction} {payload[:240]!r}"
            lines.append(f"{prefix} {detail if event.kind == 'message' else event.kind}")
        if lines:
            self.log.appendPlainText("\n".join(lines))
        if self.clock.finished:
            self.pause()
        self.update_status()
