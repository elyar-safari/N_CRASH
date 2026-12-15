"""Read-only Mathematics workspace for the fixed Round ID study."""

from datetime import date
import json
import sqlite3
from threading import Event

import numpy as np
from PySide6 import QtCore, QtWidgets as Qt

from ..research_control import ResearchCancelled
from ..round_id_research import BANDS, EDGES, local, parse_id, run
from .v4_round_comparison import date_picker, prepare_rows, table
from .v4_widgets import Panel, choice, export_target, write_data

PAGE = 75
VIEWS = ("ID structure", "ID distribution", "ID vs multiplier", "Digits and suffixes", "Sequential patterns",
         "Cross-date analysis", "Predictive results", "Held-out verification")


class RoundIDResearch(Panel):
    def __init__(self, desktop):
        super().__init__(desktop, "Development-only Round ID experiment with fixed chronological partitions.")
        self.result_value = None
        self.observations = self.filtered = ()
        self.offset = 0
        self.token = None
        self.execute = self.button("Run fixed experiment", self.start)
        self.stop = self.button("Cancel", self.cancel)
        self.ai = self.button("Prepare Codex aggregate preview", self.prepare_review)
        self.save = self.button("Export research results", self.export)
        for button in (self.stop, self.ai, self.save):
            button.setEnabled(False)
        self.tabs = Qt.QTabWidget()
        self.layout.addWidget(self.tabs, 1)
        self.pages = {}
        for name in VIEWS:
            output = Qt.QPlainTextEdit(readOnly=True, undoRedoEnabled=False)
            output.setAccessibleName(name)
            self.pages[name] = output
            self.tabs.addTab(output, name)

        records = Qt.QWidget()
        self.tabs.addTab(records, "Historical records")
        layout = Qt.QVBoxLayout(records)
        form = Qt.QFormLayout()
        form.setRowWrapPolicy(Qt.QFormLayout.RowWrapPolicy.WrapLongRows)
        layout.addLayout(form)
        self.first, self.last = date_picker(date(2026, 11, 19)), date_picker(date(2026, 11, 27))
        self.low, self.high = Qt.QLineEdit(placeholderText="Any minimum ID"), Qt.QLineEdit(placeholderText="Any maximum ID")
        self.start_clock = Qt.QTimeEdit(QtCore.QTime(0,0), displayFormat="HH:mm")
        self.end_clock = Qt.QTimeEdit(QtCore.QTime(23,59), displayFormat="HH:mm")
        for title, first, last in (("Istanbul dates", self.first, self.last), ("Round ID range", self.low, self.high),
                                   ("Istanbul hours", self.start_clock, self.end_clock)):
            pair = Qt.QHBoxLayout()
            pair.addWidget(first)
            pair.addWidget(last)
            form.addRow(title, pair)
        self.band = choice([("All multiplier bands", -1), *((name, i) for i, name in enumerate(BANDS))])
        form.addRow("Multiplier band", self.band)
        actions = Qt.QHBoxLayout()
        layout.addLayout(actions)
        self.button("Apply record filters", self.apply_filters, actions)
        self.previous = self.button("Previous", lambda: self.page(-PAGE), actions)
        self.next = self.button("Next", lambda: self.page(PAGE), actions)
        self.count = Qt.QLabel("Filters apply to the records table only.")
        layout.addWidget(self.count)
        self.rows = table(("Original Round ID", "Istanbul date", "Actual start", "Final score", "Prefix", "Suffix", "Digits"))
        layout.addWidget(self.rows, 1)
        self.previous.setEnabled(False)
        self.next.setEnabled(False)

    def refresh(self):
        if self.result_value is None and self.token is None:
            self.status.setText("Select Run fixed experiment to evaluate the frozen development dataset.")

    def start(self):
        if self.token is not None:
            return
        token = self.token = Event()
        self.execute.setEnabled(False)
        self.stop.setEnabled(True)

        def work():
            try:
                return run(self.desktop.capture, self.desktop.research, token), ""
            except (OSError, ValueError, RuntimeError, ResearchCancelled, sqlite3.Error) as error:
                return None, "Research cancelled." if token.is_set() else str(error)

        def complete(response):
            self.token = None
            self.execute.setEnabled(True)
            self.stop.setEnabled(False)
            result, message = response
            if result is None:
                self.status.setText(message)
                return
            self.result_value, self.observations = result
            self.ai.setEnabled(True)
            self.save.setEnabled(True)
            self.render_summary()
            self.apply_filters()
            self.status.setText(f'{self.result_value["classification"]} · {self.result_value["formula_lab"]}')

        if not self.submit(work, complete, message="Running the fixed development experiment…"):
            complete((None, self.status.text()))

    def cancel(self):
        if self.token is not None:
            self.token.set()

    def render_summary(self):
        result = self.result_value
        study = result["structure"]
        groups = {
            "ID structure": {"snapshot": result["dataset"], "timing": study["timing"], "raw": result["raw"],
                             "lengths": study["lengths"], "id_min": study["id_min"], "id_max": study["id_max"],
                             "classification": result["classification"]},
            "ID distribution": {key: study[key] for key in ("prefixes", "suffix_1", "suffix_2", "hours")},
            "ID vs multiplier": {"bands": dict(zip(BANDS, study["bands"])),
                                 "adjusted_associations": result["associations"]},
            "Digits and suffixes": {key: study[key] for key in ("digit_frequency", "position_frequency", "suffix_1", "suffix_2")},
            "Sequential patterns": {key: study[key] for key in (
                "same_day_session_pairs", "unit_steps", "larger_steps", "decreases", "median_positive_gap",
                "time_gap_spearman", "day_boundaries", "day_boundary_decreases", "session_boundaries",
                "session_boundary_decreases")},
            "Cross-date analysis": study["days"],
            "Predictive results": {key: {name: value for name, value in row.items() if name in ("status", "metrics", "settings")}
                                   for key, row in result["models"].items()},
            "Held-out verification": {key: {name: value for name, value in row.items() if name != "metrics"}
                                      for key, row in result["models"].items()},
        }
        for name, value in groups.items():
            self.pages[name].setPlainText(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False))

    def apply_filters(self):
        try:
            bounds = [parse_id(f"feed-{value}" if value.isdigit() else value)[1] if value else None
                      for value in (self.low.text().strip(), self.high.text().strip())]
            if any(field.text().strip() and number is None for field, number in zip((self.low, self.high), bounds)):
                raise ValueError("Enter original numeric Round IDs.")
            if all(number is not None for number in bounds) and bounds[0] > bounds[1]:
                raise ValueError("The maximum ID must be at least the minimum ID.")
            first, last = (field.date().toPython() for field in (self.first, self.last))
            if first > last:
                raise ValueError("Choose an increasing date range.")
        except ValueError as error:
            self.count.setText(str(error))
            return
        left, right = (field.time().hour() * 60 + field.time().minute() for field in (self.start_clock, self.end_clock))
        band = self.band.currentData()
        selected = []
        for row in self.observations:
            stamp, number = local(row.start), parse_id(row.identifier)[1]
            minute = stamp.hour * 60 + stamp.minute
            inside = left <= minute <= right if left <= right else minute >= left or minute <= right
            if (first <= stamp.date() <= last and inside and (bounds[0] is None or number >= bounds[0])
                    and (bounds[1] is None or number <= bounds[1]) and (band < 0 or np.digitize(row.multiplier, EDGES) == band)):
                selected.append(row)
        self.filtered, self.offset = selected, 0
        self.page(0)

    def page(self, shift):
        self.offset = max(0, self.offset + shift)
        self.previous.setEnabled(self.offset > 0)
        self.next.setEnabled(self.offset + PAGE < len(self.filtered))
        self.count.setText(f"{len(self.filtered):,} historical records · page {self.offset // PAGE + 1} · fixed study unchanged")
        records = []
        for row in self.filtered[self.offset:self.offset + PAGE]:
            stamp = local(row.start)
            digits = row.identifier[5:]
            records.append((row.identifier, stamp.date().isoformat(), stamp.time().isoformat(timespec="milliseconds"),
                            f"{row.multiplier}×", digits[:2], digits[-2:], len(digits)))
        prepare_rows(self.rows, records)

    def prepare_review(self):
        if self.result_value is None:
            return
        workspace = self.desktop.ai
        self.desktop.window.open_page("AI Assistant")
        workspace.setCurrentIndex(0)
        workspace.research(load_archive=False).prepare_round_id(self.result_value)

    def export(self):
        target = export_target(self, "Export research results", "ROUND_ID_RESEARCH_RESULTS.json", "JSON (*.json)")
        if target:
            self.submit(lambda: write_data(target, self.result_value), lambda _: self.status.setText("Research results exported."))

