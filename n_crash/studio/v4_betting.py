"""Retrospective betting feed exploration using the capture's stored receipts."""

from datetime import date
from math import ceil

from PySide6 import QtCharts, QtCore, QtWidgets as Qt

from ..betting_activity import activity_report
from ..istanbul import istanbul
from .components import table
from .v4_widgets import Panel, Plot, choice, export_target, fill, write_data


class BettingActivity(Panel):
    def __init__(self, desktop, cutoff):
        super().__init__(desktop, "Review stored betting feed observations before the Data Intelligence cutoff.")
        self.cutoff = cutoff
        self.receipt = None
        self.button("Load betting activity", self.load)
        self.export_button = self.button("Export betting evidence", self.export)
        self.export_button.setEnabled(False)
        self.view = choice((
            ("Stored events by Istanbul date", ("daily", "receipts")),
            ("Stored events by Istanbul hour", ("hourly", "receipts")),
            ("Daily median of raw n", ("daily", "n_median")),
            ("Daily median of raw bid", ("daily", "bid_median")),
            ("Hourly median of raw n", ("hourly", "n_median")),
            ("Hourly median of raw bid", ("hourly", "bid_median")),
            ("Distribution of raw n", ("distribution", "n")),
            ("Distribution of raw bid", ("distribution", "bid")),
        ))
        self.view.setEnabled(False)
        self.view.currentIndexChanged.connect(self.draw)
        self.form.addRow("Chart", self.view)
        self.chart = Plot("Stored betting feed observations")
        self.chart.setMinimumHeight(210)
        self.chart.setMaximumHeight(425)
        self.chart_note = Qt.QLabel(wordWrap=True)
        self.chart_note.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.fields = table(("Evidence", "Retained rows", "Interpretation"))
        self.fields.setAccessibleName("Betting activity data quality and missing coverage")
        self.fields.horizontalHeader().setStretchLastSection(True)
        self.sample = table(("Message", "Ordinal", "Session", "Istanbul receipt", "Raw n", "Raw bid",
                             "Preceding phase", "Phase message / ordinal", "Normalization", "UTC receipt", "Candidate round field",
                             "Candidate provider time (UTC)"))
        self.sample.setAccessibleName("Betting activity receipt provenance")
        self.report_tabs = Qt.QTabWidget()
        self.report_tabs.setAccessibleName("Betting activity evidence views")
        qualification = Qt.QLabel(
            "Raw n and Raw bid retain the feed field labels. Their meanings and units are unverified. "
            "Open Coverage and data quality for the qualification checks.", wordWrap=True)
        qualification.setAccessibleName("Betting qualification explanation")
        display = Qt.QWidget()
        layout = Qt.QVBoxLayout(display)
        layout.addWidget(self.chart)
        layout.addWidget(self.chart_note)
        self.report_tabs.addTab(display, "Historical observations")
        self.report_tabs.addTab(self.fields, "Coverage and data quality")
        self.report_tabs.addTab(self.sample, "Receipt sample")
        self.layout.addWidget(qualification)
        self.layout.addWidget(self.report_tabs)

    def load(self):
        limit = self.cutoff() or None
        self.submit(lambda: activity_report(self.desktop.capture, limit), self.display)

    def display(self, report):
        self.receipt = report
        count = report["target_counts"]["OnBets"]
        self.export_button.setEnabled(True)
        self.view.setEnabled(bool(count))
        self.status.setText(f"{count:,} stored OnBets events · {report['qualified_betting_feature_rows']:,} qualified model rows")
        interpretations = {"n": "Numeric feed field. Bet count is unverified.", "bid": "Numeric feed field. Amount unit is unverified.",
                           "l": "Candidate field. OnBets round semantics are unverified.", "ts": "Candidate provider timestamp field.",
                           "q": "Field presence only. Individual records are withheld.",
                           "currency": "Field presence only.", "currencyCode": "Field presence only."}
        unavailable = [(key.replace("_", " ").capitalize(), None, detail) for key, detail in report["unavailable"].items()]
        coverage = [(name, total, interpretations[name]) for name, total in report["on_bets_field_presence"].items()]
        counts = [(name, total, "Incoming SignalR events before the cutoff.") for name, total in report["target_counts"].items()]
        blockers = [(name, None, reason) for name, reason in report["qualification_blockers"].items()]
        fill(self.fields, blockers + coverage + unavailable + counts)
        self.fields.resizeRowsToContents()
        fill(self.sample, [(row["message"], row["ordinal"], row["session"], str(istanbul(row["receipt"])),
                            row["n"], row["bid"], row["preceding_phase"], row["phase_receipt"],
                            row["normalization_version"] or "Unrecorded", row["receipt"], row["candidate_round_field"],
                            row["candidate_provider_time"]) for row in report["evidence_sample"]])
        self.draw()

    def draw(self):
        if self.receipt is None:
            return
        group, field = self.view.currentData()
        report = self.receipt
        if not report["target_counts"]["OnBets"]:
            self.chart.draw([], "", "")
            self.chart_note.setText("No stored OnBets events before this cutoff.")
            return
        if group == "distribution":
            distribution = report["signal_distributions"][field]
            rows = distribution["bins"]
            coordinates = [boundary for item in rows for boundary in (item["from"], item["to"])]
            counts = [item["count"] for item in rows for _ in range(2)]
            self.plot([(f"Raw {field} distribution", coordinates, counts)],
                      f"Raw {field}", "Stored observations", counts=True)
            self.chart_note.setText(f"Central 5th to 95th percentile bins. Below {distribution.get('below_bins', 0):,}"
                                    f" · Above {distribution.get('above_bins', 0):,}."
                                    if rows else "No usable numeric observations for this field.")
            return

        label, ticks = "Istanbul hour", ()
        if group == "daily":
            label = "Istanbul date"
            values = {date.fromisoformat(row["date"]).toordinal(): row[field] for row in report[group]}
            coordinates = sorted(values)
            if coordinates:
                marks = sorted({coordinates[0], coordinates[-1], *(coordinates[len(coordinates) * step // 5]
                                                                  for step in range(1, 5))})
                ticks = [(point, date.fromordinal(point).isoformat()) for point in marks]
        else:
            values = {row["hour"]: row[field] for row in report[group]}
            coordinates = list(range(24))
        # Break lines across missing dates rather than depicting an invented observation.
        if group == "daily":
            coordinates = sorted(set(coordinates) | {right - 1 for left, right in zip(coordinates, coordinates[1:])
                                                      if right - left > 1})
        unit = "Stored events" if field == "receipts" else f"Raw {field.split('_')[0]} median"
        measured = [values.get(point) for point in coordinates]
        self.plot([(unit, coordinates, measured)], label, unit, x_ticks=ticks, counts=field == "receipts",
                  hourly=group == "hourly")
        note = ("Counts are stored events. Repeated values are retained as separate receipts." if field == "receipts" else
                "The median describes the selected feed field. Its betting unit is unverified.")
        self.chart_note.setText(note if any(value is not None for value in measured) else
                                "No usable numeric observations for this field.")

    def plot(self, series, x_label, y_label, *, x_ticks=(), counts=False, hourly=False):
        self.chart.draw(series, x_label, y_label, x_ticks=x_ticks)
        for line in self.chart.figure.series():
            line.setPointsVisible(True)
        for axis in self.chart.figure.axes(QtCore.Qt.Orientation.Vertical):
            if counts:
                axis.setTickType(QtCharts.QValueAxis.TickType.TicksDynamic)
                axis.setTickAnchor(0)
                axis.setTickInterval(max(1, ceil((axis.max() - axis.min()) / 5)))
                axis.setLabelFormat("%d")
        for axis in self.chart.figure.axes(QtCore.Qt.Orientation.Horizontal):
            if hourly:
                axis.setRange(0, 23)
                axis.setTickType(QtCharts.QValueAxis.TickType.TicksDynamic)
                axis.setTickAnchor(0)
                axis.setTickInterval(3)
                axis.setLabelFormat("%d")

    def export(self):
        if self.receipt is None:
            return
        path = export_target(self, "Export betting activity evidence", "betting-activity.json", "JSON (*.json)")
        if path:
            report = self.receipt
            self.submit(lambda: write_data(path, report), lambda _: self.status.setText("Betting evidence exported."))
