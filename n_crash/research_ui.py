import json
from pathlib import Path

from PySide6 import QtCharts, QtCore, QtWidgets as Qt

from .audit_view import AuditView
from .desktop_workers import ResearchJobs
from .diagnostics import calculation_failure
from .formula_ui import FormulaLab
from .phase2_ui import Phase2View, ReplayView
from .research import latest_result, run_research
from .research_diagnostics import system_diagnostics
from .studio.registry import Registry


class ResearchPanel(Qt.QWidget):
    def __init__(self, path: Path, timings=None, *, development_only=False):
        super().__init__()
        self.path = path
        self.development_only = development_only
        self.jobs = ResearchJobs(timings)
        layout = Qt.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.tabs = Qt.QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.setAccessibleName("Research lab views")
        layout.addWidget(self.tabs, 1)
        benchmark = Qt.QWidget()
        self.benchmark_page = benchmark
        benchmark_layout = Qt.QVBoxLayout(benchmark)
        benchmark_layout.setContentsMargins(0, 12, 0, 0)
        self.tabs.addTab(benchmark, "Benchmark")

        self.threshold = Qt.QDoubleSpinBox()
        self.threshold.setRange(1.01, 1_000_000)
        self.threshold.setValue(2)
        self.threshold.setPrefix("Threshold ≥ ")
        self.threshold.setSuffix("×")
        self.threshold.setAccessibleName("Outcome threshold")
        self.tabs.setCornerWidget(self.threshold)

        controls = Qt.QHBoxLayout()
        self.run_button = Qt.QPushButton("Run offline benchmark")
        self.run_button.setProperty("role", "primary")
        self.latest_button = Qt.QPushButton("Load latest run")
        self.run_button.clicked.connect(self.run)
        self.latest_button.clicked.connect(lambda: self.submit(lambda: latest_result(self.path), self.render))
        controls.addWidget(self.run_button)
        controls.addWidget(self.latest_button)
        controls.addStretch()
        options_toggle = Qt.QCheckBox("Advanced options")
        controls.addWidget(options_toggle)
        benchmark_layout.addLayout(controls)

        options = Qt.QWidget()
        options_layout = Qt.QVBoxLayout(options)
        options_layout.setContentsMargins(0, 0, 0, 0)
        model_options = Qt.QHBoxLayout()
        self.optional = Qt.QCheckBox("Include installed optional trees")
        model_options.addWidget(self.optional)
        self.sequence_device = Qt.QComboBox()
        self.sequence_device.setAccessibleName("Sequence benchmark compute device")
        self.sequence_device.addItem("Sequence models off", None)
        self.sequence_device.addItem("Sequence models on CPU", "cpu")
        self.sequence_device.addItem("Sequence models on CUDA", "cuda")
        devices = Qt.QHBoxLayout()
        device_label = Qt.QLabel("Sequence compute")
        device_label.setBuddy(self.sequence_device)
        devices.addWidget(device_label)
        devices.addWidget(self.sequence_device)
        devices.addStretch()
        benchmark_layout.addLayout(devices)
        self.sequence_status = Qt.QLabel(wordWrap=True)
        self.sequence_status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.sequence_status.setAccessibleName("Requested and actual sequence compute")
        benchmark_layout.addWidget(self.sequence_status)
        self.sequence_device.currentIndexChanged.connect(self.update_device_request)
        self.update_device_request()
        model_options.addStretch()
        options_layout.addLayout(model_options)
        self.start_time = Qt.QLineEdit()
        self.start_time.setAccessibleName("Optional research start time")
        self.start_time.setPlaceholderText("Start date and time (optional), such as 2026-11-25T00:00:00Z")
        options_layout.addWidget(self.start_time)
        options.hide()
        options_toggle.toggled.connect(options.setVisible)
        benchmark_layout.addWidget(options)

        self.benchmark_tabs = Qt.QTabWidget()
        self.benchmark_tabs.setDocumentMode(True)
        self.benchmark_tabs.tabBar().setDrawBase(False)
        self.benchmark_tabs.setAccessibleName("Benchmark results")
        benchmark_layout.addWidget(self.benchmark_tabs, 1)
        model_page = Qt.QWidget()
        model_layout = Qt.QVBoxLayout(model_page)
        self.models = Qt.QTableWidget(0, 7)
        self.models.setHorizontalHeaderLabels(
            ("Model", "Train Brier", "Validation Brier", "Holdout Brier", "Log loss", "AUC", "Holm p"),
        )
        self.models.setEditTriggers(Qt.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.models.setAlternatingRowColors(True)
        self.models.setShowGrid(False)
        self.models.verticalHeader().hide()
        self.models.horizontalHeader().setSectionResizeMode(Qt.QHeaderView.ResizeMode.ResizeToContents)
        self.models.horizontalHeader().setSectionResizeMode(0, Qt.QHeaderView.ResizeMode.Stretch)
        model_layout.addWidget(self.models)
        self.benchmark_tabs.addTab(model_page, "Models")
        self.validation = self.output_tab(self.benchmark_tabs, "Validation")
        calibration_page = Qt.QWidget()
        calibration_layout = Qt.QVBoxLayout(calibration_page)
        self.calibration_model = Qt.QComboBox()
        self.calibration_model.setAccessibleName("Calibration model")
        self.calibration_model.currentTextChanged.connect(self.render_calibration)
        calibration_layout.addWidget(self.calibration_model)
        self.chart = QtCharts.QChart()
        self.chart.setTheme(QtCharts.QChart.ChartTheme.ChartThemeDark)
        self.view = QtCharts.QChartView(self.chart)
        self.view.setMinimumHeight(190)
        calibration_layout.addWidget(self.view)
        self.calibration = self.text_box()
        calibration_layout.addWidget(self.calibration)
        self.benchmark_tabs.addTab(calibration_page, "Calibration")
        self.statistics = self.output_tab(self.benchmark_tabs, "Statistics")
        self.registry = self.output_tab(self.benchmark_tabs, "Features")

        self.diagnostic_tabs = Qt.QTabWidget()
        self.diagnostic_tabs.setDocumentMode(True)
        self.diagnostic_tabs.tabBar().setDrawBase(False)
        self.diagnostic_tabs.setAccessibleName("Capture and model diagnostics")
        diagnostics_page = Qt.QWidget()
        diagnostics_layout = Qt.QVBoxLayout(diagnostics_page)
        self.diagnostics_button = Qt.QPushButton("Refresh diagnostics")
        self.diagnostics_button.clicked.connect(
            lambda: self.submit(lambda: system_diagnostics(self.path), self.render_diagnostics),
        )
        diagnostics_layout.addWidget(self.diagnostics_button, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
        self.diagnostics = self.text_box()
        diagnostics_layout.addWidget(self.diagnostics)
        self.diagnostic_tabs.addTab(diagnostics_page, "System")
        self.anomalies = self.output_tab(self.diagnostic_tabs, "Model drift")
        self.tabs.addTab(self.diagnostic_tabs, "Diagnostics")
        self.phase2 = Phase2View(self)
        self.tabs.addTab(self.phase2, "Phase 2")
        self.replay = ReplayView(self)
        self.tabs.addTab(self.replay, "Event Replay")
        self.audit = AuditView()
        self.tabs.addTab(self.audit, "Audit")
        self.formulas = FormulaLab(self)
        self.tabs.addTab(self.formulas, "Formula Research")
        self.adaptive = FormulaLab(self, adaptive=True)
        self.tabs.addTab(self.adaptive, "Adaptive Time")
        self.registry_view = Registry(lambda: self.tabs.setCurrentWidget(self.formulas))
        self.tabs.insertTab(0, self.registry_view, "Formula Registry")
        self.tabs.tabBar().moveTab(self.tabs.indexOf(self.formulas), 1)
        self.tabs.tabBar().moveTab(self.tabs.indexOf(self.adaptive), 2)
        self.tabs.setCurrentWidget(self.registry_view)
        self.tabs.currentChanged.connect(
            lambda index: self.threshold.setVisible(self.tabs.tabText(index) in ("Benchmark", "Phase 2"))
        )
        self.threshold.hide()
        status_row = Qt.QHBoxLayout()
        self.status = Qt.QLabel("")
        self.status.setProperty("role", "muted")
        self.status.setWordWrap(True)
        status_row.addWidget(self.status, 1)
        self.cancel_button = Qt.QPushButton("Cancel research")
        self.cancel_button.hide()
        self.cancel_button.clicked.connect(self.cancel)
        status_row.addWidget(self.cancel_button)
        layout.addLayout(status_row)
        self.result = None
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(150)
        self.timer.timeout.connect(self.poll)

    @staticmethod
    def text_box():
        box = Qt.QPlainTextEdit()
        box.setReadOnly(True)
        return box

    def output_tab(self, tabs, title):
        box = self.text_box()
        tabs.addTab(box, title)
        return box

    def run(self):
        threshold, optional = self.threshold.value(), self.optional.isChecked()
        device = self.sequence_device.currentData()
        since = self.start_time.text().strip() or None
        self.submit(lambda: run_research(self.path, threshold, optional=optional, sequence_device=device,
                                         since=since, cancel=self.cancel_event, development_only=self.development_only),
                    self.render, cancellable=True)

    def update_device_request(self):
        requested = self.sequence_device.currentData()
        self.sequence_status.setText({
            None: "Sequence models are off for the next benchmark.",
            "cpu": "Next benchmark requests CPU for sequence models.",
            "cuda": "Next benchmark requests CUDA for eligible neural models, with CPU fallback. Hidden Markov uses CPU.",
        }[requested])

    def submit(self, action, callback, *, cancellable=False):
        if not self.jobs.submit(action, callback):
            return
        self.cancel_button.setEnabled(cancellable)
        self.cancel_button.setVisible(cancellable)
        for button in self.task_buttons:
            button.setEnabled(False)
        self.status.setText("Running offline research…")
        self.timer.start()

    def cancel(self):
        self.cancel_event.set()
        self.cancel_button.hide()
        self.status.setText("Stopping research at the next checkpoint…")

    def poll(self):
        ready = self.jobs.ready()
        if not ready:
            return
        (future, callback), = ready
        self.timer.stop()
        self.cancel_button.hide()
        for button in self.task_buttons:
            button.setEnabled(True)
        try:
            callback(future.result())
        except Exception as exc:
            failure = calculation_failure(exc)
            self.status.setText(f"{failure.code} · {failure.detail}")
        finally:
            for page in (self.formulas, self.adaptive):
                if callback == page.render:
                    page.reset_controls()

    @staticmethod
    def render_json(box, data):
        box.setPlainText(json.dumps(data, indent=2, ensure_ascii=False))

    def render_diagnostics(self, result):
        self.render_json(self.diagnostics, result)
        self.tabs.setCurrentWidget(self.diagnostic_tabs)
        self.diagnostic_tabs.setCurrentWidget(self.diagnostics.parentWidget())
        self.status.setText("Diagnostics refreshed.")

    def render(self, result):
        if result is None:
            self.status.setText("No saved research runs.")
            return
        self.result = result
        dataset = result["dataset"]
        self.status.setText(
            f'Run {result["id"]} · {dataset["rounds"]:,} rounds · {result["seconds"]:.1f} seconds'
            if result["status"] == "completed"
            else f'Run {result["id"]} rejected · {result.get("reason", "the leakage audit found invalid input")}'
        )
        sequence = result.get("sequence_models", {})
        requested = sequence.get("requested_device")
        if requested:
            devices = sequence.get("models", {})
            totals = {device: list(devices.values()).count(device) for device in ("cpu", "cuda")}
            detail = f"Saved benchmark requested {requested.upper()} · {totals['cuda']} CUDA · {totals['cpu']} CPU"
            for reason in sorted({row["reason"] for row in sequence.get("fallbacks", {}).values()}):
                detail += " · " + {"cuda_unavailable": "CPU fallback because CUDA is unavailable",
                                    "cuda_out_of_memory": "CPU fallback after CUDA allocation failed"}.get(reason, "CPU fallback")
            if usage := sequence.get("cuda_allocator"):
                detail += f" · PyTorch peak allocation {usage['peak_allocated_bytes'] / 2**20:.1f} MiB"
            self.sequence_status.setText(detail)
        else:
            self.sequence_status.setText("Saved benchmark has no sequence compute receipt.")
        if sequence.get("unavailable"):
            names = ", ".join(sequence["unavailable"])
            self.status.setText(f"{self.status.text()} · Unavailable: {names}. See Benchmark → Validation.")
        self.render_json(self.validation, {
            key: result[key] for key in ("id", "version", "created", "dataset", "audit", "partitions", "purged",
                                          "walk_forward", "negative_control", "selected_on_validation",
                                          "sequence_models", "independent_random_reference",
                                          "single_holdout_improvement", "configuration") if key in result
        })
        self.render_json(self.statistics, result.get("statistics", {}))
        self.render_json(self.anomalies, result.get("drift", {}))
        self.render_json(self.registry, result.get("feature_registry", {}))
        models = result.get("models", {})
        self.models.setRowCount(len(models))
        for index, (name, model) in enumerate(models.items()):
            train, validation, held, gain = (model[key] for key in ("training", "validation", "holdout", "gain"))
            values = [train["brier"] if train else None, validation["brier"] if validation else None,
                      held["brier"], held["log_loss"], held["roc_auc"], gain["holm_p"] if gain else None]
            for column, text in enumerate([name, *(f"{value:.6f}" if value is not None else "—" for value in values)]):
                item = Qt.QTableWidgetItem(text)
                if column:
                    item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
                self.models.setItem(index, column, item)
        with QtCore.QSignalBlocker(self.calibration_model):
            self.calibration_model.clear()
            self.calibration_model.addItems(models)
            selected = result.get("selected_on_validation")
            if selected:
                self.calibration_model.setCurrentText(selected)
        self.render_calibration()

    def render_calibration(self):
        name = self.calibration_model.currentText()
        self.chart.removeAllSeries()
        if not name or not self.result:
            self.calibration.clear()
            return
        metrics = self.result["models"][name]["holdout"]
        ideal = QtCharts.QLineSeries()
        ideal.setName("Perfect calibration")
        ideal.append(0.0, 0.0)
        ideal.append(1.0, 1.0)
        observed = QtCharts.QScatterSeries()
        observed.setName("Holdout reliability")
        for row in metrics["reliability"]:
            observed.append(row["predicted"], row["observed"])
        self.chart.addSeries(ideal)
        self.chart.addSeries(observed)
        self.chart.createDefaultAxes()
        for axis, title in zip(self.chart.axes(), ("Predicted probability", "Observed frequency")):
            axis.setRange(0.0, 1.0)
            axis.setTitleText(title)
        self.render_json(self.calibration, metrics)

    def shutdown(self):
        self.jobs.shutdown()
        self.timer.stop()
        self.replay.pause()

    @property
    def pending(self):
        return self.jobs.pending[0] if self.jobs.pending else None

    @property
    def cancel_event(self):
        return self.jobs.cancel

    @property
    def task_buttons(self):
        return (self.run_button, self.latest_button, self.diagnostics_button, *self.phase2.busy_buttons,
                self.replay.load_button, *self.formulas.busy_buttons, *self.adaptive.busy_buttons)
