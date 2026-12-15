"""Round-level scores from a frozen formula research replay."""

import json
from statistics import fmean

from PySide6 import QtCharts, QtCore, QtWidgets as Qt

from .istanbul import istanbul
from .point_tolerance import ABSOLUTE, RELATIVE, matched_replay, replay_points, tolerance_distance, tolerance_review


def score_text(value, *, signed=False):
    if value is None:
        return "—"
    if round(value, 4) == 0:
        return "0×"
    spec = "+.4f" if signed else ".4f"
    return format(value, spec).rstrip("0").rstrip(".") + "×"


class ToleranceControl(Qt.QWidget):
    changed = QtCore.Signal()
    ABSOLUTE_NAMES = ("Extremely close", "Very close", "Close", "Acceptable", "Extended tolerance")

    def __init__(self):
        super().__init__()
        self.absolute_suffix = "×"
        row = Qt.QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.unit = Qt.QComboBox()
        self.unit.addItem("Absolute error", "absolute")
        self.unit.addItem("Relative error", "relative")
        self.unit.setAccessibleName("Tolerance units")
        self.limit = Qt.QDoubleSpinBox()
        self.limit.setAccessibleName("Tolerance limit")
        self.limit.setDecimals(2)
        self.limit.setRange(0., 1000.)
        self.limit.setValue(.20)
        self.limit.setSuffix(self.absolute_suffix)
        self.limit.setSingleStep(.05)
        self.presets = Qt.QComboBox()
        self.presets.setAccessibleName("Tolerance preset")
        self.presets.currentIndexChanged.connect(self.select_preset)
        self.limit.valueChanged.connect(self.limit_changed)
        self.unit.currentIndexChanged.connect(self.change_unit)
        row.addWidget(self.unit)
        row.addWidget(self.presets)
        row.addWidget(self.limit)
        self.change_unit()

    def change_unit(self):
        relative = self.unit.currentData() == "relative"
        with QtCore.QSignalBlocker(self.limit):
            self.limit.setSuffix("%" if relative else self.absolute_suffix)
            self.limit.setSingleStep(1. if relative else .05)
            self.limit.setValue(5. if relative else .20)
        with QtCore.QSignalBlocker(self.presets):
            self.presets.clear()
            self.presets.addItem("Custom", None)
            if relative:
                for value in RELATIVE:
                    self.presets.addItem(f"Within {value:g}%", value)
            else:
                for name, value in zip(self.ABSOLUTE_NAMES, ABSOLUTE, strict=True):
                    self.presets.addItem(f"{name} · {value:.2f}{self.absolute_suffix}", value)
        self.limit_changed()

    def set_replay_settings(self, settings, *, probability=False, registry=False):
        self.absolute_suffix = "" if probability else "×"
        with QtCore.QSignalBlocker(self):
            self.limit.setDecimals(5 if registry else 2)
            self.limit.setMaximum(10_000_000. if registry else 1000.)
            with QtCore.QSignalBlocker(self.unit):
                self.unit.setCurrentIndex(self.unit.findData(settings["unit"]))
            self.change_unit()
            self.limit.setValue(settings["limit"])

    def select_preset(self):
        if (value := self.presets.currentData()) is not None:
            self.limit.setValue(value)

    def limit_changed(self):
        with QtCore.QSignalBlocker(self.presets):
            self.presets.setCurrentIndex(max(0, self.presets.findData(self.limit.value())))
        self.changed.emit()

    def settings(self):
        return {"unit": self.unit.currentData(), "limit": self.limit.value()}


class ToleranceBreakdown(Qt.QWidget):
    def __init__(self):
        super().__init__()
        layout = Qt.QVBoxLayout(self)
        self.summary = Qt.QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.levels = self.make_table(("Tolerance", "Formula %", "Baseline %", "Gain (pp)"))
        layout.addWidget(self.levels, 2)
        self.groups = self.make_table(("Shared cohort", "Rounds", "Within %", "Baseline %", "MAE", "Baseline MAE", "MAE gain"))
        layout.addWidget(self.groups, 1)

    @staticmethod
    def make_table(headers):
        table = Qt.QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().hide()
        table.setEditTriggers(Qt.QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.horizontalHeader().setSectionResizeMode(Qt.QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setStretchLastSection(True)
        return table

    @staticmethod
    def fill(table, rows):
        table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                table.setItem(i, j, Qt.QTableWidgetItem(str(value) if value is not None else "—"))

    def display(self, formula, reference):
        self.levels.setRowCount(0)
        self.groups.setRowCount(0)
        if not formula.get("rounds"):
            self.summary.setText(formula.get("unavailable_reason", "No shared scored holdout rounds."))
            return
        summary = (
            f'{formula["rounds"]:,} shared holdout rounds · {formula["exact"]:,} exact · '
            f'{formula["near_exact"]:,} within 0.05× including exact · MAE {formula["mae"]:.4f}× · '
            f'Mean relative error {formula["mean_relative_error_pct"]:.2f}% · '
            f'Over {formula["overestimate_pct"]:.2f}% · Under {formula["underestimate_pct"]:.2f}% · '
            f'Largest error {formula["max_abs_error"]:.4f}×')
        if (gain := formula.get("relative_mae_gain_pct")) is not None:
            summary += f' · Baseline MAE {formula["baseline_mae"]:.4f}× · Relative MAE gain {gain:+.2f}%'
        self.summary.setText(summary)
        levels = []
        for field, values, suffix in (("absolute_pct", ABSOLUTE, "×"), ("relative_pct", RELATIVE, "%")):
            for level in values:
                rate = formula[field][str(level)]
                baseline = reference.get(field, {}).get(str(level))
                levels.append((f"≤ {level:g}{suffix}", round(rate, 2),
                               round(baseline, 2) if baseline is not None else None,
                               round(rate-baseline, 2) if baseline is not None else None))
        self.fill(self.levels, levels)
        groups = []
        for label, values in (("Actual ×", formula.get("ranges", {})), ("Istanbul", formula.get("dates", {}))):
            for name, row in values.items():
                groups.append((f"{label} · {name}", row["rounds"], *(
                    round(row[key], 4) if row.get(key) is not None else None
                    for key in ("within_selected_pct", "baseline_within_selected_pct", "mae", "baseline_mae", "mae_gain"))))
        self.fill(self.groups, groups)


class RoundComparison(Qt.QDialog):
    HEADERS = ("Date", "Istanbul time", "Round", "Estimate", "Actual", "Abs. error", "Baseline error", "Error gain",
               "Error %", "90% range")
    PAGE_SIZE = 100

    def __init__(self, result, selected=None, parent=None, *, save_tolerance=None):
        super().__init__(parent)
        self.setWindowTitle("Round comparison")
        self.resize(940, 570)
        self.observations = result.get("holdout_observations", [])
        self.baseline = result.get("baseline", {}).get("holdout", {}).get("point")
        self.formulas = {}
        self.points = {}
        self.result = result
        self.page = 0
        self.matches = []
        self.matched = matched_replay(result) if self.observations else ((), {})
        layout = Qt.QVBoxLayout(self)
        controls = Qt.QHBoxLayout()
        self.formula = Qt.QComboBox()
        self.formula.setAccessibleName("Replay formula")
        for candidate in result.get("candidates", []):
            trace = replay_points(candidate, len(self.observations))
            if any(value is not None for value in trace):
                identifier = candidate["id"]
                self.formulas[identifier] = candidate
                self.points[identifier] = trace
                self.formula.addItem(f'{candidate.get("method", "Formula")} · {identifier[:8]}', identifier)
        selected_index = self.formula.findData(selected)
        if selected_index >= 0:
            self.formula.setCurrentIndex(selected_index)
        self.formula.currentIndexChanged.connect(self.render)
        controls.addWidget(self.formula, 1)
        self.search = Qt.QLineEdit()
        self.search.setPlaceholderText("Find a round ID")
        self.search.setAccessibleName("Find a replay round")
        self.search.textChanged.connect(self.filter_rounds)
        controls.addWidget(self.search, 1)
        layout.addLayout(controls)

        self.expression = Qt.QLabel()
        self.expression.setWordWrap(True)
        layout.addWidget(self.expression)
        summary = ("Holdout replay · error gain is the baseline error minus the formula error."
                   if self.formulas else result.get("comparison_unavailable", "No scored rounds for this run."))
        if self.formulas and self.baseline is not None:
            summary += f" Baseline estimate {score_text(self.baseline)}."
        version = result.get("version")
        generated = result.get("replay_generated_at")
        if version:
            summary += f" · {version}"
        if generated:
            summary += f" · Generated {istanbul(generated):%d %b %Y %H:%M:%S} Istanbul."
        if self.formulas:
            summary += " The round time is the simulated input cutoff."
        notes = Qt.QLabel(summary)
        notes.setWordWrap(True)
        layout.addWidget(notes)
        tolerances = Qt.QHBoxLayout()
        self.tolerance = ToleranceControl()
        self.tolerance.changed.connect(self.render_tolerance)
        tolerances.addWidget(self.tolerance)
        self.tolerance_summary = Qt.QLabel()
        self.tolerance_summary.setWordWrap(True)
        tolerances.addWidget(self.tolerance_summary, 1)
        if save_tolerance is not None and self.matched[0]:
            save = Qt.QPushButton("Archive tolerance review")
            save.clicked.connect(lambda: save_tolerance(**self.tolerance.settings()))
            tolerances.addWidget(save)
        layout.addLayout(tolerances)
        self.shared_only = Qt.QCheckBox("Shared rounds only")
        self.shared_only.setEnabled(bool(self.matched[0]))
        self.shared_only.toggled.connect(self.filter_rounds)
        layout.addWidget(self.shared_only)
        self.table = Qt.QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(Qt.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(Qt.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(Qt.QHeaderView.ResizeMode.ResizeToContents)
        self.tabs = Qt.QTabWidget()
        self.tabs.addTab(self.table, "Rounds")
        charts = Qt.QWidget()
        chart_layout = Qt.QVBoxLayout(charts)
        self.chart_kind = Qt.QComboBox()
        self.chart_kind.addItems(("Actual and predicted", "Absolute error", "Error distribution",
                                  "Rolling MAE", "Formula MAE comparison", "Actual and predicted with tolerance"))
        self.chart_kind.currentIndexChanged.connect(self.draw_chart)
        chart_layout.addWidget(self.chart_kind)
        self.chart = QtCharts.QChartView()
        chart_layout.addWidget(self.chart, 1)
        self.tabs.addTab(charts, "Charts")
        self.breakdown = ToleranceBreakdown()
        self.tabs.addTab(self.breakdown, "Tolerance details")
        self.tabs.currentChanged.connect(self.draw_chart)
        layout.addWidget(self.tabs, 1)

        pages = Qt.QHBoxLayout()
        self.previous = Qt.QPushButton("Previous")
        self.previous.clicked.connect(lambda: self.change_page(-1))
        self.page_label = Qt.QLabel()
        self.next = Qt.QPushButton("Next")
        self.next.clicked.connect(lambda: self.change_page(1))
        close = Qt.QPushButton("Close")
        close.clicked.connect(self.accept)
        for widget in (self.previous, self.page_label, self.next):
            pages.addWidget(widget)
        pages.addStretch()
        pages.addWidget(close)
        layout.addLayout(pages)
        self.filter_rounds()

    def render_tolerance(self):
        selected = self.formula.currentData()
        review = tolerance_review(self.result, matched=self.matched, formula_id=selected, **self.tolerance.settings())
        formula = next((row for row in review["formulas"] if row["key"] == selected), {})
        if formula.get("rounds"):
            self.tolerance_summary.setText(f'{formula["within_selected_pct"]:.1f}% within tolerance · '
                                           f'{formula["rounds"]:,} shared holdout rounds')
        else:
            self.tolerance_summary.setText("No shared scored holdout rounds")
        self.breakdown.display(formula, review["baseline"])
        self.draw_chart()

    def filter_rounds(self):
        needle = self.search.text().strip().casefold()
        scope = self.matched[0] if self.shared_only.isChecked() else range(len(self.observations))
        self.matches = [i for i in scope if needle in self.observations[i]["round_id"].casefold()] if self.formulas else []
        self.page = 0
        self.render()

    def change_page(self, delta):
        self.page += delta
        self.render()

    def render(self):
        candidate = self.formulas.get(self.formula.currentData())
        if candidate is not None:
            detail = candidate["expression"].replace(" + -", " − ")
            numerical = candidate["holdout"].get("numerical", {})
            if numerical.get("constant_raw"):
                detail += " · Constant raw output on the scored holdout rounds"
            elif numerical.get("display_distinct") == 1:
                detail += " · Outputs coincide at two-decimal display precision"
            self.expression.setText(detail)
        start = self.page * self.PAGE_SIZE
        indices = self.matches[start:start + self.PAGE_SIZE]
        self.previous.setEnabled(self.page > 0)
        self.next.setEnabled(start + self.PAGE_SIZE < len(self.matches))
        self.page_label.setText(f"{start + 1:,}–{start + len(indices):,} of {len(self.matches):,} rounds"
                                if indices else "0 matching rounds")
        self.table.setRowCount(len(indices))
        for row_index, index in enumerate(indices):
            observed = self.observations[index]
            local = istanbul(observed["started"])
            actual = observed["actual"]
            estimate = self.points[candidate["id"]][index]
            error = abs(actual - estimate) if estimate is not None else None
            baseline_error = None if self.baseline is None else abs(actual - self.baseline)
            gain = None if baseline_error is None or error is None else baseline_error - error
            radius = candidate.get("uncertainty_radius_90")
            interval = (f"{score_text(max(1., estimate-radius))}–{score_text(estimate+radius)}"
                        if radius is not None and estimate is not None else "—")
            values = (local.strftime("%Y-%m-%d"), local.strftime("%H:%M:%S"), observed["round_id"],
                      score_text(estimate), score_text(actual), score_text(error), score_text(baseline_error),
                      score_text(gain, signed=True), f"{error / actual:.1%}" if error is not None else "—", interval)
            for column, value in enumerate(values):
                item = Qt.QTableWidgetItem(value)
                if 3 <= column <= 7:
                    full = (estimate, actual, error, baseline_error, gain)[column - 3]
                    if full is not None:
                        item.setToolTip(f"{full:.12g}×")
                self.table.setItem(row_index, column, item)
        self.render_tolerance()

    def draw_chart(self):
        candidate = self.formulas.get(self.formula.currentData())
        if self.tabs.currentIndex() != 1 or not candidate:
            return
        start = self.page * self.PAGE_SIZE
        indices = self.matches[start:start + self.PAGE_SIZE]
        actual = [self.observations[i]["actual"] for i in indices]
        points = self.points[candidate["id"]]
        scored = [(index, outcome, points[index]) for index, outcome in zip(indices, actual)
                  if points[index] is not None]
        scored_indices = [index for index, _, _ in scored]
        estimates = [estimate for _, _, estimate in scored]
        errors = [abs(outcome-estimate) for _, outcome, estimate in scored]
        mode = self.chart_kind.currentText()
        chart = QtCharts.QChart()
        chart.setTheme(QtCharts.QChart.ChartTheme.ChartThemeDark)
        chart.setTitle(mode)

        def add_series(name, x, y, *, timeline=False):
            if not x:
                return
            gaps = timeline and any(right - left > 1 for left, right in zip(x, x[1:]))
            series = QtCharts.QScatterSeries() if gaps else QtCharts.QLineSeries()
            if gaps:
                series.setMarkerSize(7)
            else:
                series.setPointsVisible(timeline)
            series.setName(name)
            series.replace([QtCore.QPointF(a, b) for a, b in zip(x, y)])
            chart.addSeries(series)

        if mode in ("Actual and predicted", "Actual and predicted with tolerance"):
            if mode.endswith("with tolerance") and indices:
                settings = self.tolerance.settings()
                distances = [tolerance_distance(value, **settings) for value in actual]
                lower = [max(1., value - distance) for value, distance in zip(actual, distances)]
                upper = [value + distance for value, distance in zip(actual, distances)]
                add_series("Lower tolerance", indices, lower, timeline=True)
                add_series("Upper tolerance", indices, upper, timeline=True)
            add_series("Actual", indices, actual, timeline=True)
            add_series("Estimate", scored_indices, estimates, timeline=True)
        elif mode == "Rolling MAE":
            reference = [abs(outcome - self.baseline) for _, outcome, _ in scored] if self.baseline is not None else []
            for name, series in (("Formula", errors), ("Baseline", reference)):
                add_series(name, scored_indices, [fmean(series[max(0, i-31):i+1]) for i in range(len(series))],
                           timeline=True)
        elif mode == "Error distribution":
            bounds = [0., .5, 1., 2., 4., 8., 16., 32.]
            add_series("Rounds · lower edge of each error bin", bounds,
                       [sum(lo <= value < hi for value in errors)
                        for lo, hi in zip(bounds, [*bounds[1:], float("inf")])])
        elif mode == "Formula MAE comparison":
            common, traces = self.matched
            scores = [(self.formulas[key].get("method", key),
                       fmean(abs(self.observations[i]["actual"] - trace[i]) for i in common))
                      for key, trace in traces.items()] if common else []
            best = sorted(scores, key=lambda row: row[1])[:8]
            series = QtCharts.QBarSeries()
            bars = QtCharts.QBarSet(f"{len(common):,} shared holdout rounds · lowest eight MAE")
            bars.append([value for _, value in best])
            series.append(bars)
            chart.addSeries(series)
            chart.createDefaultAxes()
            for default in chart.axes(QtCore.Qt.Orientation.Horizontal):
                chart.removeAxis(default)
                default.deleteLater()
            axis = QtCharts.QBarCategoryAxis()
            axis.append([f"{i+1}. {name[:12]}" for i, (name, _) in enumerate(best)])
            chart.addAxis(axis, QtCore.Qt.AlignmentFlag.AlignBottom)
            series.attachAxis(axis)
        else:
            add_series("Absolute error", scored_indices, errors, timeline=True)
        if not chart.axes():
            chart.createDefaultAxes()
        previous = self.chart.chart()
        self.chart.setChart(chart)
        if previous is not None:
            previous.deleteLater()


class TemporalDetails(Qt.QDialog):
    def __init__(self, result, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Temporal research")
        self.resize(900, 580)
        layout = Qt.QVBoxLayout(self)
        tabs = Qt.QTabWidget()
        layout.addWidget(tabs)
        details = result["adaptive_diagnostics"]
        calendar = details.get("calendar", {})
        days = calendar.get("days", ())
        dates = Qt.QTableWidget(len(days), 7)
        dates.setHorizontalHeaderLabels(("Istanbul date", "Rounds", "Median", "Middle 50%", "≥5×", "≥10×", "95% CI for ≥5×"))
        dates.setEditTriggers(Qt.QAbstractItemView.EditTrigger.NoEditTriggers)
        dates.horizontalHeader().setSectionResizeMode(Qt.QHeaderView.ResizeMode.Stretch)
        for i, day in enumerate(days):
            percentage = lambda value: f"{value:.1%}" if value is not None else "—"
            cells = (day["date"], str(day["n"]), score_text(day["median"]),
                     "–".join(map(score_text, day["iqr"])) if day["iqr"] else "—",
                     percentage(day["at_five"]), percentage(day["at_ten"]),
                     "–".join(map(percentage, day["five_interval"])) if day["five_interval"] else "—")
            for j, value in enumerate(cells):
                dates.setItem(i, j, Qt.QTableWidgetItem(value))
        page = Qt.QWidget()
        page_layout = Qt.QVBoxLayout(page)
        page_layout.addWidget(Qt.QLabel(f'{calendar["anchor"]} Istanbul · {calendar["window_minutes"]} minute window'
                                       if "anchor" in calendar and "window_minutes" in calendar
                                       else "This historical run has no saved calendar window."))
        page_layout.addWidget(dates, 1)
        tabs.addTab(page, "Historical time comparison")
        for name, evidence in (("Temporal pattern research", {key: value for key, value in calendar.items() if key != "days"}),
                               ("Regime analysis", details.get("regimes", {})),
                               ("Research diagnostics", {"cohort": result["dataset"], "partitions": result.get("partitions"),
                                                         "protocol": result.get("protocol"), "runtime": result.get("versions")})):
            box = Qt.QPlainTextEdit()
            box.setReadOnly(True)
            box.setPlainText(json.dumps(evidence, indent=2, ensure_ascii=False))
            tabs.addTab(box, name)
