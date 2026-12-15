"""Date filtering, chart and evidence inspection for Data Intelligence."""

from datetime import date
from math import ceil

from PySide6 import QtCore, QtWidgets as Qt

from ..quality_timeline import select_dates
from .components import table
from .v4_widgets import Plot, choice, fill, number, replace_choices


def caption(key):
    return key.replace("_", " ").capitalize()


class QualityTimeline(Qt.QWidget):
    def __init__(self):
        super().__init__()
        self.timeline = None
        self.view = None
        self.dates = (Qt.QDateEdit(calendarPopup=True), Qt.QDateEdit(calendarPopup=True))
        self.metric = choice(())
        self.status = Qt.QLabel(wordWrap=True)
        self.chart = Plot("Development quality timeline")
        self.days = table(("Istanbul date", "Verified", "Incomplete", "Duplicates", "Invalid", "Quarantined features",
                           "Timestamp findings", "Gaps started", "Session interruptions"))
        self.days.setSelectionBehavior(Qt.QAbstractItemView.SelectionBehavior.SelectRows)
        self.days.setMinimumHeight(160)
        self.page = number(1, 1, 1)
        self.evidence = table(("Type", "Finding or boundary", "Round or feature", "Session", "Observed / gap start",
                               "Expected digest / gap end"))
        self.evidence.setMinimumHeight(135)
        layout = Qt.QVBoxLayout(self)
        controls = Qt.QFormLayout()
        for field, widget in zip(("From (Istanbul date)", "Through (Istanbul date)", "Chart metric"),
                                 (*self.dates, self.metric), strict=True):
            controls.addRow(field, widget)
            widget.setAccessibleName(field)
        apply = Qt.QPushButton("Apply dates")
        apply.clicked.connect(self.refresh)
        controls.addRow(apply)
        layout.addLayout(controls)
        layout.addWidget(self.status)
        layout.addWidget(self.chart)
        layout.addWidget(self.days)
        paging = Qt.QFormLayout()
        paging.addRow("Selected day's evidence page", self.page)
        layout.addLayout(paging)
        layout.addWidget(self.evidence)
        self.metric.currentIndexChanged.connect(self.draw)
        self.days.itemSelectionChanged.connect(lambda: self.show_evidence(reset=True))
        self.page.valueChanged.connect(self.show_evidence)

    def load(self, timeline):
        self.timeline = timeline
        days = timeline["days"]
        earliest, latest = ((days[0]["date"], days[-1]["date"]) if days else
                            (timeline["exclusive_cutoff"][:10],) * 2)
        lo, hi = (QtCore.QDate.fromString(value, "yyyy-MM-dd") for value in (earliest, latest))
        for control, value in zip(self.dates, (lo, hi), strict=True):
            control.setDateRange(lo, hi)
            control.setDate(value)
        replace_choices(self.metric, [(caption(field), field) for field in timeline["columns"]])
        self.refresh()

    def refresh(self):
        if self.timeline is None:
            return
        selected = [control.date().toString("yyyy-MM-dd") for control in self.dates]
        try:
            self.view = select_dates(self.timeline, *selected)
        except ValueError as error:
            self.status.setText(str(error))
            return
        keys = ("verified", "incomplete", "duplicate", "invalid", "quarantined_features", "timestamp_findings",
                "gaps_started", "session_interruptions")
        with QtCore.QSignalBlocker(self.days):
            fill(self.days, [(item["date"], *(item[key] for key in keys)) for item in self.view["days"]])
            if self.days.rowCount():
                self.days.selectRow(0)
        self.show_evidence(reset=True)
        self.draw()

    def draw(self):
        if self.view is None or (metric := self.metric.currentData()) is None:
            return
        begin, end = (date.fromisoformat(value).toordinal() for value in self.view["dates"])
        width = max(1, ceil((end - begin + 1) / 366))
        starts = list(range(begin, end + 1, width))
        values = [0] * len(starts)
        for item in self.view["days"]:
            ordinal = date.fromisoformat(item["date"]).toordinal()
            values[(ordinal - begin) // width] += item[metric]
        marks = sorted({0, len(starts) - 1, *(len(starts) * step // 5 for step in range(1, 5))})
        ticks = [(starts[slot], date.fromordinal(starts[slot]).isoformat()) for slot in marks]
        self.chart.draw([(caption(metric), starts, values)], "Istanbul date", "Count", x_ticks=ticks)
        scope = "Daily counts" if width == 1 else f"Counts per {width}-day bin"
        self.status.setText(f"{scope} · {sum(values):,} {caption(metric).lower()} · Select a day to inspect its evidence.")

    def show_evidence(self, _page=None, *, reset=False):
        row = self.days.currentRow()
        groups = self.view["evidence"] if self.view else {}
        items = groups.get(self.days.item(row, 0).text(), ()) if 0 <= row < self.days.rowCount() else ()
        with QtCore.QSignalBlocker(self.page):
            self.page.setMaximum(max(1, ceil(len(items) / 100)))
            if reset:
                self.page.setValue(1)
        offset = (self.page.value() - 1) * 100
        fill(self.evidence, [(caption(event["kind"]), event.get("reason") or ", ".join(event.get("reasons", ()))
                              or f"{event.get('seconds', 0):g} seconds",
                              event.get("identifier") or event.get("round") or
                              f"{event.get('previous', '')} → {event.get('current', '')}",
                              event.get("session"), event.get("first_seen") or event.get("observed") or event.get("start"),
                              event.get("expected_input_digest") or event.get("end"))
                             for event in items[offset:offset + 100]])
