"""Sortable leaderboard over the same holdout rounds as Studio replay."""

from PySide6 import QtCore, QtWidgets as Qt

from ..formula_comparison_ui import ToleranceControl
from ..formula_registry import candidate_metadata, definitions
from ..point_tolerance import tolerance_review
from ..ui_theme import card, label
from .components import NumberItem, USER_ROLE, heading, table


class Leaderboard(Qt.QWidget):
    def __init__(self, open_formula):
        super().__init__()
        self.open_formula = open_formula
        self.record, self.matched, self.candidates, self.scores = {}, ((), {}), {}, {}
        layout = Qt.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        heading(layout, "Leaderboard", "Compare experimental formulas on identical historical rounds.")
        self.archive_warning = label("", "muted")
        self.archive_warning.setWordWrap(True)
        self.archive_warning.hide()
        layout.addWidget(self.archive_warning)
        control = Qt.QHBoxLayout()
        self.archive_controls = control
        self.summary = label("Reading saved research…", "muted")
        self.summary.setWordWrap(True)
        control.addWidget(self.summary, 1)
        self.tolerance = ToleranceControl()
        self.tolerance.changed.connect(self.render)
        control.addWidget(self.tolerance)
        layout.addLayout(control)
        filters = Qt.QHBoxLayout()
        self.family = Qt.QComboBox()
        self.family.setAccessibleName("Leaderboard formula family")
        self.status_filter = Qt.QComboBox()
        self.status_filter.setAccessibleName("Leaderboard validation status")
        for field in (self.family, self.status_filter):
            field.currentIndexChanged.connect(self.render)
            filters.addWidget(field)
        filters.addStretch()
        layout.addLayout(filters)
        self.grid = table(("Formula", "Expression", "Shared n", "Within tolerance", "MAE", "RMSE",
                           "Mean relative error", "Holdout gain", "Validation", "Version", "Family",
                           "Brier (archived)", "Log loss (archived)", "Archived n"))
        self.grid.horizontalHeader().setSectionResizeMode(1, Qt.QHeaderView.ResizeMode.Stretch)
        self.grid.horizontalHeader().setSortIndicator(4, QtCore.Qt.SortOrder.AscendingOrder)
        self.grid.currentCellChanged.connect(self.inspect)
        self.grid.itemDoubleClicked.connect(lambda _: self.show_replay())
        layout.addWidget(self.grid, 1)
        detail, detail_layout = card()
        title = Qt.QHBoxLayout()
        self.detail_title = label("Formula details", "section")
        title.addWidget(self.detail_title, 1)
        self.replay = Qt.QPushButton("Inspect in replay")
        self.replay.setEnabled(False)
        self.replay.clicked.connect(self.show_replay)
        title.addWidget(self.replay)
        detail_layout.addLayout(title)
        self.expression = label()
        self.expression.setObjectName("studioExpression")
        self.expression.setWordWrap(True)
        self.expression.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        detail_layout.addWidget(self.expression)
        self.details = label("Select a formula to inspect numerical stability, baseline and holdout evidence.", "muted")
        self.details.setWordWrap(True)
        detail_layout.addWidget(self.details)
        layout.addWidget(detail)

    def add_registry_rankings(self, open_rankings):
        button = Qt.QPushButton("Archived research filters")
        button.clicked.connect(open_rankings)
        self.archive_controls.addWidget(button)

    def load(self, record, matched):
        self.record, self.matched = record or {}, matched
        self.candidates = {row["id"]: row for row in self.record.get("candidates", ())}
        registry = definitions()
        self.metadata = {key: candidate_metadata(row, self.record, registry) for key, row in self.candidates.items()}
        for field, title, values in (
            (self.family, "All families", (family for family, _ in self.metadata.values())),
            (self.status_filter, "All validation statuses", (row.get("status") or "Unavailable"
                                                              for row in self.candidates.values())),
        ):
            previous = field.currentText()
            with QtCore.QSignalBlocker(field):
                field.clear()
                field.addItems([title, *sorted(set(values))])
                field.setCurrentIndex(max(0, field.findText(previous)))
        self.render()

    def render(self):
        review = tolerance_review(self.record, matched=self.matched, by_range=False, by_date=False,
                                  **self.tolerance.settings())
        self.scores = {row["key"]: row for row in review["formulas"]}
        reference = review["baseline"].get("mae")
        evidence = len(self.record.get("validated", ()))
        counts = f'{review["shared_rounds"]:,} shared rounds · {evidence} validated in this archive'
        if reference is not None:
            counts += f" · baseline MAE {reference:.3f}×"
        self.summary.setText(counts if self.candidates else "No saved formula evaluation.")
        self.grid.setSortingEnabled(False)
        self.grid.clearContents()
        selected = self.selected()
        visible = [(key, row) for key, row in self.candidates.items()
                   if (self.family.currentIndex() <= 0 or self.family.currentText() == self.metadata[key][0])
                   and (self.status_filter.currentIndex() <= 0 or
                        self.status_filter.currentText() == (row.get("status") or "Unavailable"))]
        self.grid.setRowCount(len(visible))
        for i, (key, row) in enumerate(visible):
            metrics = self.scores[key]
            name = Qt.QTableWidgetItem(row.get("method") or key)
            name.setData(USER_ROLE, key)
            expression = Qt.QTableWidgetItem(row.get("expression", "—"))
            expression.setToolTip(expression.text())
            self.grid.setItem(i, 0, name)
            self.grid.setItem(i, 1, expression)
            for j, (field, spec) in enumerate((('rounds', ',d'), ('within_selected_pct', '.1f%'), ('mae', '.4f×'),
                                               ('rmse', '.4f×'), ('mean_relative_error_pct', '.1f%'),
                                               ('mae_gain', '+.4f×')), 2):
                value = metrics.get(field)
                display = f"{value:{spec[:-1]}}{spec[-1]}" if value is not None and spec[-1] in "%×" else (
                    f"{value:{spec}}" if value is not None else "—")
                self.grid.setItem(i, j, NumberItem(value, display))
            self.grid.setItem(i, 8, Qt.QTableWidgetItem(row.get("status") or "Unavailable"))
            family, version = self.metadata[key]
            self.grid.setItem(i, 9, Qt.QTableWidgetItem(version))
            self.grid.setItem(i, 10, Qt.QTableWidgetItem(family))
            archived = row.get("holdout", {}).get("metrics", {})
            for column, field, spec in ((11, "brier", ".5f"), (12, "log_loss", ".5f"), (13, "rounds", ",d")):
                value = archived.get(field)
                self.grid.setItem(i, column, NumberItem(value, format(value, spec) if value is not None else "—"))
        self.grid.setSortingEnabled(True)
        if visible:
            index = next((i for i in range(len(visible)) if self.grid.item(i, 0).data(USER_ROLE) == selected), 0)
            self.grid.setCurrentCell(index, 0)
        self.inspect(self.grid.currentRow())

    def selected(self):
        item = self.grid.item(self.grid.currentRow(), 0)
        return item.data(USER_ROLE) if item else None

    def show_replay(self):
        if (key := self.selected()) in self.matched[1]:
            self.open_formula(key)

    def inspect(self, index):
        key = self.selected()
        self.replay.setEnabled(key in self.matched[1])
        if key is None:
            self.detail_title.setText("Formula details")
            self.expression.clear()
            self.details.setText("Select a formula to inspect baseline and holdout evidence.")
            return
        candidate = self.candidates[key]
        self.detail_title.setText(f"{candidate.get('method') or key}  ·  {candidate.get('status') or 'Unavailable'}")
        self.expression.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.expression.setText(candidate.get("expression", ""))
        holdout = candidate.get("holdout", {})
        stability, test = holdout.get("numerical", {}), holdout.get("point_test", {})
        notes = [candidate.get("reason") or "No validation reason archived."]
        score = self.scores[key]
        if score["rounds"]:
            notes.append(f'{score["exact"]} exact · {score["near_exact"]} within 0.05× · '
                         f'{score["overestimate_pct"]:.1f}% over · {score["underestimate_pct"]:.1f}% under · '
                         f'largest error {score["max_abs_error"]:.4g}×')
            if (gain := score.get("relative_mae_gain_pct")) is not None:
                notes.append(f"Matched MAE improvement relative to baseline {gain:+.3g}%")
        if stability:
            notes.append("Constant raw output" if stability.get("constant_raw") else
                         f'{stability.get("protected_rows", 0)} protected holdout outputs')
        if (interval := test.get("ci95")) is not None:
            notes.append(f"Archived 95% gain interval {interval[0]:+.4g} to {interval[1]:+.4g}×")
        if (adjusted := test.get("p_holm")) is not None:
            notes.append(f"Holm-adjusted p {adjusted:.4g}")
        self.details.setText("\n".join(notes))
