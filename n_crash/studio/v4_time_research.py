"""Desktop Time Research workspace."""

from datetime import datetime, timedelta
from threading import Event
from zoneinfo import ZoneInfo

from PySide6 import QtCore, QtGui, QtWidgets as Qt

from ..captured_clock_comparison import LIMITS as CAPTURE_LIMITS, compare_captured_dates
from ..diagnostics import calculation_failure
from ..istanbul import ISTANBUL
from ..research_control import ResearchCancelled
from ..time_research import DESC_LIMITS, DIMENSIONS, Filters, INTERVALS, PERIODS, RATE_KEYS, STOP, THRESHOLDS, WEEKDAYS
from ..time_research import TimeResearchEngine, clock, local_time, validate_thresholds
from ..time_research_formulas import archives, open_holdout, score_holdout
from .v4_research_intelligence import ResearchIntelligence
from .v4_round_comparison import RoundComparison
from .v4_round_id_history import RoundIDHistory
from .v4_widgets import Panel, Plot, choice, distribution_steps, export_target, fill, number, replace_choices, save_plot, write_data


PAGE = 100
VIEWS = ("24-hour heatmap", "Weekday × hour heatmap", "Date × hour heatmap", "Cross-date comparison",
         "Threshold frequencies", "Multiplier distributions", "Rolling window", "Capture coverage",
         "60-minute heatmap", "Threshold laboratory")


def results_table(columns):
    widget = Qt.QTableWidget(0, len(columns))
    widget.setHorizontalHeaderLabels(columns)
    widget.setEditTriggers(Qt.QAbstractItemView.EditTrigger.NoEditTriggers)
    widget.setAlternatingRowColors(True)
    widget.verticalHeader().hide()
    widget.setSelectionBehavior(Qt.QAbstractItemView.SelectionBehavior.SelectRows)
    widget.horizontalHeader().setStretchLastSection(True)
    return widget


def percent(value):
    return f"{100 * value:.2f}%"


class TimeResearch(Panel):
    def __init__(self, desktop):
        super().__init__(desktop, "Compare completed rounds by their recorded start times. "
                         "Development research and descriptive capture use separate data scopes.")
        self.engine = TimeResearchEngine(desktop.capture)
        self.cancel = self.query = self.result = self.archive = self.formula_result = None
        self.offsets = dict.fromkeys(("summary", "comparisons", "heatmap", "observations", "formulas"), 0)
        self.observation_key = None
        self.dates, self.periods = (), PERIODS
        self.hours, self.minute_marks, self.thresholds = (), (), (1.2, *THRESHOLDS)
        self.first = Qt.QDateEdit(calendarPopup=True, displayFormat="yyyy-MM-dd")
        self.last = Qt.QDateEdit(calendarPopup=True, displayFormat="yyyy-MM-dd")
        self.start = Qt.QTimeEdit(QtCore.QTime(0, 0), displayFormat="HH:mm")
        self.end = Qt.QTimeEdit(QtCore.QTime(23, 59), displayFormat="HH:mm")
        self.zone = choice((key, key) for key in ("Europe/Istanbul", "UTC", "Europe/London", "America/New_York", "Asia/Dubai"))
        self.zone.setEditable(True)
        self.zone.setInsertPolicy(Qt.QComboBox.InsertPolicy.NoInsert)
        self.zone.lineEdit().editingFinished.connect(self.date_limits)
        self.zone.activated.connect(self.date_limits)
        self.interval = choice([(f"{value} min", value) for value in INTERVALS[:-1]] + [("1 hour", 60)])
        self.interval.setCurrentIndex(5)
        self.weekday = choice([("All days", -1), *[(name, i) for i, name in enumerate(WEEKDAYS)]])
        self.hour = choice([("All hours", -1), *[(clock(i * 60), i) for i in range(24)]])
        self.minimum = number(1, 100000, 30)
        self.date_source = choice((("Development research", "development"),
                                   ("Later captured dates (descriptive)", "captured"),
                                   ("Same start time across dates", "rounds"),
                                   ("Historical Round IDs", "ids")))
        self.date_source.setAccessibleName("Date source")
        self.date_source_note = Qt.QLabel(wordWrap=True)
        scope = Qt.QHBoxLayout()
        scope.addWidget(self.date_source)
        scope.addWidget(self.date_source_note, 1)
        self.form.addRow("Date source", scope)
        self.development_filters = Qt.QWidget()
        controls = Qt.QHBoxLayout(self.development_filters)
        controls.setContentsMargins(0, 0, 0, 0)
        primary, context = Qt.QFormLayout(), Qt.QFormLayout()
        for form in (primary, context):
            form.setFieldGrowthPolicy(Qt.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            controls.addLayout(form, 1)
        for form, caption, left, right in (
                (primary, "Development dates", self.first, self.last), (primary, "Clock", self.start, self.end),
                (context, "Zone / interval", self.zone, self.interval),
                (context, "Weekday / hour", self.weekday, self.hour)):
            row = Qt.QHBoxLayout()
            row.addWidget(left, 1)
            row.addWidget(right, 1)
            form.addRow(caption, row)
        primary.addRow("Minimum n", self.minimum)
        row = Qt.QHBoxLayout()
        self.button("Last 7 days", lambda: self.preset(7), row)
        self.button("Last 30 days", lambda: self.preset(30), row)
        self.button("All eligible", lambda: self.preset(0), row)
        self.date_button = self.button("Choose dates…", self.choose_dates, row)
        self.first.dateChanged.connect(self.sync_dates)
        self.last.dateChanged.connect(self.sync_dates)
        context.addRow(row)
        self.form.addRow(self.development_filters)
        self.apply = self.button("Run analysis", lambda: self.run())
        self.refresh_button = self.button("Refresh data", lambda: self.run(force=True))
        self.period_button = self.button("Configure periods…", self.configure_periods)
        self.clock_button = self.button("Clock and thresholds…", self.configure_clock)
        self.export_button = self.button("Export", self.export)
        self.cancel_button = self.button("Cancel", self.cancel_work)
        self.cancel_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self.date_limits()
        self.preset(7)
        self.tabs = Qt.QTabWidget()
        self.layout.addWidget(self.tabs, 1)
        self.pagers = {}
        self.build_summaries()
        self.build_charts()
        self.build_evidence()
        self.build_formulas()
        self.build_observations()
        self.build_captured_comparison()
        self.round_comparison = RoundComparison(self)
        self.round_id_history = RoundIDHistory(self)
        self.comparison_tab = Qt.QWidget()
        host = Qt.QVBoxLayout(self.comparison_tab)
        host.setContentsMargins(0, 0, 0, 0)
        host.addWidget(self.round_comparison)
        self.tabs.addTab(self.comparison_tab, "Same start time")
        self.tabs.addTab(self.round_id_history, "Round IDs")
        self.intelligence = ResearchIntelligence(desktop, self)
        self.tabs.addTab(self.intelligence, "Research Intelligence")
        self.tabs.currentChanged.connect(self.show_scope_controls)
        self.date_source.currentIndexChanged.connect(self.change_date_source)
        self.show_scope_controls()
        self.tabs.currentChanged.connect(lambda _: self.intelligence.refresh() if self.tabs.currentWidget() is self.intelligence else None)

    def add_tab(self, title):
        widget = Qt.QWidget()
        self.tabs.addTab(widget, title)
        return Qt.QVBoxLayout(widget)

    def pager(self, name, row, render, step=PAGE):
        def move(distance):
            self.offsets[name] = max(0, self.offsets[name] + distance)
            render()
        previous = self.button("Previous", lambda: move(-step), row)
        following = self.button("Next", lambda: move(step), row)
        label = Qt.QLabel()
        row.addWidget(label, 1)
        self.pagers[name] = previous, following, label
        self.update_pager(name, 0, step)

    def update_pager(self, name, count, step=PAGE):
        previous, following, label = self.pagers[name]
        offset = self.offsets[name]
        previous.setEnabled(offset > 0 and count > 0)
        following.setEnabled(offset + step < count)
        label.setText(f"{count:,} total · page {offset // step + 1}")

    def build_summaries(self):
        layout = self.add_tab("Summaries")
        row = Qt.QHBoxLayout()
        self.dimension = choice((label, key) for key, label in DIMENSIONS.items())
        self.dimension.currentIndexChanged.connect(lambda: self.reset_page("summary", self.render_summary))
        row.addWidget(self.dimension)
        self.pager("summary", row, self.render_summary)
        layout.addLayout(row)
        self.summary = results_table(("Group", "Completed", "Valid", "Excluded", "Low", "High", "Median",
                                      *RATE_KEYS, "Occupied min", "Selected min", "Sample"))
        for column, width in enumerate((122, 82, 58, 75, 55, 66, 66, 89, 89, 89, 89, 89, 89, 89, 100, 100, 116)):
            self.summary.setColumnWidth(column, width)
        self.summary.cellClicked.connect(self.show_group)
        layout.addWidget(self.summary, 2)
        self.detail = Qt.QPlainTextEdit(readOnly=True)
        self.detail.setMaximumHeight(95)
        layout.addWidget(self.detail, 1)
        self.open_group = self.button("Open selected observations", self.group_observations, layout)
        self.open_group.setEnabled(False)

    def build_charts(self):
        layout = self.add_tab("Charts")
        row = Qt.QHBoxLayout()
        self.view = choice((name, index) for index, name in enumerate(VIEWS))
        self.view.currentIndexChanged.connect(lambda: self.reset_page("heatmap", self.render_chart))
        self.chart_dimension = choice((label, key) for key, label in DIMENSIONS.items() if key != "timeline")
        self.chart_dimension.currentIndexChanged.connect(self.render_chart)
        self.threshold = choice((key, key) for key in RATE_KEYS)
        self.threshold.setCurrentIndex(1)
        self.threshold.currentIndexChanged.connect(self.render_chart)
        for widget in (self.view, self.chart_dimension, self.threshold):
            row.addWidget(widget)
        self.chart_export = self.button("Save chart…", self.save_chart, row)
        self.chart_export.setEnabled(False)
        layout.addLayout(row)
        self.chart_help = Qt.QLabel(wordWrap=True)
        layout.addWidget(self.chart_help)
        self.chart_stack = Qt.QStackedWidget()
        self.heat = results_table(("Group",))
        self.heat.setSelectionBehavior(Qt.QAbstractItemView.SelectionBehavior.SelectItems)
        self.heat.setStyleSheet("QTableWidget::item { padding: 1px; }")
        self.heat.cellClicked.connect(self.heat_selected)
        self.plot = Plot("Time Research")
        self.chart_stack.addWidget(self.heat)
        self.chart_stack.addWidget(self.plot)
        layout.addWidget(self.chart_stack, 1)
        row = Qt.QHBoxLayout()
        self.pager("heatmap", row, self.render_chart, 14)
        layout.addLayout(row)

    def build_evidence(self):
        layout = self.add_tab("Statistical evidence")
        evidence = Qt.QTabWidget()
        layout.addWidget(evidence)
        comparisons = Qt.QWidget()
        box = Qt.QVBoxLayout(comparisons)
        row = Qt.QHBoxLayout()
        self.evidence_dimension = choice((DIMENSIONS[key], key) for key in
                                         ("date", "period", "weekday", "weekend", "weekday_hour", "week_weekday", "clock"))
        self.evidence_dimension.currentIndexChanged.connect(lambda: self.reset_page("comparisons", self.render_evidence))
        row.addWidget(self.evidence_dimension)
        self.pager("comparisons", row, self.render_evidence)
        box.addLayout(row)
        self.comparison = results_table(("Reference", "Comparison", "n reference", "n comparison", "Overlap",
                                         "KS distance", "Δ >2×", "Inference"))
        self.comparison.cellClicked.connect(self.show_comparison)
        box.addWidget(self.comparison, 2)
        self.inference = Qt.QPlainTextEdit(readOnly=True)
        box.addWidget(self.inference, 1)
        evidence.addTab(comparisons, "Window comparisons")
        self.diagnostics = Qt.QPlainTextEdit(readOnly=True)
        evidence.addTab(self.diagnostics, "Time-series diagnostics")
        self.coverage = Qt.QPlainTextEdit(readOnly=True)
        evidence.addTab(self.coverage, "Collection quality")

    def build_formulas(self):
        layout = self.add_tab("Formula holdout")
        self.formula_tab = layout.parentWidget()
        row = Qt.QHBoxLayout()
        self.archives = choice(())
        row.addWidget(self.archives, 1)
        self.button("Open archive", self.read_archive, row)
        self.button("Formula Laboratory", lambda: self.desktop.window.open_page("Research Lab"), row)
        layout.addLayout(row)
        self.candidates = Qt.QListWidget()
        self.candidates.setSelectionMode(Qt.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.candidates.setMaximumHeight(110)
        layout.addWidget(self.candidates)
        row = Qt.QHBoxLayout()
        self.button("Compare selected formulas", self.run_formulas, row)
        self.formula_dimension = choice((label, key) for label, key in
                                        (("Overall", "all"), ("Dates", "date"), ("Hours", "hour"),
                                         ("Weekdays", "weekday"), ("Periods", "period"),
                                         ("Minutes", "minute"), ("Clock intervals", "clock")))
        self.formula_dimension.currentIndexChanged.connect(lambda: self.reset_page("formulas", self.render_formulas))
        row.addWidget(self.formula_dimension)
        self.pager("formulas", row, self.render_formulas)
        layout.addLayout(row)
        self.formula_detail = Qt.QLabel(wordWrap=True)
        layout.addWidget(self.formula_detail)
        self.formula_table = results_table(("Window", "Formula", "Matched", "MAE", "RMSE", "Baseline MAE", "Δ MAE", "Sample"))
        self.formula_table.setColumnWidth(1, 270)
        self.formula_results = Qt.QStackedWidget()
        self.formula_results.addWidget(self.formula_table)
        self.formula_chart = Plot("Matched holdout error")
        self.formula_results.addWidget(self.formula_chart)
        layout.addWidget(self.formula_results, 1)
        chart_actions = Qt.QHBoxLayout()
        self.formula_chart_toggle = self.button("Show score chart", self.toggle_formula_chart, chart_actions)
        self.button("Save score chart…", lambda: save_plot(self, self.formula_chart, "formula-time-scores.png"), chart_actions)
        layout.addLayout(chart_actions)

    def build_observations(self):
        layout = self.add_tab("Observations")
        self.observation_tab = layout.parentWidget()
        row = Qt.QHBoxLayout()
        self.button("All filtered rounds", lambda: self.open_observations(None), row)
        self.button("Export observations", self.export_observations, row)
        self.pager("observations", row, self.show_observations)
        self.observation_label = Qt.QLabel()
        row.addWidget(self.observation_label, 1)
        layout.addLayout(row)
        self.observations = results_table(("Round ID", "Local start", "Multiplier", "UTC start", "UTC crash",
                                           "UTC collector receipt", "Capture session"))
        for column in (1, 3, 4, 5):
            self.observations.setColumnWidth(column, 223)
        layout.addWidget(self.observations, 1)

    def build_captured_comparison(self):
        layout = self.add_tab("Captured dates")
        self.captured_tab = layout.parentWidget()
        detail = Qt.QLabel(CAPTURE_LIMITS, wordWrap=True)
        layout.addWidget(detail)
        forms = Qt.QHBoxLayout()
        dates, times = Qt.QFormLayout(), Qt.QFormLayout()
        for form in (dates, times):
            form.setFieldGrowthPolicy(Qt.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            forms.addLayout(form, 1)
        self.captured_first = Qt.QDateEdit(QtCore.QDate(2026, 12, 10), calendarPopup=True,
                                           displayFormat="yyyy-MM-dd")
        self.captured_second = Qt.QDateEdit(QtCore.QDate(2026, 12, 11), calendarPopup=True,
                                            displayFormat="yyyy-MM-dd")
        first_day = QtCore.QDate(local_time(STOP, ISTANBUL).date())
        for label, field in (("Reference date", self.captured_first), ("Comparison date", self.captured_second)):
            field.setMinimumDate(first_day)
            dates.addRow(label, field)
        self.captured_start = Qt.QTimeEdit(QtCore.QTime(6, 0), displayFormat="HH:mm")
        self.captured_end = Qt.QTimeEdit(QtCore.QTime(7, 0), displayFormat="HH:mm")
        times.addRow("Istanbul start", self.captured_start)
        times.addRow("Istanbul end (exclusive)", self.captured_end)
        layout.addLayout(forms)
        self.captured_run = self.button("Compare captured dates", self.run_captured_comparison, layout)
        self.captured_info = Qt.QLabel(wordWrap=True)
        layout.addWidget(self.captured_info)
        self.captured_table = results_table(("Measure", "Reference date", "Comparison date", "Difference"))
        self.captured_table.setColumnWidth(0, 195)
        self.captured_table.setColumnWidth(1, 135)
        self.captured_table.setColumnWidth(2, 135)
        layout.addWidget(self.captured_table, 1)

    def change_date_source(self):
        if self.date_source.currentData() == "captured":
            self.tabs.setCurrentWidget(self.captured_tab)
        elif self.date_source.currentData() == "rounds":
            self.tabs.setCurrentWidget(self.comparison_tab)
        elif self.date_source.currentData() == "ids":
            self.tabs.setCurrentWidget(self.round_id_history)
        elif self.tabs.currentWidget() in (self.captured_tab, self.comparison_tab, self.round_id_history):
            self.tabs.setCurrentIndex(0)

    def show_scope_controls(self):
        tab = self.tabs.currentWidget()
        scopes = {self.captured_tab: "captured", self.comparison_tab: "rounds", self.round_id_history: "ids"}
        with QtCore.QSignalBlocker(self.date_source):
            source = scopes.get(tab, "development")
            self.date_source.setCurrentIndex(self.date_source.findData(source))
        self.update_date_source_note()
        development = tab not in scopes and tab is not self.intelligence
        for widget in (self.development_filters, self.apply, self.refresh_button, self.period_button,
                       self.clock_button, self.export_button):
            widget.setVisible(development)
        self.cancel_button.setVisible(development or self.cancel is not None and tab not in
                                      (self.comparison_tab, self.round_id_history))

    def update_date_source_note(self):
        if self.date_source.currentData() == "captured":
            self.date_source_note.setText("Choose two Istanbul dates. The comparison checks that both are outside the sealed cohorts.")
        elif self.date_source.currentData() == "rounds":
            self.date_source_note.setText("Match start times across dates and display each round’s original ID and score.")
        elif self.date_source.currentData() == "ids":
            self.date_source_note.setText("Find original records by exact game-provided Round ID.")
        else:
            latest = self.last.maximumDate().toString("yyyy-MM-dd")
            self.date_source_note.setText(f"Development dates end on {latest} in the selected time zone. "
                                          "For later dates, choose Later captured dates.")

    def run_captured_comparison(self):
        if self.cancel:
            return
        first, second = self.captured_first.date().toPython(), self.captured_second.date().toPython()
        start, end = (widget.time().hour() * 60 + widget.time().minute()
                      for widget in (self.captured_start, self.captured_end))

        def done(result):
            reference, comparison = result["windows"]
            a, b = reference["statistics"], comparison["statistics"]
            self.captured_info.setText(f"{first.isoformat()} and {second.isoformat()} · "
                                       f"{clock(start)}–{clock(end)} Istanbul · end exclusive")
            self.captured_table.setHorizontalHeaderLabels(("Measure", first.isoformat(), second.isoformat(),
                                                            "Change from reference"))
            rows = [("Qualified completed rounds", a["valid"], b["valid"], None),
                    ("Occupied minutes", f'{reference["occupied_minutes"]}/{reference["selected_minutes"]}',
                     f'{comparison["occupied_minutes"]}/{comparison["selected_minutes"]}', None),
                    ("Median multiplier", a.get("median"), b.get("median"), None),
                    ("Lowest multiplier", a.get("low"), b.get("low"), None),
                    ("Highest multiplier", a.get("high"), b.get("high"), None)]
            for limit in RATE_KEYS:
                left, right = (value["rates"].get(limit) for value in (a, b))
                delta = result["rate_differences"].get(limit)
                rows.append((limit, f"{left['count']} · {percent(left['rate'])}" if left else "—",
                             f"{right['count']} · {percent(right['rate'])}" if right else "—",
                             f"{100 * delta:+.2f} pp" if delta is not None else None))
            fill(self.captured_table, rows)
            empty = sum(item["valid"] == 0 for item in (a, b))
            self.status.setText(("Descriptive comparison complete.",
                                 "One selected window has no qualified captured rounds.",
                                 "Neither selected window has any qualified captured rounds.")[empty])

        self.work(lambda token: compare_captured_dates(self.engine.path, first, second, start, end, token),
                  done, "Checking the prospective reserve and reading later captured rounds…")

    def reset_page(self, key, render):
        self.offsets[key] = 0
        render()

    def date_limits(self):
        try:
            day = local_time(STOP - 1, ZoneInfo(self.zone.currentText().strip())).date()
        except (ValueError, KeyError):
            self.status.setText("Enter an IANA time zone such as Europe/Istanbul.")
            return
        for widget in (self.first, self.last):
            widget.setDateRange(QtCore.QDate(1900, 1, 1), QtCore.QDate(day.year, day.month, day.day))
        self.update_date_source_note()

    def preset(self, days):
        last = self.last.maximumDate()
        self.last.setDate(last)
        first = last.addDays(1 - days) if days else self.first.minimumDate()
        if not days and (earliest := self.first_observed_date()):
            first = QtCore.QDate(earliest.year, earliest.month, earliest.day)
        self.first.setDate(first)
        self.dates = ()
        self.sync_dates()

    def first_observed_date(self):
        if self.result and self.result["first_record_utc"]:
            try:
                zone = ZoneInfo(self.zone.currentText().strip())
            except (ValueError, KeyError):
                return None
            return datetime.fromisoformat(self.result["first_record_utc"]).astimezone(zone).date()
        return None

    def sync_dates(self):
        start, end = self.first.date().toPython(), self.last.date().toPython()
        self.dates = tuple(day for day in self.dates if start <= day <= end)
        self.date_button.setText(f"{len(self.dates)} chosen dates" if self.dates else "Choose dates…")

    def choose_dates(self):
        start, end = self.first.date().toPython(), self.last.date().toPython()
        if earliest := self.first_observed_date():
            start = max(start, earliest)
        if not 0 <= (end - start).days <= 366:
            self.status.setText("Choose a date range of up to one year to select individual dates.")
            return
        dialog = Qt.QDialog(self, windowTitle="Compare specific dates")
        layout = Qt.QVBoxLayout(dialog)
        listing = Qt.QListWidget()
        listing.setSelectionMode(Qt.QAbstractItemView.SelectionMode.MultiSelection)
        for offset in range((end - start).days + 1):
            day = start + timedelta(days=offset)
            item = Qt.QListWidgetItem(day.isoformat(), listing)
            item.setSelected(day in self.dates)
        layout.addWidget(listing)
        layout.addWidget(Qt.QLabel("An empty date selection includes every date in the range."))
        actions = Qt.QDialogButtonBox(Qt.QDialogButtonBox.StandardButton.Ok | Qt.QDialogButtonBox.StandardButton.Cancel)
        actions.accepted.connect(dialog.accept)
        actions.rejected.connect(dialog.reject)
        layout.addWidget(actions)
        if dialog.exec():
            self.dates = tuple(datetime.fromisoformat(item.text()).date() for item in listing.selectedItems())
            self.sync_dates()

    def configure_periods(self):
        dialog = Qt.QDialog(self, windowTitle="Configure time periods")
        layout = Qt.QVBoxLayout(dialog)
        layout.addWidget(Qt.QLabel("Enter one period per line using label | HH:mm | HH:mm. End minutes are included."))
        editor = Qt.QPlainTextEdit("\n".join(f"{name} | {clock(start)} | {clock(end)}" for name, start, end in self.periods))
        layout.addWidget(editor)
        error = Qt.QLabel(wordWrap=True)
        layout.addWidget(error)

        def parse():
            try:
                periods = []
                for line in editor.toPlainText().splitlines():
                    if not line.strip():
                        continue
                    name, begin, end = (part.strip() for part in line.split("|"))
                    times = [QtCore.QTime.fromString(value, "HH:mm") for value in (begin, end)]
                    if not name or any(not time.isValid() for time in times):
                        raise ValueError
                    periods.append((name, *(time.hour() * 60 + time.minute() for time in times)))
                if not 1 <= len(periods) <= 24 or len({item[0] for item in periods}) != len(periods):
                    raise ValueError
            except ValueError:
                error.setText("Enter 1–24 uniquely named periods with valid 24-hour start and end times.")
                return
            self.periods = tuple(periods)
            dialog.accept()

        actions = Qt.QDialogButtonBox(Qt.QDialogButtonBox.StandardButton.Ok | Qt.QDialogButtonBox.StandardButton.Cancel)
        actions.accepted.connect(parse)
        actions.rejected.connect(dialog.reject)
        layout.addWidget(actions)
        dialog.exec()

    def configure_clock(self):
        dialog = Qt.QDialog(self, windowTitle="Clock selection and thresholds")
        form = Qt.QFormLayout(dialog)
        edits = [Qt.QLineEdit(", ".join(map(str, values))) for values in
                 (self.hours, self.minute_marks, self.thresholds)]
        for label, edit in zip(("Hours 0–23", "Minute marks 0–59", "Strict above thresholds"), edits, strict=True):
            form.addRow(label, edit)
        form.addRow(Qt.QLabel("Use comma-separated values. Blank hours or minutes include all."))
        hint = Qt.QLabel(wordWrap=True)
        form.addRow(hint)
        buttons = Qt.QDialogButtonBox(Qt.QDialogButtonBox.StandardButton.Ok | Qt.QDialogButtonBox.StandardButton.Cancel)
        form.addRow(buttons)

        def commit():
            try:
                hours, mins, limits = [tuple(dict.fromkeys(convert(item.strip()) for item in edit.text().split(",") if item.strip()))
                                      for edit, convert in zip(edits, (int, int, float), strict=True)]
                validate_thresholds(limits)
                if any(not 0 <= v < 24 for v in hours) or any(not 0 <= v < 60 for v in mins):
                    raise ValueError("Choose hours 0–23 and minute marks 0–59.")
            except ValueError as error:
                hint.setText(str(error))
                return
            self.hours, self.minute_marks, self.thresholds = hours, mins, limits
            self.clock_button.setToolTip(f"{len(hours) or 'All'} hours · {len(mins) or 'All'} minute marks · {len(limits)} thresholds")
            dialog.accept()

        buttons.accepted.connect(commit)
        buttons.rejected.connect(dialog.reject)
        dialog.exec()

    def filters(self):
        start, end = self.start.time(), self.end.time()
        return Filters(self.first.date().toPython(), self.last.date().toPython(),
                       start.hour() * 60 + start.minute(), end.hour() * 60 + end.minute(),
                       self.zone.currentText().strip(), self.interval.currentData(), self.weekday.currentData(),
                       self.hour.currentData(), self.minimum.value(), self.dates, self.periods,
                       self.hours, self.minute_marks, self.thresholds)

    def cancel_work(self):
        if self.cancel:
            self.cancel.set()
            self.status.setText("Cancelling…")

    def work(self, operation, done, message, *, failed=None):
        if self.cancel:
            return
        token = self.cancel = Event()
        for button in (self.apply, self.refresh_button, self.export_button, self.captured_run):
            button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.show_scope_controls()

        def execute():
            try:
                return operation(token), None
            except ResearchCancelled:
                return None, "Research cancelled."
            except (ValueError, KeyError) as error:
                return None, str(error)
            except Exception as error:
                return None, calculation_failure(error).detail

        def complete(returned):
            self.cancel = None
            self.apply.setEnabled(True)
            self.refresh_button.setEnabled(True)
            self.captured_run.setEnabled(True)
            self.export_button.setEnabled(self.result is not None)
            self.cancel_button.setEnabled(False)
            self.show_scope_controls()
            value, error = returned
            self.status.setText(error or "")
            if not error:
                done(value)
            elif failed:
                failed(error)

        if not self.submit(execute, complete, message=message):
            complete((None, self.status.text()))

    def refresh(self):
        if self.result is None and self.cancel is None and not self.apply.isHidden():
            self.run()

    def run(self, *, force=False):
        try:
            query = self.filters()
        except (ValueError, KeyError) as error:
            self.status.setText(str(error))
            return

        def operation(token):
            catalog = archives(self.engine.path)
            return self.engine.run(query, token, force=force), catalog

        def done(returned):
            self.result, saved = returned
            self.query = query
            self.offsets = dict.fromkeys(self.offsets, 0)
            self.observation_key = None
            fill(self.observations, ())
            self.update_pager("observations", 0)
            self.observation_label.clear()
            self.formula_result = None
            self.render_formulas()
            replace_choices(self.archives, [(f"{item['created'][:19].replace('T', ' ')} UTC · "
                                             f"{item['model_version']} · {item['id'][:10]}", item["id"]) for item in saved])
            self.export_button.setEnabled(True)
            replace_choices(self.threshold, [(key, key) for key in self.result["rate_keys"]])
            self.render_summary()
            self.render_evidence()
            self.render_chart()
            self.render_quality()
            self.status.setText(f"{self.result['observation_count']:,} canonical completed rounds · "
                                f"{query.zone} · {self.result['conclusion']}")

        self.work(operation, done, "Reading and analyzing the protected capture history…")


    def render_summary(self):
        if not self.result:
            return
        dimension = self.dimension.currentData()
        items = list(self.result["groups"][dimension].items())
        offset = self.offsets["summary"]
        self.visible_groups = items[offset:offset + PAGE]
        keys = self.result["rate_keys"]
        headers = ("Group", "Completed", "Valid", "Excluded", "Low", "High", "Median",
                   *keys, "Occupied min", "Selected min", "Sample")
        self.summary.setColumnCount(len(headers))
        self.summary.setHorizontalHeaderLabels(headers)
        fill(self.summary, [(name, item["completed"], item["valid"], item["excluded"],
                             item.get("low"), item.get("high"), item.get("median"),
                             *[f"{entry['count']} · {percent(entry['rate'])}" if (entry := item["rates"].get(key))
                               else "—" for key in keys],
                             item["observed_minutes"], item["selected_minutes"],
                             "Below minimum" if item["below_minimum"] else "Meets minimum")
                            for name, item in self.visible_groups])
        self.update_pager("summary", len(items))
        self.detail.setPlainText(DESC_LIMITS)
        self.open_group.setEnabled(False)

    def show_group(self, index, _):
        name, item = self.visible_groups[index]
        lines = [f"{name} · {item['valid']:,} valid observations · {item['excluded']:,} excluded"]
        for key, entry in item["rates"].items():
            bounds = " to ".join(map(percent, entry["wilson_95_iid_reference"]))
            lines.append(f"{key}   {entry['count']:,} · {percent(entry['rate'])} · nominal 95% interval {bounds}")
        if item["rates"]:
            lines.append("10th / 25th / 50th / 75th / 90th / 99th percentiles   "
                         + " / ".join(f"{value:.4g}×" for value in item["quantiles"]))
        if self.dimension.currentData() == "weekday_hour":
            contrast = self.result["weekday_hour_interactions"].get(name)
            if contrast:
                difference = 100 * contrast["difference_in_differences"]
                lines.append(f"Observed weekday × hour interaction >2×   {difference:+.2f} pp · reference "
                             f"{contrast['reference_weekday']} / {contrast['reference_hour']} · four cell sizes "
                             f"{contrast['counts']} · descriptive")
            else:
                lines.append("Interaction unavailable. Four cells must meet the minimum observation count.")
        lines.append(DESC_LIMITS)
        self.detail.setPlainText("\n".join(lines))
        self.open_group.setEnabled(True)

    def group_observations(self):
        index = self.summary.currentRow()
        if index >= 0:
            self.open_observations((self.dimension.currentData(), self.visible_groups[index][0]))

    def render_chart(self):
        if not self.result:
            return
        view, threshold = self.view.currentData(), self.threshold.currentData()
        self.chart_dimension.setEnabled(view in (4, 5, 7, 9))
        self.threshold.setEnabled(view not in (5, 6, 7, 9))
        self.chart_export.setEnabled(True)
        for widget in self.pagers["heatmap"]:
            widget.setVisible(view == 2)
        if view in (0, 1, 2, 8):
            self.render_heatmap(view, threshold)
            return
        self.chart_stack.setCurrentWidget(self.plot)
        dimension = "date" if view == 3 else self.chart_dimension.currentData()
        items = list(self.result["groups"][dimension].items())
        self.chart_help.setText("Click the chart to inspect observations. "
                                "Distribution curves show up to 12 available groups." if view == 5 else
                                "Click the chart to inspect observations. Rolling windows use observed rounds in the trailing hour.")
        self.plot.figure.setTitle(VIEWS[view])
        self.series_keys = {}
        if view == 5:
            self.plot_distribution(dimension, items)
        elif view == 9:
            self.plot_threshold_lab(dimension, items)
        else:
            self.plot_frequency(view, threshold, dimension, items)
        for series in self.plot.figure.series():
            series.setPointsVisible(series.count() <= 120)
            if not series.property("timeResearchClick"):
                series.clicked.connect(self.plot_selected)
                series.setProperty("timeResearchClick", True)

    def render_heatmap(self, view, threshold):
        self.chart_stack.setCurrentWidget(self.heat)
        self.chart_help.setText(f"Observed share {threshold}. Hover for precise rates and sample sizes. Click to open rounds.")
        if view == 8:
            self.minute_heatmap(threshold)
            return
        dimension = ("hour", "weekday_hour", "date_hour")[view]
        groups = self.result["groups"]
        dates = list(groups["date"])
        offset = self.offsets["heatmap"]
        rows = ("All selected days",) if view == 0 else WEEKDAYS if view == 1 else dates[offset:offset + 14]
        self.update_pager("heatmap", len(dates), 14)
        self.heat.setUpdatesEnabled(False)
        self.heat.setColumnCount(25)
        self.heat.setHorizontalHeaderLabels(("Group", *(f"{hour:02d}" for hour in range(24))))
        self.heat.horizontalHeader().setStretchLastSection(False)
        self.heat.setColumnWidth(0, 112)
        for column in range(1, 25):
            self.heat.setColumnWidth(column, 48)
        self.heat_keys = {}
        self.heat.setRowCount(len(rows))
        for index, name in enumerate(rows):
            self.heat.setItem(index, 0, Qt.QTableWidgetItem(name))
            for hour in range(24):
                key = f"{hour:02d}:00" if view == 0 else f"{name} {hour:02d}:00"
                item = groups[dimension].get(key, {})
                entry = item.get("rates", {}).get(threshold)
                cell = Qt.QTableWidgetItem(f"{entry['rate']:.0%}" if entry else "—")
                cell.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                if entry:
                    share = entry["rate"]
                    cell.setBackground(QtGui.QColor.fromRgbF(.08 + .06 * share, .19 + .35 * share, .25 + .27 * share))
                share_text = percent(entry["rate"]) if entry else "No valid observations"
                cell.setToolTip(f"{key} · {share_text} · {item.get('valid', 0):,} rounds · "
                                f"{item.get('observed_minutes', 0)} occupied of {item.get('selected_minutes', 0)} selected minutes")
                self.heat.setItem(index, hour + 1, cell)
                self.heat_keys[index, hour + 1] = dimension, key
            self.heat.setRowHeight(index, 35)
        self.heat.setUpdatesEnabled(True)

    def minute_heatmap(self, threshold):
        self.heat.setColumnCount(21)
        self.heat.setHorizontalHeaderLabels(("Minute marks", *(str(column) for column in range(20))))
        self.heat.setColumnWidth(0, 138)
        for column in range(1, 21):
            self.heat.setColumnWidth(column, 53)
        self.heat.setRowCount(3)
        self.heat_keys = {}
        for row in range(3):
            self.heat.setRowHeight(row, 43)
            self.heat.setItem(row, 0, Qt.QTableWidgetItem(f"{row*20:02d}–{row*20+19:02d}"))
            for column in range(20):
                minute = f"{20*row+column:02d}"
                data = self.result["groups"]["minute"][minute]
                frequency = data["rates"].get(threshold)
                cell = Qt.QTableWidgetItem(f'{minute} · {frequency["rate"]:.0%}' if frequency else f"{minute} · —")
                cell.setToolTip(f"Minute {minute} · n={data['valid']} · {data['observed_minutes']} occupied minutes")
                if frequency:
                    share = frequency["rate"]
                    cell.setBackground(QtGui.QColor.fromRgbF(.08 + .06 * share, .19 + .35 * share, .25 + .27 * share))
                self.heat.setItem(row, column + 1, cell)
                self.heat_keys[row, column + 1] = "minute", minute
        self.chart_help.setText(f"Strict observed share {threshold} for each minute mark of the selected hours. Click to inspect rounds.")

    def plot_threshold_lab(self, dimension, items):
        keys = [name for name, _ in items]
        curves = []
        for limit in self.result["rate_keys"]:
            rates = [100 * item["rates"][limit]["rate"] if item["valid"] else None for _, item in items]
            curves.append((limit, range(len(keys)), rates))
            self.series_keys[limit] = dimension, keys
        step = max(1, (len(keys) + 7) // 8)
        self.plot.draw(curves, DIMENSIONS[dimension], "Observed frequency (%)", x_ticks=[(i, keys[i]) for i in range(0, len(keys), step)])
        self.chart_help.setText("Observed frequencies. Select a line to inspect the captured rounds. "
                                "Open Summaries for event counts and nominal intervals.")

    def save_chart(self):
        save_plot(self, self.chart_stack.currentWidget(), "time-research-chart.png")

    def plot_distribution(self, dimension, items):
        offset = self.offsets["summary"] if dimension == self.dimension.currentData() else 0
        curves = []
        for name, item in [(name, item) for name, item in items[offset:] if item["valid"]][:12]:
            x, y = distribution_steps(item)
            curves.append((name, x, y))
            self.series_keys[name] = dimension, name
        self.plot.draw(curves, "Crash multiplier ×", "Empirical cumulative frequency")

    def plot_frequency(self, view, threshold, dimension, items):
        if view == 6:
            rolling = self.result["patterns"]["rolling"]
            step = max(1, (len(rolling) + 1199) // 1200)
            keys = [item["window_end_exclusive"] for item in rolling[::step]]
            points = [item["rate"] * 100 for item in rolling[::step]]
            axis = "Rolling observed share >2× (%)"
            dimension = "rolling"
        else:
            keys = [name for name, _ in items]
            if view == 7:
                points = [(100 * item["observed_minutes"] / item["selected_minutes"])
                          if item["selected_minutes"] else None for _, item in items]
                axis = "Occupied selected minutes (%)"
            else:
                points = [100 * item["rates"][threshold]["rate"] if item["rates"] else None for _, item in items]
                axis = f"Observed share {threshold} (%)"
        step = max(1, (len(keys) + 7) // 8)
        ticks = [(i, keys[i]) for i in range(0, len(keys), step)]
        self.series_keys[axis] = dimension, keys
        self.plot.draw([(axis, range(len(keys)), points)], DIMENSIONS.get(dimension, "Window end (exclusive)"), axis, x_ticks=ticks)

    def plot_selected(self, point):
        series = self.sender()
        if series and (found := self.series_keys.get(series.name())):
            dimension, keys = found
            index = round(point.x())
            if isinstance(keys, str):
                self.open_observations((dimension, keys))
            elif 0 <= index < len(keys):
                self.open_observations((dimension, keys[index]))

    def heat_selected(self, row, column):
        if key := self.heat_keys.get((row, column)):
            self.open_observations(key)

    def render_evidence(self):
        if not self.result:
            return
        dimension = self.evidence_dimension.currentData()
        rows = [item for item in self.result["comparisons"] if item["dimension"] == dimension]
        offset = self.offsets["comparisons"]
        self.visible_evidence = rows[offset:offset + PAGE]
        fill(self.comparison, [(item["reference"], item["comparison"], item["n_reference"], item["n_comparison"],
                                item["overlap"], f"{item['ks_distance']:.4f}",
                                f"{100 * item['rate_differences']['>2×']:+.2f} pp",
                                item.get("unavailable", "Conditional on block assumptions"))
                               for item in self.visible_evidence])
        self.update_pager("comparisons", len(rows))
        self.inference.setPlainText(self.result["conclusion"] + "\n" + self.result["inference_protocol"]["assumptions"])

    def show_comparison(self, row, _):
        item = self.visible_evidence[row]
        lines = [f"{item['comparison']} minus {item['reference']} · overlap {item['overlap']:,}"]
        lines.extend(f"{key}   {100 * difference:+.2f} pp" for key, difference in item["rate_differences"].items())
        for key, result in item.get("conditional_inference", {}).items():
            low, high = result["bootstrap_percentile_95"]
            lines.append(f"{key}   estimate {result['estimate']:.4g} · block 95% [{low:.4g}, {high:.4g}] "
                         f"· Holm p {result['holm_p']:.4g} · {item['matched_blocks']} matched blocks")
        if "unavailable" in item:
            lines.append(item["unavailable"])
        lines.append(self.result["inference_protocol"]["assumptions"])
        self.inference.setPlainText("\n".join(lines))

    def render_quality(self):
        collection = self.result["collection"]
        lines = [DESC_LIMITS, "", f"Capture sessions in selection   {collection['sessions']:,}",
                 f"Continuous observed segments   {collection['runs']:,}",
                 f"Provider identifier discontinuities   {collection['provider_identifier_discontinuities']:,}",
                 f"Long or overlapping intervals   {collection['long_or_overlapping_intervals']:,}",
                 f"First observed development date   {self.result['first_record_date']}",
                 f"Exclusive cutoff   {self.result['exclusive_development_cutoff']}"]
        gaps = self.result["coverage_gaps"]
        lines.extend(("", f"{len(gaps):,} selected periods without a valid observed start"))
        lines.extend(f"{gap['start']} to {gap['end_exclusive']} (exclusive) · {gap['minutes']} min" for gap in gaps[:1000])
        if len(gaps) > 1000:
            lines.append("Export includes the complete list.")
        self.coverage.setPlainText("\n".join(lines))
        info = self.result["patterns"]
        diagnostics = [f"Qualified consecutive bins   {info['diagnostic_bins']}",
                       f"Rolling windows with observations   {len(info['rolling']):,}",
                       info.get("unavailable", ""), info["clustering"]]
        if "autocorrelation" in info:
            diagnostics.extend((f"Autocorrelation at lags 1 onward   {info['autocorrelation']}",
                                f"ADF and KPSS   {info.get('stationarity', info.get('stationarity_unavailable'))}",
                                f"Exploratory PELT change points   {info.get('exploratory_change_points', 'Unavailable')}"))
        self.diagnostics.setPlainText("\n".join(filter(None, diagnostics)))

    def open_observations(self, key):
        if self.result and not self.cancel:
            self.observation_key = key
            self.reset_page("observations", self.show_observations)

    def show_observations(self):
        key, offset = self.observation_key, self.offsets["observations"]

        def done(value):
            count, rows = value
            fill(self.observations, rows)
            self.update_pager("observations", count)
            self.observation_label.setText(key[1] if key else "All filtered rounds")
            self.tabs.setCurrentWidget(self.observation_tab)

        self.work(lambda _: self.engine.page(key, offset, PAGE), done, "Reading observation page…")

    def export_observations(self):
        if self.cancel or self.result is None:
            return
        target = export_target(self, "Export observations", "time-research-observations.csv", "Observations (*.csv)")
        if target:
            key = self.observation_key
            columns = [self.observations.horizontalHeaderItem(index).text()
                       for index in range(self.observations.columnCount())]

            def operation(token):
                def records():
                    count, _ = self.engine.page(key, 0, 0)
                    for offset in range(0, count, PAGE):
                        _, page = self.engine.page(key, offset, PAGE)
                        yield from page
                write_data(target, {}, columns=columns, rows=records(), cancel=token)

            self.work(operation, lambda _: self.status.setText(f"Exported to {target.name}."),
                      "Exporting observations…")

    def read_archive(self):
        identifier = self.archives.currentData()
        if not identifier:
            self.status.setText("No eligible Formula Laboratory archives are listed.")
            return

        def operation(token):
            snapshot = self.engine.load(token)
            return open_holdout(self.engine.path, identifier, {row.identifier: row for row in snapshot.rows}, token)

        def done(archive):
            self.archive = archive
            self.formula_result = None
            self.candidates.clear()
            for key, name in archive[0]["candidates"].items():
                item = Qt.QListWidgetItem(name, self.candidates)
                item.setData(QtCore.Qt.ItemDataRole.UserRole, key)
            self.render_formulas()
            self.formula_detail.setText(f"{len(archive[1]):,} archived holdout observations agree with canonical capture. "
                                        "Select formulas to score with the last applied filters.")

        self.work(operation, done, "Verifying saved holdout and capture identity…")

    def run_formulas(self):
        if not self.archive or self.archive[0]["archive"] != self.archives.currentData():
            self.status.setText("Open the selected archive first.")
            return
        selected = tuple(item.data(QtCore.Qt.ItemDataRole.UserRole) for item in self.candidates.selectedItems())
        if not selected:
            self.status.setText("Select at least one archived formula.")
            return

        def done(report):
            self.formula_result = report
            self.reset_page("formulas", self.render_formulas)

        self.work(lambda token: score_holdout(self.archive, self.query, selected, token),
                  done, "Scoring the shared archived holdout…")

    def render_formulas(self):
        result = self.formula_result
        rows = ([item for item in result["results"] if item["dimension"] == self.formula_dimension.currentData()]
                if result else [])
        offset = self.offsets["formulas"]
        fill(self.formula_table, [(item["window"], item["formula"], item["n"], f"{item['mae']:.4g}",
                                   f"{item['rmse']:.4g}", f"{item['baseline_mae']:.4g}",
                                   f"{item['mae_minus_baseline']:+.4g}", "Below minimum" if item["below_minimum"] else "Meets minimum")
                                  for item in rows[offset:offset + PAGE]])
        self.update_pager("formulas", len(rows))
        self.formula_detail.setText(f"{result['matched_count']:,} shared of {result['window_holdout_count']:,} filtered "
                                    "holdout observations. " + result["limitations"] if result else "")
        if self.formula_results.currentWidget() is self.formula_chart:
            self.draw_formula_chart(rows)

    def toggle_formula_chart(self):
        show_chart = self.formula_results.currentWidget() is self.formula_table
        self.formula_results.setCurrentWidget(self.formula_chart if show_chart else self.formula_table)
        self.formula_chart_toggle.setText("Show score table" if show_chart else "Show score chart")
        if show_chart:
            self.render_formulas(reset=False)

    def draw_formula_chart(self, rows):
        dimension = self.formula_dimension.currentData()
        keys = list(dict.fromkeys(row["window"] for row in rows))
        if dimension in ("date", "hour", "minute", "clock"):
            keys.sort()
        windows = {key: index for index, key in enumerate(keys)}
        series = {}
        baseline = {}
        for row in rows:
            offset = windows[row["window"]]
            series.setdefault(row["formula"], {})[offset] = row["mae"]
            baseline[offset] = row["baseline_mae"]
        curves = [(name, sorted(data), [data[i] for i in sorted(data)]) for name, data in
                  (*series.items(), ("Frozen baseline", baseline))]
        self.formula_chart.draw(curves, "Historical holdout window", "Mean absolute error ×",
                                x_ticks=[(i, key) for i, key in enumerate(keys) if i % max(1, (len(keys)+7)//8) == 0])
        for line in self.formula_chart.figure.series():
            line.setPointsVisible(line.count() <= 40)

    def export(self):
        if self.cancel or self.result is None:
            return
        target = export_target(self, "Export Time Research", "time-research.json", "Research evidence (*.json)")
        if target:
            payload = {**self.result, "formula_holdout": self.formula_result}
            self.work(lambda token: write_data(target, payload, cancel=token),
                      lambda _: self.status.setText(f"Exported to {target.name}."), "Exporting research evidence…")

