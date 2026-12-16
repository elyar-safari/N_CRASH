"""Round History date and time window controls."""

from datetime import datetime, timedelta

from PySide6 import QtCore, QtWidgets as Qt

from ..istanbul import ClockCheck
from ..round_comparison import seconds
from ..round_explorer import NOTE, QUICK, SORTS, history
from .components import scroll
from .v4_round_comparison import date_picker, prepare_rows, table
from .v4_round_id_history import clock, score
from .v4_widgets import choice

COLUMNS = ("Round ID", "Date", "Start time", "Stop time", "Duration", "Final score")
ORDER_LABELS = {"id": ("Highest first", "Lowest first"),
                "duration": ("Longest first", "Shortest first"),
                "score": ("Highest first", "Lowest first")}


def editor(value, label):
    date = date_picker(value.date())
    time = Qt.QTimeEdit(QtCore.QTime(value.time()), displayFormat="HH:mm:ss.zzz")
    date.setAccessibleName(f"{label} date")
    time.setAccessibleName(f"{label} time (Istanbul)")
    return date, time


def write_clock(fields, value):
    date, time = fields
    with QtCore.QSignalBlocker(date), QtCore.QSignalBlocker(time):
        date.setDate(QtCore.QDate(value.date()))
        time.setTime(QtCore.QTime(value.time()))


def read_clock(fields):
    date, time = fields
    return datetime.combine(date.date().toPython(), time.time().toPython())


class RoundExplorer(Qt.QWidget):
    def __init__(self, desktop):
        super().__init__()
        self.desktop = desktop
        self.result = self.applied = None
        self.pending = False
        self.order, self.descending = "start", True
        outer = Qt.QVBoxLayout(self)
        ordering = Qt.QHBoxLayout()
        outer.addLayout(ordering)
        self.filter_toggle = Qt.QPushButton("Show filters", checkable=True)
        self.filter_toggle.toggled.connect(self.set_filters_visible)
        ordering.addWidget(self.filter_toggle)
        body = Qt.QWidget()
        layout = Qt.QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSizeConstraint(Qt.QLayout.SizeConstraint.SetMinimumSize)
        area = scroll(body)
        area.setSizePolicy(Qt.QSizePolicy.Policy.Ignored, Qt.QSizePolicy.Policy.Ignored)
        outer.addWidget(area, 1)
        self.filters = Qt.QWidget()
        form = Qt.QFormLayout(self.filters)
        form.setContentsMargins(0, 0, 0, 0)
        form.setRowWrapPolicy(Qt.QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(Qt.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        layout.addWidget(self.filters)
        self.filters.hide()
        now = ClockCheck().read().replace(tzinfo=None)
        self.first = editor(now - timedelta(days=1), "Start")
        self.last = editor(now, "End")
        headings = Qt.QHBoxLayout()
        headings.addWidget(Qt.QLabel("Date"), 1)
        headings.addWidget(Qt.QLabel("Time (24-hour)"), 1)
        form.addRow("", headings)
        for title, (date, time) in (("From (Istanbul)", self.first), ("To (exclusive)", self.last)):
            fields = Qt.QHBoxLayout()
            fields.addWidget(date, 1)
            fields.addWidget(time, 1)
            label = Qt.QLabel(title)
            label.setBuddy(date)
            form.addRow(label, fields)
        self.quick = choice((("Custom window", ""), *((title, key) for key, title in QUICK.items())))
        self.quick.activated.connect(lambda _: self.apply())
        form.addRow("Quick window", self.quick)
        self.identifier = Qt.QLineEdit(placeholderText="Original ID or ID digits", maxLength=21)
        self.partial = Qt.QCheckBox("Partial ID")
        ids = Qt.QHBoxLayout()
        ids.addWidget(self.identifier, 1)
        ids.addWidget(self.partial)
        form.addRow("Round ID", ids)
        self.id_state = choice((("All IDs", "all"), ("Missing IDs", "missing"), ("Duplicate IDs", "duplicate")))
        form.addRow("ID quality", self.id_state)
        self.minimum = Qt.QLineEdit(placeholderText="Any minimum")
        self.maximum = Qt.QLineEdit(placeholderText="Any maximum")
        scores = Qt.QHBoxLayout()
        scores.addWidget(self.minimum)
        scores.addWidget(self.maximum)
        form.addRow("Multiplier range", scores)
        self.sort_field = choice(zip(COLUMNS, SORTS, strict=True))
        self.sort_direction = choice((("Newest first", True), ("Oldest first", False)))
        self.sort_field.setAccessibleName("Sort by")
        self.sort_direction.setAccessibleName("Order")
        self.sort_field.activated.connect(lambda _: self.select_sort(self.sort_field.currentData(), self.descending))
        self.sort_direction.activated.connect(lambda _: self.select_sort(self.order, self.sort_direction.currentData()))
        sort_label = Qt.QLabel("Sort by")
        sort_label.setBuddy(self.sort_field)
        ordering.addWidget(sort_label)
        ordering.addWidget(self.sort_field, 1)
        order_label = Qt.QLabel("Order")
        order_label.setBuddy(self.sort_direction)
        ordering.addWidget(order_label)
        ordering.addWidget(self.sort_direction, 1)
        for date, time in (self.first, self.last):
            date.dateChanged.connect(lambda _: self.quick.setCurrentIndex(0))
            time.timeChanged.connect(lambda _: self.quick.setCurrentIndex(0))
        self.records = table(COLUMNS)
        self.records.setAccessibleName("Historical rounds")
        header = self.records.horizontalHeader()
        header.setSectionResizeMode(Qt.QHeaderView.ResizeMode.Stretch)
        header.setSortIndicatorShown(True)
        self.show_sort(self.order, self.descending)
        header.sectionClicked.connect(self.sort_by)
        layout.addWidget(self.records, 1)
        self.records.cellDoubleClicked.connect(self.inspect)
        row_actions = Qt.QHBoxLayout()
        layout.addLayout(row_actions)
        self.button("Open record", lambda: self.inspect(self.records.currentRow()), row_actions)
        self.use_button = self.button("Use selected as reference", self.use_reference, row_actions)
        row_actions.addStretch()
        self.previous = self.button("Previous page", lambda: self.page(-1), row_actions)
        self.next = self.button("Next page", lambda: self.page(1), row_actions)
        self.previous.setEnabled(False)
        self.next.setEnabled(False)
        self.controls = [self.filters, self.sort_field, self.sort_direction, self.use_button]
        actions = Qt.QGridLayout()
        outer.addLayout(actions)
        for column, (label, handler) in enumerate((
                ("Apply", self.apply), ("Clear filters", self.reset), ("Refresh", self.apply),
                ("Previous window", lambda: self.shift(-1)), ("Next window", lambda: self.shift(1)),
                ("Cancel", self.desktop.time_research.cancel_work))):
            button = Qt.QPushButton(label)
            button.clicked.connect(handler)
            actions.addWidget(button, column // 3, column % 3)
            if column != 5:
                self.controls.append(button)
            if column == 0:
                self.apply_button = button
            elif column == 5:
                self.cancel_button = button
        self.cancel_button.setEnabled(False)
        self.status = Qt.QLabel(NOTE, wordWrap=True)
        outer.addWidget(self.status)
        for date, time in (self.first, self.last):
            date.dateChanged.connect(self.changed)
            time.timeChanged.connect(self.changed)
        for field in (self.minimum, self.maximum, self.identifier):
            field.textChanged.connect(self.changed)
        self.id_state.currentIndexChanged.connect(self.changed)
        self.quick.currentIndexChanged.connect(self.changed)
        self.partial.toggled.connect(self.changed)

    def changed(self):
        self.pending = True
        for button in (self.previous, self.next, self.use_button):
            button.setEnabled(False)
        self.status.setText("Filters changed. Select Apply to update the displayed rounds.")

    def button(self, label, handler, layout):
        button = Qt.QPushButton(label)
        button.clicked.connect(handler)
        layout.addWidget(button)
        return button

    def set_filters_visible(self, visible):
        self.filters.setVisible(visible)
        self.filter_toggle.setText("Hide filters" if visible else "Show filters")

    def refresh(self):
        if self.result is None and not self.pending and self.desktop.time_research.cancel is None:
            self.apply()

    def apply(self):
        try:
            parameters = {"start": read_clock(self.first).isoformat(), "end": read_clock(self.last).isoformat(),
                          "quick": self.quick.currentData(), "identifier": self.identifier.text(),
                          "partial": self.partial.isChecked(), "id_state": self.id_state.currentData(),
                          "minimum": float(self.minimum.text()) if self.minimum.text().strip() else None,
                          "maximum": float(self.maximum.text()) if self.maximum.text().strip() else None,
                          "order": self.order, "descending": self.descending}
        except ValueError:
            self.status.setText("Enter numeric minimum and maximum multipliers.")
            return
        self.load(parameters)

    def reset(self):
        for field in (self.identifier, self.minimum, self.maximum):
            field.clear()
        self.partial.setChecked(False)
        self.id_state.setCurrentIndex(0)
        self.quick.setCurrentIndex(self.quick.findData("24h"))
        self.show_sort("start", True)
        self.apply()

    def shift(self, direction):
        start, end = read_clock(self.first), read_clock(self.last)
        if start >= end:
            self.status.setText("Choose an increasing time window before shifting it.")
            return
        step = (end - start) * direction
        write_clock(self.first, start + step)
        write_clock(self.last, end + step)
        self.quick.setCurrentIndex(0)
        self.apply()

    def page(self, delta):
        if self.result is not None and not self.pending:
            self.load(self.applied, self.result["page"] + delta, self.result["as_of"])

    def sort_by(self, column):
        order = SORTS[column]
        descending = not self.descending if self.order == order else order != "id"
        self.select_sort(order, descending)

    def show_sort(self, order, descending):
        self.order, self.descending = order, descending
        self.sort_field.setCurrentIndex(self.sort_field.findData(order))
        for index, label in enumerate(ORDER_LABELS.get(order, ("Newest first", "Oldest first"))):
            self.sort_direction.setItemText(index, label)
        self.sort_direction.setCurrentIndex(self.sort_direction.findData(descending))
        direction = QtCore.Qt.SortOrder.DescendingOrder if descending else QtCore.Qt.SortOrder.AscendingOrder
        self.records.horizontalHeader().setSortIndicator(SORTS.index(order), direction)

    def select_sort(self, order, descending):
        if self.desktop.time_research.cancel is not None:
            self.show_sort(self.order, self.descending)
            self.status.setText("Wait for the current historical query or cancel it.")
            return
        self.show_sort(order, descending)
        if self.result is not None and not self.pending:
            self.load(dict(self.applied, order=order, descending=descending), 0, self.result["as_of"])

    def load(self, parameters, page=0, snapshot=None):
        panel = self.desktop.time_research
        if panel.cancel is not None:
            self.status.setText("Wait for the current historical query or cancel it.")
            return
        for control in self.controls:
            control.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.previous.setEnabled(False)
        self.next.setEnabled(False)
        self.status.setText("Reading verified game-event starts…")

        def finish():
            for control in self.controls:
                control.setEnabled(True)
            self.cancel_button.setEnabled(False)
            active = self.result is not None and not self.pending
            self.use_button.setEnabled(active)
            self.previous.setEnabled(active and self.result["page"] > 0)
            self.next.setEnabled(active and self.result["next"] is not None)

        def done(result):
            self.result, self.applied = result, parameters
            self.pending = False
            self.show_sort(parameters["order"], parameters["descending"])
            for fields, value in ((self.first, result["first"]), (self.last, result["last"])):
                write_clock(fields, datetime.fromisoformat(value))
            prepare_rows(self.records, [(row["round_id"], row["date"], clock(row["start"], row["date"]),
                                         clock(row["stop"], row["date"]), seconds(row["duration_us"]),
                                         score(row["multiplier"])) for row in result["rows"]])
            self.records.scrollToTop()
            for i, row in enumerate(result["rows"]):
                if row.get("repeated_id"):
                    self.records.item(i, 0).setToolTip(f"Repeated ID · capture session {row['session_id']}")
            finish()
            count = len(result["rows"])
            first, last = result["first"].replace("T", " "), result["last"].replace("T", " ")
            message = (f"Page {result['page']+1} · {count} {'row' if count == 1 else 'rows'}"
                       if count else result.get("empty_reason", "No Match"))
            if result.get("repeated_ids_on_page"):
                message += f" · {result['repeated_ids_on_page']} rows with repeated IDs, shown separately"
            if result.get("protected_window") or result.get("protected_sessions"):
                message += " · Protected cohorts excluded"
            self.status.setText(f"{first} to {last} Istanbul · end excluded · {message}")

        def failed(error):
            if self.applied is not None:
                self.show_sort(self.applied["order"], self.applied["descending"])
            finish()
            self.status.setText(error)

        panel.work(lambda token: history(self.desktop.capture, **parameters, page=page, as_of=snapshot, cancel=token),
                   done, "Reading Round History…", failed=failed)

    def row(self, index):
        return self.result["rows"][index] if self.result is not None and 0 <= index < len(self.result["rows"]) else None

    def use_reference(self):
        row = self.row(self.records.currentRow())
        if self.pending or row is None or row["multiplier"] is None:
            self.status.setText("Select a completed round with a verified start and final score.")
            return
        self.desktop.time_research.round_comparison.set_reference(row)
        self.desktop.open_round_comparison()

    def inspect(self, index, *_):
        if (row := self.row(index)) is None:
            return
        dialog = Qt.QDialog(self, windowTitle=row["round_id"] or "Historical round")
        form = Qt.QFormLayout(dialog)
        for title, field in (("Round ID","round_id"), ("Istanbul start","start"), ("Istanbul stop","stop"),
                             ("Original start event","start_original"), ("Stored stop event","stop_original"),
                             ("Collector start receipt (UTC)","start_receipt"), ("Collector result receipt (UTC)","result_receipt"),
                             ("Stored first seen","first_seen_original"), ("Evidence source","evidence"), ("Capture session","session_id"),
                             ("Occurrence ID","occurrence_id"), ("Observation status","observation_status"),
                             ("Source connection","source_connection")):
            value = row[field]
            label = Qt.QLabel(str(value) if value is not None else "Unavailable")
            label.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(title, label)
        form.addRow("Final score", Qt.QLabel(score(row["multiplier"]) or "Unavailable"))
        close = Qt.QDialogButtonBox(Qt.QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dialog.reject)
        form.addRow(close)
        dialog.exec()

