"""Desktop view for historical formula estimates and observed comparisons."""

from PySide6 import QtCore, QtWidgets as Qt

from .formula_comparison_ui import score_text
from .formula_forecast import CONSENSUS, DAY_SECONDS, METHODS, MINIMUM, MINUTE_FORMULA
from .formula_performance import CLOSEST_WINDOW, PERFORMANCE_LIMIT, compare_forecast_pair, valid_point
from .formula_performance_ui import FormulaPerformance
from .formula_shortlist_ui import TopFormulas
from .high_threshold import THRESHOLD as HIGH_MULTIPLIER
from .istanbul import istanbul
from .research_data import utc_text
from .ui_theme import card, label

AUTOMATIC = "automatic"
AUTOMATIC_LABEL = "Best live formula (auto)"
COMPARISON_LABELS = {"istanbul": "Istanbul-time", "auto": "Best live (auto)", "ties": "Tie"}


def multiplier(value):
    return "—" if value is None else f"{value:.2f}×"


def clock_range(time, radius):
    if radius >= DAY_SECONDS // 2:
        return "00:00:00–23:59:59 Istanbul (all day)"
    center = QtCore.QTime.fromString(time, "HH:mm:ss")
    start = center.addSecs(-radius).toString("HH:mm:ss")
    end = center.addSecs(radius).toString("HH:mm:ss")
    wrap = " (across midnight)" if start > end else ""
    return f"{start}–{end} Istanbul{wrap}"


class ForecastView(Qt.QWidget):
    def __init__(self):
        super().__init__()
        self.data = None
        self.method_labels = {AUTOMATIC: AUTOMATIC_LABEL}
        self.performance_dialog = None
        self.shortlist_dialog = None
        self.clock_display_rows = None
        self.live_table_rows = None
        self.comparison_row = None
        layout = Qt.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        lead, lead_layout = card("lead")
        self.caption = label("Historical preview", "section")
        self.caption.setWordWrap(True)
        lead_layout.addWidget(self.caption)
        self.method = Qt.QComboBox()
        self.method.setAccessibleName("Forecast formula")
        self.method.addItem(AUTOMATIC_LABEL, AUTOMATIC)
        for key, (name, _) in METHODS.items():
            self.method.addItem(name, key)
            self.method_labels[key] = name
        self.method.currentIndexChanged.connect(self.render)
        lead_layout.addWidget(self.method)
        self.selection_detail = label("", "muted")
        self.selection_detail.setWordWrap(True)
        self.selection_detail.hide()
        lead_layout.addWidget(self.selection_detail)
        self.estimate = label("—", "forecast")
        lead_layout.addWidget(self.estimate)
        self.timing = label("Waiting for verified round data.", "muted")
        self.timing.setWordWrap(True)
        lead_layout.addWidget(self.timing)
        self.high_next = label("", "muted")
        self.high_next.setWordWrap(True)
        lead_layout.addWidget(self.high_next)
        self.closest_ranking = Qt.QPushButton(f"Closest in last {CLOSEST_WINDOW} rounds")
        self.closest_ranking.setEnabled(False)
        self.closest_ranking.clicked.connect(lambda: self.show_performance(show_closest=True))
        lead_layout.addWidget(self.closest_ranking, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)

        live_card, live_layout = card()
        live_layout.addWidget(label("Live scores", "section"))
        self.latest_comparison = label("Waiting for a verified result.", "muted")
        self.latest_comparison.setWordWrap(True)
        self.latest_comparison.setAccessibleName("Latest verified round")
        live_layout.addWidget(self.latest_comparison)
        values = Qt.QHBoxLayout()
        self.live_estimate, self.live_actual, self.live_error = (label("—", "score") for _ in range(3))
        for title, widget in (("Predicted", self.live_estimate), ("Actual", self.live_actual), ("Error", self.live_error)):
            column = Qt.QVBoxLayout()
            widget.setAccessibleName(f"Latest round {title.lower()} multiplier")
            column.addWidget(label(title, "muted"))
            column.addWidget(widget)
            values.addLayout(column, 1)
        live_layout.addLayout(values)
        self.live_note = label("", "muted")
        self.live_note.setWordWrap(True)
        self.live_note.hide()
        live_layout.addWidget(self.live_note)
        self.high_latest = label("", "muted")
        self.high_latest.setWordWrap(True)
        live_layout.addWidget(self.high_latest)

        time_card, time_layout = card()
        self.clock_now = label("Waiting for the Istanbul clock.", "muted")
        self.clock_now.setAccessibleName("Current Istanbul time")
        time_layout.addWidget(self.clock_now)
        time_summary = Qt.QHBoxLayout()
        forecast_value = Qt.QVBoxLayout()
        time_title = label("Istanbul-time forecast", "section")
        time_title.setWordWrap(True)
        forecast_value.addWidget(time_title)
        self.clock_estimate = label("—", "forecast")
        self.clock_estimate.setAccessibleName("Istanbul-time estimate")
        forecast_value.addWidget(self.clock_estimate)
        time_summary.addLayout(forecast_value)
        self.clock_detail = label("Waiting for the next announced round.", "muted")
        self.clock_detail.setWordWrap(True)
        self.clock_detail.setMinimumHeight(38)
        self.clock_detail.setToolTip(
            "Fits a density estimate to verified scores from the same Istanbul clock minute on earlier dates."
        )
        time_summary.addWidget(self.clock_detail, 1)
        time_layout.addLayout(time_summary)
        score_header = Qt.QHBoxLayout()
        score_header.addWidget(label("Earlier-date scores", "section"), 1)
        self.clock_show_predictions = Qt.QCheckBox("Show prediction details")
        score_header.addWidget(self.clock_show_predictions)
        time_layout.addLayout(score_header)
        self.clock_match_summary = label("Waiting for Istanbul clock matches.", "muted")
        self.clock_match_summary.setWordWrap(True)
        time_layout.addWidget(self.clock_match_summary)
        self.clock_match_table = self.make_table(("Date", "Time (Istanbul)", "Round", "Saved prediction",
                                                 "Score", "Abs. error"), stretch=0)
        self.clock_match_table.setAccessibleName("Earlier-date scores for the current Istanbul minute")
        self.clock_match_table.setAlternatingRowColors(True)
        self.clock_match_table.setFixedHeight(156)
        for column, width in ((1, 112), (2, 100), (3, 132), (4, 80), (5, 90)):
            self.clock_match_table.setColumnWidth(column, width)
        self.clock_show_predictions.toggled.connect(self.set_earlier_date_details)
        self.set_earlier_date_details(False)
        time_layout.addWidget(self.clock_match_table)
        summary = Qt.QHBoxLayout()
        summary.setSpacing(12)
        summary.addWidget(lead, 4)
        summary.addWidget(live_card, 4)
        layout.addLayout(summary)
        self.build_round_history(layout)
        layout.addWidget(time_card)

        evidence = label("Experimental estimates. These formulas have no validated next-round advantage.", "muted")
        evidence.setWordWrap(True)
        layout.addWidget(evidence)
        self.model_status = label("Preparing the full formula library from verified rounds.", "muted")
        self.model_status.setWordWrap(True)
        formula_actions = Qt.QHBoxLayout()
        layout.addWidget(self.model_status)
        formula_actions.addWidget(label("Live formula results", "section"), 1)
        self.upcoming_button = Qt.QPushButton("Upcoming round")
        self.upcoming_button.setEnabled(False)
        self.upcoming_button.clicked.connect(lambda: self.scroll_to_formula_row(0))
        formula_actions.addWidget(self.upcoming_button)
        self.latest_result_button = Qt.QPushButton("Latest comparison")
        self.latest_result_button.setEnabled(False)
        self.latest_result_button.clicked.connect(lambda: self.scroll_to_formula_row(self.comparison_row))
        formula_actions.addWidget(self.latest_result_button)
        self.top_formulas = Qt.QPushButton("Top formulas")
        self.top_formulas.clicked.connect(self.show_shortlist)
        formula_actions.addWidget(self.top_formulas)
        layout.addLayout(formula_actions)
        high_controls = Qt.QHBoxLayout()
        self.high_only = Qt.QCheckBox(f"Forecasts above {HIGH_MULTIPLIER}×")
        self.high_only.toggled.connect(self.filter_high_forecasts)
        high_controls.addWidget(self.high_only)
        self.high_frequency = label("", "muted")
        self.high_frequency.setWordWrap(True)
        self.high_frequency.hide()
        high_controls.addWidget(self.high_frequency, 1)
        layout.addLayout(high_controls)
        self.formulas = self.make_table(("Round", "Formula", "Predicted", "Actual", "Abs. error", "Status",
                                         f"Above {HIGH_MULTIPLIER}× record"), stretch=1)
        self.formulas.setAccessibleName("Live predictions and same-round actual scores")
        for column, width in ((0, 92), (2, 92), (3, 74), (4, 91), (5, 142), (6, 132)):
            self.formulas.setColumnWidth(column, width)
        self.formulas.setColumnHidden(6, True)
        self.formulas.horizontalHeaderItem(6).setToolTip(
            f"Hits out of forecasts above {HIGH_MULTIPLIER}× in the latest saved, verified pre-start rounds."
        )
        self.formulas.setMinimumHeight(120)
        self.live_table_note = label("", "muted")
        self.live_table_note.setWordWrap(True)
        layout.addWidget(self.live_table_note)
        layout.addWidget(self.formulas, 2)

    def build_round_history(self, layout):
        history_header = Qt.QHBoxLayout()
        history_title = label("Round-by-round comparison", "section")
        history_title.setToolTip("Saved times are shown in Istanbul time.")
        history_header.addWidget(history_title, 1)
        self.performance = Qt.QPushButton("Formula performance")
        self.performance.setEnabled(False)
        self.performance.clicked.connect(self.show_performance)
        history_header.addWidget(self.performance)
        self.compare = Qt.QPushButton("Compare formulas")
        self.compare.setEnabled(False)
        self.compare.clicked.connect(self.compare_selected_round)
        history_header.addWidget(self.compare)
        self.compare_scores = Qt.QPushButton("Actual vs Predicted")
        self.compare_scores.setEnabled(False)
        self.compare_scores.clicked.connect(lambda: self.show_performance(show_comparison=True))
        history_header.addWidget(self.compare_scores)
        layout.addLayout(history_header)
        self.comparison_totals = label("", "muted")
        self.comparison_totals.setWordWrap(True)
        self.comparison_totals.setToolTip("All saved rounds with two verified pre-start predictions and a verified result.")
        self.render_comparison_totals({})
        layout.addWidget(self.comparison_totals)
        self.history = self.make_table(("Saved (Istanbul)", "Round", "Istanbul-time", "Best live (auto)",
                                        "Actual", "Closer"), stretch=5)
        self.history.setAccessibleName("Istanbul and automatic forecasts by round")
        self.history.setSelectionMode(Qt.QAbstractItemView.SelectionMode.SingleSelection)
        self.history.itemSelectionChanged.connect(self.update_comparison_button)
        self.history.cellDoubleClicked.connect(self.compare_selected_round)
        self.history.setHorizontalScrollMode(Qt.QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.history.setMinimumHeight(138)
        self.history.setMaximumHeight(220)
        for column, width in ((0, 130), (1, 88), (2, 104), (3, 116), (4, 71)):
            self.history.setColumnWidth(column, width)
        self.history_state = label("Round comparisons appear when predictions are saved.", "muted")
        self.history_state.setWordWrap(True)
        layout.addWidget(self.history_state)
        layout.addWidget(self.history, 1)
        self.history.hide()

    @staticmethod
    def make_table(headers, *, stretch):
        table = Qt.QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().hide()
        table.setEditTriggers(Qt.QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(Qt.QAbstractItemView.SelectionBehavior.SelectRows)
        table.horizontalHeader().setSectionResizeMode(stretch, Qt.QHeaderView.ResizeMode.Stretch)
        return table

    @staticmethod
    def cell(table, row, column, text, tip=None):
        item = Qt.QTableWidgetItem(text)
        item.setToolTip(tip or text)
        table.setItem(row, column, item)

    def update_forecast(self, data):
        if data != self.data:
            self.data = data
            self.render()
            if self.performance_dialog is not None:
                self.refresh_performance()
            if self.shortlist_dialog is not None:
                self.shortlist_dialog.update_forecast(data)

    def show_shortlist(self):
        if self.shortlist_dialog is None:
            self.shortlist_dialog = TopFormulas(self)
            self.shortlist_dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
            self.shortlist_dialog.finished.connect(self.close_shortlist)
            self.shortlist_dialog.update_forecast(self.data)
        self.shortlist_dialog.show()
        self.shortlist_dialog.raise_()
        self.shortlist_dialog.activateWindow()

    def close_shortlist(self):
        self.shortlist_dialog = None

    def set_istanbul_clock(self, now):
        local = istanbul(now).isoformat(" ", timespec="seconds")
        self.clock_now.setText(f"Istanbul now · {local[:-6]} (UTC{local[-6:]})")

    def set_earlier_date_details(self, visible):
        table = self.clock_match_table
        for column in (2, 3, 5):
            table.setColumnHidden(column, not visible)
        for column, width in ((1, 112), (4, 80)):
            mode = Qt.QHeaderView.ResizeMode.Interactive if visible else Qt.QHeaderView.ResizeMode.Stretch
            table.horizontalHeader().setSectionResizeMode(column, mode)
            if visible:
                table.setColumnWidth(column, width)
        if self.clock_display_rows is not None:
            self.render_earlier_dates(self.clock_display_rows[0])

    def render_earlier_dates(self, key):
        matches = self.data.get("earlier_clock_scores", ())
        context = self.data.get("clock_context")
        name = self.method_labels.get(key, key)
        self.clock_match_table.horizontalHeaderItem(3).setToolTip(
            f"{name} estimate saved before this historical round started."
        )
        if context:
            minute = context["time"][:5]
            window = f"{minute}:00–{minute}:59 Istanbul"
            if matches:
                count = f'{len(matches):,} {"round" if len(matches) == 1 else "rounds"}'
                model = f" · {name}" if self.clock_show_predictions.isChecked() else ""
                self.clock_match_summary.setText(f"{window} · {count}{model}")
            else:
                self.clock_match_summary.setText(f"{window} · No earlier-date rounds")
        else:
            self.clock_match_summary.setText("Waiting for Istanbul clock matches.")
        if (key, matches) == self.clock_display_rows:
            return
        self.clock_display_rows = key, matches
        self.clock_match_table.setRowCount(len(matches))
        for i, match in enumerate(matches):
            when = istanbul(match["started"])
            actual, prediction = match["actual"], match["predictions"].get(key)
            error = abs(actual - prediction) if prediction is not None else None
            for col, text in enumerate((when.strftime("%d %b %Y"), when.strftime("%H:%M:%S"),
                                        match["round_id"].removeprefix("feed-"), score_text(prediction),
                                        score_text(actual), score_text(error))):
                self.cell(self.clock_match_table, i, col, text)
            self.clock_match_table.item(i, 1).setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            self.clock_match_table.item(i, 4).setTextAlignment(
                QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
            )

    def show_performance(self, *, show_comparison=False, show_closest=False):
        preferred = self.forecast_method() if show_comparison else None
        self.performance_dialog = FormulaPerformance(self.use_live_formula, self, preferred=preferred)
        self.refresh_performance()
        if show_comparison:
            self.performance_dialog.tabs.setCurrentWidget(self.performance_dialog.comparison)
        elif show_closest:
            self.performance_dialog.tabs.setCurrentWidget(self.performance_dialog.closest)
        self.performance_dialog.exec()
        self.performance_dialog.deleteLater()
        self.performance_dialog = None

    def refresh_performance(self):
        live = {key for key, row in self.data["preview"].items() if row.get("ready", True)}
        current = self.data["current"]
        if current:
            live.update(key for key, row in current["formulas"].items() if row["value"] is not None)
        self.performance_dialog.update_results(self.data["performance"], live, windows=self.data.get("performance_windows"),
                                               actual_rounds=self.data.get("actual_rounds"))
        self.performance_dialog.update_closest_ranking(
            self.data.get("automatic_ranking"), self.data.get("automatic_formula"), self.data.get("automatic_window"),
            current["round_id"] if current else None)

    def use_live_formula(self, key):
        index = self.method.findData(key)
        if index < 0:
            return False
        with QtCore.QSignalBlocker(self.method):
            self.method.setCurrentIndex(index)
        self.render()
        return True

    def sync_methods(self):
        names = {AUTOMATIC: AUTOMATIC_LABEL, **{key: data[0] for key, data in METHODS.items()}}
        for formulas in (self.data["preview"], *(run["formulas"] for run in self.data["history"])):
            for key, formula in formulas.items():
                names.setdefault(key, formula.get("name", key))
        if names == self.method_labels:
            return
        current = self.method.currentData()
        with QtCore.QSignalBlocker(self.method):
            self.method.clear()
            for key, name in names.items():
                self.method.addItem(name, key)
            selected = self.method.findData(current)
            self.method.setCurrentIndex(max(0, selected))
        self.method_labels = names

    @property
    def auto_select(self):
        return self.method.currentData() == AUTOMATIC

    def forecast_method(self):
        if self.auto_select:
            return (self.data.get("automatic_formula") or {}).get("key")
        return self.method.currentData()

    @staticmethod
    def formula_rows(formulas):
        for key, (name, description) in METHODS.items():
            yield key, name, description, formulas.get(key, {})
        for key, data in formulas.items():
            if key not in METHODS:
                yield key, data.get("name", key), data.get("expression", ""), data

    def update_comparison_button(self):
        self.compare.setEnabled(bool(self.history.selectedItems()))

    def compare_selected_round(self):
        row = self.history.currentRow()
        if self.data and 0 <= row < len(self.data["history"]):
            self.round_comparison(self.data["history"][row]).exec()

    def round_comparison(self, run):
        dialog = Qt.QDialog(self)
        dialog.setWindowTitle(f'Round {run["round_id"].removeprefix("feed-")} · Formula comparison')
        dialog.resize(640, 410)
        layout = Qt.QVBoxLayout(dialog)
        actual = run["actual"]
        saved = istanbul(run["created"]).strftime("%d %b %Y %H:%M:%S")
        layout.addWidget(label(f'Actual {score_text(actual)} · Saved {saved} Istanbul · {run["status"]}', "section"))
        table = self.make_table(("Formula", "Estimate", "Abs. error", "Rounds used", "Status"), stretch=0)
        table.setObjectName("roundFormulaComparison")
        formulas = list(self.formula_rows(run["formulas"]))
        table.setRowCount(len(formulas))
        for row, (_, name, description, saved_formula) in enumerate(formulas):
            estimate = saved_formula.get("value")
            error = (abs(estimate - actual) if estimate is not None and actual is not None
                     and run["status"] == "Scored · pre-start" else None)
            self.cell(table, row, 0, name, description)
            self.cell(table, row, 1, score_text(estimate))
            self.cell(table, row, 2, score_text(error))
            used = saved_formula.get("n")
            self.cell(table, row, 3, f"{used:,}" if used is not None else "—")
            self.cell(table, row, 4, "Saved" if estimate is not None else saved_formula.get("reason", "Unavailable"))
        layout.addWidget(table, 1)
        buttons = Qt.QDialogButtonBox(Qt.QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        return dialog

    def render_live_scores(self, method):
        recent = self.data.get("actual_rounds", ())
        actual = prediction = error = None
        note = ""
        if recent:
            latest = recent[-1]
            saved = self.data.get("bound_forecasts", {}).get(latest.identifier, {})
            if self.auto_select:
                method = (saved.get("automatic_formula") or {}).get("key")
            actual = latest.multiplier
            when = istanbul(utc_text(latest.crash))
            self.latest_comparison.setText(f'Round {latest.identifier.removeprefix("feed-")} · {when:%H:%M:%S} Istanbul')
            value = saved.get("formulas", {}).get(method, {}).get("value")
            if valid_point(value):
                prediction = value
                error = abs(actual - prediction)
            else:
                note = "No saved pre-start prediction for this formula."
        else:
            self.latest_comparison.setText("Waiting for a verified result.")
        for widget, value in ((self.live_estimate, prediction), (self.live_actual, actual), (self.live_error, error)):
            widget.setText(multiplier(value))
            widget.setToolTip(score_text(value))
        self.live_note.setText(note)
        self.live_note.setVisible(bool(note))

    def render_high_probability(self, current):
        from .formula_registry import historical_method

        forecast = current.get("high_forecast") if current else None
        if forecast:
            definition = historical_method(forecast["method"], probability=True)
            classification = " · Statistical baseline" if definition.baseline else ""
            self.high_next.setText(f'Chance above {HIGH_MULTIPLIER}× · {forecast["probability"]:.1%} · '
                                   f'{forecast["method"]}{classification}')
            self.high_next.setToolTip(f'{forecast["hits"]} of {forecast["rounds"]} earlier verified rounds crossed the threshold.')
        else:
            self.high_next.setText(f"Above {HIGH_MULTIPLIER}× forecast · waiting for a saved pre-start estimate")
            self.high_next.setToolTip("")
        self.high_next.setVisible(self.auto_select)
        latest = self.data.get("high_latest")
        if latest:
            identifier = latest["round_id"].removeprefix("feed-")
            self.high_latest.setText(
                f'Round {identifier} · Above {HIGH_MULTIPLIER}× chance {latest["probability"]:.1%} · '
                f'Actual {score_text(latest["actual"])} · Brier loss {latest["brier"]:.3f}'
            )
        else:
            self.high_latest.setText("")
        self.high_latest.setVisible(self.auto_select and bool(latest))

    def scroll_to_formula_row(self, index):
        if index is not None and (item := self.formulas.item(index, 0)) is not None:
            self.formulas.scrollToItem(item, Qt.QAbstractItemView.ScrollHint.PositionAtTop)

    def filter_high_forecasts(self, checked):
        self.formulas.setColumnHidden(6, not checked)
        self.high_frequency.setVisible(checked)
        if self.data is not None:
            self.render_formula_table(self.data["current"])

    def render_formula_table(self, current):
        entries = []
        recent = self.data.get("actual_rounds") or ()
        high_only = self.high_only.isChecked()
        pairs = {}
        if high_only:
            performance = self.data.get("performance_windows", {}).get(
                PERFORMANCE_LIMIT, self.data.get("performance")) or {}
            pairs = performance.get("pairs", {})
            high_count = sum(row.multiplier > HIGH_MULTIPLIER for row in recent)
            self.high_frequency.setText(
                f"{high_count} of {len(recent)} recent results above {HIGH_MULTIPLIER}× · {high_count / len(recent):.1%}"
                if recent else "Waiting for verified results."
            )

        def append_empty(round_id, actual, status):
            entries.append(((round_id.removeprefix("feed-"), "—", "—", score_text(actual), "—", status, "—"), ""))

        def append(round_id, formulas, actual, hour):
            first = len(entries)
            for key, name, description, formula in self.formula_rows(formulas):
                estimate = formula.get("value")
                if not valid_point(estimate):
                    estimate = None
                if high_only and (estimate is None or estimate <= HIGH_MULTIPLIER):
                    continue
                error = abs(estimate - actual) if estimate is not None and actual is not None else None
                status = (("Scored" if actual is not None else "Saved") if estimate is not None
                          else formula.get("reason", "Unavailable"))
                if estimate is not None and formula.get("output_kind") == "fitted_constant":
                    status += " · Fitted constant"
                if key == "istanbul" and hour is not None:
                    name += f" · {hour:02d}:00 Istanbul"
                record = "—"
                if high_only:
                    calls = [point for point in pairs.get(key, ()) if point.estimate > HIGH_MULTIPLIER]
                    if calls:
                        hits = sum(point.actual > HIGH_MULTIPLIER for point in calls)
                        record = f"{hits}/{len(calls)} hits"
                entries.append(((round_id.removeprefix("feed-"), name, score_text(estimate), score_text(actual),
                                 score_text(error), status, record), description))
            if high_only and len(entries) == first:
                append_empty(round_id, actual, f"No forecast above {HIGH_MULTIPLIER}×")

        if current:
            append(current["round_id"], current["formulas"], None, current["istanbul_hour"])
        self.upcoming_button.setEnabled(bool(current))
        self.comparison_row = None
        saved = self.data.get("round_forecasts", {})
        observed = next((row for row in reversed(recent) if row.identifier in saved), recent[-1] if recent else None)
        if observed and (not current or current["round_id"] != observed.identifier):
            self.comparison_row = len(entries)
            if observed.identifier in saved:
                append(observed.identifier, saved[observed.identifier], observed.multiplier, None)
            else:
                append_empty(observed.identifier, observed.multiplier, "No saved pre-start forecast")
        self.latest_result_button.setEnabled(self.comparison_row is not None)
        self.live_table_note.setText("" if entries else "Waiting for the feed to announce a round.")
        self.live_table_note.setVisible(not entries)
        if entries == self.live_table_rows:
            return
        self.live_table_rows = entries
        self.formulas.setRowCount(len(entries))
        for i, (values, description) in enumerate(entries):
            for col, value in enumerate(values):
                self.cell(self.formulas, i, col, value, description if col == 1 else None)

    def render(self):
        if self.data is None:
            return
        self.sync_methods()
        self.model_status.setText(self.data.get("model_status", ""))
        self.performance.setEnabled(self.data.get("performance") is not None)
        self.compare_scores.setEnabled(self.performance.isEnabled())
        self.closest_ranking.setEnabled(self.data.get("automatic_ranking") is not None)
        current = self.data["current"]
        formulas = current["formulas"] if current else self.data["preview"]
        method = self.forecast_method()
        choice = self.data.get("automatic_formula") or {}
        wins = choice.get("round_wins")
        detail = self.method_labels.get(method, method or "Collecting comparable pre-start results")
        if wins is not None:
            detail += f' · Closest on {wins} of {choice["shared_rounds"]} recent shared rounds'
        chosen = formulas.get(method, {})
        if method == "historical" and chosen.get("value") is not None:
            detail += f' · Median of {chosen["n"]:,} eligible observations'
        elif chosen.get("reason"):
            detail += f' · {chosen["reason"]}'
        elif chosen.get("value") is None and method is not None:
            detail += " · This method has insufficient eligible inputs"
        self.selection_detail.setText(detail)
        self.selection_detail.setVisible(bool(detail))
        self.render_live_scores(method)
        self.render_high_probability(current)
        if current:
            caption = f'Round {current["round_id"].removeprefix("feed-")} · saved estimate'
            if method == CONSENSUS:
                caption = f'Round {current["round_id"].removeprefix("feed-")} · live consensus'
        elif self.auto_select or (self.data["active"] and formulas.get(method, {}).get("value") is None):
            caption = "Waiting for the next round"
        else:
            caption = "Historical preview"
        self.caption.setText(caption)
        upcoming_estimate = formulas.get(method, {}).get("value") if current or not self.auto_select else None
        self.estimate.setText(multiplier(upcoming_estimate))
        if current:
            saved = istanbul(current["created"]).strftime("%H:%M:%S")
            self.timing.setText(f'{current["status"]} · saved {saved} Istanbul')
        elif formulas["historical"]["n"] < MINIMUM:
            self.timing.setText(f'{formulas["historical"]["n"]} of {MINIMUM} verified completed rounds collected.')
        elif self.data["active"]:
            self.timing.setText("Waiting for the feed to announce an upcoming round ID.")
        else:
            self.timing.setText("Start capture to match estimates to upcoming round IDs.")

        clock_key = self.render_clock_forecast(current)
        self.render_earlier_dates(clock_key or MINUTE_FORMULA)
        self.render_formula_table(current)

        self.render_comparison_totals(self.data.get("comparison_totals", {}))
        self.render_round_history(self.data["history"])

    def render_comparison_totals(self, totals):
        istanbul_wins, auto_wins, ties = (totals.get(key, 0) for key in ("istanbul", "auto", "ties"))
        compared = istanbul_wins + auto_wins + ties
        self.comparison_totals.setText(f"Istanbul-time wins {istanbul_wins:,} · Best live (auto) wins {auto_wins:,} · "
                                       f"Ties {ties:,} · Rounds compared {compared:,}")

    def render_round_history(self, history):
        old_row = self.history.item(self.history.currentRow(), 1)
        selected_id = old_row.data(QtCore.Qt.ItemDataRole.UserRole) if old_row else None
        selected_row = 0
        self.history_state.setVisible(not history)
        self.history.setVisible(bool(history))
        self.history.setRowCount(len(history))
        for row, run in enumerate(history):
            clock_method = (run.get("clock_formula") or {}).get("key")
            live_method = (run.get("automatic_formula") or {}).get("key")
            clock_value = run["formulas"].get(clock_method, {}).get("value")
            live_value = run["formulas"].get(live_method, {}).get("value")
            actual = run["actual"]
            clock_error, live_error, winner = compare_forecast_pair(
                clock_value, live_value, actual, scored=run["status"] == "Scored · pre-start"
            )
            closer = COMPARISON_LABELS.get(winner, "—")
            local = istanbul(run["created"])
            values = (local.strftime("%d %b %H:%M:%S"), run["round_id"].removeprefix("feed-"),
                      score_text(clock_value), score_text(live_value), score_text(actual), closer)
            self.cell(self.history, row, 0, values[0], local.isoformat(" ", timespec="seconds"))
            self.cell(self.history, row, 1, values[1])
            identity = run.get("id") or (run["round_id"], run["created"])
            self.history.item(row, 1).setData(QtCore.Qt.ItemDataRole.UserRole, identity)
            for column, key, error in ((2, clock_method, clock_error), (3, live_method, live_error)):
                detail = self.method_labels.get(key, key)
                if detail and error is not None:
                    detail += f" · Absolute error {error:.12g}×"
                self.cell(self.history, row, column, values[column], detail)
            self.cell(self.history, row, 4, values[4], run["status"])
            self.cell(self.history, row, 5, closer, run["status"] if closer == "—" else None)
            if identity == selected_id:
                selected_row = row
            if "lead_seconds" in run:
                self.history.item(row, 0).setToolTip(
                    f'{local.isoformat(" ", timespec="seconds")} · {run["lead_seconds"]:+.3f}s to round start')
        if history:
            self.history.selectRow(selected_row)
        self.update_comparison_button()

    def render_clock_forecast(self, current):
        choice = (current or {}).get("clock_formula") or {}
        key = choice.get("key")
        estimate = current["formulas"].get(key, {}).get("value") if current else None
        if current is None:
            preview = self.data["preview"].get(MINUTE_FORMULA, {})
            self.clock_estimate.setText(multiplier(preview.get("value")))
            if preview.get("value") is None:
                self.clock_detail.setText("Waiting for earlier-date scores in the current Istanbul minute.")
            else:
                self.clock_detail.setText(f'Minute preview · {preview["n"]:,} earlier rounds\nWaiting for the next announced round.')
            return MINUTE_FORMULA
        self.clock_estimate.setText(multiplier(estimate))
        round_id = current["round_id"].removeprefix("feed-")
        if "minute" in choice:
            minute = choice["minute"]
            window = f"{minute}:00–{minute}:59 Istanbul"
            evidence = (f'{choice["rounds"]:,} earlier rounds' if key
                        else "No earlier-date scores for this minute")
            self.clock_detail.setText(f"Round {round_id} · {evidence}\nSaved window {window}")
        elif key is None:
            self.clock_detail.setText(f"Round {round_id} · No saved Istanbul-time estimate.")
        else:
            name = self.method_labels.get(key, key)
            time = current["clock_context"]["time"]
            radius = choice.get("radius_seconds", current["clock_context"]["radius_seconds"])
            self.clock_detail.setText(f"Round {round_id} · {name}\nSaved window {clock_range(time, radius)}")
        return key
