"""Qt controls and leaderboard for the offline formula laboratory."""

from dataclasses import replace
import json

from PySide6 import QtCore, QtWidgets as Qt

from .formula_comparison_ui import RoundComparison, ToleranceControl
from .istanbul import istanbul
from .point_tolerance import matched_replay, save_tolerance_review, tolerance_review
from .research_data import utc_text


class FormulaLab(Qt.QWidget):
    progress = QtCore.Signal(str)
    archive_ready = QtCore.Signal()
    NO_FORMULA = "No validated predictive formula."
    HEADERS = ("Formula ID", "Expression", "Shared holdout MAE", "Shared MAE gain", "Status", "Complexity",
               "Train scored", "Validation scored", "Original holdout n", "Train MAE", "Validation MAE",
               "Original 95% CI · gain", "Original Holm p · MAE", "Original holdout Brier",
               "Stability", "Reason", "Method", "Version", "Training period", "Validation period", "Holdout period",
               "Shared baseline MAE", "Within tolerance (%)", "Shared n", "Exact", "Within 0.05×",
               "Mean relative error (%)", "Over (%)", "Under (%)", "Largest error", "Relative MAE gain (%)")

    def __init__(self, panel, *, adaptive=False):
        super().__init__()
        self.panel = panel
        self.adaptive = adaptive
        self.result = None
        self.control = None
        self.checkpoint_id = None
        self.latest = None
        self.progress.connect(self.show_progress)
        layout = Qt.QVBoxLayout(self)
        self.verdict = Qt.QLabel(self.NO_FORMULA)
        self.verdict.setProperty("role", "section")
        layout.addWidget(self.verdict)
        self.live = Qt.QLabel("Waiting for verified round observations.")
        self.live.setWordWrap(True)
        self.clock = Qt.QLabel("Istanbul")
        layout.addWidget(self.live)
        layout.addWidget(self.clock)
        if self.adaptive:
            self.last_evaluation = Qt.QLabel("No independent adaptive run saved.")
            self.last_evaluation.setWordWrap(True)
            layout.addWidget(self.last_evaluation)
        self.engine, self.optimizer = Qt.QComboBox(), Qt.QComboBox()
        self.engine.addItems(("Auto (PySR preferred)", "Native", "PySR", "gplearn"))
        self.optimizer.addItems(("Genetic programming", "Evolutionary symbolic", "Bayesian", "Differential evolution",
                                 "Random", "Grid", "Optuna"))
        self.candidates = self.spin(30, 512, 96, "Candidates")
        self.seconds = self.spin(5, 1800, 120, "Active seconds")
        self.workers = self.spin(1, 4, 2, "CPU workers")
        self.seed = self.spin(0, 2**31 - 1, 42, "Seed")
        self.target = Qt.QDoubleSpinBox()
        self.target.setRange(1.01, 1000.)
        self.target.setValue(2.)
        self.target.setAccessibleName("Probability threshold")
        settings = Qt.QHBoxLayout()
        for name, widget in (("Symbolic engine", self.engine), ("Optimization", self.optimizer)):
            caption = Qt.QLabel(name)
            caption.setBuddy(widget)
            widget.setAccessibleName(name)
            settings.addWidget(caption)
            settings.addWidget(widget, 1)
        layout.addLayout(settings)
        options = Qt.QHBoxLayout()
        for name, widget in (("Candidates", self.candidates), ("Seconds", self.seconds), ("CPU workers", self.workers),
                             ("Seed", self.seed), ("Threshold ×", self.target)):
            options.addWidget(Qt.QLabel(name))
            options.addWidget(widget)
        options.addStretch()
        layout.addLayout(options)
        if self.adaptive:
            dates = Qt.QHBoxLayout()
            self.time_width = self.spin(1, 120, 15, "Time window minutes")
            self.recent_days = self.spin(1, 14, 3, "Recent dates")
            self.anchor_hour = self.spin(0, 23, 6, "Comparison hour in Istanbul")
            for name, widget in (("Window minutes", self.time_width), ("Recent dates", self.recent_days),
                                 ("Comparison hour", self.anchor_hour)):
                dates.addWidget(Qt.QLabel(name))
                dates.addWidget(widget)
            dates.addStretch()
            layout.addLayout(dates)
        self.start = Qt.QPushButton("Run discovery")
        self.start.setToolTip("Run offline formula discovery on verified historical rounds.")
        self.start.clicked.connect(self.run)
        self.catalog = None
        if self.adaptive:
            self.catalog = Qt.QPushButton("Replay full catalog")
            self.catalog.setToolTip("Replay every registered point formula for round-by-round comparison.")
            self.catalog.clicked.connect(self.run_catalog)
        self.pause = Qt.QPushButton("Pause")
        self.pause.setEnabled(False)
        self.pause.clicked.connect(self.toggle_pause)
        self.resume = Qt.QPushButton("Resume saved checkpoint")
        self.resume.clicked.connect(self.resume_saved)
        self.saved = Qt.QPushButton("Load latest")
        self.saved.clicked.connect(self.load_saved)
        self.filter = Qt.QComboBox()
        self.filter.addItems(("All formulas", "Validated", "Rejected", "Invalid", "Unavailable"))
        self.filter.setAccessibleName("Filter by verification")
        self.filter.currentIndexChanged.connect(self.populate)
        self.compare = Qt.QPushButton("Compare rounds")
        self.compare.setEnabled(False)
        self.compare.clicked.connect(self.compare_rounds)
        self.matched_tolerance = ((), {})
        self.tolerance_metrics = {}
        actions = self.actions = Qt.QHBoxLayout()
        for widget in (self.start, self.catalog, self.pause, self.resume, self.saved, self.filter):
            if widget is not None:
                actions.addWidget(widget)
        actions.addStretch()
        layout.addLayout(actions)
        self.status = Qt.QLabel("Historical replay · CPU · results are saved to the research database")
        self.status.setWordWrap(True)
        results = Qt.QHBoxLayout()
        results.addWidget(self.status, 1)
        if self.adaptive:
            self.temporal = Qt.QPushButton("Time and regime analysis")
            self.temporal.setEnabled(False)
            self.temporal.clicked.connect(self.show_temporal)
            results.addWidget(self.temporal)
        results.addWidget(self.compare)
        layout.addLayout(results)
        tolerance_row = Qt.QHBoxLayout()
        self.tolerance = ToleranceControl()
        self.tolerance.changed.connect(self.populate)
        tolerance_row.addWidget(self.tolerance)
        self.tolerance_cohort = Qt.QLabel("Tolerance uses shared holdout rounds")
        tolerance_row.addWidget(self.tolerance_cohort, 1)
        layout.addLayout(tolerance_row)
        self.table = Qt.QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.setSortingEnabled(True)
        self.table.setSelectionBehavior(Qt.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(Qt.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.setColumnWidth(0, 128)
        self.table.setColumnWidth(1, 244)
        self.table.setColumnWidth(4, 90)
        self.table.setColumnWidth(self.HEADERS.index("Reason"), 440)
        self.table.setMinimumHeight(113)
        self.table.itemSelectionChanged.connect(self.show_detail)
        layout.addWidget(self.table, 4)
        self.detail = Qt.QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setPlaceholderText("Select a formula to inspect its metrics and fitted parameters.")
        self.detail.setMinimumHeight(50)
        layout.addWidget(self.detail, 1)

    @staticmethod
    def spin(low, high, value, name):
        widget = Qt.QSpinBox()
        widget.setRange(low, high)
        widget.setValue(value)
        widget.setAccessibleName(name)
        return widget

    def attach_discovery(self, open_discovery):
        self.start.setText("Run historical research")
        self.start.setToolTip("Evaluate predefined formulas and the legacy historical search.")
        button = Qt.QPushButton("Open automatic discovery")
        button.clicked.connect(open_discovery)
        self.actions.insertWidget(1, button)

    @property
    def busy_buttons(self):
        return (self.start, self.resume, self.saved, self.catalog) if self.adaptive else (self.start, self.resume, self.saved)

    @QtCore.Slot(str)
    def show_progress(self, message):
        if self.control is not None:
            self.status.setText(message)

    def set_clock(self, now):
        self.clock.setText(now.strftime("Istanbul · %d %b %Y · %H:%M:%S"))
        if self.latest:
            receipt = istanbul(utc_text(self.latest.available))
            age = max(0, int((now - receipt).total_seconds()))
            self.clock.setText(self.clock.text() + f" · latest receipt {age:,}s ago")

    def update_observations(self, snapshot):
        self.latest = snapshot["latest"]
        if self.adaptive and (review := snapshot.get("adaptive_review")):
            when = istanbul(review["created"]).strftime("%d %b %H:%M:%S")
            self.last_evaluation.setText(f'Latest adaptive replay · {when} Istanbul · {review["message"]}')
        if self.latest is None:
            self.live.setText("Waiting for verified round observations.")
            return
        shift = snapshot["distribution_shift"]
        line = (f'{snapshot["total"]:,} verified rounds · latest {self.latest.identifier} '
                f'· {self.latest.multiplier:g}×')
        if shift:
            line += (f' · latest {shift["recent_n"]} median {shift["recent_median"]:.2f}× '
                     f'· ≥2× rate {shift["recent_rate"]:.1%} vs {shift["prior_rate"]:.1%} '
                     f'in the preceding {shift["prior_n"]} rounds')
        self.live.setText(line)

    def config(self):
        from .formula_lab import Configuration

        extra = {}
        if self.adaptive:
            from .formula_lab import LIBRARY, TIME_LIBRARY

            extra = {"adaptive": True, "methods": tuple(method.name for method in (*LIBRARY, *TIME_LIBRARY)),
                     "window_minutes": self.time_width.value(), "recent_days": self.recent_days.value(),
                     "anchor_hour": self.anchor_hour.value()}
        return Configuration(threshold=self.target.value(), seed=self.seed.value(), engine=self.engine.currentText(),
                             optimizer=self.optimizer.currentText(), candidates=self.candidates.value(),
                             seconds=self.seconds.value(), workers=self.workers.value(), **extra)

    def run(self):
        self.begin(self.config())

    def run_catalog(self):
        # A catalog replay runs more fits and diagnostic passes than a regular discovery.
        config = self.config()
        self.begin(replace(config, catalog=True, finalists=10, seconds=max(600, config.seconds)))

    def begin(self, config, action=None):
        from .formula_lab import Control, run_formula_lab

        if self.panel.pending:
            return
        self.control = Control(config.seconds, self.progress.emit, self.panel.cancel_event)
        self.pause.setText("Pause")
        self.pause.setEnabled(True)
        self.panel.submit(action or (lambda: run_formula_lab(self.panel.path, config, control=self.control,
                                                            development_only=self.panel.development_only)),
                          self.render, cancellable=True)
        self.status.setText("Starting offline experiment…")

    def toggle_pause(self):
        if self.control is None:
            return
        if self.control.pause.is_set():
            self.control.pause.clear()
            self.pause.setText("Pause")
        else:
            self.control.pause.set()
            self.pause.setText("Continue")
            self.status.setText("Pause requested at the next checkpoint…")

    def resume_saved(self):
        from .formula_lab import ADAPTIVE_VERSION, CHECKPOINT, Configuration, run_formula_lab
        from .research import CATALOG_VERSION, list_runs, read_run

        def resume():
            if self.checkpoint_id:
                identifier = self.checkpoint_id
            else:
                version = ADAPTIVE_VERSION + "-checkpoint" if self.adaptive else CHECKPOINT
                entries = list_runs(self.panel.path, version, limit=1)
                if self.adaptive:
                    entries += list_runs(self.panel.path, CATALOG_VERSION + "-checkpoint", limit=1)
                latest = max(entries, key=lambda run: run["created"], default=None)
                identifier = latest["id"] if latest else None
            if identifier is None:
                return None
            saved = read_run(self.panel.path, identifier)["configuration"]["options"]
            config = Configuration(**saved)
            self.control.seconds = config.seconds
            return run_formula_lab(self.panel.path, config, control=self.control, resume_id=identifier,
                                   development_only=self.panel.development_only)

        self.begin(self.config(), resume)

    def load_saved(self):
        from .formula_lab import latest_formula_run

        self.panel.submit(lambda: latest_formula_run(self.panel.path, adaptive=self.adaptive, include_catalog=True),
                          self.render)

    def reset_controls(self):
        self.control = None
        self.pause.setEnabled(False)
        self.pause.setText("Pause")

    def render(self, result):
        self.reset_controls()
        if result is None:
            self.status.setText("No saved formula experiment or checkpoint.")
            return
        self.result = result
        self.matched_tolerance = matched_replay(result)
        self.compare.setEnabled(bool(self.matched_tolerance[1]))
        if self.adaptive:
            self.temporal.setEnabled(bool(result.get("adaptive_diagnostics")))
        self.checkpoint_id = result.get("checkpoint_id")
        adapter = result.get("checkpoint", {}).get("search", {}).get("adapter", {})
        backend_detail = (f" · Legacy adapter {adapter['selected']} · {adapter['status']}"
                          if self.panel.development_only and adapter.get("selected") else "")
        self.status.setText(f'{result["status"]} · {result["dataset"]["rounds"]:,} historical rounds{backend_detail}')
        completed = result["status"] == "completed"
        verdict = result.get("message") or "Saved historical formula evaluation."
        self.verdict.setText(verdict if completed else self.NO_FORMULA)
        self.panel.status.setText("" if completed else result.get("message", "This historical run has no saved explanation."))
        self.populate()
        if result["status"] == "completed":
            self.archive_ready.emit()

    def compare_rounds(self):
        selected = self.table.item(self.table.currentRow(), 0)
        identifier = self.result.get("id")

        def archive(unit, limit):
            self.panel.submit(lambda: save_tolerance_review(self.panel.path, identifier, unit, limit),
                              lambda record: self.status.setText(
                                  f'Tolerance review saved · {record["shared_rounds"]:,} shared holdout rounds'))

        RoundComparison(self.result, selected.text() if selected else None, self,
                        save_tolerance=archive if identifier else None).exec()

    def show_temporal(self):
        from .formula_comparison_ui import TemporalDetails

        TemporalDetails(self.result, self).exec()

    def populate(self):
        requested = self.filter.currentText()
        rows = [row for row in (self.result or {}).get("candidates", [])
                if requested == "All formulas" or requested == row.get("status", "Unavailable")]
        partitions = (self.result or {}).get("partitions", {})
        periods = [f"{block['first']} to {block['last']}" if block and block.get("first") and block.get("last") else None
                   for block in (partitions.get(name) for name in ("train", "validation", "holdout"))]
        review = tolerance_review(self.result or {}, matched=self.matched_tolerance, by_range=False, by_date=False,
                                  **self.tolerance.settings())
        self.tolerance_metrics = {row["key"]: row for row in review["formulas"]}
        self.tolerance_cohort.setText(f'{review["shared_rounds"]:,} shared holdout rounds'
                                      if review["shared_rounds"] else "No shared scored holdout rounds")
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            hold = row.get("holdout", {})
            point = hold.get("point_test", {})
            numerical = hold.get("numerical", {})
            interval = point.get("ci95")
            counts = tuple(row.get(split, {}).get("metrics", {}).get("rounds")
                           for split in ("train", "validation", "holdout"))
            expression = (row.get("expression") or row.get("method") or row["id"]).replace(" + -", " − ")
            comparison = self.tolerance_metrics.get(row["id"], {})
            values = (row["id"], expression, comparison.get("mae"), comparison.get("mae_gain"),
                      row.get("status", "Unavailable"), row.get("complexity"), *counts, row.get("train", {}).get("metrics", {}).get("mae"),
                      row.get("validation", {}).get("metrics", {}).get("mae"),
                      f"{interval[0]:+.5g} to {interval[1]:+.5g}" if interval else None,
                      point.get("p_holm"), hold.get("metrics", {}).get("brier"),
                      ("Constant" if numerical.get("constant_raw") else f'{numerical.get("protected_rows", 0)} protected')
                      if numerical else None, row.get("reason"), row.get("method"), self.result.get("version"),
                      *periods, *(comparison.get(key) for key in (
                          "baseline_mae", "within_selected_pct", "rounds", "exact", "near_exact",
                          "mean_relative_error_pct", "overestimate_pct", "underestimate_pct", "max_abs_error",
                          "relative_mae_gain_pct")))
            for j, value in enumerate(values):
                item = Qt.QTableWidgetItem()
                item.setData(QtCore.Qt.ItemDataRole.DisplayRole,
                             round(value, 8) if isinstance(value, float) else value if value is not None else "—")
                eligible = {6: "train", 7: "validation", 8: "holdout"}.get(j)
                if eligible:
                    total = row.get("counts", {}).get(eligible)
                    if total is not None:
                        item.setToolTip(f"{value or 0:,} of {total:,} rounds scored")
                    else:
                        item.setToolTip("Round count unavailable" if value is None else f"{value:,} scored rounds")
                else:
                    item.setToolTip(str(value) if value is not None else "")
                self.table.setItem(i, j, item)
        self.table.setSortingEnabled(True)
        self.detail.clear()

    def show_detail(self):
        selected = self.table.item(self.table.currentRow(), 0)
        if not selected or not self.result:
            return
        for row in self.result.get("candidates", []):
            if row["id"] == selected.text():
                evidence = dict(row)
                evidence["holdout"] = {key: value for key, value in row.get("holdout", {}).items()
                                       if key not in ("raw_outputs", "point_estimates", "threshold_probabilities")}
                evidence["shared_holdout_accuracy"] = self.tolerance_metrics.get(row["id"], {})
                expression = row.get("expression") or row.get("method") or row["id"]
                self.detail.setPlainText(f"{expression}\n\n" + json.dumps(evidence, indent=2, ensure_ascii=False))
                return
