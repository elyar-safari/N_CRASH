"""Compare individual saved formula predictions with the same round's result."""

from math import isclose

from PySide6 import QtCore, QtGui, QtWidgets as Qt

from .formula_catalog import SHORTLIST_SIZE
from .formula_comparison_ui import score_text
from .formula_forecast import METHODS
from .formula_performance import valid_point
from .istanbul import istanbul
from .research_data import utc_text
from .ui_theme import label


def round_label(identifier, timestamp):
    return f'Round {identifier.removeprefix("feed-")} · {istanbul(timestamp):%d %b %Y %H:%M:%S} Istanbul'


class TopFormulas(Qt.QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Top formulas by round")
        self.resize(890, 450)
        self.data = {}
        self.catalog = None
        self.actuals = {}
        layout = Qt.QVBoxLayout(self)
        self.summary = label("", "section")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        choices = Qt.QHBoxLayout()
        self.mode = Qt.QComboBox()
        self.mode.addItems(("Live rounds", "Historical replay"))
        self.mode.setAccessibleName("Comparison mode")
        self.mode.currentIndexChanged.connect(self.render)
        choices.addWidget(self.mode)
        self.live_rounds = Qt.QComboBox()
        self.live_rounds.addItem("Follow latest round", None)
        self.live_rounds.setAccessibleName("Captured round")
        self.live_rounds.currentIndexChanged.connect(self.render)
        choices.addWidget(self.live_rounds, 1)
        self.rounds = Qt.QComboBox()
        self.rounds.setAccessibleName("Holdout round")
        self.rounds.currentIndexChanged.connect(self.render)
        choices.addWidget(self.rounds, 1)
        self.show_all = Qt.QCheckBox("Show all")
        self.show_all.toggled.connect(self.render)
        choices.addWidget(self.show_all)
        layout.addLayout(choices)

        self.context = label("", "muted")
        self.context.setWordWrap(True)
        layout.addWidget(self.context)
        self.table = Qt.QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(("Rank", "Formula", "Predicted", "Actual", "Abs. error", "Next round"))
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(Qt.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(Qt.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.horizontalHeader().setSectionResizeMode(1, Qt.QHeaderView.ResizeMode.Stretch)
        for column, width in ((0, 58), (2, 103), (3, 96), (4, 103), (5, 118)):
            self.table.setColumnWidth(column, width)
        layout.addWidget(self.table, 1)
        buttons = Qt.QDialogButtonBox(Qt.QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.close)
        layout.addWidget(buttons)

    def update_forecast(self, data):
        self.data = data or {}
        actuals = {row.identifier: row for row in reversed(self.data.get("actual_rounds", ()))}
        if actuals != self.actuals:
            self.actuals = actuals
            selected = self.live_rounds.currentData()
            with QtCore.QSignalBlocker(self.live_rounds):
                self.live_rounds.clear()
                self.live_rounds.addItem("Follow latest round", None)
                for row in actuals.values():
                    self.live_rounds.addItem(round_label(row.identifier, utc_text(row.crash)), row.identifier)
                self.live_rounds.setCurrentIndex(max(0, self.live_rounds.findData(selected)))

        catalog = self.data.get("formula_replay")
        if catalog != self.catalog:
            self.catalog = catalog
            selected = self.rounds.currentData()
            with QtCore.QSignalBlocker(self.rounds):
                self.rounds.clear()
                for item in (catalog or {}).get("replay", ()):
                    self.rounds.addItem(round_label(item["round_id"], item["started"]), item["round_id"])
                self.rounds.setCurrentIndex(max(0, self.rounds.findData(selected)))
        self.render()

    def render(self):
        replay_mode = self.mode.currentIndex() == 1
        self.rounds.setVisible(replay_mode)
        self.live_rounds.setVisible(not replay_mode)
        self.table.setColumnHidden(5, replay_mode)
        if replay_mode:
            self.render_replay()
        else:
            self.render_live_round()

    def render_replay(self):
        index = self.rounds.currentIndex()
        if index < 0:
            self.summary.setText("No historical replay rounds")
            self.context.setText("In Research Lab → Adaptive Time, select Replay full catalog.")
            self.table.setRowCount(0)
            return
        replay = self.catalog["replay"][index]
        actual = replay["actual"]
        self.summary.setText(f'Round {replay["round_id"].removeprefix("feed-")} · Actual {score_text(actual)}')
        forecasts = {key: dict(self.catalog["formulas"][key], value=value)
                     for key, value in replay["predictions"].items()}
        self.context.setText("Historical holdout replay")
        self.fill_scores(forecasts, actual, {})

    def render_live_round(self):
        selected = self.live_rounds.currentData()
        observed = self.actuals.get(selected) if selected is not None else next(iter(self.actuals.values()), None)
        actual = observed.multiplier if observed else None
        saved = self.data.get("round_forecasts", {}).get(observed.identifier, {}) if observed else {}
        if observed:
            when = round_label(observed.identifier, utc_text(observed.crash))
            self.summary.setText(f"{when} · Actual {score_text(actual)}")
        else:
            self.summary.setText("Waiting for a verified result")
        current = self.data.get("current")
        notes = []
        if observed and not any(valid_point(formula.get("value")) for formula in saved.values()):
            notes.append("No saved pre-start predictions for this round.")
        if current:
            notes.append(f'Upcoming predictions are for round {current["round_id"].removeprefix("feed-")}.')
        self.context.setText(" ".join(notes))
        self.fill_scores(saved, actual, current["formulas"] if current else {})

    def fill_scores(self, forecasts, actual, upcoming):
        scored = []
        for key, formula in forecasts.items():
            estimate = formula.get("value")
            if valid_point(estimate):
                name, description = METHODS.get(key, (key, ""))
                scored.append((abs(estimate - actual), formula.get("name", name), key, estimate,
                               formula.get("expression", description)))
        scored.sort(key=lambda item: (item[0], item[1].casefold(), item[2]))
        entries = scored if self.show_all.isChecked() else scored[:SHORTLIST_SIZE]
        self.table.setRowCount(len(entries))
        rank, last_rank_error = 1, None
        for i, (error, name, key, predicted, description) in enumerate(entries):
            if last_rank_error is None or not isclose(error, last_rank_error, abs_tol=1e-12, rel_tol=0.):
                rank, last_rank_error = i + 1, error
            cells = (str(rank), name, score_text(predicted), score_text(actual), score_text(error),
                     score_text(upcoming.get(key, {}).get("value")))
            for col, value in enumerate(cells):
                item = Qt.QTableWidgetItem(value)
                if col != 1:
                    item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                if col in (0, 1) and rank == 1:
                    item.setForeground(QtGui.QColor("#69e6cb"))
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                item.setToolTip(description if col == 1 and description else value)
                self.table.setItem(i, col, item)

