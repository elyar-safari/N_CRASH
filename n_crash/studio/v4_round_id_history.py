"""Windows workspace for comparing exact original round IDs."""

from datetime import timedelta

from PySide6 import QtCore, QtWidgets as Qt

from ..istanbul import ClockCheck
from ..round_id_history import NOTE, SORTS, identifiers, lookup
from .components import scroll
from .v4_round_comparison import date_picker, prepare_rows, table
from .v4_widgets import choice

PAGE = 50
COLUMNS = ("Round ID", "Date", "Start time", "Stop time", "Final score")


def clock(stamp, day):
    if stamp is None:
        return None
    date_part, value = stamp.split("T")
    clock_text = value[:-6]
    return clock_text if date_part == day else date_part + " " + clock_text


def score(value):
    return str(value).removesuffix(".0") + "×" if value is not None else None


def occurrence(item):
    count = item["records"]
    return f"{count} {'record' if count == 1 else 'records'}" if count else "No permitted record"


class RoundIDHistory(Qt.QWidget):
    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.result = self.selection = None
        self.offset = 0
        outer = Qt.QVBoxLayout(self)
        body = Qt.QWidget()
        layout = Qt.QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSizeConstraint(Qt.QLayout.SizeConstraint.SetMinimumSize)
        area = scroll(body)
        area.setSizePolicy(Qt.QSizePolicy.Policy.Ignored, Qt.QSizePolicy.Policy.Ignored)
        outer.addWidget(area, 1)
        layout.addWidget(Qt.QLabel("Find original records by exact Round ID.", wordWrap=True))
        form = Qt.QFormLayout()
        form.setFieldGrowthPolicy(Qt.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(Qt.QFormLayout.RowWrapPolicy.WrapLongRows)
        layout.addLayout(form)
        self.ids = Qt.QLineEdit(placeholderText="e.g. 81000001, feed-82000002", maxLength=4000)
        form.addRow("Exact Round IDs", self.ids)
        self.ids.returnPressed.connect(self.search)
        self.range_enabled = Qt.QCheckBox("Filter by Istanbul date range")
        form.addRow(self.range_enabled)
        today = ClockCheck().read().date()
        self.first = date_picker(today - timedelta(days=7))
        self.last = date_picker(today)
        date_fields = Qt.QHBoxLayout()
        date_fields.addWidget(self.first)
        date_fields.addWidget(self.last)
        form.addRow("First and last date", date_fields)
        form.setRowVisible(date_fields, False)
        self.range_enabled.toggled.connect(lambda enabled: form.setRowVisible(date_fields, enabled))
        self.order = choice(SORTS)
        form.addRow("Sort records", self.order)
        chronological = Qt.QPushButton("Chronological comparison by start time…")
        chronological.clicked.connect(self.open_chronological)
        form.addRow(chronological)
        self.views = Qt.QTabWidget()
        layout.addWidget(self.views, 1)
        self.records = table(COLUMNS)
        self.records.setAccessibleName("Original round records")
        self.records.horizontalHeader().setSectionResizeMode(Qt.QHeaderView.ResizeMode.Stretch)
        self.records.cellDoubleClicked.connect(self.inspect)
        self.views.addTab(self.records, "Round records")
        self.counts = table(("Round ID", "Occurrences", "Known Istanbul dates"))
        self.views.addTab(self.counts, "ID counts")
        self.counts.horizontalHeader().setSectionResizeMode(Qt.QHeaderView.ResizeMode.ResizeToContents)
        self.counts.horizontalHeader().setStretchLastSection(True)

        actions = Qt.QHBoxLayout()
        outer.addLayout(actions)
        self.run = Qt.QPushButton("Search Round IDs")
        self.run.clicked.connect(self.search)
        actions.addWidget(self.run)
        self.inspect_button = Qt.QPushButton("Open record")
        self.inspect_button.clicked.connect(lambda: self.inspect(self.records.currentRow()))
        self.inspect_button.setEnabled(False)
        actions.addWidget(self.inspect_button)
        self.records.itemSelectionChanged.connect(
            lambda: self.inspect_button.setEnabled(self.records.currentRow() >= 0 and bool(self.result)))
        self.cancel_button = Qt.QPushButton("Cancel")
        self.cancel_button.clicked.connect(panel.cancel_work)
        self.cancel_button.setEnabled(False)
        actions.addWidget(self.cancel_button)
        self.back = Qt.QPushButton("Previous")
        self.back.clicked.connect(lambda: self.load(self.offset - PAGE))
        actions.addWidget(self.back)
        self.forward = Qt.QPushButton("Next")
        self.forward.clicked.connect(lambda: self.load(self.offset + PAGE))
        actions.addWidget(self.forward)
        self.back.setEnabled(False)
        self.forward.setEnabled(False)
        self.status = Qt.QLabel(NOTE, wordWrap=True)
        outer.addWidget(self.status)

    def open_chronological(self):
        clock_view = self.panel.round_comparison
        clock_view.advanced.setChecked(True)
        clock_view.mode.setCurrentIndex(clock_view.mode.findData("chronological"))
        if clock_view.filters.isHidden():
            clock_view.toggle_filters()
        self.panel.tabs.setCurrentWidget(self.panel.comparison_tab)

    def from_round(self, identifier):
        self.ids.setText(identifier)
        self.range_enabled.setChecked(False)
        self.panel.desktop.open_round_id_history()
        self.search()

    def search(self):
        value = self.ids.text()
        try:
            identifiers(value)
        except ValueError as error:
            self.status.setText(str(error))
            return
        first, last = ((self.first.date().toPython(), self.last.date().toPython())
                       if self.range_enabled.isChecked() else (None, None))
        self.load(0, (value, first, last, self.order.currentData()))

    def load(self, offset, selection=None):
        if self.panel.cancel is not None:
            self.status.setText("Wait for the active Time Research task or cancel it.")
            return
        fresh = selection is not None
        selection = selection if fresh else self.selection
        as_of = None if fresh else self.result["as_of"]
        path = self.panel.engine.path
        for button in (self.run, self.back, self.forward):
            button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.status.setText("Searching exact IDs in permitted capture records…")

        def finish():
            self.run.setEnabled(True)
            self.cancel_button.setEnabled(False)
            self.back.setEnabled(self.offset > 0)
            self.forward.setEnabled(bool(self.result) and self.result["next"] is not None)

        def done(result):
            self.result, self.selection, self.offset = result, selection, offset
            finish()
            self.records.clearSelection()
            prepare_rows(self.records, [(row["round_id"], row["date"], clock(row["start"], row["date"]),
                                         clock(row["stop"], row["date"]), score(row["multiplier"]))
                                        for row in result["rows"]])
            for index, row in enumerate(result["rows"]):
                self.records.item(index, 0).setToolTip(f'{row["round_id"]} · capture session {row["session_id"]}')
                if row["date"] is not None:
                    self.records.item(index, 1).setToolTip(row["date_basis"])
            prepare_rows(self.counts, [(item["round_id"], occurrence(item), ", ".join(item["dates"]))
                                       for item in result["ids"]])
            shown = result["ids"]
            summary = " · ".join(f'{item["round_id"]}: {occurrence(item)}' for item in shown[:3])
            if len(shown) > 3:
                summary += " · See ID counts for all IDs."
            self.status.setText(summary)
            self.inspect_button.setEnabled(False)
            if fresh:
                self.views.setCurrentIndex(0)

        def failed(message):
            finish()
            self.status.setText(message)

        self.panel.work(lambda token: lookup(path, *selection, offset, PAGE, as_of=as_of, cancel=token),
                        done, "Searching exact Round IDs…", failed=failed)

    def inspect(self, index, *_):
        if self.result is None or not 0 <= index < len(self.result["rows"]):
            return
        row = self.result["rows"][index]
        dialog = Qt.QDialog(self, windowTitle=row["round_id"])
        form = Qt.QFormLayout(dialog)
        for title, value in (
                ("Round ID", row["round_id"]), ("Capture session", str(row["session_id"])),
                ("Date basis", row["date_basis"]), ("Istanbul start", row["start"]),
                ("Istanbul stop", row["stop"]), ("Final score", score(row["multiplier"])),
                ("Original start", row["start_original"]), ("Original stop", row["stop_original"]),
                ("First seen", row["first_seen_original"]), ("Result receipt (UTC)", row["result_receipt"]),
                ("Evidence", row["evidence"]),
                ("Repeated timed capture", "Yes" if row["repeated_capture"] else "Unconfirmed")):
            label = Qt.QLabel(value or "Unavailable")
            label.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(title, label)
        close = Qt.QDialogButtonBox(Qt.QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dialog.reject)
        form.addRow(close)
        dialog.exec()

