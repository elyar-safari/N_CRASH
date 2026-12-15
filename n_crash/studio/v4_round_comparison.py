"""Desktop controls for comparing actual historical rounds."""

from datetime import date, timedelta
from collections import defaultdict
from pathlib import Path
from shutil import copyfileobj
from tempfile import NamedTemporaryFile

from PySide6 import QtCharts, QtCore, QtGui, QtWidgets as Qt

from ..istanbul import ClockCheck
from ..round_comparison import Query, browse, compare, seconds, supplied_time
from ..round_comparison_export import export
from .components import scroll
from .theme import BLUE, TEXT
from .v4_widgets import choice

PAGE = 50
MODES = (("Same start time across dates", "score"), ("Closest reference round", "reference"), ("Exact clock target", "exact"),
         ("Time window", "window"), ("Round-by-round", "chronological"),
         ("Same clock time", "same-clock"), ("Custom tolerance and filters", "custom"))
SORTS = (("Closest time match", "closest"), ("Date newest first", "newest"), ("Date oldest first", "date"),
         ("Highest score", "highest"), ("Lowest score", "lowest"), ("Round ID", "id"),
         ("Signed time difference", "difference"))
SCORE_COLUMNS = ("Round ID", "Date", "Start time", "Stop time", "Duration (s)", "Final score",
                 "Signed Δ (s)", "Absolute Δ (s)", "Match status")
DETAIL_COLUMNS = ("Reference date", "Reference ID", "Reference start", "Comparison date", "Actual start",
           "Difference (s)", "Round ID", "Multiplier", "Stop", "Duration (s)", "Verification / match")
CHARTS = ("Reference clock", "Historical multipliers", "Signed difference", "Start / stop timeline",
          "Date and time heatmap", "Chronological rounds")


def date_picker(day):
    return Qt.QDateEdit(QtCore.QDate(day), calendarPopup=True, displayFormat="yyyy-MM-dd")


def table(columns, *, frozen=False):
    widget = (ScoreTable if frozen else Qt.QTableWidget)(0, len(columns))
    widget.setHorizontalHeaderLabels(columns)
    widget.setAlternatingRowColors(True)
    widget.setEditTriggers(Qt.QAbstractItemView.EditTrigger.NoEditTriggers)
    widget.setSelectionBehavior(Qt.QAbstractItemView.SelectionBehavior.SelectRows)
    widget.verticalHeader().hide()
    widget.setMinimumHeight(150)
    return widget


class ScoreTable(Qt.QTableWidget):
    """Keep the four identifying columns in view when scrolling horizontally."""

    def __init__(self, rows, columns):
        super().__init__(rows, columns)
        self.fixed = Qt.QTableView(self)
        self.fixed.setStyleSheet("""
            QTableView { background:#111827; alternate-background-color:#151F30;
                         selection-background-color:#233C64; color:#F8FAFC; border:none; }
            QTableView::item { padding:3px 6px; }
        """)
        self.fixed.setModel(self.model())
        self.fixed.setSelectionModel(self.selectionModel())
        self.fixed.setSelectionBehavior(Qt.QAbstractItemView.SelectionBehavior.SelectRows)
        self.fixed.setEditTriggers(Qt.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.fixed.setAlternatingRowColors(True)
        self.fixed.setFrameShape(Qt.QFrame.Shape.NoFrame)
        self.fixed.verticalHeader().hide()
        self.fixed.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.fixed.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.fixed.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollMode(Qt.QAbstractItemView.ScrollMode.ScrollPerPixel)
        for column in range(4, columns):
            self.fixed.hideColumn(column)
        self.horizontalHeader().sectionResized.connect(self.sync_columns)
        self.horizontalHeader().setStretchLastSection(True)
        self.verticalScrollBar().valueChanged.connect(self.fixed.verticalScrollBar().setValue)
        self.fixed.verticalScrollBar().valueChanged.connect(self.verticalScrollBar().setValue)
        self.fixed.clicked.connect(lambda index: self.cellClicked.emit(index.row(), index.column()))

    def sync_columns(self):
        for i in range(4):
            self.fixed.setColumnWidth(i, self.columnWidth(i))
        rect = self.viewport().geometry()
        self.fixed.horizontalHeader().setFixedHeight(self.horizontalHeader().height())
        self.fixed.setGeometry(rect.x(), self.frameWidth(), sum(self.columnWidth(i) for i in range(4)),
                               rect.height() + self.horizontalHeader().height())
        self.fixed.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.sync_columns()


def prepare_rows(widget, rows):
    widget.clearSelection()
    widget.setCurrentCell(-1, -1)
    widget.setRowCount(len(rows))
    for index, values in enumerate(rows):
        for column, value in enumerate(values):
            item = Qt.QTableWidgetItem()
            if isinstance(value, (int, float)):
                item.setData(QtCore.Qt.ItemDataRole.DisplayRole, value)
            else:
                item.setText(value or "Unavailable")
            item.setToolTip(item.text())
            widget.setItem(index, column, item)


def short_clock(timestamp, day=None):
    if not timestamp:
        return None
    date_part, clock = timestamp.split("T")
    clock = clock[:-6]
    return f"{date_part} {clock}" if day and date_part != day else clock


def details(parent, record):
    dialog = Qt.QDialog(parent, windowTitle=record["round_id"])
    layout = Qt.QFormLayout(dialog)
    for label, entry in (
        ("Round ID", record["round_id"]), ("Capture session", str(record["session_id"])),
        ("Final multiplier", f'{record["multiplier"]}×'), ("Istanbul start", record["start"]),
        ("Istanbul stop", record["stop"]), ("Duration (seconds)", seconds(record["duration_us"])),
        ("Collector receipt", record["received"]), ("Stored start", record["start_original"]),
        ("Stored crash", record["stop_original"]), ("Stored receipt", record["received_original"]),
        ("Verification", record["verification"]), ("Scope", record["scope"]),
    ):
        value = Qt.QLabel(entry or "Unavailable")
        value.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addRow(label, value)
    buttons = Qt.QDialogButtonBox(Qt.QDialogButtonBox.StandardButton.Close)
    buttons.rejected.connect(dialog.reject)
    layout.addRow(buttons)
    dialog.exec()


class ReferencePicker(Qt.QDialog):
    def __init__(self, comparison):
        super().__init__(comparison, windowTitle="Round History · Select an actual reference round")
        self.comparison = comparison
        self.resize(890, 540)
        self.result = None
        self.rows = []
        self.offset = 0
        layout = Qt.QVBoxLayout(self)
        form = Qt.QFormLayout()
        self.day = date_picker(comparison.reference_day.date().toPython())
        self.clock = Qt.QLineEdit(comparison.at.text(), placeholderText="HH:mm:ss.SSS")
        self.identifier = Qt.QLineEdit(placeholderText="Optional ID of the reference round only")
        form.addRow("Istanbul date", self.day)
        form.addRow("Find closest to", self.clock)
        form.addRow("Find reference by ID", self.identifier)
        layout.addLayout(form)
        self.info = Qt.QLabel("Enter a date and optional clock time, then find recorded rounds.", wordWrap=True)
        layout.addWidget(self.info)
        self.list = table(("Actual start", "Round ID", "Final multiplier", "Stop", "Verification"))
        self.list.setColumnWidth(0, 250)
        self.list.setColumnWidth(3, 215)
        layout.addWidget(self.list, 1)
        actions = Qt.QHBoxLayout()
        layout.addLayout(actions)
        self.find = comparison.button("Find rounds", lambda: self.load(0), actions)
        self.previous = comparison.button("Previous", lambda: self.load(self.offset - PAGE), actions)
        self.following = comparison.button("Next", lambda: self.load(self.offset + PAGE), actions)
        self.select = comparison.button("Use selected round", self.select_current, actions)
        self.previous.setEnabled(False)
        self.following.setEnabled(False)
        self.select.setEnabled(False)
        comparison.button("Close", self.reject, actions)
        self.list.itemSelectionChanged.connect(lambda: self.select.setEnabled(self.list.currentRow() >= 0 and self.find.isEnabled()))
        self.list.cellDoubleClicked.connect(lambda *_: self.select_current())
        self.day.dateChanged.connect(self.reset)
        self.clock.textEdited.connect(self.reset)
        self.identifier.textEdited.connect(self.reset)

    def reset(self):
        self.result = None
        self.rows = []
        self.list.setRowCount(0)
        for button in (self.select, self.previous, self.following):
            button.setEnabled(False)
        self.info.setText("Find recorded rounds for the selected date and time.")

    def load(self, offset):
        if not self.find.isEnabled():
            return
        try:
            at = supplied_time(self.clock.text().strip()) if self.clock.text().strip() else None
        except ValueError as error:
            self.info.setText(str(error))
            return
        search = self.day.date().toPython(), at, self.identifier.text().strip()
        if not offset or not self.result or search != self.search:
            offset, as_of = 0, None
        else:
            as_of = self.result["as_of"]
        self.offset, self.search = offset, search
        for field in (self.find, self.day, self.clock, self.identifier):
            field.setEnabled(False)
        self.select.setEnabled(False)
        self.previous.setEnabled(False)
        self.following.setEnabled(False)
        self.info.setText("Reading verified starts…")

        def done(result, error):
            for field in (self.find, self.day, self.clock, self.identifier):
                field.setEnabled(True)
            if error:
                self.info.setText(error)
                return
            self.result, self.rows = result, result["items"]
            prepare_rows(self.list, [(r["start"], r["round_id"], r["multiplier"], r["stop"], r["verification"])
                                     for r in self.rows])
            label = f'{result["total"]:,} eligible rounds · page {offset // PAGE + 1}' if self.rows else result["status"]
            reasons = ", ".join(f"{n} {key.replace('_', ' ')}" for key, n in result["excluded"].items() if n)
            self.info.setText(label + (f" · Excluded: {reasons}" if reasons else ""))
            self.previous.setEnabled(offset > 0)
            self.following.setEnabled(result["next"] is not None)
            if self.rows:
                self.list.selectRow(0)
                self.select.setEnabled(True)

        path = self.comparison.panel.engine.path
        self.comparison.work(lambda token: browse(path, search[0], at=at, identifier=search[2],
                                                  offset=offset, as_of=as_of, cancel=token), done,
                             "Finding actual reference rounds…")

    def select_current(self):
        row = self.list.currentRow()
        if self.find.isEnabled() and 0 <= row < len(self.rows):
            self.comparison.set_reference(self.rows[row])
            self.accept()


class RoundComparison(Qt.QWidget):
    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.query = self.result = None
        self.offset = 0
        self.today = ClockCheck().read().date()
        outer = Qt.QVBoxLayout(self)
        content = Qt.QWidget()
        layout = Qt.QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSizeConstraint(Qt.QLayout.SizeConstraint.SetMinimumSize)
        self.scroll_area = scroll(content)
        self.scroll_area.setSizePolicy(Qt.QSizePolicy.Policy.Ignored, Qt.QSizePolicy.Policy.Ignored)
        self.scroll_area.setAccessibleName("Round comparison options and results")
        outer.addWidget(self.scroll_area, 1)
        note = Qt.QLabel("Compare rounds from different dates by their Istanbul start times.", wordWrap=True)
        layout.addWidget(note)
        self.advanced = Qt.QCheckBox("Advanced comparison and charts")
        layout.addWidget(self.advanced)
        self.advanced.toggled.connect(self.show_fields)
        forms = Qt.QHBoxLayout()
        self.filters = Qt.QWidget()
        forms.setContentsMargins(0, 0, 0, 0)
        self.filters.setLayout(forms)
        layout.addWidget(self.filters)
        ref, compare_form = Qt.QFormLayout(), Qt.QFormLayout()
        for form in (ref, compare_form):
            form.setFieldGrowthPolicy(Qt.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            form.setRowWrapPolicy(Qt.QFormLayout.RowWrapPolicy.WrapLongRows)
            forms.addLayout(form, 1)
        self.mode = choice(MODES)
        self.reference_day = date_picker(self.today)
        self.at = Qt.QLineEdit("13:00:30")
        self.end = Qt.QLineEdit("14:00", placeholderText="Blank ends at next midnight")
        self.reference_id = Qt.QLineEdit(placeholderText="Optional original round ID")
        self.reference_day.dateChanged.connect(lambda: self.reference_id.clear())
        self.at.textChanged.connect(lambda: self.reference_id.clear())
        self.reference_name = Qt.QLabel("Using the entered clock time", wordWrap=True)
        self.reference_id.textChanged.connect(
            lambda value: self.reference_name.setText(f"Selected round {value}" if value else "Using the entered clock time"))
        self.tolerance = choice([("Exact second (0 s)", 0)] + [(f"±{n} seconds", n) for n in (5, 10, 15, 30, 60)]
                                + [("±2 minutes", 120), ("±5 minutes", 300), ("Custom seconds", -1)])
        self.tolerance.setCurrentIndex(self.tolerance.findData(30))
        self.tolerance.setToolTip("Zero requires identical start times, including any stored fractions of a second.")
        self.custom = Qt.QSpinBox()
        self.custom.setRange(0, 86400)
        self.custom.setValue(30)
        tolerance = Qt.QHBoxLayout()
        tolerance.addWidget(self.tolerance, 1)
        tolerance.addWidget(self.custom)
        self.tolerance.currentIndexChanged.connect(lambda: self.custom.setVisible(self.tolerance.currentData() == -1))
        self.custom.hide()
        ref.addRow("Comparison mode", self.mode)
        ref.addRow("Reference date", self.reference_day)
        ref.addRow("Reference time (Istanbul)", self.at)
        ref.addRow("Window end (exclusive)", self.end)
        ref.addRow("Reference round ID", self.reference_id)
        ref.addRow("Start tolerance", tolerance)
        ref.addRow(self.reference_name)
        self.button("Choose reference round…", self.pick, ref)
        self.preset = choice((("Selected dates", 0), ("Previous day (relative to reference)", 1), ("Consecutive / custom range", -1),
                              *((f"Previous {n} days", n) for n in (7, 14, 30, 90)),
                              ("All captured dates", -2)))
        self.preset.setCurrentIndex(self.preset.findData(7))
        self.first = date_picker(self.today - timedelta(days=7))
        self.last = date_picker(self.today - timedelta(days=1))
        dates = Qt.QHBoxLayout()
        dates.addWidget(self.first)
        dates.addWidget(self.last)
        self.extra = Qt.QLineEdit((self.today - timedelta(days=1)).isoformat(), placeholderText="YYYY-MM-DD, YYYY-MM-DD")
        self.preset.currentIndexChanged.connect(self.show_fields)
        self.mode.currentIndexChanged.connect(self.show_fields)
        choose_day = date_picker(self.today - timedelta(days=1))
        selected_actions = Qt.QHBoxLayout()
        selected_actions.addWidget(choose_day)
        self.button("Add date", lambda: self.toggle_date(choose_day, True), selected_actions)
        self.button("Remove date", lambda: self.toggle_date(choose_day, False), selected_actions)
        self.identifier = Qt.QLineEdit(placeholderText="Any ID")
        self.minimum = Qt.QLineEdit(placeholderText="Any minimum")
        self.maximum = Qt.QLineEdit(placeholderText="Any maximum")
        scores = Qt.QHBoxLayout()
        scores.addWidget(self.minimum)
        scores.addWidget(self.maximum)
        self.order = choice(SORTS)
        self.weekday = choice((("All days", -1), ("Weekdays", 7), ("Weekend", 8),
                              *((day, i) for i, day in enumerate(("Monday", "Tuesday", "Wednesday",
                                                                   "Thursday", "Friday", "Saturday", "Sunday")))))
        self.compare_form = compare_form
        self.ref_form = ref
        self.dates_fields = dates
        compare_form.addRow("Comparison dates", self.preset)
        compare_form.addRow("Range start / end", dates)
        compare_form.addRow("Selected dates", self.extra)
        compare_form.addRow("Add or remove a date", selected_actions)
        compare_form.addRow("Filter result by ID", self.identifier)
        compare_form.addRow("Multiplier range", scores)
        compare_form.addRow("Sort results", self.order)
        compare_form.addRow("Day of week", self.weekday)
        self.selected_actions = selected_actions
        self.score_fields = scores
        self.button("Today vs yesterday", self.today_yesterday, compare_form)
        actions = Qt.QHBoxLayout()
        outer.addLayout(actions)
        self.edit_button = self.button("Hide filters", self.toggle_filters, actions)
        self.run_button = self.button("Compare rounds", self.run, actions)
        self.cancel_button = self.button("Cancel", panel.cancel_work, actions)
        self.cancel_button.setEnabled(False)
        self.save_button = self.button("Export…", self.save, actions)
        self.save_button.setEnabled(False)
        self.info = Qt.QLabel("Choose a reference time and comparison dates, then select Compare rounds.", wordWrap=True)
        outer.addWidget(self.info)
        self.views = Qt.QTabWidget()
        layout.addWidget(self.views, 1)
        results = Qt.QWidget()
        rows = Qt.QVBoxLayout(results)
        self.views.addTab(results, "Round scores")
        self.table = table(SCORE_COLUMNS, frozen=True)
        self.table.setAccessibleName("Round scores by Istanbul start time")
        self.table.horizontalHeader().setSectionResizeMode(Qt.QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setMinimumSectionSize(65)
        self.table.horizontalHeaderItem(6).setToolTip("Seconds earlier (−) or later (+) than the reference start")
        self.table.horizontalHeaderItem(7).setToolTip("Absolute distance from the reference start in seconds")
        rows.addWidget(self.table, 1)
        self.table.cellClicked.connect(self.inspect)
        self.detail_table = table(DETAIL_COLUMNS)
        for index, width in enumerate((105, 116, 116, 120, 116, 105, 116, 90, 128, 106, 275)):
            self.detail_table.setColumnWidth(index, width)
        self.detail_table.cellClicked.connect(self.inspect)
        row_actions = Qt.QHBoxLayout()
        rows.addLayout(row_actions)
        self.button("Open record", lambda: self.inspect(self.table.currentRow()), row_actions)
        self.button("Compare selected IDs", self.compare_selected_ids, row_actions)
        self.button("Use selected as reference", self.use_selected, row_actions)
        row_actions.addStretch()
        self.previous = self.button("Previous", lambda: self.load(self.offset - PAGE), row_actions)
        self.following = self.button("Next", lambda: self.load(self.offset + PAGE), row_actions)
        self.previous.setEnabled(False)
        self.following.setEnabled(False)
        chart_view = Qt.QWidget()
        charts = Qt.QVBoxLayout(chart_view)
        self.chart_tab = self.views.addTab(chart_view, "Charts")
        self.chart_type = choice(((title, title) for title in CHARTS))
        charts.addWidget(self.chart_type)
        self.plot = QtCharts.QChartView()
        self.plot.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        self.heat = table(("Date",))
        self.heat.cellDoubleClicked.connect(self.heat_click)
        charts.addWidget(self.plot, 1)
        charts.addWidget(self.heat, 1)
        self.heat.hide()
        self.chart_type.currentIndexChanged.connect(self.draw_chart)
        self.detail_tab = self.views.addTab(self.detail_table, "Detailed records")
        self.views.currentChanged.connect(lambda index: self.draw_chart() if index == self.chart_tab else None)
        self.show_fields()
        for field in self.filters.findChildren(Qt.QLineEdit):
            if not isinstance(field.parentWidget(), Qt.QAbstractSpinBox):
                field.textChanged.connect(self.invalidate)
        for field in (self.reference_day, self.first, self.last):
            field.dateChanged.connect(self.invalidate)
        for field in (self.mode, self.preset, self.tolerance, self.order, self.weekday):
            field.currentIndexChanged.connect(self.invalidate)
        self.custom.valueChanged.connect(self.invalidate)
        self.advanced.toggled.connect(self.invalidate)

    def invalidate(self):
        if self.result is None:
            return
        self.result = None
        for widget in (self.previous, self.following, self.save_button):
            widget.setEnabled(False)
        for grid in (self.table, self.detail_table, self.heat):
            grid.setRowCount(0)
        self.plot.chart().removeAllSeries()
        self.views.setCurrentIndex(0)
        self.info.setText("Selection changed. Choose Compare rounds to apply it.")

    def button(self, title, callback, parent):
        button = Qt.QPushButton(title)
        button.clicked.connect(callback)
        if isinstance(parent, Qt.QFormLayout):
            parent.addRow(button)
        else:
            parent.addWidget(button)
        return button

    def toggle_filters(self):
        visible = self.filters.isHidden()
        self.filters.setVisible(visible)
        self.edit_button.setText("Hide filters" if visible else "Edit filters")
        self.scroll_area.verticalScrollBar().setValue(0)

    def show_fields(self):
        advanced = self.advanced.isChecked()
        if not advanced and self.mode.currentData() != "score":
            self.mode.setCurrentIndex(self.mode.findData("score"))
        self.ref_form.setRowVisible(self.mode, advanced)
        self.ref_form.setRowVisible(self.end, advanced and self.mode.currentData() == "window")
        self.ref_form.setRowVisible(self.reference_id, advanced and self.mode.currentData() in ("score", "reference"))
        self.compare_form.setRowVisible(self.dates_fields, self.preset.currentData() == -1)
        custom_filters = advanced and self.mode.currentData() != "score"
        for field in (self.extra, self.selected_actions):
            self.compare_form.setRowVisible(field, self.preset.currentData() == 0 or custom_filters)
        for field in (self.identifier, self.score_fields, self.weekday):
            self.compare_form.setRowVisible(field, custom_filters)
        self.views.setTabVisible(self.chart_tab, advanced)
        self.views.setTabVisible(self.detail_tab, advanced)

    def today_yesterday(self):
        today = ClockCheck().read().date()
        self.reference_day.setDate(QtCore.QDate(today))
        self.reference_id.clear()
        self.mode.setCurrentIndex(self.mode.findData("score"))
        self.preset.setCurrentIndex(self.preset.findData(1))
        self.extra.setText((today - timedelta(days=1)).isoformat())

    def toggle_date(self, picker, add):
        fields = {value.strip() for value in self.extra.text().split(",") if value.strip()}
        selected = picker.date().toString("yyyy-MM-dd")
        if add:
            fields.add(selected)
        else:
            fields.discard(selected)
        self.extra.setText(", ".join(sorted(fields)))

    def pick(self):
        return ReferencePicker(self).exec() == Qt.QDialog.DialogCode.Accepted

    def set_reference(self, record):
        if self.filters.isHidden():
            self.toggle_filters()
        self.reference_day.setDate(QtCore.QDate(date.fromisoformat(record["date"])))
        self.at.setText(record["start"].split("T")[1].split("+")[0])
        self.reference_id.setText(record["round_id"])
        self.mode.setCurrentIndex(self.mode.findData("score"))
        self.reference_name.setText(f'{record["round_id"]} · {record["date"]} · {short_clock(record["start"])} · '
                                     f'{str(record["multiplier"]).removesuffix(".0")}×')
        self.info.setText("Reference selected. Choose comparison dates and select Compare rounds.")

    def work(self, operation, done, message):
        if self.panel.cancel is not None:
            error = "Time Research is busy. Wait for the active task or cancel it, then try again."
            self.info.setText(error)
            done(None, error)
            return
        for widget in (self.run_button, self.filters, self.advanced, self.views, self.edit_button):
            widget.setEnabled(False)
        self.save_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.info.setText(message)

        def finish():
            for widget in (self.run_button, self.filters, self.advanced, self.views, self.edit_button):
                widget.setEnabled(True)
            self.save_button.setEnabled(self.result is not None)
            self.cancel_button.setEnabled(False)

        def success(value):
            finish()
            done(value, None)

        def failure(error):
            finish()
            self.info.setText(error)
            done(None, error)

        self.panel.work(operation, success, message, failed=failure)

    def run(self):
        try:
            preset = self.preset.currentData()
            mode = self.mode.currentData()
            custom_filters = self.advanced.isChecked() and mode != "score"
            days = ()
            if preset == 0 or custom_filters:
                days = tuple(date.fromisoformat(value.strip()) for value in self.extra.text().split(",") if value.strip())
            self.query = Query(
                self.reference_day.date().toPython(), days,
                self.first.date().toPython() if preset == -1 else None,
                self.last.date().toPython() if preset == -1 else None,
                preset if preset > 0 else None, preset == -2,
                mode, supplied_time(self.at.text().strip()),
                supplied_time(self.end.text().strip()) if mode == "window" and self.end.text().strip() else None,
                self.reference_id.text().strip() if mode in ("score", "reference") else "",
                self.identifier.text().strip() if custom_filters else "",
                float(self.minimum.text()) if custom_filters and self.minimum.text().strip() else None,
                float(self.maximum.text()) if custom_filters and self.maximum.text().strip() else None,
                self.custom.value() if self.tolerance.currentData() == -1 else self.tolerance.currentData(),
                self.order.currentData(),
                self.weekday.currentData() if custom_filters and self.weekday.currentData() != -1 else None,
                score_order=self.order.currentData(),
            )
            self.query.validate()
        except ValueError as error:
            self.info.setText(str(error))
            return
        self.load(0, fresh=True)

    def load(self, offset, fresh=False):
        query = self.query if fresh else self.executed_query
        as_of = self.result["selection"]["as_of"] if self.result and not fresh else None
        path = self.panel.engine.path

        def done(result, error):
            if error:
                return
            self.result, self.offset, self.executed_query = result, offset, query
            self.save_button.setEnabled(True)
            self.previous.setEnabled(offset > 0)
            self.following.setEnabled(result["next"] is not None)
            self.render()
            if fresh:
                self.views.setCurrentIndex(0)
            if fresh and not self.filters.isHidden():
                self.toggle_filters()
        self.work(lambda token: compare(path, query, offset, PAGE, as_of=as_of, cancel=token),
                  done, "Comparing permitted historical rounds…")

    def render(self):
        ref = self.result["reference"] or {}
        config = self.result["selection"]
        products, scores = [], []
        for entry in self.result["rows"]:
            row = entry["round"] or {}
            delta = entry["difference_us"]
            difference = (f'{float(seconds(delta)):+.6f}'.rstrip("0").rstrip(".") if delta else "0") if delta is not None else None
            start = short_clock(row.get("start"))
            multiplier = str(row["multiplier"]).removesuffix(".0") + "×" if row else None
            stop = short_clock(row.get("stop"))
            if stop and row["stop"][:10] != entry["date"]:
                days_later = (date.fromisoformat(row["stop"][:10]) - date.fromisoformat(entry["date"])).days
                stop += f" (+{days_later}d)"
            identity = row.get("round_id") or ("No Match" if entry["status"] == "No Match" else "Unavailable")
            status = entry["status"]
            if not row and status == "No Match" and any(entry.get("excluded", {}).values()):
                status += " · excluded evidence"
            scores.append((identity, entry["date"], start, stop, seconds(row.get("duration_us")),
                           multiplier, difference, seconds(entry["absolute_difference_us"]), status))
            products.append((
                config["reference_date"], ref.get("round_id"), short_clock(ref.get("start")), entry["date"],
                start, difference, row.get("round_id"), row.get("multiplier"), short_clock(row.get("stop"), row.get("date")),
                seconds(row.get("duration_us")), " · ".join(filter(None, (entry["status"], row.get("verification")))),
            ))
        prepare_rows(self.table, scores)
        self.table.resizeColumnsToContents()
        self.table.sync_columns()
        self.table.scrollToTop()
        self.table.horizontalScrollBar().setValue(0)
        prepare_rows(self.detail_table, products)
        for index, entry in enumerate(self.result["rows"]):
            if entry["round"]:
                if entry["status"] == "Reference round":
                    self.table.item(index, 0).setToolTip("Selected reference round")
                if entry["round"]["stop"]:
                    self.table.item(index, 3).setToolTip(entry["round"]["stop"])
                item = self.table.item(index, 5)
                font = item.font()
                font.setBold(True)
                item.setFont(font)
                item.setForeground(QtGui.QColor("#93ead3"))
        reference = f'{ref["round_id"]} · {ref["date"]} {short_clock(ref["start"])} Istanbul · {ref["multiplier"]}×' if ref else (
            f'{config["reference_date"]} at {self.executed_query.at.isoformat()} Istanbul' if
            config["target_clock_us"] is not None else config["mode"])
        tolerance = f' · ±{config["tolerance_seconds"]} s' if config["target_clock_us"] is not None else ""
        days = config["comparison_dates"]
        dates = ", ".join(days) if len(days) <= 3 else f"{len(days)} dates from {days[0]} through {days[-1]}"
        excluded = config["excluded"]
        conflicts = excluded.get("conflicting_id_or_event", 0)
        duplicates = excluded.get("duplicate_capture", 0)
        other = sum(excluded.values()) - conflicts - duplicates
        self.info.setText(f"{reference}{tolerance} · {dates} · Page {self.offset // PAGE + 1}\n"
                          f"Excluded · Duplicates {duplicates} · Conflicts {conflicts} · Unverified {other} · "
                          f"Protected dates {len(config['protected_dates'])} · Reserved sessions {config['protected_sessions']}")
        protected = ", ".join(config["protected_dates"]) or "None"
        self.info.setToolTip(", ".join(days) + f"\nProtected dates: {protected}\n" + self.result["limitations"])
        if self.views.currentIndex() == self.chart_tab:
            self.draw_chart()

    def selected(self, index):
        if self.result and 0 <= index < len(self.result["rows"]):
            return self.result["rows"][index]["round"]
        return None

    def inspect(self, index, *_):
        if row := self.selected(index):
            details(self, row)

    def compare_selected_ids(self):
        rows = sorted({item.row() for item in self.table.selectedItems()})
        ids = [row["round_id"] for index in rows if (row := self.selected(index))]
        if ids:
            self.panel.round_id_history.from_round(", ".join(ids))

    def use_selected(self):
        if row := self.selected(self.table.currentRow()):
            self.set_reference(row)

    def save(self):
        if not self.result:
            return
        filename, selected = Qt.QFileDialog.getSaveFileName(self, "Export historical round comparison",
                                                            "round-comparison.csv", "CSV (*.csv);;Excel (*.xlsx)")
        if not filename:
            return
        kind = "xlsx" if selected == "Excel (*.xlsx)" else "csv"
        target = Path(filename)
        if target.suffix.lower() != "." + kind:
            target = target.with_suffix("." + kind)
        path, query, as_of = self.panel.engine.path, self.executed_query, self.result["selection"]["as_of"]

        def write(token):
            temporary = None
            try:
                with export(path, query, kind, as_of=as_of, cancel=token) as data, NamedTemporaryFile(
                        dir=target.parent, delete=False) as stream:
                    temporary = Path(stream.name)
                    copyfileobj(data, stream)
                temporary.replace(target)
                return str(target)
            finally:
                if temporary:
                    temporary.unlink(missing_ok=True)

        self.work(write, lambda filename, error: self.info.setText(error or f"Exported {filename}"),
                  "Exporting all matching records…")

    def show_records(self, matches):
        if len(matches) == 1:
            details(self, matches[0])
        elif matches:
            ids = [row["round_id"] for row in matches]
            selected, confirmed = Qt.QInputDialog.getItem(self, "Captured rounds", "Choose a round", ids, 0, False)
            if confirmed:
                details(self, matches[ids.index(selected)])

    def draw_heatmap(self, entries):
        cells = defaultdict(list)
        for entry in entries:
            row = entry["round"]
            cells[(row["date"], row["clock_us"] // 60_000_000)].append(row)
        dates = sorted({day for day, _ in cells})
        minutes = sorted({minute for _, minute in cells})
        self.heat.clear()
        self.heat.setRowCount(len(dates))
        self.heat.setColumnCount(len(minutes) + 1)
        self.heat.setHorizontalHeaderLabels(["Istanbul date"] +
                                            [f"{minute // 60:02}:{minute % 60:02}" for minute in minutes])
        self.heat.setColumnWidth(0, 120)
        for index, day in enumerate(dates):
            self.heat.setItem(index, 0, Qt.QTableWidgetItem(day))
            for column, minute in enumerate(minutes, 1):
                if matches := cells[(day, minute)]:
                    cell = Qt.QTableWidgetItem(str(len(matches)))
                    cell.setData(QtCore.Qt.ItemDataRole.UserRole, matches)
                    cell.setToolTip("Recorded starts in this minute. Double-click to open the original rounds.")
                    cell.setBackground(QtGui.QColor.fromHsv(205, 140, min(245, 100 + 20 * len(matches))))
                    self.heat.setItem(index, column, cell)

    def heat_click(self, row, column):
        if item := self.heat.item(row, column):
            self.show_records(item.data(QtCore.Qt.ItemDataRole.UserRole) or [])

    def draw_chart(self):
        if not self.result:
            return
        title = self.chart_type.currentData()
        entries = sorted((entry for entry in self.result["rows"] if entry["round"]),
                         key=lambda entry: entry["round"]["start_us"])
        heat = title == "Date and time heatmap"
        self.plot.setVisible(not heat)
        self.heat.setVisible(heat)
        if heat:
            self.draw_heatmap(entries)
            return
        previous = self.plot.chart()
        chart = QtCharts.QChart()
        self.plot.setChart(chart)
        previous.deleteLater()
        chart.setTitle(title + " · current page")
        chart.setTheme(QtCharts.QChart.ChartTheme.ChartThemeDark)
        chart.legend().hide()
        if title == "Signed difference":
            entries = [entry for entry in entries if entry["difference_us"] is not None]
        dates = {day: i + 1 for i, day in enumerate(sorted({e["date"] for e in entries}))}
        series = QtCharts.QScatterSeries()
        series.setColor(QtGui.QColor(BLUE))
        series.setMarkerSize(10)
        index = {}
        axis_titles = {
            "Reference clock": ("Captured date", "Istanbul clock seconds"),
            "Historical multipliers": ("Captured round in time order", "Final multiplier"),
            "Signed difference": ("Captured date", "Seconds from reference clock"),
            "Start / stop timeline": ("Istanbul clock seconds", "Captured round row"),
            "Chronological rounds": ("Elapsed seconds from first shown start", "Final multiplier"),
        }
        for position, entry in enumerate(entries, 1):
            row = entry["round"]
            clock = row["clock_us"] / 1_000_000
            day = dates[entry["date"]]
            if title == "Start / stop timeline" and row["duration_us"] is not None:
                track = QtCharts.QLineSeries()
                track.append(clock, position)
                track.append(clock + row["duration_us"] / 1_000_000, position)
                chart.addSeries(track)
                track.clicked.connect(lambda _, actual=row: details(self, actual))
            point = {
                "Reference clock": (day, clock), "Historical multipliers": (position, row["multiplier"]),
                "Signed difference": (day, (entry["difference_us"] or 0) / 1_000_000),
                "Start / stop timeline": (clock, position),
                "Chronological rounds": ((row["start_us"] - entries[0]["round"]["start_us"]) / 1_000_000, row["multiplier"]),
            }[title]
            series.append(*point)
            index.setdefault(point, []).append(row)
        chart.addSeries(series)
        if title == "Reference clock" and dates and (clock := self.result["selection"]["target_clock_us"]) is not None:
            reference = QtCharts.QLineSeries()
            reference.setName("Reference clock")
            reference.setColor(QtGui.QColor("#f8b952"))
            reference.append(.8, clock / 1_000_000)
            reference.append(len(dates) + .2, clock / 1_000_000)
            chart.addSeries(reference)
        chart.createDefaultAxes()
        bottom = chart.axes(QtCore.Qt.Orientation.Horizontal)
        left = chart.axes(QtCore.Qt.Orientation.Vertical)
        if bottom and dates and title in ("Reference clock", "Signed difference"):
            chart.removeAxis(bottom[0])
            bottom[0].deleteLater()
            axis = QtCharts.QCategoryAxis()
            axis.setLabelsPosition(QtCharts.QCategoryAxis.AxisLabelsPosition.AxisLabelsPositionOnValue)
            axis.setStartValue(.5)
            for day, value in dates.items():
                axis.append(day[5:], value)
            axis.setRange(.5, len(dates) + .5)
            chart.addAxis(axis, QtCore.Qt.AlignmentFlag.AlignBottom)
            for item in chart.series():
                item.attachAxis(axis)
            bottom = [axis]
        for axes, label in zip((bottom, left), axis_titles[title]):
            for axis in axes:
                axis.setTitleText(label)
                axis.setLabelsColor(QtGui.QColor(TEXT))
        series.clicked.connect(lambda point: self.show_records(index.get((point.x(), point.y()), ())))

