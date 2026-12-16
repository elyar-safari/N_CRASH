import json
import math
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from itertools import groupby
from pathlib import Path

from PySide6 import QtCharts, QtCore, QtGui, QtWidgets as Qt

from .analysis import (
    LOG_CHART_PATTERNS, STREAK_DISCOVERY_MINIMUM, STREAK_VALIDATION_MINIMUM, compare_rounds_by_time, completed,
    discover_streak_patterns, experiment, high_round_analysis, import_rounds,
    log_chart_report, log_chart_shapes, summarize, timestamp,
    round_times_by_date,
)
from .browser import BROWSERS, OBSERVATION_PAGE_UNAVAILABLE, monitor
from .browser_pairing import WindowsPairing
from .capture_controls import COMMANDS, CaptureControls
from .context_model import context_report
from .database_intelligence import inventory
from .database_intelligence_ui import DatabaseIntelligence
from .desktop_workers import CaptureWorker, DesktopJobs
from .diagnostics import OBSERVATION_DATABASE_RETRY, Timings, audit_failure_text, calculation_failure, public_error_detail
from .embedded_browser import EmbeddedBrowser
from .feed_model import feed_history
from .exporting import LIVE_QUERY, export, public_event, public_origin, public_schema_fields, sanitized_record
from .fairness import import_round_proofs, record_reveal, reveal_history
from .forecast_records import read_forecast_records
from .formula_forecast_ui import ForecastView
from .high_threshold import run_validation
from .istanbul import ClockCheck, istanbul
from .live_times import GROUPS, WINDOWS, LiveRounds
from .mobile_settings import MobileSettings
from .point_tolerance import save_tolerance_review
from .research_data import load_rounds, microseconds, utc_text
from .research import read_run
from .reliability import ReliabilityRecorder
from .research_ui import ResearchPanel
from .storage import DATA, ROOT, TARGET, backup, connect, initialize, inspect_database, utc
from .tab_capture import serve_tab
from .time_validation import latest_time_validation, run_time_validation
from .studio.archive import load_archive, load_regime_archive
from .studio.comparison import FormulaComparison
from .studio.dashboard import build_dashboard, draw_history
from .studio.leaderboard import Leaderboard
from .studio.shell import StudioShell
from .studio.temporal import CalendarView
from .studio.theme import STUDIO_STYLE
from .ui_theme import card, ensure_theme_fonts, label, metric

DATABASE = DATA / "databases" / "capture.sqlite3"
ROUND_ARCHIVE = ROOT.parent / "Crash v2" / "crash-predictor" / "data" / "rounds.jsonl"


def describe_streak(pattern):
    names = {"L": "below 2×", "M": "2–5×", "H": "above 5×", "A": "2× or higher"}
    runs = []
    for key, group in groupby(pattern):
        length = len(list(group))
        runs.append(f"{length} rounds {names[key]}" if length > 1 else names[key])
    return " → ".join(runs)


class Window(Qt.QMainWindow):
    capture_status = QtCore.Signal(int, str)
    pairing_ready = QtCore.Signal(str)
    rounds_committed = QtCore.Signal()

    def __init__(self, *, v4=False):
        super().__init__()
        self.setWindowTitle("N_CRASH Research Studio V4.2 — Adaptive Mathematical Research" if v4 else "N_CRASH Studio V3")
        self.resize(1320, 830)
        self.setMinimumSize(960, 640)
        ensure_theme_fonts()
        self.setStyleSheet(STUDIO_STYLE)
        self.timings = Timings() if v4 or "--observe-reliability" in sys.argv else None
        self.background = DesktopJobs(timings=self.timings)
        self.live_pool = ThreadPoolExecutor(max_workers=1)
        self.round_index = LiveRounds(DATABASE)
        self.live_future = None
        self.live_ready = False
        self.live_dirty = False
        self.live_round = None
        self.live_revision = -1
        self.live_quality = ""
        self.live_clock = ClockCheck()
        self.rounds_committed.connect(self.request_live_refresh, QtCore.Qt.ConnectionType.QueuedConnection)
        self.capture_worker = CaptureWorker(self.timings)
        self.reliability = None
        if self.timings:
            self.reliability = ReliabilityRecorder(DATABASE, DATA / "reliability", timings=self.timings)
            self.reliability_timer = QtCore.QTimer(self, interval=20, timerType=QtCore.Qt.TimerType.PreciseTimer)
            self.reliability_timer.timeout.connect(self.reliability.beat)
            self.reliability_timer.start()
        self.chrome_control_state = None
        self.close_pending = False
        self.capture_generation = 0
        self.capture_status.connect(self.show_current_capture_status)
        self.pairing_ready.connect(self.show_pairing)
        self.tables = {}
        self.shell = StudioShell(v4=v4)
        self.pages = self.shell.pages
        self.nav = self.shell.nav
        self.stats_header = self.shell.database_state
        self.capture_state = self.shell.capture
        self.status = self.shell.message
        self.istanbul_clock = self.shell.clock
        self.setCentralWidget(self.shell)
        self.archive_pending = False
        self.archive_reload_target = None
        self.calendar_pending = False
        self.calendar_loaded = False
        self.replay = FormulaComparison(lambda: self.reload_archive(explicit=True),
                                        lambda: self.open_page("Formula Forecast"),
                                        self.archive_tolerance,
                                        (lambda: self.v4.compare_tolerance()) if v4 else None)
        self.pages["Formula Comparison"].addWidget(self.replay, 1)
        self.leaderboard = Leaderboard(self.open_formula)
        self.pages["Leaderboard"].addWidget(self.leaderboard, 1)
        self.calendar = CalendarView(self.open_time_comparison, self.reload_calendar)
        self.replay.chart.timings = self.calendar.regime_chart.timings = self.timings
        self.pages["Calendar"].addWidget(self.calendar, 1)
        self.formula_forecast_view = ForecastView()
        self.pages["Formula Forecast"].addWidget(self.formula_forecast_view, 1)
        self.database_view = DatabaseIntelligence(self.check_integrity, self.validate_high_forecast, self.open_database_replay)
        self.pages["Database Intelligence"].addWidget(self.database_view, 1)
        self.embedded_browser = EmbeddedBrowser(DATA / "browser-profile")
        self.embedded_browser.external_capture.connect(self.external_capture_setup)

        self.capture_buttons = self.buttons(
            "Built-in Browser", ("Start Chrome capture", self.start_existing_tab),
            ("Open separate Chrome profile", self.start_capture), ("Stop capture", self.stop_capture),
        )
        self.capture_buttons[0].setProperty("role", "primary")
        self.capture_buttons[-1].setEnabled(False)
        self.pairing_panel, pairing_layout = card()
        pairing_layout.addWidget(label("Chrome capture", "section"))
        self.pairing_setup = Qt.QWidget()
        setup_layout = Qt.QVBoxLayout(self.pairing_setup)
        setup_layout.setContentsMargins(0, 0, 0, 0)
        setup = label(
            "Load N_CRASH Tab Capture in your regular Chrome profile, then pair the working Crash tab "
            "with the code below. N_CRASH moves the paired tab into its own window.", "muted"
        )
        setup.setWordWrap(True)
        setup_layout.addWidget(setup)
        self.extension_path = Qt.QLineEdit(str(ROOT / "chrome_extension"))
        self.extension_path.setReadOnly(True)
        setup_layout.addWidget(self.extension_path)
        pairing_row = Qt.QHBoxLayout()
        pairing_row.addWidget(label("Pairing code", "muted"))
        self.pairing_code = Qt.QLineEdit()
        self.pairing_code.setReadOnly(True)
        self.pairing_code.setEchoMode(Qt.QLineEdit.EchoMode.Password)
        pairing_row.addWidget(self.pairing_code)
        copy = Qt.QPushButton("Copy code")
        copy.clicked.connect(self.copy_pairing_code)
        pairing_row.addWidget(copy)
        setup_layout.addLayout(pairing_row)
        pairing_layout.addWidget(self.pairing_setup)
        self.chrome_status = label("Waiting for the Crash tab to pair.", "muted")
        self.chrome_status.setWordWrap(True)
        pairing_layout.addWidget(self.chrome_status)
        credential_actions = Qt.QHBoxLayout()
        self.new_pairing_code = Qt.QPushButton("New pairing code")
        self.new_pairing_code.clicked.connect(lambda: self.chrome_controls and self.chrome_controls.invitation_requested.set())
        self.revoke_pairing = Qt.QPushButton("Revoke pairing")
        self.revoke_pairing.clicked.connect(self.revoke_chrome_pairing)
        credential_actions.addWidget(self.new_pairing_code)
        credential_actions.addWidget(self.revoke_pairing)
        pairing_layout.addLayout(credential_actions)
        self.chrome_recovery = Qt.QCheckBox("Recover game feed automatically")
        self.chrome_recovery.setToolTip(
            "For unattended capture. Reloads the visible Crash page once after its game connection stays closed. "
            "Requires extension 1.4.0."
        )
        self.chrome_recovery.toggled.connect(self.set_chrome_recovery)
        pairing_layout.addWidget(self.chrome_recovery)
        window_row = Qt.QHBoxLayout()
        self.chrome_window_buttons = {}
        for action in ("show-window", "reload"):
            button = Qt.QPushButton(COMMANDS[action])
            button.setEnabled(False)
            button.clicked.connect(lambda checked=False, action=action: self.command_chrome(action))
            window_row.addWidget(button)
            self.chrome_window_buttons[action] = button
        window_row.addStretch()
        pairing_layout.addLayout(window_row)
        self.pairing_panel.hide()
        self.pages["Built-in Browser"].addWidget(self.pairing_panel)
        self.pages["Built-in Browser"].addWidget(self.embedded_browser, 1)
        build_dashboard(self)
        self.filters = [Qt.QLineEdit() for _ in range(3)]
        row = Qt.QHBoxLayout()
        for field, hint in zip(self.filters, ("Connection URL", "Event name", "Payload contains")):
            field.setPlaceholderText(hint)
            row.addWidget(field)
        self.pages["Live Monitor"].addLayout(row)
        self.paused = Qt.QCheckBox("Pause display")
        monitor_actions = Qt.QHBoxLayout()
        monitor_actions.addWidget(self.paused)
        monitor_actions.addStretch()
        export_button = Qt.QPushButton("Export filtered messages")
        export_button.clicked.connect(self.export_messages)
        monitor_actions.addWidget(export_button)
        self.pages["Live Monitor"].addLayout(monitor_actions)
        self.table("Live Monitor")
        self.pages["Live Monitor"].addWidget(label("Selected message", "section"))
        self.detail = self.report("Live Monitor")
        self.detail.setPlaceholderText("Select an event to inspect its sanitized payload.")
        self.detail.setMaximumHeight(160)
        self.tables["Live Monitor"].itemSelectionChanged.connect(self.inspect_message)

        self.sessions = Qt.QComboBox()
        self.sessions.setAccessibleName("Captured round session")
        self.sessions.setMinimumWidth(180)
        self.from_time, self.until_time = Qt.QLineEdit(), Qt.QLineEdit()
        self.from_time.setPlaceholderText("From UTC, e.g. 2026-11-19T00:00:00+00:00")
        self.until_time.setPlaceholderText("Until UTC (exclusive)")
        round_filters = Qt.QHBoxLayout()
        round_filters.addWidget(self.sessions)
        round_filters.addWidget(self.from_time, 1)
        round_filters.addWidget(self.until_time, 1)
        self.pages["Round Tracker"].addLayout(round_filters)
        self.buttons("Round Tracker", ("Import recorded rounds", lambda: self.import_file("recorded")),
                     ("Import synthetic rounds", lambda: self.import_file("synthetic")),
                     ("Apply filters", self.reload_rounds))
        round_hint = label("Completed rounds appear automatically after the Chrome tab connects.", "muted")
        round_hint.setWordWrap(True)
        self.pages["Round Tracker"].addWidget(round_hint)
        self.table("Round Tracker")
        self.protocol_view = Qt.QComboBox()
        self.protocol_view.setAccessibleName("Protocol inventory view")
        self.protocol_view.addItems(["Event schemas", "HTTP resources", "Observed frames"])
        self.pages["Protocol Explorer"].addWidget(self.protocol_view)
        self.table("Protocol Explorer")
        self.report("Pre-Round Research").setPlainText(
            "Live feature eligibility is unverified. The offline experiment uses the previous "
            "completed round only when its crash timestamp precedes the current round start."
        )
        self.buttons("Statistics", ("Refresh statistics", self.calculate))
        self.statistics_session = Qt.QLabel("Uses the selected Round Tracker session.")
        self.pages["Statistics"].addWidget(self.statistics_session)
        self.last_statistics = None
        self.chart_view = QtCharts.QChartView()
        self.chart_view.setMinimumHeight(220)
        statistics_metrics = Qt.QHBoxLayout()
        self.statistics_values = []
        for title in ("Completed rounds", "Median", "Mean", "Maximum"):
            widget, value = metric(title)
            statistics_metrics.addWidget(widget, 1)
            self.statistics_values.append(value)
        self.pages["Statistics"].addLayout(statistics_metrics)
        self.chart_view.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        chart_card, chart_layout = card()
        chart_layout.addWidget(label("Multiplier distribution", "section"))
        self.chart_view.chart().setBackgroundBrush(QtGui.QColor("#151f30"))
        self.chart_empty = label("No completed rounds in this session.", "muted")
        self.chart_empty.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        chart_layout.addWidget(self.chart_empty, 1)
        chart_layout.addWidget(self.chart_view, 1)
        self.chart_view.hide()
        self.pages["Statistics"].addWidget(chart_card, 1)
        self.statistics = self.report("Statistics")
        self.statistics.setMaximumHeight(160)
        self.add_details_toggle("Statistics", self.statistics, "Show statistics data")

        self.prediction_tabs = Qt.QTabWidget()
        self.prediction_tabs.setDocumentMode(True)
        self.prediction_tabs.tabBar().setDrawBase(False)
        self.prediction_tabs.setAccessibleName("Prediction research views")
        self.pages["Prediction Research"].addWidget(self.prediction_tabs, 1)
        prediction_pages = {}
        for name in ("Live research", "Time comparison", "History by time", "Patterns", "Backtest", "Diagnostics"):
            page = Qt.QWidget()
            panel = Qt.QVBoxLayout(page)
            panel.setContentsMargins(0, 12, 4, 4)
            panel.setSpacing(12)
            scroll = Qt.QScrollArea()
            scroll.setFrameShape(Qt.QFrame.Shape.NoFrame)
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setWidget(page)
            self.prediction_tabs.addTab(scroll, name)
            prediction_pages[name] = panel

        self.threshold = Qt.QDoubleSpinBox()
        self.threshold.setRange(1.0, 1_000_000.0)
        self.threshold.setValue(2.0)
        self.threshold.setPrefix("Threshold ≥ ")
        self.threshold.setSuffix("×")
        self.threshold.setAccessibleName("Offline experiment threshold")
        self.prediction_tabs.setCornerWidget(self.threshold)

        live_card, live_layout = card("lead")
        live_layout.addWidget(label("Latest verified result", "section"))
        self.live_multiplier = label("—", "forecast")
        live_layout.addWidget(self.live_multiplier)
        self.live_forecast = label("Waiting for a verified start and result.", "muted")
        self.live_forecast.setWordWrap(True)
        self.live_forecast.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        live_layout.addWidget(self.live_forecast)
        live_layout.addStretch()
        self.live_freshness = label("", "muted")
        self.live_freshness.setWordWrap(True)
        live_layout.addWidget(self.live_freshness)

        forecast_card, forecast_layout = card()
        forecast_layout.addWidget(label("Historical median", "section"))
        self.history_median = label("—", "forecast")
        forecast_layout.addWidget(self.history_median)
        self.forecast = label("Waiting for verified historical rounds.", "muted")
        self.forecast.setWordWrap(True)
        forecast_layout.addWidget(self.forecast)
        forecast_layout.addStretch()
        forecast_metrics = Qt.QHBoxLayout()
        forecast_metrics.setSpacing(12)
        forecast_metrics.addWidget(live_card, 3)
        forecast_metrics.addWidget(forecast_card, 2)
        forecast_page = prediction_pages["Live research"]
        forecast_page.addLayout(forecast_metrics)
        self.model_status = label("No reliable live predictive signal. Model evaluation is available in Backtest.", "muted")
        self.model_status.setWordWrap(True)
        forecast_page.addWidget(self.model_status)
        forecast_page.addStretch()

        history_page = prediction_pages["History by time"]
        history_options = Qt.QHBoxLayout()
        self.history_window = Qt.QComboBox()
        self.history_window.setAccessibleName("Historical time window")
        self.history_window.addItems(WINDOWS)
        self.history_window.setCurrentText("All available data")
        self.history_group = Qt.QComboBox()
        self.history_group.setAccessibleName("Group historical results by")
        self.history_group.addItems(GROUPS)
        for widget in (self.history_window, self.history_group):
            history_options.addWidget(widget)
            widget.currentIndexChanged.connect(self.request_live_refresh)
        history_options.addStretch()
        history_page.addLayout(history_options)
        history_page.addWidget(label("Istanbul round starts · 95% interval for the observed 2× rate", "muted"))
        self.history_group_status = label("Waiting for verified observations.", "muted")
        history_page.addWidget(self.history_group_status)
        history_table = self.table("Prediction Research", layout=history_page, name="History by time")
        history_table.setMinimumHeight(250)
        history_table.horizontalHeader().setSectionResizeMode(Qt.QHeaderView.ResizeMode.ResizeToContents)

        patterns = Qt.QGridLayout()
        patterns.setHorizontalSpacing(12)
        patterns.setVerticalSpacing(12)
        patterns.setColumnStretch(0, 1)
        patterns.setColumnStretch(1, 1)
        context_card, context_layout = card()
        context_layout.addWidget(label("Time and round context", "section"))
        self.context_summary = label("Waiting for timed feed results.", "muted")
        self.context_summary.setWordWrap(True)
        context_layout.addWidget(self.context_summary)
        patterns.addWidget(context_card, 0, 0)
        comparison_card, comparison_layout = card()
        comparison_card.setMaximumWidth(680)
        comparison_layout.addWidget(label("Same time across dates", "section"))
        comparison_layout.addWidget(label("Round start time · Europe/Istanbul", "muted"))
        time_range = Qt.QHBoxLayout()
        self.comparison_start = Qt.QTimeEdit()
        self.comparison_end = Qt.QTimeEdit()
        self.comparison_start_label = label("Time", "muted")
        self.comparison_end_label = label("Until", "muted")
        for field, caption in ((self.comparison_start, self.comparison_start_label),
                               (self.comparison_end, self.comparison_end_label)):
            field.setDisplayFormat("HH:mm:ss")
            field.setKeyboardTracking(False)
            field.setAccessibleName(caption.text())
            field.setToolTip("Overnight windows use the date they start. Equal times select a full day.")
            field.timeChanged.connect(self.change_comparison_window)
            caption.setBuddy(field)
            time_range.addWidget(caption)
            time_range.addWidget(field)
        self.comparison_mode = Qt.QComboBox()
        self.comparison_mode.setAccessibleName("Time match")
        self.comparison_mode.addItem("Match one minute", 60)
        self.comparison_mode.addItem("Match one second", 1)
        self.comparison_mode.addItem("Custom window", None)
        self.comparison_mode.currentIndexChanged.connect(self.change_comparison_window)
        time_range.addWidget(self.comparison_mode)
        self.comparison_follow = Qt.QCheckBox("Follow current time")
        self.comparison_follow.setToolTip(
            "Update from the Istanbul clock every second. Minute mode matches the current clock minute."
        )
        self.comparison_follow.setChecked(True)
        self.comparison_follow.toggled.connect(self.change_comparison_window)
        time_range.addWidget(self.comparison_follow)
        time_range.addStretch()
        comparison_layout.addLayout(time_range)
        self.comparison_rounds = ()
        round_options = Qt.QHBoxLayout()
        date_label = label("Date", "muted")
        self.round_date = Qt.QComboBox()
        self.round_date.setAccessibleName("Date for individual round results")
        self.round_date.setToolTip("For overnight windows, dates refer to the start of the window.")
        date_label.setBuddy(self.round_date)
        round_options.addWidget(date_label)
        self.round_date.currentTextChanged.connect(self.reset_round_page)
        round_options.addWidget(self.round_date)
        round_options.addStretch()
        self.round_summary_toggle = Qt.QCheckBox("Show daily summary")
        round_options.addWidget(self.round_summary_toggle)
        comparison_layout.addLayout(round_options)

        detail = self.table("Prediction Research", layout=comparison_layout, name="Individual rounds")
        detail.setAccessibleName("Individual round scores at the same time across dates")
        detail.horizontalHeader().setSectionResizeMode(Qt.QHeaderView.ResizeMode.Stretch)
        detail.verticalHeader().setDefaultSectionSize(32)
        detail.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        round_footer = Qt.QHBoxLayout()
        self.round_page = 0
        self.round_previous = Qt.QPushButton("Previous")
        self.round_next = Qt.QPushButton("Next")
        self.round_previous.clicked.connect(lambda: self.change_round_page(-1))
        self.round_next.clicked.connect(lambda: self.change_round_page(1))
        self.round_page_status = label("", "muted")
        round_footer.addWidget(self.round_page_status, 1)
        round_footer.addWidget(self.round_previous)
        round_footer.addWidget(self.round_next)
        comparison_layout.addLayout(round_footer)

        self.comparison_table = self.table("Prediction Research", layout=comparison_layout, name="Time comparison")
        self.comparison_table.setAccessibleName("Daily summary for the selected time window")
        self.comparison_table.horizontalHeader().setSectionResizeMode(Qt.QHeaderView.ResizeMode.Stretch)
        self.comparison_table.setFixedHeight(230)
        self.comparison_table.hide()
        self.round_summary_toggle.toggled.connect(self.comparison_table.setVisible)
        self.round_summary_toggle.toggled.connect(self.show_time_comparison)
        self.daily_round_times = {}
        self.all_round_times = ()
        self.comparison_table.cellClicked.connect(
            lambda row, _: self.round_date.setCurrentText(self.comparison_table.item(row, 0).text())
        )
        self.change_comparison_window()
        with QtCore.QSignalBlocker(self.comparison_end):
            self.comparison_end.setTime(self.comparison_start.time().addSecs(60))
        comparison_row = Qt.QHBoxLayout()
        comparison_row.addWidget(comparison_card, 1)
        comparison_row.addStretch()
        prediction_pages["Time comparison"].addLayout(comparison_row)
        prediction_pages["Time comparison"].addStretch()
        log_card, log_layout = card()
        log_layout.addWidget(label("Log-chart patterns", "section"))
        self.log_chart_summary = label("Waiting for timed feed results.", "muted")
        self.log_chart_summary.setWordWrap(True)
        log_layout.addWidget(self.log_chart_summary)
        patterns.addWidget(log_card, 0, 1)
        high_card, high_layout = card()
        high_layout.addWidget(label("High multipliers", "section"))
        self.high_round_rates = label("Waiting for timed feed results.", "muted")
        self.high_round_rates.setWordWrap(True)
        high_layout.addWidget(self.high_round_rates)
        patterns.addWidget(high_card, 1, 0)
        pattern_card, pattern_layout = card()
        pattern_layout.addWidget(label("Streak discovery", "section"))
        pattern_layout.addWidget(label("Sequences before a round above 5×", "muted"))
        self.pattern_status = label("Waiting for timed feed results.")
        self.pattern_status.setWordWrap(True)
        self.pattern_rates = label("", "muted")
        self.pattern_rates.setWordWrap(True)
        pattern_layout.addWidget(self.pattern_status)
        pattern_layout.addWidget(self.pattern_rates)
        patterns.addWidget(pattern_card, 1, 1)
        run_patterns = Qt.QPushButton("Analyze saved patterns")
        run_patterns.clicked.connect(self.analyze_patterns)
        prediction_pages["Patterns"].addWidget(run_patterns, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
        prediction_pages["Patterns"].addLayout(patterns)
        prediction_pages["Patterns"].addStretch()

        backtest_page = prediction_pages["Backtest"]
        experiment_controls = Qt.QHBoxLayout()
        self.experiment_source = Qt.QComboBox()
        self.experiment_source.setAccessibleName("Experiment data source")
        self.experiment_source.addItems(("Verified archive and live feed", "Selected Round Tracker session"))
        experiment_controls.addWidget(self.experiment_source)
        self.experiment_button = Qt.QPushButton("Run walk-forward experiment")
        self.experiment_button.setProperty("role", "primary")
        self.experiment_button.clicked.connect(self.run_experiment)
        experiment_controls.addWidget(self.experiment_button)
        self.time_validation_button = Qt.QPushButton("Test Istanbul time features")
        self.time_validation_button.clicked.connect(self.start_time_validation)
        experiment_controls.addWidget(self.time_validation_button)
        experiment_controls.addStretch()
        backtest_page.addLayout(experiment_controls)
        self.experiment_status = label("", "muted")
        self.experiment_status.setWordWrap(True)
        self.experiment_status.hide()
        backtest_page.addWidget(self.experiment_status)
        self.prediction = self.report("Prediction Research", layout=backtest_page)
        self.prediction.setMinimumHeight(200)
        self.prediction.hide()
        legacy = Qt.QPushButton("Show saved forecast history")
        legacy.clicked.connect(self.load_saved_forecasts)
        backtest_page.addWidget(legacy, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
        legacy_table = self.table("Prediction Research", layout=backtest_page)
        legacy_table.setMinimumHeight(160)
        legacy_table.hide()
        backtest_page.addStretch()
        self.pipeline_report = self.report("Prediction Research", layout=prediction_pages["Diagnostics"])
        self.pipeline_observation = label("No verified observations.", "muted")
        prediction_pages["Diagnostics"].insertWidget(0, self.pipeline_observation)
        self.pipeline_report.setMinimumHeight(300)
        self.prediction_tabs.currentChanged.connect(self.prediction_tab_changed)
        self.prediction_tab_changed()
        self.research_panel = ResearchPanel(DATABASE, self.timings, development_only=v4)
        self.pages["Research Lab"].addWidget(self.research_panel, 1)
        fairness = self.pages["Provably-Fair Verifier"]
        limitation = label("Provider multiplier and nonce checks require a documented algorithm and matching reveal data.",
                           "muted")
        limitation.setWordWrap(True)
        fairness.addWidget(limitation)
        self.fairness_algorithm = Qt.QComboBox()
        self.fairness_algorithm.setAccessibleName("Fairness hash algorithm")
        self.fairness_algorithm.addItems(("SHA-256", "HMAC-SHA-256"))
        self.fairness_expected = Qt.QLineEdit()
        self.fairness_expected.setPlaceholderText("Expected hexadecimal digest")
        self.fairness_round = Qt.QLineEdit()
        self.fairness_round.setPlaceholderText("Captured round ID (optional), such as feed-42")
        self.fairness_reveal = Qt.QLineEdit()
        self.fairness_reveal.setPlaceholderText("Exact revealed UTF-8 input")
        self.fairness_reveal.setEchoMode(Qt.QLineEdit.EchoMode.Password)
        self.fairness_key = Qt.QLineEdit()
        self.fairness_key.setPlaceholderText("HMAC key")
        self.fairness_key.setEchoMode(Qt.QLineEdit.EchoMode.Password)
        self.fairness_key.hide()
        self.fairness_algorithm.currentIndexChanged.connect(lambda index: self.fairness_key.setVisible(bool(index)))
        for control in (self.fairness_algorithm, self.fairness_round, self.fairness_expected,
                        self.fairness_reveal, self.fairness_key):
            fairness.addWidget(control)
        self.buttons("Provably-Fair Verifier", ("Verify digest", self.verify_fairness),
                     ("Import round proofs", self.import_fairness_proofs),
                     ("Show recent checks", self.show_fairness_history))
        self.fairness_result = self.report("Provably-Fair Verifier")
        settings = self.pages["Settings and Logs"]
        settings_card, settings_layout = card()
        settings_layout.addWidget(label("Capture configuration", "section"))
        configuration = label(f"Target  {TARGET}\nDatabase  {DATABASE}", "muted")
        configuration.setWordWrap(True)
        configuration.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        settings_layout.addWidget(configuration)
        if self.reliability:
            self.observation_progress = label("Observation active · waiting for first sample", "muted")
            self.observation_progress.setAccessibleName("Observation progress")
            settings_layout.addWidget(self.observation_progress)
        browser_label = label("Separate-profile browser", "muted")
        self.capture_browser = Qt.QComboBox()
        for channel, (name, _) in BROWSERS.items():
            self.capture_browser.addItem(name, channel)
        self.capture_browser.setAccessibleName(browser_label.text())
        browser_label.setBuddy(self.capture_browser)
        self.capture_browser.currentIndexChanged.connect(
            lambda _: self.capture_buttons[1].setText(f"Open separate {self.capture_browser.currentText()} profile"),
        )
        settings_layout.addWidget(browser_label)
        settings_layout.addWidget(self.capture_browser)
        settings.addWidget(settings_card)
        self.mobile_settings = MobileSettings()
        settings.addWidget(self.mobile_settings)
        self.mobile_status_timer = QtCore.QTimer(self, interval=10000)
        self.mobile_status_timer.timeout.connect(self.mobile_settings.publish)
        self.mobile_status_timer.start()
        self.hosts = Qt.QLineEdit()
        self.hosts.setPlaceholderText("Additional public WebSocket hostnames (comma-separated)")
        settings.addWidget(self.hosts)
        self.buttons("Settings and Logs", ("Back up database", self.backup_database))
        self.table("Settings and Logs")
        self.v4 = None
        if v4:
            from .studio.v4_desktop import ResearchDesktop

            self.v4 = ResearchDesktop(self, DATABASE, DATA)
        self.shell.changed.connect(self.workspace_changed)
        self.research_panel.formulas.archive_ready.connect(self.reload_archive)
        self.research_panel.adaptive.archive_ready.connect(self.reload_archive)
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(250)
        self.tick_count = 0
        self.schedule(lambda: initialize(DATABASE), self.database_initialized)
        self.clock_timer = QtCore.QTimer(self, interval=1000)
        self.clock_timer.timeout.connect(self.update_istanbul_clock)
        self.clock_timer.start()
        self.update_istanbul_clock()

    def open_page(self, page):
        self.shell.open_page(page)

    def open_time_comparison(self):
        self.open_page("Prediction Research")
        self.prediction_tabs.setCurrentIndex(1)

    def workspace_changed(self, page):
        if self.v4:
            self.v4.enter(page)
        if page == "Built-in Browser":
            self.embedded_browser.enter()
        if page == "Calendar" and not self.calendar_loaded and self.live_ready:
            self.reload_calendar()
        self.refresh_if_idle()

    def external_capture_setup(self, channel):
        self.capture_browser.setCurrentIndex(self.capture_browser.findData(channel))
        self.open_page("Built-in Browser")
        self.capture_buttons[1].setFocus()

    def reload_archive(self, *, explicit=False):
        if explicit:
            self.archive_reload_target = self.replay.record
        if self.archive_pending:
            return
        self.archive_pending = True

        def read():
            skipped = []
            try:
                archive = load_archive(DATABASE, lambda: skipped.append(1))
                return archive, len(skipped), False
            except sqlite3.Error:
                return (None, ((), {})), len(skipped), True

        def display(result):
            self.archive_pending = False
            reload_target = self.archive_reload_target
            self.archive_reload_target = None
            (record, matched), skipped, failed = result
            warning = ("Saved research could not be read. Try reloading." if failed else
                       f"Integrity check skipped {skipped} invalid archive record(s)." if skipped else "")
            if record and record.get("historical_training_provenance") == "not independently established":
                warning = f"{warning} Historical training provenance is unverified.".strip()
            if not (self.replay.record or {}).get("registry_job_id") or self.replay.record is reload_target:
                self.replay.archive_warning.setText(warning)
                self.replay.archive_warning.setVisible(bool(warning))
                self.replay.load(record, matched)
            self.leaderboard.archive_warning.setText(warning)
            self.leaderboard.archive_warning.setVisible(bool(warning))
            self.leaderboard.load(record, matched)
            self.research_panel.registry_view.load(record)
            self.dashboard_formula_count.setText(f'{len(record["candidates"]):,}' if record else "—")
            self.dashboard_validated_count.setText(f'{len(record.get("validated", ())):,}' if record else "—")
            self.dashboard_archive.setText(
                f'{len(matched[0]):,} matched holdout rounds across {len(matched[1])} scored formulas' if record
                else warning or "No complete scored archive")
            if warning:
                self.set_status(warning)

        if not self.schedule(read, display):
            self.archive_pending = False
            self.archive_reload_target = None

    def reload_calendar(self):
        if self.calendar_pending:
            return
        self.calendar_pending = True

        def read():
            from .temporal_diagnostics import weekly_report

            try:
                rounds, _ = load_rounds(DATABASE)
                return (rounds, load_regime_archive(DATABASE), weekly_report(rounds)), False
            except (sqlite3.Error, ValueError, KeyError):
                return ((), None, None), True

        def display(result):
            self.calendar_pending = False
            (rounds, regimes, weekly), error = result
            if error:
                self.set_status("Could not load the Istanbul calendar. Check database integrity and reload.")
                return
            self.calendar_loaded = True
            self.calendar.load_history(rounds, weekly)
            self.calendar.load_regimes(regimes)

        if not self.schedule(read, display):
            self.calendar_pending = False

    def open_formula(self, key):
        self.open_page("Formula Comparison")
        self.replay.select_formula(key)

    def archive_tolerance(self, identifier, unit, limit):
        self.schedule(lambda: save_tolerance_review(DATABASE, identifier, unit, limit),
                      lambda record: self.set_status(
                          f'Tolerance review saved · {record["shared_rounds"]:,} shared holdout rounds'))

    def dashboard_data(self):
        _, [activity] = self.query(
            """SELECT (SELECT count(*) FROM raw_messages),
               (SELECT count(*) FROM connections),
               (SELECT count(*) FROM (SELECT r.round_id,r.started,r.crashed,r.multiplier
                FROM capture_rounds r JOIN capture_sessions ON capture_sessions.id=r.session_id
                WHERE source='live' AND multiplier IS NOT NULL AND r.quarantined=0 AND r.duplicate_of IS NULL
                GROUP BY r.round_id,r.started,r.crashed,r.multiplier)),
               (SELECT count(*) FROM application_errors),
               (SELECT count(*) FROM raw_messages WHERE observed>=
                strftime('%Y-%m-%dT%H:%M:%f','now','-10 seconds') || '000+00:00')"""
        )
        _, recent = self.query(
            """WITH latest AS (
                SELECT round_id, multiplier, coalesce(crashed,first_seen) AS observed,
                       r.rowid AS position,
                       row_number() OVER (PARTITION BY r.round_id,r.started,r.crashed,r.multiplier
                           ORDER BY r.canonical DESC,r.rowid DESC) AS preference
                FROM capture_rounds r JOIN capture_sessions ON capture_sessions.id=r.session_id
                WHERE source='live' AND multiplier IS NOT NULL AND r.quarantined=0 AND r.duplicate_of IS NULL
            )
            SELECT round_id,multiplier FROM latest WHERE preference=1
            ORDER BY observed DESC, position DESC LIMIT 32"""
        )
        return activity, recent

    def show_dashboard(self, result):
        (messages, connections, total, errors, rate), recent = result
        latest = f"{recent[0][1]:.2f}×" if recent else "—"
        self.stats_header.setText("SQLite connected")
        for widget, value in zip(self.dashboard_values, (latest, f"{total:,}", f"{messages:,}", f"{rate / 10:.1f}")):
            widget.setText(value)
        history = tuple((identifier.removeprefix("feed-"), value) for identifier, value in reversed(recent))
        if history != self.dashboard_rounds:
            self.dashboard_rounds = history
            draw_history(self)
        values = [value for _, value in history]
        shapes = log_chart_shapes(values)
        self.trend_pattern.setVisible(bool(shapes))
        self.trend_pattern.setText(f"Latest shape · {shapes[0]}" if shapes else "")
        self.recent_empty.setVisible(not recent)
        for index, (row, identifier_label, multiplier_label) in enumerate(self.recent_rows):
            row.setVisible(index < len(recent))
            if index < len(recent):
                identifier, multiplier = recent[index]
                identifier_label.setText(identifier.removeprefix("feed-"))
                multiplier_label.setText(f"{multiplier:.2f}×")
        self.feed_summary.setText(f"{connections:,} observed connections  ·  {errors:,} logged capture errors")

    def add_details_toggle(self, page, widget, text):
        widget.hide()
        toggle = Qt.QCheckBox(text)
        toggle.toggled.connect(widget.setVisible)
        self.pages[page].insertWidget(self.pages[page].indexOf(widget), toggle)

    def report(self, page, *, layout=None):
        box = Qt.QPlainTextEdit()
        box.setReadOnly(True)
        (layout if layout is not None else self.pages[page]).addWidget(box)
        return box

    def table(self, page, *, layout=None, name=None):
        table = Qt.QTableWidget()
        table.setEditTriggers(Qt.QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(Qt.QAbstractItemView.SelectionBehavior.SelectRows)
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        table.setWordWrap(False)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(35)
        table.horizontalHeader().setDefaultAlignment(QtCore.Qt.AlignmentFlag.AlignLeft)
        table.horizontalHeader().setMinimumSectionSize(72)
        (layout if layout is not None else self.pages[page]).addWidget(table)
        self.tables[name or page] = table
        return table

    def buttons(self, page, *actions):
        row = Qt.QHBoxLayout()
        buttons = []
        for label, action in actions:
            button = Qt.QPushButton(label)
            button.clicked.connect(action)
            row.addWidget(button)
            buttons.append(button)
        row.addStretch()
        self.pages[page].addLayout(row)
        return buttons

    def set_status(self, text):
        self.status.setText(text)

    def capture_badge(self, text, state):
        if self.reliability:
            self.reliability.connection({"live": "connected", "error": "error",
                                         "waiting": "waiting", "idle": "idle"}.get(state, "unknown"))
        self.capture_state.setText(text)
        self.capture_state.setProperty("state", state)
        style = self.capture_state.style()
        style.unpolish(self.capture_state)
        style.polish(self.capture_state)
        self.mobile_settings.publish()

    def show_current_capture_status(self, generation, text):
        if generation == self.capture_generation:
            self.show_capture_status(text)

    def show_capture_status(self, text):
        # The paired relay's typed state owns both Chrome indicators.
        if self.chrome_controls and text.startswith("Chrome tab disconnected"):
            return
        interrupted = text.startswith(("Browser interrupted", "Capture interrupted"))
        retrying = text.endswith(". Retrying in 5 seconds.")
        failed = text.startswith("Capture failed")
        if self.reliability:
            if failed or interrupted or (retrying and self.capture_state.property("state") == "live"):
                self.reliability.event("disconnects")
            if failed or text == OBSERVATION_DATABASE_RETRY:
                self.reliability.event("errors")
        self.set_status(text)
        if text == "Capture stopped" or failed:
            if failed:
                self.capture_badge("Connection failed" if self.chrome_controls else "Capture error", "error")
            else:
                self.capture_badge("Capture idle", "idle")
            for button in self.capture_buttons[:2]:
                button.setEnabled(True)
            self.capture_buttons[-1].setEnabled(False)
            self.pairing_panel.hide()
        elif interrupted or retrying:
            self.capture_badge("Reconnecting", "waiting")
            if self.reliability:
                self.reliability.connection("reconnecting")
        elif text == "Capture data gaps unresolved.":
            self.capture_badge("Capture gaps unresolved", "waiting")
        elif text.startswith(OBSERVATION_PAGE_UNAVAILABLE):
            self.capture_badge("Provider page unavailable", "waiting")
        elif not self.chrome_controls and text.startswith(("Connected to", "Chrome connected", "Google Chrome connected",
                              "Microsoft Edge connected", "History result", "Chart result")):
            self.capture_badge("Capture connected", "live")


    def stop_capture(self):
        if self.chrome_controls:
            self.chrome_controls.pause_requested.set()
        self.capture_worker.request_stop(lambda complete: QtCore.QTimer.singleShot(6000, complete))
        self.capture_buttons[-1].setEnabled(False)
        self.capture_badge("Stopping capture", "waiting")

    def schedule(self, action, callback):
        if not self.background.submit(action, callback):
            self.set_status("Background work is busy. Retry when it finishes.")
            return False
        return True

    def tick(self):
        self.update_chrome_controls()
        for future, callback in self.background.ready():
            try:
                callback(future.result())
            except Exception as exc:
                if self.reliability:
                    self.reliability.event("errors")
                failure = calculation_failure(exc)
                self.set_status(f"Background task · {failure.code} · {failure.detail}")
        self.tick_count += 1
        if self.reliability and self.tick_count % 4 == 0:
            self.observation_progress.setText(self.reliability.progress())
        self.live_tick()
        if self.tick_count % 8 == 0 and not self.background.pending:
            self.refresh()

    def refresh_if_idle(self):
        if not self.background.pending:
            self.refresh()

    def query(self, sql, params=()):
        def read():
            with closing(connect(DATABASE, read_only=True)) as db:
                cursor = db.execute(sql, params)
                return [c[0] for c in cursor.description], [tuple(row) for row in cursor]
        return self.timings.call("desktop-db-query", read) if self.timings else read()

    def fill(self, name, result):
        table = self.tables[name]
        headers, rows = result
        if getattr(table, "last_result", None) == result:
            return
        table.last_result = result
        table.setUpdatesEnabled(False)
        table.clear()
        table.setColumnCount(len(headers))
        table.setHorizontalHeaderLabels([
            header.capitalize() + " (Istanbul)" if header in ("observed", "started", "crashed")
            else "Chance >5×" if header == "over_five"
            else header.replace("_", " ").capitalize()
            for header in headers
        ])
        widths = {"round_id": 124, "observed": 155, "started": 155, "crashed": 155,
                  "multiplier": 108, "target": 145, "event": 145, "direction": 90,
                  "url": 190, "protocol": 115, "id": 74, "session_id": 88}
        if name == "Prediction Research":
            widths.update(round_id=92, estimate=78, actual=72, signed_error=98, timing=112,
                          over_five=97, model=110)
        table.horizontalHeader().setStretchLastSection(True)
        for column, header in enumerate(headers):
            table.setColumnWidth(column, widths.get(header, 160))
        if name == "Live Monitor":
            header = table.horizontalHeader()
            for index, field in enumerate(("observed", "event", "direction", "protocol", "url", "id")):
                logical = headers.index(field)
                header.moveSection(header.visualIndex(logical), index)
            for field in ("parsed", "payload"):
                table.setColumnHidden(headers.index(field), True)
        table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                if value is not None:
                    full = str(value)
                    if headers[j] == "multiplier":
                        item = Qt.QTableWidgetItem(f"{value:.2f}×")
                        item.setForeground(QtGui.QColor("#77e8cb"))
                    elif headers[j] in ("observed", "started", "crashed"):
                        try:
                            display = istanbul(full).strftime("%d %b %H:%M:%S")
                        except ValueError:
                            display = "—"
                            full = "Invalid timestamp"
                        item = Qt.QTableWidgetItem(display)
                        item.setToolTip(full)
                    else:
                        if name == "Settings and Logs" and headers[j] == "detail":
                            full = public_error_detail(full)
                        elif name == "Protocol Explorer":
                            sanitizer = {"target": public_event, "url": public_origin, "origin": public_origin,
                                         "fields": public_schema_fields}.get(headers[j])
                            if sanitizer:
                                full = sanitizer(full)
                        item = Qt.QTableWidgetItem(full[:250])
                        if name == "Prediction Research":
                            item.setToolTip(full)
                    item.setData(QtCore.Qt.ItemDataRole.UserRole, full)
                    table.setItem(i, j, item)
        table.setUpdatesEnabled(True)

    def inspect_message(self):
        table = self.tables["Live Monitor"]
        row = table.currentRow()
        if row >= 0:
            items = [table.item(row, column) for column in (9, 10)]
            self.detail.setPlainText("\n\n".join(
                item.data(QtCore.Qt.ItemDataRole.UserRole) or "" for item in items if item
            ))
        else:
            self.detail.clear()

    def filter_values(self):
        return tuple(value for field in self.filters for value in (field.text(), field.text()))

    def refresh(self):
        page = self.shell.current_page
        if page == "Dashboard":
            self.schedule(self.dashboard_data, self.show_dashboard)
        elif page == "Live Monitor" and not self.paused.isChecked():
            filters = self.filter_values()

            def messages():
                headers, rows = self.query(LIVE_QUERY + " LIMIT 120", filters)
                return headers, [tuple(sanitized_record(zip(headers, row)).values()) for row in rows]

            self.schedule(messages, lambda result: self.fill(page, result))
        elif page == "Protocol Explorer":
            sql = (
                "SELECT * FROM protocol_schemas ORDER BY last_seen DESC LIMIT 200",
                "SELECT * FROM resource_observations ORDER BY last_seen DESC LIMIT 200",
                "SELECT * FROM frames ORDER BY last_seen DESC LIMIT 200",
            )[self.protocol_view.currentIndex()]
            self.schedule(lambda: self.query(sql), lambda result: self.fill(page, result))
        elif page == "Settings and Logs":
            self.schedule(lambda: self.query(
                "SELECT observed,detail FROM application_errors ORDER BY id DESC LIMIT 120"),
                lambda result: self.fill(page, result))
        elif page == "Database Intelligence":
            self.schedule(lambda: inventory(DATABASE), self.database_view.update_inventory)
        elif page in ("Round Tracker", "Statistics"):
            self.schedule(lambda: self.query(
                "SELECT id,source FROM capture_sessions ORDER BY id DESC"),
                lambda result: self.update_sessions(page, result))

    def update_sessions(self, page, result):
        _, sessions = result
        current = self.sessions.currentData() if self.sessions.currentIndex() > 0 else None
        if [self.sessions.itemData(i) for i in range(self.sessions.count())] != [i for i, _ in sessions]:
            self.sessions.clear()
            for session, source in sessions:
                self.sessions.addItem(f"Session {session}  |  {source}", session)
            index = self.sessions.findData(current)
            if index >= 0:
                self.sessions.setCurrentIndex(index)
        if self.sessions.count():
            if page == "Round Tracker":
                self.reload_rounds()
            else:
                self.calculate()

    def selection(self):
        session = self.sessions.currentData()
        if session is None:
            self.set_status("Select a session in Round Tracker")
            return None
        try:
            lower, upper = [timestamp(box.text()) if box.text() else ""
                            for box in (self.from_time, self.until_time)]
            if lower and upper and lower >= upper:
                raise ValueError("The start of the filter must precede its end")
        except ValueError as exc:
            self.set_status(str(exc))
            return None
        return session, lower, upper

    def reload_rounds(self):
        if selected := self.selection():
            session, lower, upper = selected
            self.schedule(lambda: self.query(
                """SELECT round_id, first_seen AS observed, started, crashed, multiplier, evidence, occurrence_id,
                          CASE WHEN quarantined=1 THEN 'Quarantined' WHEN duplicate_of IS NOT NULL THEN 'Duplicate capture'
                               WHEN started IS NULL OR crashed IS NULL THEN 'Incomplete timing' ELSE 'Captured' END AS status
                FROM capture_rounds
                WHERE session_id=? AND multiplier IS NOT NULL AND (?='' OR COALESCE(started,first_seen)>=?)
                AND (?='' OR COALESCE(started,first_seen)<?)
                ORDER BY COALESCE(started,first_seen) DESC,rowid DESC LIMIT 500""", (session, lower, lower, upper, upper)),
                lambda result: self.fill("Round Tracker", result))

    def calculate(self):
        if selected := self.selection():
            self.statistics_session.setText(f"Session {selected[0]}")
            threshold = self.threshold.value()
            def work():
                with closing(connect(DATABASE)) as db:
                    return summarize(completed(db, *selected, occurrence_history=True), threshold)
            self.schedule(work, self.show_statistics)

    def show_statistics(self, result):
        if result == self.last_statistics:
            return
        self.last_statistics = result
        self.show_report(self.statistics, result)
        for widget, key in zip(self.statistics_values, ("rounds", "median", "mean", "maximum")):
            value = result.get(key)
            widget.setText("—" if value is None else f"{value:,}" if key == "rounds" else f"{value:.2f}×")
        chart = self.chart_view.chart()
        chart.removeAllSeries()
        for axis in chart.axes():
            chart.removeAxis(axis)
            axis.deleteLater()
        chart.setTheme(QtCharts.QChart.ChartTheme.ChartThemeDark)
        chart.setBackgroundBrush(QtGui.QColor("#151f30"))
        chart.setMargins(QtCore.QMargins(2, 4, 2, 2))
        histogram = result.get("histogram")
        self.chart_empty.setVisible(not histogram)
        self.chart_view.setVisible(bool(histogram))
        if histogram:
            bars = QtCharts.QBarSet("Completed rounds")
            bars.append(list(histogram.values()))
            bars.setColor(QtGui.QColor("#65e6c7"))
            bars.setBorderColor(QtGui.QColor("#65e6c7"))
            series = QtCharts.QBarSeries()
            series.append(bars)
            chart.addSeries(series)
            categories = QtCharts.QBarCategoryAxis()
            categories.append(list(histogram))
            categories.setGridLineVisible(False)
            categories.setLabelsColor(QtGui.QColor("#b9c8dd"))
            chart.addAxis(categories, QtCore.Qt.AlignmentFlag.AlignBottom)
            series.attachAxis(categories)
            count = QtCharts.QValueAxis()
            maximum = max(histogram.values())
            step = max(1, math.ceil(maximum / 5))
            count.setRange(0, step * max(1, math.ceil(maximum / step)))
            count.setTickType(QtCharts.QValueAxis.TickType.TicksDynamic)
            count.setTickAnchor(0)
            count.setTickInterval(step)
            count.setGridLineColor(QtGui.QColor("#30425a"))
            count.setLabelsColor(QtGui.QColor("#b9c8dd"))
            count.setLabelFormat("%d")
            chart.addAxis(count, QtCore.Qt.AlignmentFlag.AlignLeft)
            series.attachAxis(count)
        chart.legend().hide()

    def database_initialized(self, _):
        if self.v4:
            self.v4.start()
        if self.reliability:
            self.reliability.start()
        self.stats_header.setText("SQLite connected")
        self.live_ready = True
        self.request_live_refresh()
        self.schedule(lambda: latest_time_validation(DATABASE), self.show_time_validation)
        self.dashboard_db.setText("SQLite connected · schema readable")
        self.refresh()
        self.reload_archive()
        if self.shell.current_page == "Calendar":
            self.reload_calendar()

    def update_istanbul_clock(self):
        now = self.live_clock.read()
        self.istanbul_clock.setText(now.strftime("Istanbul  %d %b  %H:%M:%S"))
        self.calendar.set_clock(now)
        self.istanbul_clock.setToolTip(now.isoformat(timespec="seconds"))
        self.show_freshness(now)
        self.research_panel.formulas.set_clock(now)
        self.research_panel.adaptive.set_clock(now)
        self.sync_comparison_clock(now)
        self.formula_forecast_view.set_istanbul_clock(now)
        self.database_view.refresh_age(now)
        if self.formula_forecast_view.isVisible():
            self.request_live_refresh()

    def prediction_tab_changed(self):
        tab = self.prediction_tabs.tabText(self.prediction_tabs.currentIndex())
        self.threshold.setVisible(tab == "Backtest")
        if tab == "Time comparison" and self.comparison_follow.isChecked():
            self.sync_comparison_clock(self.live_clock.read())
        self.request_live_refresh()

    def request_live_refresh(self):
        self.live_dirty = True

    def live_tick(self):
        if self.live_future and self.live_future.done():
            future, control = self.live_future, self.live_control
            self.live_future = None
            if self.timings:
                self.timings.queue("live-snapshot", 0)
            try:
                self.show_live_snapshot(future.result(), control)
            except Exception as exc:
                self.live_quality = f"Live synchronization · {calculation_failure(exc).code}"
                self.show_freshness()
        if not self.live_ready or self.live_future or not (self.live_dirty or self.tick_count % 8 == 0):
            return
        self.live_dirty = False
        window = WINDOWS[self.history_window.currentText()]
        group = self.history_group.currentText()
        tab = self.prediction_tabs.tabText(self.prediction_tabs.currentIndex())
        self.live_control = window, group
        snapshot = self.round_index.snapshot
        if self.timings:
            self.timings.queue("live-snapshot", 1)
            action, parameters = self.timings.call, ("live-snapshot", snapshot)
        else:
            action, parameters = snapshot, ()
        self.live_future = self.live_pool.submit(
            action, *parameters, microseconds(utc()), window, group,
            known_revision=self.live_revision if tab in ("Time comparison", "Patterns") else None,
            include_groups=tab == "History by time",
            include_forecasts=True, forecast_active=self.capture_worker.active,
        )

    def show_live_snapshot(self, result, control):
        if result["formula_forecast"] is not None:
            self.formula_forecast_view.update_forecast(result["formula_forecast"])
        self.research_panel.formulas.update_observations(result)
        self.research_panel.adaptive.update_observations(result)
        self.database_view.update_observation(result)
        self.live_round = result["latest"]
        self.dashboard_history_count.setText(f'{result["total"]:,}')
        self.dashboard_history_count.setToolTip("Verified historical rounds from the live collection.")
        if self.live_round:
            row = self.live_round
            label_time = istanbul(utc_text(row.available)).strftime("%d %b %H:%M:%S")
            self.live_multiplier.setText(f"{row.multiplier:g}×")
            self.live_forecast.setText(f"{row.identifier} · Received {label_time} Istanbul · {result['total']:,} verified rounds")
            self.pipeline_observation.setText(
                f"Latest processed observation · {row.identifier} · {label_time} Istanbul · "
                f"GUI refreshed {istanbul(utc()):%H:%M:%S}"
            )
        else:
            self.live_multiplier.setText("—")
            self.live_forecast.setText("Waiting for a verified start and result.")
            self.pipeline_observation.setText("No verified observations.")
        warnings = []
        if result["overdue"]:
            warnings.append(f'{result["overdue"]:,} starts without a verified result')
        if result["gaps"]:
            warnings.append(f'{result["gaps"]:,} recent intervals over two minutes')
        if result["overlaps"]:
            warnings.append(f'{result["overlaps"]:,} overlapping observations excluded')
        if result["future_dated"]:
            warnings.append(f'{result["future_dated"]:,} future-dated results withheld')
        if result["clock_or_latency"] is not None and abs(result["clock_or_latency"]) >= 15:
            warnings.append(f'Receipt minus provider time {result["clock_or_latency"]:+.1f}s · check clock or delivery')
        self.live_quality = " · ".join(warnings)
        self.show_freshness()
        if result["comparison"] is not None:
            self.live_revision = result["revision"]
            self.comparison_rounds = result["comparison"]
            self.show_time_comparison()
        window, group = control
        if (window, group) != (WINDOWS[self.history_window.currentText()], self.history_group.currentText()):
            return
        stats = result["summary"]
        if stats["count"]:
            self.history_median.setText(f'{stats["median"]:.2f}×')
            self.forecast.setText(
                f'{self.history_window.currentText()} · {stats["count"]:,} rounds\n'
                f'{stats["at_two"]:.1%} reached 2× · Middle 50% {stats["q25"]:.2f}–{stats["q75"]:.2f}×'
            )
        else:
            self.history_median.setText("—")
            self.forecast.setText("No verified rounds in this window.")
        self.dashboard_research.setText(self.forecast.text().replace("\n", " · ") + "\n" + self.model_status.text())
        tab = self.prediction_tabs.tabText(self.prediction_tabs.currentIndex())
        if tab == "History by time":
            rows = []
            for name, row in result["groups"].items():
                variance = row["variance"]
                lower, upper = row["ci95"]
                counts = f'{row["below_two"]:,} / {row["two_to_five"]:,} / {row["above_five"]:,}'
                rows.append((name, f'{row["count"]:,}', f'{row["median"]:.2f}×',
                             f'{row["q25"]:.2f}–{row["q75"]:.2f}×',
                             f'{variance:.2f}' if variance is not None else "—",
                             f'{row["at_two"]:.1%}', f'{lower:.1%}–{upper:.1%}', counts))
            self.fill("History by time", (("group", "rounds", "median", "q25–q75", "variance", "reached 2×",
                                          "95% interval", "<2 / 2–5 / >5"), rows))
            self.history_group_status.setText(
                f"{len(rows):,} groups" if rows else "No matching groups in the selected window."
            )

    def show_freshness(self, now=None):
        if not hasattr(self, "live_freshness"):
            return
        now = now or datetime.now(timezone.utc)
        detail = "No verified observations"
        if self.live_round:
            age = (microseconds(now.isoformat()) - self.live_round.available) / 1_000_000
            detail = "Clock check needed · receipt is in the future" if age < -5 else (
                f'{"Stale" if age >= 120 else "Last receipt"} · {max(0, age):.0f}s ago'
            )
        if self.live_clock.last_jump is not None:
            detail += f" · System clock changed by {self.live_clock.last_jump:+.1f}s"
        if self.live_quality:
            detail += "\n" + self.live_quality
        self.live_freshness.setText(detail)
        if hasattr(self, "dashboard_live"):
            round_text = "" if not self.live_round else (
                f"{self.live_round.identifier} · {self.live_round.multiplier:g}× · "
                f"{istanbul(utc_text(self.live_round.available)):%H:%M:%S} Istanbul\n"
            )
            self.dashboard_live.setText(round_text + detail)

    def start_time_validation(self):
        self.time_validation_button.setEnabled(False)
        self.experiment_status.setText("Running offline time validation…")
        self.experiment_status.show()
        threshold = self.threshold.value()

        def evaluate():
            try:
                return run_time_validation(DATABASE, threshold, development_only=self.research_panel.development_only)
            except Exception as exc:
                return {"status": "failed", "reason": f"{type(exc).__name__}: {exc}"}

        if not self.schedule(evaluate, self.show_time_validation):
            self.show_time_validation({"status": "failed", "reason": "Background work queue is busy."})

    def show_time_validation(self, result):
        self.time_validation_button.setEnabled(True)
        if result is None:
            self.pipeline_report.setPlainText("No offline inference recorded. Run Test Istanbul time features from Backtest.")
            return
        if result["status"] != "completed":
            reason = result.get("reason", "The offline run could not be completed.")
            self.show_report(self.pipeline_report, {"status": result["status"], "inference_error": reason})
            self.experiment_status.setText(reason)
            self.experiment_status.show()
            return
        metrics = result["holdout"]["models"]["Logistic regression · Istanbul time"]
        gain = result["holdout"]["time_tests"]["Logistic regression · Istanbul time"]
        interval = gain["interval"]
        self.model_status.setText(
            f'No validated live predictive signal · Offline {result["version"]} · '
            f'{istanbul(result["created"]):%d %b %H:%M:%S} Istanbul\n'
            f'Istanbul logistic holdout Brier {metrics["brier"]:.6f} · Holm p {gain["holm_p"]:.4g} · '
            f'95% gain interval [{interval["lower"]:+.5f}, {interval["upper"]:+.5f}]'
        )
        trace = dict(result["diagnostics"], gui_refresh=utc(), latest_processed_round=(
            self.live_round.identifier if self.live_round else None))
        trace["records"] = trace["records"][-20:]
        self.show_report(self.pipeline_report, trace)
        self.experiment_status.setText("Istanbul time validation saved. Full-precision samples are in Diagnostics.")
        self.experiment_status.show()
        self.show_report(self.prediction, {key: result[key] for key in
             ("dataset", "partitions", "validation", "holdout", "unavailable", "supported_on_both", "eligible_for_live")})
        self.prediction.show()

    def load_saved_forecasts(self):
        def fetch():
            return list(read_forecast_records(DATABASE, include_legacy=True, versions=(), legacy_limit=30))

        def render(records):
            rows = []
            for entry in records:
                saved = entry["record"]
                point = saved["estimated_multiplier"] if entry["kind"] != "unavailable" else None
                actual, created = saved["actual"], saved["created"]
                timing = entry["provenance"].get("scoring_status", "Archived · occurrence unverified")
                error = (f"{point-actual:+.2f}×"
                         if timing == "Scored · pre-start" and point is not None and actual is not None else None)
                try:
                    calculated = istanbul(created).isoformat(timespec="seconds")
                except (ValueError, TypeError, AttributeError):
                    calculated = "Unavailable"
                labels = {"legacy-baseline": "Statistical baseline", "legacy-estimate": "Historical estimate",
                          "unavailable": "Unavailable"}
                rows.append((saved["round_id"].removeprefix("feed-"), f"{point:.2f}×" if point is not None else "Unavailable",
                             f"{actual:.2f}×" if actual is not None else None, error, timing,
                             labels[entry["kind"]], calculated, saved["multiplier_method"]))
            self.fill("Prediction Research", (("round_id", "estimate", "actual", "signed_error", "timing", "type",
                                               "calculated_istanbul", "model"), rows))
            self.tables["Prediction Research"].show()

        self.schedule(fetch, render)

    def analyze_patterns(self):
        rounds = self.comparison_rounds
        self.context_summary.setText("Analyzing saved timed outcomes…")

        def evaluate():
            phase_history = feed_history(DATABASE)
            return (high_round_analysis(rounds), discover_streak_patterns(rounds), log_chart_report(rounds),
                    context_report(rounds, phase_history))

        def render(result):
            high, streak, chart, context = result
            count = high[0]["rounds"]
            self.high_round_rates.setText(" · ".join(
                f'{row["threshold"]}× or higher {row["hits"] / count:.1%}' for row in high
            ) if count else "Waiting for timed feed results.")
            self.show_streak_pattern(streak)
            self.show_log_chart(chart)
            self.show_forecast_context(context)

        self.schedule(evaluate, render)

    def show_forecast_context(self, context):
        if not context["rounds"]:
            self.context_summary.setText("Waiting for consecutive timed rounds.")
            return
        lines = [f'{context["rounds"]:,} eligible rounds across {context["days"]} dates · Europe/Istanbul']
        rates = [
            f"{hour * 4:02d}–{hour * 4 + 4:02d}h {hits / count:.1%}"
            for hour, (hits, count, _) in context["time_buckets"].items()
        ]
        lines.append("Observed above 5× by time block · " + "   ·   ".join(rates))
        tested = [row for row in context["features"] if row["test_days"]]
        supported = [row["name"] for row in tested if row["probability_valid"] or row["multiplier_valid"]]
        lines.append("Checks include time-specific streaks, chart shapes, and earlier matches from the same date.")
        if supported:
            lines.append("Passed validation across later dates · " + ", ".join(supported))
        elif tested:
            lines.append(f"{len(tested)} signals tested across later dates · More evidence needed for an adjustment.")
        else:
            lines.append("Collecting observations across dates for validation.")
        weekday = next(row for row in context["features"] if row["name"] == "Day of week")
        if not weekday["test_days"]:
            lines.append("Day-of-week validation needs more observations on the same weekday across weeks.")
        self.context_summary.setText("\n".join(lines))

    def change_comparison_window(self):
        custom = self.comparison_mode.currentData() is None
        if custom and self.comparison_follow.isChecked():
            with QtCore.QSignalBlocker(self.comparison_follow), QtCore.QSignalBlocker(self.comparison_end):
                self.comparison_follow.setChecked(False)
                self.comparison_end.setTime(self.comparison_start.time().addSecs(60))
        self.comparison_follow.setEnabled(not custom)
        follow = self.comparison_follow.isChecked()
        self.comparison_start.setReadOnly(follow)
        if follow:
            self.set_comparison_time(self.live_clock.read())
        self.comparison_start_label.setText("From" if custom else "Time")
        self.comparison_start.setAccessibleName(self.comparison_start_label.text())
        self.comparison_end_label.setVisible(custom)
        self.comparison_end.setVisible(custom)
        self.round_page = 0
        self.show_time_comparison()

    def set_comparison_time(self, now):
        with QtCore.QSignalBlocker(self.comparison_start):
            self.comparison_start.setTime(QtCore.QTime(now.hour, now.minute, now.second))

    def sync_comparison_clock(self, now):
        if self.comparison_follow.isChecked():
            self.set_comparison_time(now)
            if self.comparison_start.isVisible() and self.comparison_window() != self.shown_comparison_window:
                self.round_page = 0
                self.show_time_comparison()

    def comparison_window(self):
        start = self.comparison_start.time()
        duration = self.comparison_mode.currentData()
        if duration == 60 and self.comparison_follow.isChecked():
            start = QtCore.QTime(start.hour(), start.minute())
        end = start.addSecs(duration) if duration is not None else self.comparison_end.time()
        return start, end

    def show_time_comparison(self):
        start, end = self.shown_comparison_window = self.comparison_window()
        start_minute, end_minute = start.hour() * 60 + start.minute(), end.hour() * 60 + end.minute()
        precision = {"start_second": start.second(), "end_second": end.second()}
        if self.round_summary_toggle.isChecked():
            results = compare_rounds_by_time(self.comparison_rounds, start_minute, end_minute, **precision)
            rows = []
            for date, count, median, at_two, above_five in results:
                rows.append((
                    date, f"{count:,}", f"{median:.2f}×" if count else "—",
                    f"{at_two:,} ({at_two / count:.1%})" if count else "—",
                    f"{above_five:,} ({above_five / count:.1%})" if count else "—",
                ))
            self.fill("Time comparison", (("date", "rounds", "median", "reached 2×", "above 5×"), rows))
        grouped = round_times_by_date(self.comparison_rounds, start_minute, end_minute, **precision)
        dates = ("All dates", *grouped)
        if dates != tuple(self.round_date.itemText(index) for index in range(self.round_date.count())):
            selected = self.round_date.currentText()
            with QtCore.QSignalBlocker(self.round_date):
                self.round_date.clear()
                self.round_date.addItems(dates)
                if selected in dates:
                    self.round_date.setCurrentText(selected)
        if grouped is not self.daily_round_times:
            self.all_round_times = tuple(sorted(
                (row for day in grouped.values() for row in day),
                key=lambda row: (-row[0].date().toordinal(), row[0].time()),
            ))
        self.daily_round_times = grouped
        self.show_round_page()

    def reset_round_page(self):
        self.round_page = 0
        self.show_round_page()

    def change_round_page(self, direction):
        self.round_page += direction
        self.show_round_page()

    def show_round_page(self):
        date = self.round_date.currentText()
        rounds = self.all_round_times if date == "All dates" else self.daily_round_times.get(date, ())
        page_size = 12
        pages = max(1, (len(rounds) + page_size - 1) // page_size)
        self.round_page = min(max(0, self.round_page), pages - 1)
        offset = self.round_page * page_size
        page = rounds[offset:offset + page_size]
        rows = []
        previous = None
        for when, score in page:
            day = when.date()
            rows.append((day.strftime("%a, %d %b %Y") if day != previous else "",
                         when.strftime("%H:%M:%S"), f"{str(score).removesuffix('.0')}×"))
            previous = day

        table = self.tables["Individual rounds"]
        result = (("Date", "Time", "Score"), rows)
        if getattr(table, "last_result", None) != result:
            self.fill("Individual rounds", result)
            center = QtCore.Qt.AlignmentFlag.AlignCenter
            right = QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
            table.horizontalHeaderItem(1).setTextAlignment(center)
            table.horizontalHeaderItem(2).setTextAlignment(right)
            strong = QtGui.QFont(table.font())
            strong.setBold(True)
            time_font = QtGui.QFont(table.font())
            time_font.setFamily("Consolas")
            for row, (when, _) in enumerate(page):
                date_item, time_item, score_item = (table.item(row, column) for column in range(3))
                date_item.setFont(strong)
                date_item.setToolTip(when.date().isoformat())
                time_item.setTextAlignment(center)
                time_item.setFont(time_font)
                score_item.setTextAlignment(right)
                score_item.setFont(strong)
                score_item.setForeground(QtGui.QColor("#93ead3"))
            table.setFixedHeight(table.horizontalHeader().sizeHint().height() + 2 * table.frameWidth()
                                 + max(1, len(rows)) * table.verticalHeader().defaultSectionSize())

        self.round_previous.setVisible(pages > 1)
        self.round_next.setVisible(pages > 1)
        self.round_previous.setEnabled(self.round_page > 0)
        self.round_next.setEnabled(self.round_page + 1 < pages)
        count = f"{len(rounds):,} {'round' if len(rounds) == 1 else 'rounds'}"
        if pages > 1:
            shown = f"{offset + 1:,}"
            if len(page) > 1:
                shown += f"–{offset + len(page):,}"
            count = f"{shown} of {count}"
        self.round_page_status.setText(
            count if rounds else "No verified rounds in this time window"
        )

    def show_log_chart(self, report):
        total = report["test_rounds"]
        if total == 0 or not report["shapes"]:
            self.log_chart_summary.setText("Waiting for enough timed rounds to test chart shapes.")
            return
        shapes = report["shapes"]
        passed = sum(row["probability_valid"] or row["multiplier_valid"] for row in shapes.values())
        baseline = report["test_hits"] / total
        lines = [f"{len(shapes)} shapes tested on {total:,} later rounds · {baseline:.1%} went above 5×."]
        lines.append(
            f"{passed} shapes passed validation for at least one estimate."
            if passed else "Chart shapes need more evidence before they can adjust a forecast."
        )
        latest = report["latest"]
        if latest:
            lines.append(f"Latest timed shape · {latest[0]}")
        for name in dict.fromkeys((*LOG_CHART_PATTERNS[:2], *latest[:1])):
            row = shapes[name]
            earlier = row["matches"] - row["test_matches"]
            earlier_hits = row["hits"] - row["test_hits"]
            lines.append(
                f'{name} · Above 5× after {earlier_hits}/{earlier} earlier matches '
                f'and {row["test_hits"]}/{row["test_matches"]} later matches.'
            )
        self.log_chart_summary.setText("\n".join(lines))

    def show_streak_pattern(self, report):
        candidates = report["candidates"]
        if not candidates:
            self.pattern_status.setText(
                f"Waiting for a sequence with at least {STREAK_DISCOVERY_MINIMUM} earlier matches."
            )
            self.pattern_rates.clear()
            return
        validated = sum(
            row["adjusted_p"] is not None and row["adjusted_p"] < 0.05 for row in candidates
        )
        status = (
            f"{validated} of {len(candidates)} candidates passed validation on later rounds."
            if validated else "No candidate passed validation on later rounds."
        )
        self.pattern_status.setText(status)
        baseline_rounds = report["test_rounds"]
        baseline = report["test_baseline_hits"] / baseline_rounds if baseline_rounds else 0
        lines = []
        if baseline_rounds:
            lines.append(
                f'{report["searched"]:,} sequences screened on earlier rounds · '
                f'{baseline:.1%} above 5× across {baseline_rounds:,} eligible rounds in the latest 30%'
            )
        for row in candidates:
            sequence = describe_streak(row["pattern"])
            test_count, test_hits = row["test_count"], row["test_hits"]
            later = (
                f"{test_hits} of {test_count} later matches ({test_hits / test_count:.1%})"
                if test_count else "No later matches"
            )
            if test_count < STREAK_VALIDATION_MINIMUM:
                later += f" · Validation requires {STREAK_VALIDATION_MINIMUM} later matches"
            latest = " · Matches latest captured sequence" if row["latest_matches"] else ""
            lines.append(
                f'{sequence}\n{row["discovery_hits"]} of {row["discovery_count"]} earlier matches'
                f' · {later}{latest}'
            )
        self.pattern_rates.setText("\n\n".join(lines))

    def run_experiment(self):
        session, lower, upper = None, "", ""
        if self.experiment_source.currentIndex() == 1:
            selected = self.selection()
            if selected is None:
                self.experiment_status.setText(self.status.text())
                self.experiment_status.show()
                return
            session, lower, upper = selected
        threshold = self.threshold.value()
        self.experiment_button.setEnabled(False)
        self.experiment_status.setText("Running walk-forward experiment…")
        self.experiment_status.show()
        self.prediction.hide()

        def run():
            try:
                return experiment(DATABASE, session, threshold, lower, upper, archive=ROUND_ARCHIVE)
            except (ValueError, OSError, sqlite3.Error) as exc:
                failure = calculation_failure(exc)
                return {"error": failure.detail, "failure_code": failure.code}

        if not self.schedule(run, self.show_experiment):
            self.show_experiment({"error": "Background work queue is busy."})

    def show_experiment(self, result):
        self.experiment_button.setEnabled(True)
        if "error" in result:
            self.experiment_status.setText(result["error"])
            return
        self.experiment_status.setText(
            f'Experiment {result["experiment"]} saved · {result["evaluated_rounds"]:,} evaluated rounds'
        )
        self.show_report(self.prediction, result)
        self.prediction.show()

    @staticmethod
    def show_report(box, result):
        box.setPlainText(json.dumps(result, indent=2))

    def verify_fairness(self):
        commitment, revealed = self.fairness_expected.text(), self.fairness_reveal.text()
        round_id = self.fairness_round.text().strip() or None
        key = self.fairness_key.text() if self.fairness_algorithm.currentIndex() else None
        self.fairness_reveal.clear()
        self.fairness_key.clear()

        def verify():
            try:
                return record_reveal(DATABASE, commitment, revealed, key, round_id=round_id)
            except ValueError as exc:
                return {"error": str(exc)}

        self.schedule(verify, lambda result: self.show_report(self.fairness_result, result))

    def show_fairness_history(self):
        self.schedule(lambda: reveal_history(DATABASE), lambda result: self.show_report(self.fairness_result, result))

    def import_fairness_proofs(self):
        file, _ = Qt.QFileDialog.getOpenFileName(self, "Import captured round proofs", str(DATA), "JSON (*.json)")
        if file:
            self.schedule(lambda: import_round_proofs(DATABASE, Path(file)),
                          lambda result: self.show_report(self.fairness_result, result))

    def show_pairing(self, code):
        previous = self.pairing_code.text()
        if previous and code != previous:
            clipboard = Qt.QApplication.clipboard()
            if clipboard.text() == previous:
                clipboard.clear()
        self.pairing_code.setText(code)
        self.pairing_setup.setVisible(bool(code))

    @property
    def chrome_controls(self):
        return self.capture_worker.controls

    def update_chrome_controls(self):
        if not self.chrome_controls or not self.capture_worker.active:
            return
        state, link = self.chrome_controls.ui_snapshot()
        previous = self.chrome_control_state
        titles = {"starting": "Starting", "connected": "Connected", "reconnecting": "Reconnecting",
                  "waiting_tab": "Waiting for browser tab", "unavailable": "Extension unavailable",
                  "expired": "Authentication expired", "revoked": "Pairing revoked", "failed": "Connection failed",
                  "paused": "Capture paused", "incomplete": "Capture gaps unresolved"}
        mode, game, action, feedback = state
        waiting_feed = link.state == "connected" and game in ("waiting", "quiet", "reconnecting")
        title = ("Waiting for feed" if waiting_feed else
                 "Pairing required" if link.state == "unavailable" and link.pairing == "unpaired" else titles[link.state])
        style = ("live" if link.state == "connected" and not waiting_feed else
                 "error" if link.state in ("failed", "expired", "revoked") else "waiting")
        if self.capture_state.text() != title or self.capture_state.property("state") != style:
            self.capture_badge(title, style)
        if (state, link) == previous:
            return
        self.chrome_control_state = state, link
        for button in self.chrome_window_buttons.values():
            button.setEnabled(mode == "connected" and link.state in ("connected", "incomplete") and action is None)
        self.new_pairing_code.setVisible(link.pairing != "active")
        self.revoke_pairing.setVisible(link.pairing in ("active", "expired"))
        pairing = {"unpaired": "Not paired", "active": "Authenticated" if link.extension == "online" else "Saved and valid",
                   "expired": "Expired", "revoked": "Revoked"}
        extension = {"waiting": "Waiting for contact", "online": "Connected", "unverified": "Unverified",
                     "reconnecting": "Reconnecting", "unavailable": "Unavailable"}
        tab = {"unknown": "Not reported", "missing": "Not detected", "multiple": "Select a Crash tab",
               "searching": "Discovering", "eligible": "Detected", "attach_failed": "Attachment failed",
               "paused": "Capture paused"}
        text = (f"Pairing: {pairing[link.pairing]} · Extension: {extension[link.extension]} · Browser tab: {tab[link.tab]}"
                f"\nCapture: {title} · {link.detail}")
        if link.state in ("connected", "incomplete"):
            game_detail = {"waiting": "Waiting for game data", "receiving": "Game feed active",
                           "reconnecting": "Game feed reopening", "quiet": "Game feed quiet"}
            text += f" · {game_detail[game]}"
        if action:
            text += f" · {COMMANDS[action]} requested"
        elif feedback:
            text += f" · {feedback}"
        if link.last_seen:
            text += " · Last verified " + datetime.fromisoformat(link.last_seen).astimezone().strftime("%H:%M:%S")
        self.chrome_status.setText(text)
        if previous is None or (previous[1].state, previous[1].detail) != (link.state, link.detail):
            self.set_status(link.detail)
            if self.v4:
                self.v4.update_dashboard()

    def revoke_chrome_pairing(self):
        if self.chrome_controls and Qt.QMessageBox.question(
                self, "Revoke browser pairing", "Remove the browser credential and stop its capture?") == Qt.QMessageBox.StandardButton.Yes:
            self.chrome_controls.revocation_requested.set()

    def command_chrome(self, action):
        if self.chrome_controls and self.chrome_controls.issue(action):
            self.update_chrome_controls()

    def set_chrome_recovery(self, enabled):
        if self.chrome_controls:
            self.chrome_controls.set_auto_recovery(enabled)

    def copy_pairing_code(self):
        if code := self.pairing_code.text():
            clipboard = Qt.QApplication.clipboard()
            clipboard.setText(code)

            def expire():
                if clipboard.text() == code:
                    clipboard.clear()

            QtCore.QTimer.singleShot(60_000, self, expire)

    def start_existing_tab(self):
        controls = CaptureControls()
        controls.set_auto_recovery(self.chrome_recovery.isChecked())
        self.start_capture_worker(
            lambda stop, report: serve_tab(DATABASE, stop, report,
                              self.pairing_ready.emit,
                              controls=controls, rounds_changed=self.rounds_committed.emit,
                              pairing_store=WindowsPairing(DATABASE),
                              diagnostic_path=DATA / "reliability" / "chrome-capture-transitions.jsonl"),
            "Starting the Chrome tab relay…",
            controls=controls,
        )

    def start_capture(self):
        hosts = tuple(h.strip().lower() for h in self.hosts.text().split(",") if h.strip())
        channel = self.capture_browser.currentData()
        self.start_capture_worker(
            lambda stop, report: monitor(DATABASE, stop, report, hosts=hosts, channel=channel,
                            rounds_changed=self.rounds_committed.emit),
            f"Starting {BROWSERS[channel][0]} with a separate profile…",
        )

    def start_capture_worker(self, operation, starting_message, *, controls=None):
        generation = self.capture_generation + 1

        def report(text):
            self.capture_status.emit(generation, text)

        if not self.capture_worker.start(lambda stop: operation(stop, report), lambda: initialize(DATABASE), report,
                                         lambda: self.pairing_ready.emit(""), controls):
            self.set_status("Stop the current capture before starting another.")
            return
        self.capture_generation = generation
        self.chrome_control_state = None
        self.pairing_panel.setVisible(controls is not None)
        self.set_status(starting_message)
        if controls:
            self.update_chrome_controls()
        else:
            self.capture_badge("Connecting", "waiting")
        for button in self.capture_buttons[:2]:
            button.setEnabled(False)
        self.capture_buttons[-1].setEnabled(True)

    def import_file(self, source):
        file, _ = Qt.QFileDialog.getOpenFileName(self, "Import completed rounds", str(DATA), "CSV (*.csv)")
        if file:
            self.schedule(lambda: import_rounds(DATABASE, file, source),
                          lambda result: self.set_status(f"Imported {result[1]} {source} rounds in session {result[0]}"))

    def export_messages(self):
        self.save_as("Export messages", "CSV (*.csv);;JSON (*.json);;Parquet (*.parquet)", "messages.csv",
                     lambda destination: self.queue_export(destination))

    def queue_export(self, destination):
        filters = self.filter_values()
        self.schedule(lambda: export(DATABASE, destination, filters),
                      lambda _: self.set_status(f"Exported to {destination}"))

    def backup_database(self):
        self.save_as("Back up SQLite", "SQLite (*.sqlite3)",
                     f"capture-{utc()[:10]}.sqlite3",
                     lambda destination: self.schedule(lambda: backup(DATABASE, destination),
                         lambda _: self.set_status(f"Backup saved to {destination}")))

    def check_integrity(self):
        self.schedule(lambda: inspect_database(DATABASE), self.show_integrity)

    def show_integrity(self, report):
        self.database_view.show_health(report)
        self.dashboard_db.setText("SQLite integrity passed" if report["ok"] else "SQLite integrity check found issues")
        if report["ok"]:
            self.set_status(f"SQLite integrity passed · schema {report['schema_version']} · {report['journal_mode'].upper()}")
        else:
            self.set_status(f"SQLite integrity failed · {report['integrity'][0]} · "
                            f"{len(report['foreign_key_violations'])} reported foreign-key violations")

    def validate_high_forecast(self):
        self.database_view.validate_button.setEnabled(False)
        self.database_view.review.setText("Scoring independent chronological partitions…")

        def evaluate():
            try:
                return run_validation(DATABASE, development_only=self.research_panel.development_only)
            except (ValueError, RuntimeError, OSError, sqlite3.Error) as exc:
                failure = calculation_failure(exc)
                return {"status": "Evaluation unavailable", "reason": failure.detail, "failure_code": failure.code}

        def complete(result):
            self.database_view.validate_button.setEnabled(True)
            self.database_view.review.setText(f'{result["status"]} · {result["reason"]}')
            self.request_live_refresh()
            self.refresh_if_idle()

        if not self.schedule(evaluate, complete):
            self.database_view.validate_button.setEnabled(True)
            self.database_view.review.setText("Background work queue is busy.")

    def open_database_replay(self, identifier):
        if identifier:
            def read():
                record = read_run(DATABASE, identifier)
                if record and record.get("holdout_round_ids") and "holdout_observations" not in record:
                    from .formula_lab import with_comparison_observations

                    return with_comparison_observations(DATABASE, record)
                return record

            def archive(unit, limit):
                self.schedule(lambda: save_tolerance_review(DATABASE, identifier, unit, limit),
                              lambda record: self.set_status(
                                  f'Tolerance review saved · {record["shared_rounds"]:,} shared holdout rounds'))

            def display(record):
                from .point_tolerance import matched_replay

                if record and record.get("status") == "completed" and record.get("candidates"):
                    matched = matched_replay(record)
                    if matched[0]:
                        self.replay.load(record, matched)
                        self.open_page("Formula Comparison")
                        return
                self.database_view.show_run(record, save_tolerance=archive)

            self.schedule(read, display)

    def save_as(self, title, file_filter, default, action):
        directory = DATA / "exports"
        directory.mkdir(parents=True, exist_ok=True)
        file, selected = Qt.QFileDialog.getSaveFileName(self, title, str(directory / default), file_filter)
        if file:
            destination = Path(file).resolve()
            if not destination.is_relative_to(DATA.parent):
                self.set_status("Choose a destination inside the project directory")
                return
            if not destination.suffix:
                destination = destination.with_suffix(selected.split("*", 1)[1].rstrip(")"))
            action(destination)

    def closeEvent(self, event):
        if self.capture_worker.running:
            event.ignore()
            if not self.close_pending:
                self.close_pending = True
                self.capture_worker.stop.set()
            self.set_status("Waiting for Chrome capture to stop…")
            QtCore.QTimer.singleShot(250, self.close)
            return
        self.capture_worker.stop.set()
        self.show_pairing("")
        if self.v4:
            self.v4.close()
        if self.reliability:
            self.reliability_timer.stop()
            self.reliability.close()
        self.embedded_browser.shutdown()
        self.timer.stop()
        self.clock_timer.stop()
        self.live_ready = False
        self.round_index.formula_forecast.close()
        self.live_pool.shutdown(wait=False, cancel_futures=True)
        self.research_panel.shutdown()
        self.background.shutdown()
        super().closeEvent(event)


def main():
    QtCore.QCoreApplication.setAttribute(QtCore.Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = Qt.QApplication(sys.argv)
    if "--smoke-test-chart" in sys.argv:
        import base64
        import os
        from io import BytesIO

        from PIL import Image, ImageDraw, ImageFont

        from .chart_ocr import ChartReader

        fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        with Image.new("RGB", (325, 106), "#182044") as picture, BytesIO() as png:
            font = ImageFont.truetype(str(fonts / "arialbd.ttf"), 63)
            ImageDraw.Draw(picture).text((305, 85), "1.52x", font=font, fill="white", anchor="rs")
            picture.save(png, "PNG")
            encoded = base64.b64encode(png.getvalue())
        reader = ChartReader()
        try:
            value = reader.read(encoded)
        finally:
            reader.close()
        sys.exit(0 if value == 152 else 1)
    audit_output = None
    if any(flag in sys.argv for flag in ("--audit-studio-v4", "--audit-auto-discovery", "--audit-final-integration",
                                         "--audit-remaining-math", "--audit-regime-research", "--audit-v43-capture")):
        import os

        if "--audit-v43-capture" in sys.argv:
            from .studio.v43_acceptance import run, seed

            index = sys.argv.index("--audit-v43-capture") + 1
        elif "--audit-regime-research" in sys.argv:
            from .studio.v4_regime_acceptance import run, seed

            index = sys.argv.index("--audit-regime-research") + 1
        elif "--audit-remaining-math" in sys.argv:
            from functools import partial
            from .studio.v4_final_acceptance import run, seed

            run = partial(run, extended=True)
            index = sys.argv.index("--audit-remaining-math") + 1
        elif "--audit-final-integration" in sys.argv:
            from .studio.v4_final_acceptance import run, seed

            index = sys.argv.index("--audit-final-integration") + 1
        elif "--audit-auto-discovery" in sys.argv:
            from .studio.v4_discovery_acceptance import run, seed

            index = sys.argv.index("--audit-auto-discovery") + 1
        else:
            from .studio.v4_acceptance import run, seed

            index = sys.argv.index("--audit-studio-v4") + 1
        if (index >= len(sys.argv) or not os.environ.get("N_CRASH_DATA_DIR")
                or DATA.resolve() == (ROOT / "data").resolve() or DATABASE.exists()):
            sys.exit(2)
        audit_output = Path(sys.argv[index]).resolve()
        if audit_output.exists():
            sys.exit(2)
        seed(DATABASE)
    window = Window(v4=True)
    window.show()
    if len(sys.argv) == 1:
        try:
            saved_browser = WindowsPairing(DATABASE).read()
            if saved_browser.get("auto") and saved_browser.get("key"):
                QtCore.QTimer.singleShot(0, window.start_existing_tab)
        except (ValueError, OSError):
            window.set_status("Chrome credential storage unavailable. Check Windows Credential Manager.")
    if audit_output is not None:
        def audit():
            try:
                run(window, audit_output)
                app.exit(0)
            except Exception as error:
                audit_output.mkdir(parents=True, exist_ok=True)
                (audit_output / "failure.txt").write_text(audit_failure_text(error), encoding="utf-8")
                app.exit(1)

        QtCore.QTimer.singleShot(0, audit)
    if "--smoke-test-browser" in sys.argv:
        index = sys.argv.index("--smoke-test-browser") + 1
        url = QtCore.QUrl(sys.argv[index]) if index < len(sys.argv) else QtCore.QUrl()
        if url.scheme() != "http" or url.host() not in ("127.0.0.1", "localhost"):
            window.close()
            sys.exit(2)
        browser = window.embedded_browser
        probe_failure = "--verify-browser-recovery" in sys.argv
        browser.address.setText("https://n-crash.invalid/" if probe_failure else url.toString())
        window.open_page("Built-in Browser")
        timer = QtCore.QTimer(window, interval=100)

        def verify_fixture():
            nonlocal probe_failure
            if probe_failure:
                if browser.navigation == "Load failed" and browser.content.currentWidget() is browser.placeholder:
                    probe_failure = False
                    timer.stop()
                    def continue_fixture():
                        browser.open_address(url.toString())
                        timer.start()
                    QtCore.QTimer.singleShot(1700, continue_fixture)
                return
            if browser.page and browser.navigation == "Loaded":
                browser.page.runJavaScript(
                    "document.body?.dataset.socket === 'received'",
                    lambda ready: app.exit(0) if ready and browser.handshakes else None,
                )

        timer.timeout.connect(verify_fixture)
        timer.start()
        QtCore.QTimer.singleShot(20000, lambda: app.exit(1))
    sequence_smoke = "--smoke-test-sequence" in sys.argv
    if "--smoke-test" in sys.argv or sequence_smoke:
        smoke_timer = QtCore.QTimer(window)
        started = False

        def finish_when_ready():
            nonlocal started
            if "SQLite connected" not in window.stats_header.text():
                return
            if not sequence_smoke:
                app.exit(0)
                return
            panel = window.research_panel
            if not started:
                panel.sequence_device.setCurrentIndex(panel.sequence_device.findData("cuda"))
                panel.run_button.click()
                started = True
            elif panel.pending is None:
                from .sequence_models import HMM, NEURAL_MODELS

                sequence = (panel.result or {}).get("sequence_models", {})
                expected = dict.fromkeys(NEURAL_MODELS, "cuda")
                expected[HMM] = "cpu"
                app.exit(0 if sequence.get("models") == expected else 2)

        smoke_timer.timeout.connect(finish_when_ready)
        smoke_timer.start(50)
        QtCore.QTimer.singleShot(120000 if sequence_smoke else 8000, lambda: app.exit(1))
    result = app.exec()
    window.close()
    sys.exit(result)
