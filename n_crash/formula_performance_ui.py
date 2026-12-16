"""Live formula leaderboard and common-round error chart."""

from collections import Counter
from itertools import groupby
from math import ceil, log

from PySide6 import QtCharts, QtCore, QtGui, QtWidgets as Qt

from .formula_comparison_ui import score_text
from .formula_performance import (CLOSEST_WINDOW, DEFAULT_PERFORMANCE_WINDOW, MIN_COVERAGE, MIN_RANK_ROUNDS,
                                  PERFORMANCE_LIMIT, PERFORMANCE_WINDOWS, chart_rounds, closest_order)
from .ui_theme import label


def comparison_caption(point):
    error = None if point.estimate is None else abs(point.estimate - point.actual)
    return (f'Round {point.round_id.removeprefix("feed-")} · Predicted {score_text(point.estimate)} · '
            f'Actual {score_text(point.actual)} · Error {score_text(error)}')


class FormulaPerformance(Qt.QDialog):
    HEADERS = ("Rank", "Formula", "Common MAE (×)", "Paired MAE (×)", "Paired gain (×)", "Scored", "Coverage (%)")

    def __init__(self, select, parent=None, *, preferred=None):
        super().__init__(parent)
        self.setWindowTitle("Live formula performance")
        self.resize(930, 570)
        self.select = select
        self.preferred = preferred
        self.results = None
        self.available = set()
        self.windows = {}
        self.default_results = None
        self.rank_summary = ""
        self.actual_rounds = None
        self.comparison_inputs = None
        self.closest_inputs = None
        layout = Qt.QVBoxLayout(self)
        self.summary = label("", "section")
        self.summary.setWordWrap(True)
        header = Qt.QHBoxLayout()
        header.addWidget(self.summary, 1)
        self.window_size = Qt.QComboBox()
        self.window_size.setAccessibleName("Number of recent completed rounds to compare")
        for size in PERFORMANCE_WINDOWS:
            self.window_size.addItem(f"Last {size} completed", size)
        self.window_size.setCurrentIndex(self.window_size.findData(DEFAULT_PERFORMANCE_WINDOW))
        self.window_size.currentIndexChanged.connect(self.render_results)
        header.addWidget(self.window_size)
        layout.addLayout(header)
        self.rank_context = label("Common MAE uses the same rounds for every ranked formula. Paired gain compares each "
                                  "formula with the historical median on its own scored rounds.", "muted")
        self.rank_context.setWordWrap(True)
        layout.addWidget(self.rank_context)
        self.tabs = Qt.QTabWidget()
        self.table = Qt.QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(Qt.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(Qt.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(Qt.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(Qt.QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, Qt.QHeaderView.ResizeMode.Stretch)
        self.table.setSortingEnabled(True)
        self.table.sortItems(0, QtCore.Qt.SortOrder.AscendingOrder)
        self.table.itemSelectionChanged.connect(self.update_selection)
        self.tabs.addTab(self.table, "Table")
        self.chart = QtCharts.QChartView()
        self.tabs.addTab(self.chart, "Chart")
        self.comparison = Qt.QWidget()
        compare_layout = Qt.QVBoxLayout(self.comparison)
        compare_controls = Qt.QHBoxLayout()
        compare_controls.addWidget(label("Formula"))
        self.chart_formula = Qt.QComboBox()
        self.chart_formula.setAccessibleName("Formula plotted on the comparison chart")
        self.chart_formula.currentIndexChanged.connect(self.refresh_comparison)
        compare_controls.addWidget(self.chart_formula, 1)
        compare_controls.addWidget(label("Scale"))
        self.chart_scale = Qt.QComboBox()
        self.chart_scale.addItem("Logarithmic", "log")
        self.chart_scale.addItem("Linear", "linear")
        self.chart_scale.currentIndexChanged.connect(self.refresh_comparison)
        compare_controls.addWidget(self.chart_scale)
        compare_layout.addLayout(compare_controls)
        self.comparison_latest = label("", "section")
        self.comparison_latest.setWordWrap(True)
        compare_layout.addWidget(self.comparison_latest)
        self.comparison_chart = QtCharts.QChartView()
        compare_layout.addWidget(self.comparison_chart, 1)
        self.tabs.addTab(self.comparison, "Actual vs Predicted")

        self.closest = Qt.QWidget()
        closest_layout = Qt.QVBoxLayout(self.closest)
        self.closest_context = label("", "muted")
        self.closest_context.setWordWrap(True)
        self.closest_context.setToolTip("When formulas tie for the smallest error, each gets credit for that round.")
        closest_layout.addWidget(self.closest_context)
        self.closest_auto = label("", "section")
        self.closest_auto.setWordWrap(True)
        self.closest_auto.setToolTip("Equal win counts favor the historical median first, then the stored formula ID.")
        closest_layout.addWidget(self.closest_auto)
        headers = ("Rank", "Formula", "Times closest", "Scored", "Status")
        self.closest_table = Qt.QTableWidget(0, len(headers))
        self.closest_table.setAccessibleName("Live formula ranking by closest results")
        self.closest_table.setHorizontalHeaderLabels(headers)
        self.closest_table.verticalHeader().hide()
        self.closest_table.setEditTriggers(Qt.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.closest_table.setSelectionBehavior(Qt.QAbstractItemView.SelectionBehavior.SelectRows)
        self.closest_table.setAlternatingRowColors(True)
        header = self.closest_table.horizontalHeader()
        header.setSectionResizeMode(Qt.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, Qt.QHeaderView.ResizeMode.Stretch)
        self.closest_table.horizontalHeaderItem(3).setToolTip("Saved predictions scored within the displayed window.")
        closest_layout.addWidget(self.closest_table, 1)
        self.tabs.addTab(self.closest, f"Closest · {CLOSEST_WINDOW} rounds")
        self.tabs.currentChanged.connect(self.draw_chart)
        layout.addWidget(self.tabs, 1)

        actions = Qt.QHBoxLayout()
        self.selection = label("Select a formula in the table.", "muted")
        self.selection.setWordWrap(True)
        actions.addWidget(self.selection, 1)
        self.use_formula = Qt.QPushButton("Use for live forecast")
        self.use_formula.setEnabled(False)
        self.use_formula.clicked.connect(self.apply_selection)
        actions.addWidget(self.use_formula)
        close = Qt.QPushButton("Close")
        close.clicked.connect(self.reject)
        actions.addWidget(close)
        layout.addLayout(actions)

    def selected_key(self):
        row = self.table.currentRow()
        item = self.table.item(row, 1)
        return item.data(QtCore.Qt.ItemDataRole.UserRole) if item else None

    def update_selection(self):
        comparing = self.tabs.currentWidget() is self.comparison
        key = self.chart_formula.currentData() if comparing else self.selected_key()
        self.use_formula.setEnabled(key in self.available)
        item = self.table.item(self.table.currentRow(), 1)
        name = self.chart_formula.currentText() if comparing else item.text() if item else ""
        if name:
            suffix = "" if key in self.available else " · unavailable for upcoming rounds"
            self.selection.setText(name + suffix)
        else:
            self.selection.setText("Select a formula in the table.")

    def apply_selection(self):
        key = self.chart_formula.currentData() if self.tabs.currentWidget() is self.comparison else self.selected_key()
        if key in self.available and self.select(key):
            self.accept()

    def update_results(self, results, available, *, windows=None, actual_rounds=None):
        old_source = self.windows.get(PERFORMANCE_LIMIT, self.default_results)
        self.default_results = results
        self.windows = windows or {}
        new_source = self.windows.get(PERFORMANCE_LIMIT, self.default_results)
        actual_changed = actual_rounds != self.actual_rounds or new_source != old_source
        self.actual_rounds = actual_rounds
        self.window_size.setEnabled(bool(self.windows))
        self.render_results(available=available, actual_changed=actual_changed)

    def update_closest_ranking(self, ranking, choice, window, round_id):
        if ranking is None:
            return
        archived = self.windows.get(CLOSEST_WINDOW, {}).get("rows", ())
        names = {row["key"]: (row["name"], row["n"]) for row in archived}
        wins, eligible = ranking["wins"], ranking["eligible"]
        selected = (choice or {}).get("key")
        keys = {key for key, (_, n) in names.items() if n} | eligible
        if selected:
            keys.add(selected)
        entries = []
        ranked = sorted(wins, key=lambda key: closest_order(key, wins[key]))
        unranked = sorted(keys - wins.keys(), key=lambda key: names.get(key, (key, 0))[0].casefold())
        rank, last_wins = None, None
        for position, key in enumerate(ranked + unranked, 1):
            count = wins.get(key)
            if count is not None and count != last_wins:
                rank, last_wins = position, count
            name, scored = names.get(key, (key, 0))
            status = ""
            if key == selected:
                status = "Auto selected"
            elif key not in eligible:
                status = "Unavailable"
            elif count is None:
                status = "Needs shared rounds"
            entries.append(("—" if count is None else str(rank), name,
                            "—" if count is None else str(count), str(scored), status))

        context = (f'{ranking["rounds"]} of {CLOSEST_WINDOW} recent scored rounds · '
                   f'{ranking["shared_rounds"]} shared by ranked formulas')
        if selected:
            name = names.get(selected, (selected, 0))[0]
            target = f' for round {round_id.removeprefix("feed-")}' if round_id else ""
            verb = "Auto saved" if round_id else "Auto currently favors"
            auto = (f'{verb} {name}{target} · '
                    f'closest on {choice["round_wins"]} of {choice["shared_rounds"]} shared rounds')
            auto += f" · last {window} scored rounds" if window else " · window unavailable for this saved choice"
        else:
            auto = "Auto is waiting for comparable forecasts."
        self.closest_context.setText(context)
        self.closest_auto.setText(auto)
        if entries == self.closest_inputs:
            return
        self.closest_inputs = entries
        self.closest_table.setRowCount(len(entries))
        for row, values in enumerate(entries):
            for column, value in enumerate(values):
                item = Qt.QTableWidgetItem(value)
                if values[-1] == "Auto selected":
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                self.closest_table.setItem(row, column, item)

    def render_results(self, _index=None, *, available=None, actual_changed=False):
        results = self.windows.get(self.window_size.currentData(), self.default_results)
        if results is None:
            return
        available = self.available if available is None else available
        if results == self.results and available == self.available:
            if self.tabs.currentWidget() is self.comparison and (actual_changed or _index is not None):
                self.draw_comparison()
            return
        previous = self.selected_key()
        self.results = results
        self.available = available
        rows = results["rows"]
        gained = [row for row in rows if row["rank"] == 1]
        if gained:
            best = gained[0]["name"] if len(gained) == 1 else f"{len(gained)} formulas tied"
            self.rank_summary = (f'Lowest observed common MAE {score_text(gained[0]["common_mae"])} · {best} · '
                                 f'{results["common_rounds"]:,} shared rounds')
        else:
            self.rank_summary = (f'{results["rounds"]:,} completed rounds with verified pre-start estimates · '
                                 f'ranking requires {MIN_RANK_ROUNDS} shared rounds')
        self.summary.setToolTip(f"Uses up to the last {PERFORMANCE_LIMIT} saved forecasts. "
                                f"Ranking starts with formulas that cover at least {MIN_COVERAGE:.0%} of the window. "
                                "Live rankings describe observed error and may change as new results arrive.")
        with QtCore.QSignalBlocker(self.table):
            self.table.setSortingEnabled(False)
            self.table.setCurrentCell(-1, -1)
            self.table.clearContents()
            self.table.setRowCount(len(rows))
            for i, row in enumerate(rows):
                count = results["rounds"]
                values = (row["rank"], row["name"], row["common_mae"], row["paired_mae"], row["paired_gain"],
                          row["n"], row["coverage"] * 100 if count else None)
                for j, value in enumerate(values):
                    item = Qt.QTableWidgetItem()
                    item.setData(QtCore.Qt.ItemDataRole.DisplayRole,
                                 round(value, 6) if isinstance(value, float) else value if value is not None else "—")
                    if j == 1:
                        item.setData(QtCore.Qt.ItemDataRole.UserRole, row["key"])
                    if j == 4 and value is not None:
                        item.setToolTip(f'{value:+.9g}× over {row["n"]:,} paired rounds. Positive means lower error.')
                    self.table.setItem(i, j, item)
            self.table.setSortingEnabled(True)
            chosen = previous or self.preferred or (gained[0]["key"] if gained else None)
            for i in range(self.table.rowCount()):
                if self.table.item(i, 1).data(QtCore.Qt.ItemDataRole.UserRole) == chosen:
                    self.table.selectRow(i)
                    break
        self.sync_chart_formulas()
        self.draw_chart()

    def sync_chart_formulas(self):
        selected = self.chart_formula.currentData() or self.preferred or self.selected_key()
        names = {row["key"]: row["name"] for row in self.results["rows"]}
        for window in self.windows.values():
            names.update({row["key"]: row["name"] for row in window["rows"]})
        if selected and selected not in names:
            names[selected] = self.chart_formula.currentText() or selected
        with QtCore.QSignalBlocker(self.chart_formula):
            self.chart_formula.clear()
            for key, name in sorted(names.items(), key=lambda value: value[1].casefold()):
                self.chart_formula.addItem(name, key)
            self.chart_formula.setCurrentIndex(max(0, self.chart_formula.findData(selected)))

    def draw_chart(self):
        comparing = self.tabs.currentWidget() is self.comparison
        closest = self.tabs.currentWidget() is self.closest
        self.rank_context.setVisible(not comparing and not closest)
        self.window_size.setVisible(not closest)
        self.selection.setVisible(not closest)
        self.use_formula.setVisible(not closest)
        if closest:
            self.summary.setText(f"Closest in the last {CLOSEST_WINDOW} scored rounds")
            return
        self.summary.setText("Saved predictions and verified outcomes" if comparing else self.rank_summary)
        self.update_selection()
        if comparing:
            self.draw_comparison()
            return
        if self.tabs.currentIndex() != 1 or self.results is None:
            return
        chart = QtCharts.QChart()
        chart.setTheme(QtCharts.QChart.ChartTheme.ChartThemeDark)
        ranked = [row for row in self.results["rows"] if row["rank"] is not None]
        visible = ranked[:8]
        baseline = next((row for row in ranked if row["key"] == "historical"), None)
        if baseline is not None and baseline not in visible:
            visible.append(baseline)
        selected = next((row for row in ranked if row["key"] == self.selected_key()), None)
        if selected is not None and selected not in visible:
            visible.append(selected)
        if not visible:
            chart.setTitle(f"Need {MIN_RANK_ROUNDS} shared rounds to compare formula errors")
        else:
            chart.setTitle(f'Common-round mean absolute error · {self.results["common_rounds"]} rounds · lower is better')
            series = QtCharts.QHorizontalBarSeries()
            bars = QtCharts.QBarSet("Mean absolute error")
            visible = visible[::-1]
            bars.append([row["common_mae"] for row in visible])
            series.append(bars)
            chart.addSeries(series)
            labels = QtCharts.QBarCategoryAxis()
            names = [f'{row["rank"]}. {row["name"][:27]}' for row in visible]
            occurrences = Counter(names)
            labels.append([name if occurrences[name] == 1 else f"{name} · {i+1}"
                           for i, name in enumerate(names)])
            chart.addAxis(labels, QtCore.Qt.AlignmentFlag.AlignLeft)
            series.attachAxis(labels)
            errors = QtCharts.QValueAxis()
            errors.setRange(0., max(.01, max(row["common_mae"] for row in visible) * 1.12))
            errors.setLabelFormat("%.3f")
            errors.setTitleText("Mean absolute error (×)")
            chart.addAxis(errors, QtCore.Qt.AlignmentFlag.AlignBottom)
            series.attachAxis(errors)
            series.setLabelsVisible(True)
            series.setLabelsFormat("@value")
            series.setLabelsPrecision(4)
            chart.legend().hide()
        self.replace_chart(self.chart, chart)

    def refresh_comparison(self):
        if self.tabs.currentWidget() is self.comparison:
            self.update_selection()
            self.draw_comparison()

    def draw_comparison(self):
        if self.results is None:
            return
        key = self.chart_formula.currentData()
        scope = self.window_size.currentData()
        source = self.windows.get(PERFORMANCE_LIMIT, self.results)
        paired = source.get("pairs", {})
        predictions = paired.get(key, ())
        if self.actual_rounds is None:
            actual = [(point.round_id, point.actual, point.occurrence) for point in reversed(paired.get("historical", ()))]
        else:
            actual = [(row.identifier, row.multiplier, (row.session, row.start)) for row in self.actual_rounds]
        points = chart_rounds(actual[-scope:], predictions)
        scale = self.chart_scale.currentData()
        inputs = key, self.chart_formula.currentText(), scale, tuple(points)
        if inputs == self.comparison_inputs:
            return
        self.comparison_inputs = inputs
        chart = QtCharts.QChart()
        chart.setTheme(QtCharts.QChart.ChartTheme.ChartThemeDark)
        if not points:
            self.comparison_latest.setText("Waiting for a verified completed round.")
            self.replace_chart(self.comparison_chart, chart)
            return

        known = sum(point.estimate is not None for point in points)
        unit = "round" if len(points) == 1 else "rounds"
        chart.setTitle(f'{self.chart_formula.currentText()} · predictions for {known:,} of {len(points):,} {unit}')
        self.comparison_latest.setText(comparison_caption(points[-1]))
        rounds = QtCharts.QValueAxis()
        rounds.setTitleText("Verified rounds, oldest first")
        rounds.setRange(0 if len(points) == 1 else .6, max(2., len(points) + .4))
        rounds.setLabelFormat("%d")
        rounds.setTickType(QtCharts.QValueAxis.TickType.TicksDynamic)
        rounds.setTickAnchor(1.)
        rounds.setTickInterval(max(1, round((len(points) - 1) / 5)))
        chart.addAxis(rounds, QtCore.Qt.AlignmentFlag.AlignBottom)
        high = max(max(point.actual, point.estimate or 1.) for point in points)
        if scale == "log":
            scores = QtCharts.QLogValueAxis()
            base = 10. if high > 256. else 2.
            scores.setBase(base)
            scores.setLabelFormat("%.4g")
            scores.setRange(.95, base ** ceil(log(max(base, high * 1.04), base)))
            scores.setTitleText("Multiplier (×)")
        else:
            scores = QtCharts.QValueAxis()
            scores.setRange(.95, max(1.1, high * 1.08))
            scores.setTitleText("Multiplier (×)")
        chart.addAxis(scores, QtCore.Qt.AlignmentFlag.AlignLeft)

        def show_round(position, hovered):
            if inputs != self.comparison_inputs:
                return
            index = min(len(points) - 1, max(0, round(position.x()) - 1))
            self.comparison_latest.setText(comparison_caption(points[index] if hovered else points[-1]))

        def add_line(name, values, color, *, predicted=False, show_legend=True):
            if len(values) == 1:
                series = QtCharts.QScatterSeries()
                series.setMarkerSize(9.)
                series.setColor(QtGui.QColor(color))
                series.setBorderColor(QtGui.QColor(color))
            else:
                series = QtCharts.QLineSeries()
                pen = QtGui.QPen(QtGui.QColor(color), 2.)
                if predicted:
                    pen.setStyle(QtCore.Qt.PenStyle.DashLine)
                series.setPen(pen)
            series.setName(name)
            series.setPointsVisible(len(values) == 1 or len(points) <= 25)
            series.replace([QtCore.QPointF(index, value) for index, value in values])
            series.hovered.connect(show_round)
            chart.addSeries(series)
            series.attachAxis(rounds)
            series.attachAxis(scores)
            if not show_legend:
                for marker in chart.legend().markers(series):
                    marker.setVisible(False)

        add_line("Actual", [(i, point.actual) for i, point in enumerate(points, 1)], "#71e4c9")
        show_legend = True
        for present, group in groupby(enumerate(points, 1), key=lambda row: row[1].estimate is not None):
            if present:
                values = [(i, point.estimate) for i, point in group]
                add_line("Predicted", values, "#ffbd77", predicted=True, show_legend=show_legend)
                show_legend = False
        self.replace_chart(self.comparison_chart, chart)

    @staticmethod
    def replace_chart(view, chart):
        previous = view.chart()
        view.setChart(chart)
        if previous is not None:
            previous.deleteLater()
