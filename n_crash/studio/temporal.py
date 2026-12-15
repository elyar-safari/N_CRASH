"""Calendar and archived regime views for observed Istanbul round starts."""

from collections import Counter
from datetime import datetime
from statistics import median

from PySide6 import QtCore, QtGui, QtWidgets as Qt

from ..istanbul import ISTANBUL, istanbul
from ..temporal_diagnostics import calendar_report, weekly_report, wilson
from ..ui_theme import card, label
from .charts import TraceChart
from .components import table
from .theme import BLUE, MUTED, TEXT


class CalendarView(Qt.QWidget):
    def __init__(self, open_comparison, reload_history):
        super().__init__()
        self.rounds = ()
        self.following = None
        layout = Qt.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        controls = Qt.QHBoxLayout()
        self.clock = label("Istanbul  —", "section")
        controls.addWidget(self.clock, 1)
        for text, action in (("Reload history", reload_history), ("Compare Istanbul times", open_comparison)):
            button = Qt.QPushButton(text)
            button.clicked.connect(action)
            controls.addWidget(button)
        layout.addLayout(controls)
        tile, body = card()
        body.addWidget(label("Rounds reaching 5× by date and hour", "section"))
        body.addWidget(label("Darker cells have fewer hits. Hover over a cell for the round count and 95% interval.",
                             "muted"))
        self.heatmap = table(("Istanbul date", *(f"{hour:02}" for hour in range(24))))
        self.heatmap.setMinimumHeight(174)
        self.heatmap.horizontalHeader().setMinimumSectionSize(35)
        self.heatmap.horizontalHeader().setSectionResizeMode(0, Qt.QHeaderView.ResizeMode.ResizeToContents)
        for hour in range(24):
            self.heatmap.horizontalHeader().setSectionResizeMode(hour + 1, Qt.QHeaderView.ResizeMode.Stretch)
        self.heatmap.cellClicked.connect(self.use_hour)
        body.addWidget(self.heatmap)
        self.weekly = table(("Istanbul week", "Rounds", "Days", "Median", "Change",
                             "Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"))
        self.weekly.setMinimumHeight(155)
        self.weekly.setAccessibleName("Weekly observed distribution and weekday heatmap")
        self.weekly_note = label("Weekly comparisons use observed Istanbul dates.", "muted")
        body.addWidget(self.weekly_note)
        body.addWidget(self.weekly)
        layout.addWidget(tile)

        split = Qt.QSplitter()
        split.setChildrenCollapsible(False)
        dates, dates_body = card()
        dates_body.addWidget(label("Distribution across dates", "section"))
        form = Qt.QHBoxLayout()
        self.anchor = Qt.QTimeEdit()
        self.anchor.setDisplayFormat("HH:mm:ss")
        self.anchor.setAccessibleName("Istanbul comparison time")
        form.addWidget(self.anchor)
        self.follow = Qt.QCheckBox("Follow Istanbul clock")
        self.follow.toggled.connect(self.follow_now)
        form.addWidget(self.follow)
        self.width = Qt.QSpinBox()
        self.width.setRange(1, 120)
        self.width.setValue(15)
        self.width.setSuffix(" min total")
        self.width.setAccessibleName("Calendar comparison window")
        form.addWidget(self.width)
        dates_body.addLayout(form)
        self.distribution = table(("Date", "Rounds", "Median", "Middle 50%", "≥5×", "95% interval"))
        self.distribution.setMinimumHeight(128)
        dates_body.addWidget(self.distribution, 1)
        self.anchor.timeChanged.connect(self.render_dates)
        self.width.valueChanged.connect(self.render_dates)
        split.addWidget(dates)
        regime, regime_body = card()
        regime_body.addWidget(label("Archived historical regimes", "section"))
        self.regime_note = label("No regime analysis in the selected archive.", "muted")
        self.regime_note.setWordWrap(True)
        regime_body.addWidget(self.regime_note)
        self.regime_chart = TraceChart("Archived rolling regime medians")
        regime_body.addWidget(self.regime_chart, 1)
        split.addWidget(regime)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        layout.addWidget(split, 1)

    def set_clock(self, now):
        self.clock.setText(now.strftime("Istanbul  %d %b %Y  %H:%M:%S"))
        first = self.following is None
        self.following = now
        # The distribution is descriptive and recalculates on minute changes while following.
        if first or (self.follow.isChecked() and self.isVisible()):
            hour = QtCore.QTime(now.hour, now.minute, now.second if first else 0)
            if hour.minute() != self.anchor.time().minute() or hour.hour() != self.anchor.time().hour() or first:
                self.anchor.setTime(hour)

    def follow_now(self, enabled):
        if enabled and self.following:
            now = self.following
            self.anchor.setTime(QtCore.QTime(now.hour, now.minute))

    def use_hour(self, row, column):
        if column:
            self.follow.setChecked(False)
            self.anchor.setTime(QtCore.QTime(column - 1, 0))

    def load_history(self, rounds, weekly=None):
        self.rounds = rounds
        self.render_weeks(weekly if weekly is not None else weekly_report(rounds))
        count, hits = Counter(), Counter()
        for row in rounds:
            local = datetime.fromtimestamp(row.start / 1e6, ISTANBUL)
            slot = local.date(), local.hour
            count[slot] += 1
            hits[slot] += row.multiplier >= 5.
        dates = sorted({date for date, _ in count}, reverse=True)
        self.heatmap.setRowCount(len(dates))
        for row, date in enumerate(dates):
            self.heatmap.setItem(row, 0, Qt.QTableWidgetItem(date.isoformat()))
            for hour in range(24):
                key = date, hour
                n, high = count[key], hits[key]
                item = Qt.QTableWidgetItem(f"{high/n:.0%}" if n >= 10 else "·" if n else "—")
                item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                if n:
                    low, upper = wilson(high, n)
                    item.setToolTip(f"{date:%d %b %Y} · {hour:02}:00 Istanbul\n{high}/{n} ≥5× · 95% {low:.1%}–{upper:.1%}")
                    weight = min(1., high / n * 2) if n >= 10 else 0.1
                    item.setBackground(QtGui.QColor.fromRgb(21 + int(29 * weight), 31 + int(72 * weight),
                                                            48 + int(131 * weight)))
                    item.setForeground(QtGui.QColor(TEXT if n >= 10 else MUTED))
                self.heatmap.setItem(row, hour + 1, item)
        self.render_dates()

    def render_weeks(self, report):
        weeks = list(reversed(report["weeks"]))
        self.weekly_note.setText(
            f'{len(weeks)} observed ISO weeks · {report["days_without_observations"]} missing dates · '
            'Descriptive changes and 95% Wilson intervals')
        self.weekly.setRowCount(len(weeks))
        for index, week in enumerate(weeks):
            change = week["median_change"]
            values = (week["week"], f'{week["n"]:,}', f'{week["observed_days"]}/7',
                      f'{week["median"]:.3g}×', f"{change:+.3g}×" if change is not None else "—")
            for column, value in enumerate(values):
                self.weekly.setItem(index, column, Qt.QTableWidgetItem(value))
            low, high = week["five_interval"]
            self.weekly.item(index, 0).setToolTip(f'≥5× share {week["at_five"]:.1%} · 95% {low:.1%}–{high:.1%}')
            for column, cell in enumerate(week["weekdays"], start=len(values)):
                n, share = cell["n"], cell["at_five"]
                item = Qt.QTableWidgetItem(f"{share:.0%}" if n >= 10 else "·" if n else "—")
                item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                if n:
                    low, high = cell["five_interval"]
                    item.setToolTip(f"{n:,} rounds · {share:.1%} ≥5× · 95% {low:.1%}–{high:.1%}")
                    weight = min(1., share * 2) if n >= 10 else .1
                    item.setBackground(QtGui.QColor.fromRgb(21 + int(29*weight), 31 + int(72*weight),
                                                            48 + int(131*weight)))
                self.weekly.setItem(index, column, item)

    def render_dates(self):
        if not self.rounds:
            self.distribution.setRowCount(0)
            return
        tm = self.anchor.time()
        report = calendar_report(self.rounds, self.width.value(),
                                 anchor_seconds=tm.hour() * 3600 + tm.minute() * 60 + tm.second())
        rows = list(reversed(report["days"]))
        self.distribution.setRowCount(len(rows))
        for i, row in enumerate(rows):
            n = row["n"]
            values = (row["date"], f"{n:,}", f'{row["median"]:.3g}×' if n else "—",
                      "–".join(f"{value:.3g}×" for value in row["iqr"]) if n else "—",
                      f'{row["at_five"]:.1%}' if n else "—",
                      "–".join(f"{value:.1%}" for value in row["five_interval"]) if n else "—")
            for j, value in enumerate(values):
                self.distribution.setItem(i, j, Qt.QTableWidgetItem(value))

    def load_regimes(self, record):
        regimes = (record or {}).get("adaptive_diagnostics", {}).get("regimes", {})
        rolling = regimes.get("rolling", ())
        alerts = [f'{name} {len(values["alerts"])}' for name, values in regimes.get("detectors", {}).items()
                  if "alerts" in values and not values.get("unavailable")]
        counts = " · ".join(alerts)
        self.regime_note.setText(f'Rolling median · windows of {int(median(row["n"] for row in rolling))} rounds'
                                 f'\nArchived alerts · {counts}' if rolling and alerts else
                                 "No regime analysis in the selected archive.")
        self.regime_chart.plot((("Rolling median", BLUE, [row["median"] for row in rolling]),) if rolling else (),
                               [istanbul(row["through"]).strftime("%d %b %Y · %H:%M:%S") for row in rolling],
                               logarithmic=False)
