"""Desktop inventory, integrity checks and saved formula replay."""

from PySide6 import QtCharts, QtCore, QtWidgets as Qt

from .database_intelligence import REPLAY_VERSIONS, TOLERANCE_VERSIONS
from .formula_comparison_ui import RoundComparison, ToleranceBreakdown
from .high_threshold import VERSION as HIGH_VERSION, is_high
from .istanbul import istanbul
from .research_data import microseconds, utc_text
from .ui_theme import RoundTrend, card, label


def display_time(when):
    return f"{istanbul(when):%d %b %Y %H:%M:%S} Istanbul" if when else "—"


class DatabaseIntelligence(Qt.QWidget):
    def __init__(self, check, validate, replay):
        super().__init__()
        self.latest = None
        self.runs = ()
        layout = Qt.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        status, status_layout = card()
        self.current = label("Waiting for verified observations.", "section")
        self.current.setWordWrap(True)
        status_layout.addWidget(self.current)
        self.freshness = label("", "muted")
        self.freshness.setWordWrap(True)
        status_layout.addWidget(self.freshness)
        self.observation_health = label("", "muted")
        self.observation_health.setWordWrap(True)
        status_layout.addWidget(self.observation_health)
        status_layout.addWidget(label("Recent verified multipliers", "section"))
        self.chart = RoundTrend()
        status_layout.addWidget(self.chart)
        layout.addWidget(status)

        details, details_layout = card()
        form = Qt.QFormLayout()
        self.fields = {}
        for name in ("Rounds", "Messages", "Data sources", "Size and schema", "Coverage", "Missing observations",
                     "Duplicate observations", "Feature availability"):
            field = label("—", "muted")
            field.setWordWrap(True)
            form.addRow(name, field)
            self.fields[name] = field
        details_layout.addLayout(form)
        self.health = label("Integrity check available on demand.", "muted")
        self.health.setWordWrap(True)
        health_button = Qt.QPushButton("Check integrity")
        health_button.clicked.connect(check)
        row = Qt.QHBoxLayout()
        row.addWidget(self.health, 1)
        row.addWidget(health_button)
        details_layout.addLayout(row)
        layout.addWidget(details)

        evaluation, evaluation_layout = card()
        evaluation_layout.addWidget(label("Formula evaluation history", "section"))
        self.review = label("No saved 7× validation yet.", "muted")
        self.review.setWordWrap(True)
        evaluation_layout.addWidget(self.review)
        self.validate_button = Qt.QPushButton("Run independent 7× validation")
        self.validate_button.clicked.connect(validate)
        evaluation_layout.addWidget(self.validate_button, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)
        actions = Qt.QHBoxLayout()
        self.run = Qt.QComboBox()
        self.run.setAccessibleName("Saved formula evaluation")
        actions.addWidget(self.run, 1)
        self.replay_button = Qt.QPushButton("Actual vs Predicted")
        self.replay_button.setEnabled(False)
        self.replay_button.clicked.connect(lambda: replay(self.run.currentData()))
        actions.addWidget(self.replay_button)
        self.run.currentIndexChanged.connect(lambda: self.replay_button.setEnabled(bool(self.run.currentData())))
        evaluation_layout.addLayout(actions)
        layout.addWidget(evaluation)
        layout.addStretch()

    def update_inventory(self, data):
        rounds, transport = data["rounds"], data["transport"]
        sources = " · ".join(f"{name} {count:,} sessions" for name, count in data["sources"].items()) or "—"
        evidence = " · ".join(f"{name} {count:,}" for name, count in data["evidence"].items())
        missing = sum(transport[key] for key in ("interior", "leading", "trailing", "wholly_dropped"))
        features = ", ".join(sorted(data["feature_observations"])) or "no saved candidate fields"
        stages = data["stages"]
        fields = {
            "Rounds": f'{rounds["stored"]:,} stored rows · {rounds["completed"]:,} with a multiplier',
            "Messages": f'{data["messages"]:,} captured · latest {display_time(data["latest_message"])}',
            "Data sources": "\n".join(filter(None, (sources, evidence))),
            "Size and schema": f'{data["bytes"] / 2**20:,.1f} MiB · SQLite schema {data["schema_version"]} · {data["journal_mode"].upper()}',
            "Coverage": f'{display_time(rounds["first_start"])} to {display_time(rounds["last_start"])}',
            "Missing observations": f'{rounds["without_result"]:,} starts without results · {rounds["untimed"]:,} results without full timing · '
                                    f'{missing:,} missing message sequences within observed boundaries',
            "Duplicate observations": f'{data["duplicate_observations"]:,} repeated timed results · {data["conflicting_ids"]:,} conflicting IDs',
            "Feature availability": f'{stages["pre_start_receipts"]:,} stage receipts · {stages["provider_stage_timestamps"]:,} stage timestamps · '
                                    f'available local time and verified prior results · {features}',
        }
        for name, value in fields.items():
            self.fields[name].setText(value)
        runs = tuple((run["id"], run["created"], run["model_version"]) for run in data["runs"])
        if runs != self.runs:
            saved = self.run.currentData()
            with QtCore.QSignalBlocker(self.run):
                self.run.clear()
                for identifier, created, version in runs:
                    self.run.addItem(f"{display_time(created)} · {version}", identifier)
                self.run.setCurrentIndex(max(0, self.run.findData(saved)))
            self.replay_button.setEnabled(bool(self.run.currentData()))
            self.runs = runs

    def update_observation(self, snapshot):
        self.latest = snapshot["latest"]
        latest = self.latest
        self.current.setText(
            f'{latest.identifier} · {latest.multiplier:g}× · {snapshot["total"]:,} verified rounds'
            if latest else "Waiting for verified observations.")
        self.observation_health.setText(
            f'{snapshot.get("overdue", 0):,} overdue starts · {snapshot.get("gaps", 0):,} recent timing gaps · '
            f'{snapshot.get("future_dated", 0):,} future-dated outcomes withheld'
        )
        forecast = snapshot.get("formula_forecast") or {}
        self.chart.set_values(row.multiplier for row in forecast.get("actual_rounds", ())[-32:])
        trial = forecast.get("high_review")
        if trial and self.validate_button.isEnabled():
            self.review.setText(f'{trial["status"]} · {trial["reason"]}')

    def refresh_age(self, now):
        if self.latest:
            age = (microseconds(now.isoformat()) - self.latest.available) / 1_000_000
            state = "Clock check needed" if age < 0 else f'{"Stale" if age >= 120 else "Last receipt"} · {age:.0f}s ago'
            self.freshness.setText(f'{display_time(utc_text(self.latest.available))} · {state}')

    def show_health(self, report):
        if report["ok"]:
            self.health.setText(f'Integrity passed · schema {report["schema_version"]}')
        else:
            self.health.setText(f'Integrity needs attention · {report["integrity"][0]} · '
                                f'{len(report["foreign_key_violations"])} reported foreign-key violations')

    def show_run(self, record, *, save_tolerance=None):
        if record is None:
            self.review.setText("This evaluation record is unavailable.")
            return
        if record["version"] == HIGH_VERSION:
            self.threshold_replay(record).exec()
        elif record["version"] in TOLERANCE_VERSIONS:
            self.tolerance_details(record).exec()
        elif record["version"] in REPLAY_VERSIONS:
            dialog = RoundComparison(record, parent=self, save_tolerance=save_tolerance)
            dialog.tabs.setCurrentIndex(1)
            dialog.exec()

    def tolerance_details(self, record):
        dialog = Qt.QDialog(self)
        dialog.setWindowTitle("Saved tolerance review")
        dialog.resize(920, 650)
        layout = Qt.QVBoxLayout(dialog)
        unit = "%" if record["unit"] == "relative" else "×"
        layout.addWidget(label(f'{record["limit"]:g}{unit} tolerance · {record["shared_rounds"]:,} shared holdout rounds'))
        selector = Qt.QComboBox()
        selector.setAccessibleName("Saved tolerance formula")
        for row in record["formulas"]:
            selector.addItem(f'{row.get("method", row["key"])} · {row["key"][:8]}', row)
        layout.addWidget(selector)
        breakdown = ToleranceBreakdown()
        layout.addWidget(breakdown, 1)
        period = label("", "muted")
        period.setWordWrap(True)
        layout.addWidget(period)

        def render():
            formula = selector.currentData() or {}
            breakdown.display(formula, record.get("baseline", {}))
            validation = record.get("period_validation", {})
            if "repeated_mae_gain" not in formula:
                period.setText(validation.get("reason", "No date-level test in this saved review."))
                return
            results = [f'{day} · Holm p {data["mae_test"]["p_holm"]:.4f}'
                       for day, data in formula.get("dates", {}).items() if "mae_test" in data]
            verdict = ("Positive MAE gain on all evaluated holdout dates" if formula["repeated_mae_gain"]
                       else "No repeated corrected MAE gain on the evaluated dates")
            period.setText(" · ".join([verdict, *results]))

        selector.currentIndexChanged.connect(render)
        render()
        close = Qt.QDialogButtonBox(Qt.QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dialog.reject)
        layout.addWidget(close)
        return dialog

    def threshold_replay(self, record):
        dialog = Qt.QDialog(self)
        dialog.setWindowTitle(f'Above 7× validation · {record["status"]}')
        dialog.resize(890, 580)
        layout = Qt.QVBoxLayout(dialog)
        reason = label(record["reason"], "section")
        reason.setWordWrap(True)
        layout.addWidget(reason)
        tabs = Qt.QTabWidget()
        for split in ("validation", "holdout"):
            metrics = record.get(split)
            if not metrics:
                continue
            page = Qt.QWidget()
            body = Qt.QVBoxLayout(page)
            lower, upper = metrics["paired"]["ci95"]
            evidence = label(f'{metrics["rounds"]:,} rounds · Brier {metrics["model_brier"]:.6f} · '
                             f'baseline {metrics["baseline_brier"]:.6f} · paired 95% CI {lower:+.6f} to {upper:+.6f} · '
                             f'corrected p {metrics["corrected_p"]:.4f}', "muted")
            evidence.setWordWrap(True)
            body.addWidget(evidence)
            chart = QtCharts.QChart()
            chart.setTheme(QtCharts.QChart.ChartTheme.ChartThemeDark)
            chance = QtCharts.QLineSeries(name="Predicted probability")
            baseline = QtCharts.QLineSeries(name="Training baseline")
            actual = QtCharts.QScatterSeries(name="Actual above 7×")
            actual.setMarkerSize(5.)
            trace = metrics["trace"]
            for index, row in enumerate(trace, 1):
                chance.append(index, row["probability"])
                actual.append(index, float(is_high(row["actual"])))
            baseline.append(1, record["fit"]["baseline"])
            baseline.append(len(trace), record["fit"]["baseline"])
            for series in (chance, baseline, actual):
                chart.addSeries(series)
            chart.createDefaultAxes()
            chart.axes(QtCore.Qt.Orientation.Horizontal)[0].setTitleText("Chronological round")
            axis = chart.axes(QtCore.Qt.Orientation.Vertical)[0]
            axis.setRange(0., 1.)
            axis.setTitleText("Probability and outcome")
            body.addWidget(QtCharts.QChartView(chart), 1)
            tabs.addTab(page, split.title())
        if tabs.count():
            tabs.setCurrentIndex(tabs.count() - 1)
            layout.addWidget(tabs, 1)
        buttons = Qt.QDialogButtonBox(Qt.QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        return dialog
