"""Studio's in-page historical replay for saved point forecasts."""

from html import escape
import csv
from pathlib import Path

from PySide6 import QtCore, QtWidgets as Qt

from ..formula_comparison_ui import ToleranceControl, score_text
from ..formula_registry import candidate_metadata, definitions
from ..istanbul import istanbul
from ..point_tolerance import EPSILON, tolerance_distance
from ..ui_theme import card, label
from .charts import SERIES, TraceChart
from .components import USER_ROLE, TableRows, heading, scroll, table
from .theme import TEXT


class FormulaComparison(Qt.QWidget):
    def __init__(self, reload_archive, show_live, archive_tolerance, diagnostics=None):
        super().__init__()
        self.record = None
        self.probability = False
        self.default_tolerance = None
        self.observations = ()
        self.indices, self.forecasts = (), {}
        self.candidates, self.colors = {}, {}
        self.local, self.captions, self.filtered = {}, {}, ()
        self.visible_rows = ()
        self.archive_tolerance = archive_tolerance
        layout = Qt.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        heading(layout, "Formula Comparison", "Experimental results on matched historical holdout rounds.")
        self.archive_warning = label("", "muted")
        self.archive_warning.setWordWrap(True)
        self.archive_warning.hide()
        layout.addWidget(self.archive_warning)
        split = Qt.QSplitter()
        split.setChildrenCollapsible(False)
        layout.addWidget(split, 1)
        research = Qt.QSplitter(QtCore.Qt.Orientation.Vertical)
        research.setChildrenCollapsible(False)
        split.addWidget(research)

        chart_panel, plot = card()
        chart_header = Qt.QHBoxLayout()
        chart_header.addWidget(label("Actual vs predicted", "section"), 1)
        self.position_label = label("Reading saved replay…", "muted")
        chart_header.addWidget(self.position_label)
        plot.addLayout(chart_header)
        self.legend = label()
        self.legend.setWordWrap(True)
        plot.addWidget(self.legend)
        self.chart = TraceChart("Actual and predicted multipliers for the selected historical rounds")
        self.chart.picked.connect(self.pick_round)
        self.chart.zoomed.connect(self.zoom)
        self.chart.panned.connect(self.pan)
        plot.addWidget(self.chart, 1)
        self.selected_result = label("Select a round on the chart or in the table.", "muted")
        self.selected_result.setWordWrap(True)
        plot.addWidget(self.selected_result)
        research.addWidget(chart_panel)

        matches_panel, matches_layout = card()
        matches_layout.addWidget(label("Matched rounds", "section"))
        self.match_rows = TableRows(("Round", "Istanbul start", "Actual", "Predicted", "Abs. error",
                                     "Relative error", "Tolerance"), self)
        self.matches = table(model=self.match_rows)
        header = self.matches.horizontalHeader()
        header.setSectionResizeMode(Qt.QHeaderView.ResizeMode.Interactive)
        metrics = header.fontMetrics()
        for section, width in ((0, 105), (2, 70), (3, 85), (4, 90), (5, 112), (6, 88)):
            title = self.match_rows.headers[section]
            header.resizeSection(section, max(width, metrics.horizontalAdvance(title) + 24))
        header.setSectionResizeMode(1, Qt.QHeaderView.ResizeMode.Stretch)
        self.matches.selectionModel().currentRowChanged.connect(lambda index: self.inspect_row(index.row()))
        self.matches.setMinimumHeight(75)
        matches_layout.addWidget(self.matches, 1)
        research.addWidget(matches_panel)
        research.setStretchFactor(0, 3)
        research.setStretchFactor(1, 1)
        research.setSizes([420, 160])

        side, controls = card()
        side.setMinimumWidth(235)
        side.setMaximumWidth(360)
        controls.addWidget(label("Replay controls", "section"))
        self.note = label("Reading saved archive…", "muted")
        self.note.setWordWrap(True)
        controls.addWidget(self.note)
        buttons = Qt.QHBoxLayout()
        for title, action in (("Reload archive", reload_archive), ("Live view", show_live)):
            button = Qt.QPushButton(title)
            button.clicked.connect(action)
            buttons.addWidget(button)
        controls.addLayout(buttons)
        form = Qt.QFormLayout()
        form.setFieldGrowthPolicy(Qt.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.focus = Qt.QComboBox()
        self.focus.setAccessibleName("Formula for matched results")
        self.focus.setSizeAdjustPolicy(Qt.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.focus.setMinimumContentsLength(10)
        self.focus.currentIndexChanged.connect(self.render)
        form.addRow("Inspect formula", self.focus)
        self.from_date, self.through_date = Qt.QDateEdit(), Qt.QDateEdit()
        for caption, entry in (("From date", self.from_date), ("Through date", self.through_date)):
            entry.setAccessibleName(caption)
            entry.setDisplayFormat("dd MMM yyyy")
            entry.setCalendarPopup(True)
            entry.dateChanged.connect(self.filter_rounds)
            form.addRow(caption, entry)
        self.from_time, self.through_time = Qt.QTimeEdit(), Qt.QTimeEdit(QtCore.QTime(23, 59, 59))
        for caption, entry in (("From time", self.from_time), ("Through time", self.through_time)):
            entry.setAccessibleName(caption)
            entry.setDisplayFormat("HH:mm:ss")
            entry.timeChanged.connect(self.filter_rounds)
            form.addRow(caption, entry)
        self.scale = Qt.QComboBox()
        self.scale.addItems(("Logarithmic", "Linear"))
        self.scale.setAccessibleName("Chart scale")
        self.scale.currentIndexChanged.connect(self.render)
        form.addRow("Chart scale", self.scale)
        controls.addLayout(form)
        self.tolerance = ToleranceControl()
        tolerance_layout = self.tolerance.layout()
        tolerance_layout.setDirection(Qt.QBoxLayout.Direction.TopToBottom)
        self.tolerance.changed.connect(self.render)
        controls.addWidget(label("Tolerance band", "eyebrow"))
        controls.addWidget(self.tolerance)
        self.band = Qt.QCheckBox("Show band around actual")
        self.band.setChecked(True)
        self.band.toggled.connect(self.render)
        controls.addWidget(self.band)
        self.save = Qt.QPushButton("Save tolerance review")
        self.save.setEnabled(False)
        self.save.clicked.connect(self.save_review)
        controls.addWidget(self.save)
        self.export_button = Qt.QPushButton("Export filtered replay CSV")
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self.choose_export)
        controls.addWidget(self.export_button)
        self.details = None
        if diagnostics:
            self.details = Qt.QPushButton("Residuals and tolerance sensitivity")
            self.details.clicked.connect(diagnostics)
            controls.addWidget(self.details)

        controls.addWidget(label("Visible formula lines", "eyebrow"))
        self.visible = Qt.QListWidget()
        self.visible.setObjectName("formulaVisibility")
        self.visible.setAccessibleName("Visible formula lines")
        self.visible.setFixedHeight(104)
        self.visible.itemChanged.connect(self.render)
        controls.addWidget(self.visible)
        row = Qt.QHBoxLayout()
        self.play = Qt.QPushButton("Play")
        self.play.setCheckable(True)
        self.play.toggled.connect(self.set_playback)
        row.addWidget(self.play)
        self.span = Qt.QSpinBox()
        self.span.setRange(10, 250)
        self.span.setValue(60)
        self.span.setSuffix(" rounds")
        self.span.setAccessibleName("Replay window size")
        self.span.valueChanged.connect(self.render)
        row.addWidget(self.span, 1)
        controls.insertLayout(3, row)
        self.seek = Qt.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.seek.setRange(0, 0)
        self.seek.setAccessibleName("Replay position")
        self.seek.valueChanged.connect(self.render)
        controls.insertWidget(4, self.seek)
        controls.addStretch()
        settings = scroll(side)
        settings.setMinimumWidth(252)
        settings.setMaximumWidth(370)
        split.addWidget(settings)
        split.setStretchFactor(0, 4)
        split.setStretchFactor(1, 1)
        split.setSizes([780, 260])
        self.timer = QtCore.QTimer(self, interval=500)
        self.timer.timeout.connect(self.advance)

    def load(self, record, matched, *, preferred=None, tolerance=None):
        if record and record == self.record and not preferred and tolerance is None:
            return
        self.record = record
        self.probability = (record or {}).get("output_domain") == "probability"
        if (record or {}).get("registry_job_id"):
            self.archive_warning.hide()
            if self.default_tolerance is None:
                self.default_tolerance = self.tolerance.settings()
            self.tolerance.set_replay_settings(tolerance or self.tolerance.settings(),
                                               probability=self.probability, registry=True)
        elif self.default_tolerance is not None:
            self.tolerance.set_replay_settings(self.default_tolerance)
            self.default_tolerance = None
        self.chart.setAccessibleName("Observed events and estimated probabilities" if self.probability else
                                     "Actual and predicted multipliers for the selected historical rounds")
        self.scale.setEnabled(not self.probability)
        if self.details:
            self.details.setEnabled(not self.probability)
        self.indices, self.forecasts = matched
        self.observations = (record or {}).get("holdout_observations", ())
        self.candidates = {row["id"]: row for row in (record or {}).get("candidates", ())}
        self.colors = {key: SERIES[index % len(SERIES)] for index, key in enumerate(self.forecasts)}
        self.local = {i: istanbul(self.observations[i]["started"]) if self.observations[i].get("started") else None
                      for i in self.indices}
        self.captions = {i: local.strftime("%d %b %Y · %H:%M:%S") for i, local in self.local.items() if local}
        previous = {self.visible.item(row).data(USER_ROLE) for row in range(self.visible.count())
                    if self.visible.item(row).checkState() == QtCore.Qt.CheckState.Checked}
        selected = preferred or self.focus.currentData()
        selected = selected if selected in self.forecasts else next(iter(self.forecasts), None)
        with QtCore.QSignalBlocker(self.focus), QtCore.QSignalBlocker(self.visible):
            self.focus.clear()
            self.visible.clear()
            for key in self.forecasts:
                candidate = self.candidates[key]
                name = candidate.get("method") or key
                self.focus.addItem(f"{name} · {key[:6]}", key)
                choice = Qt.QListWidgetItem(f"{name} · {key[:6]}")
                choice.setData(USER_ROLE, key)
                choice.setToolTip(candidate.get("expression", name))
                choice.setCheckState(QtCore.Qt.CheckState.Checked if key == selected or key in previous
                                     else QtCore.Qt.CheckState.Unchecked)
                self.visible.addItem(choice)
            self.focus.setCurrentIndex(self.focus.findData(selected))
        dates = [local.date() for local in self.local.values() if local]
        if dates:
            lower, upper = QtCore.QDate(min(dates)), QtCore.QDate(max(dates))
            for entry, value in ((self.from_date, lower), (self.through_date, upper)):
                with QtCore.QSignalBlocker(entry):
                    entry.setDateRange(lower, upper)
                    entry.setDate(value)
        self.note.setText(f"{len(self.indices):,} matched rounds · {len(self.forecasts)} scored formulas"
                          if self.indices else ("No matched probabilities in this archive." if self.probability
                                                else "No matched point forecasts in this archive."))
        self.save.setEnabled(bool(record and record.get("id") and self.indices))
        self.filter_rounds()

    def save_review(self):
        self.archive_tolerance(self.record["id"], **self.tolerance.settings())

    def select_formula(self, key):
        if key not in self.forecasts:
            return
        self.focus.setCurrentIndex(self.focus.findData(key))
        for row in range(self.visible.count()):
            item = self.visible.item(row)
            if item.data(USER_ROLE) == key:
                item.setCheckState(QtCore.Qt.CheckState.Checked)
                self.visible.scrollToItem(item)
                break

    def filter_rounds(self):
        start, end = self.from_date.date().toPython(), self.through_date.date().toPython()
        first, last = self.from_time.time().toPython(), self.through_time.time().toPython()

        def eligible(i):
            local = self.local[i]
            if not local:
                return False
            clock = local.time().replace(microsecond=0)
            within_hour = first <= clock <= last if first <= last else clock >= first or clock <= last
            return start <= local.date() <= end and within_hour

        self.filtered = tuple(i for i in self.indices if eligible(i))
        with QtCore.QSignalBlocker(self.seek):
            self.seek.setRange(0, max(0, len(self.filtered) - 1))
            self.seek.setValue(max(0, len(self.filtered) - self.span.value()))
        self.play.setEnabled(len(self.filtered) > 1)
        self.export_button.setEnabled(bool(self.filtered))
        self.render()

    def choose_export(self):
        path, _ = Qt.QFileDialog.getSaveFileName(self, "Export historical experiment", "historical-replay.csv",
                                                "CSV files (*.csv)")
        if path:
            if not Path(path).suffix:
                path += ".csv"
            try:
                self.export_csv(path)
            except FileExistsError:
                Qt.QMessageBox.warning(self, "Export failed", "Choose a new destination filename.")
            except OSError:
                Qt.QMessageBox.warning(self, "Export failed", "The CSV could not be written to the selected file.")

    def export_csv(self, path):
        selected = self.focus.currentData()
        keys = [self.visible.item(i).data(USER_ROLE) for i in range(self.visible.count())
                if self.visible.item(i).checkState() == QtCore.Qt.CheckState.Checked]
        if selected in self.forecasts and selected not in keys:
            keys.append(selected)
        registry = definitions()
        meta = {key: candidate_metadata(self.candidates[key], self.record, registry) for key in keys}
        settings = self.tolerance.settings()
        unit, limit = settings["unit"], settings["limit"]

        def safe_text(value):
            value = " ".join(str(value).splitlines()).strip()
            return "'" + value if value.startswith(("=", "+", "-", "@")) else value

        with open(path, "x", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            domain_columns = ("observed_event", "estimated_probability") if self.probability else (
                "actual_multiplier", "estimate_multiplier")
            writer.writerow(("round_id", "istanbul_start", "source_run", "formula_id", "formula", "family",
                             "version", "validation", "result_type", *domain_columns,
                             "absolute_error", "relative_error_pct", "tolerance_unit", "tolerance_limit", "within"))
            for index in self.filtered:
                round_id = self.observations[index]["round_id"]
                actual = self.observations[index]["actual"]
                distance = tolerance_distance(actual, unit, limit)
                for key in keys:
                    row = self.candidates[key]
                    family, version = meta[key]
                    estimate = self.forecasts[key][index]
                    error = abs(actual - estimate)
                    fields = (round_id, self.local[index].isoformat(), self.record.get("id") or self.record.get("registry_job_id", ""), key,
                              row.get("method") or key, family, version, row.get("status") or "Unavailable")
                    relative = 100 * error / actual if actual else None
                    within = error <= distance + EPSILON if actual or unit == "absolute" else None
                    writer.writerow((*map(safe_text, fields), "Historical experimental estimate", actual, estimate,
                                     error, relative, unit, limit, within))

    def render(self):
        if not hasattr(self, "timer"):
            return
        current = self.seek.value()
        self.visible_rows = self.filtered[current:current + self.span.value()]
        indices = self.visible_rows
        actual = [self.observations[i]["actual"] for i in indices]
        selected = self.focus.currentData()
        selected_trace = self.forecasts.get(selected)
        series = [("Observed event" if self.probability else "Actual", TEXT, actual)]
        for row in range(self.visible.count()):
            item = self.visible.item(row)
            if item.checkState() == QtCore.Qt.CheckState.Checked:
                key = item.data(USER_ROLE)
                series.append((item.text(), self.colors[key], [self.forecasts[key][i] for i in indices]))
        self.legend.setText(" &nbsp; ".join(f'<span style="color:{color};">●</span> {escape(name)}'
                                           for name, color, _ in series) if indices else "")
        settings = self.tolerance.settings()
        unit, limit = settings["unit"], settings["limit"]
        distances = [tolerance_distance(value, unit, limit) for value in actual]
        bounds = ()
        if self.band.isChecked() and indices:
            floor = 0. if self.probability else 1.
            upper = 1. if self.probability else float("inf")
            bounds = ([max(floor, value - distance) for value, distance in zip(actual, distances)],
                      [min(upper, value + distance) for value, distance in zip(actual, distances)])
        times = [self.captions[i] for i in indices]
        self.chart.plot(series if indices else (), times, logarithmic=self.scale.currentIndex() == 0, bounds=bounds,
                        probability=self.probability)
        self.position_label.setText(f"{current + 1:,}–{current + len(indices):,} of {len(self.filtered):,}"
                                    if indices else "No matches in range")
        self.selected_result.setText("Select a round on the chart or in the table.")
        rows = []
        format_value = (lambda value: "—" if value is None else f"{value:.6g}") if self.probability else score_text
        for i, outcome, time, distance in zip(indices, actual, times, distances):
            estimate = selected_trace[i] if selected_trace is not None else None
            error = abs(estimate - outcome) if estimate is not None else None
            comparable = error is not None and (outcome or unit == "absolute")
            rows.append((self.observations[i]["round_id"], time, format_value(outcome), format_value(estimate),
                         format_value(error), f"{error / outcome:.3%}" if error is not None and outcome else "—",
                         ("Within" if error <= distance + EPSILON else "Outside") if comparable else "—"))
        self.match_rows.replace(rows)

    def inspect_row(self, row):
        if 0 <= row < len(self.visible_rows):
            result = self.match_rows.rows[row]
            self.selected_result.setText(f"{result[0]}  ·  {result[1]}  ·  Actual {result[2]}  ·  "
                                         f"Predicted {result[3]} (historical experiment)  ·  Error {result[4]} ({result[5]})")

    def pick_round(self, index):
        self.matches.selectRow(index)
        self.matches.scrollTo(self.match_rows.index(index, 0))
        self.inspect_row(index)

    def zoom(self, delta):
        self.span.setValue(self.span.value() + (-10 if delta > 0 else 10))

    def pan(self, delta):
        end = max(0, len(self.filtered) - self.span.value())
        self.seek.setValue(min(end, max(0, self.seek.value() + delta)))

    def set_playback(self, playing):
        self.play.setText("Pause" if playing else "Play")
        if playing:
            if self.seek.value() + self.span.value() >= len(self.filtered):
                self.seek.setValue(0)
            self.timer.start()
        else:
            self.timer.stop()

    def advance(self):
        if self.seek.value() + self.span.value() < len(self.filtered):
            self.seek.setValue(self.seek.value() + 1)
        else:
            self.play.setChecked(False)

    def hideEvent(self, event):
        self.play.setChecked(False)
        super().hideEvent(event)
