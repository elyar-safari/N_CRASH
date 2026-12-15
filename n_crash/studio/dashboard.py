"""Studio overview and the completed-round observation chart."""

from PySide6 import QtCore, QtWidgets as Qt

from ..ui_theme import card, label, metric
from .charts import TraceChart
from .components import heading
from .theme import BLUE


def build_dashboard(window):
    panel = window.pages["Dashboard"]
    masthead = Qt.QHBoxLayout()
    title = Qt.QVBoxLayout()
    title.setSpacing(4)
    heading(title, "Dashboard", "Completed rounds, feed activity and historical formula research.")
    masthead.addLayout(title, 1)
    for text, key, primary in (("Browser controls", "Built-in Browser", False),
                               ("Open formula replay", "Formula Comparison", True)):
        action = Qt.QPushButton(text)
        if primary:
            action.setProperty("role", "primary")
        action.clicked.connect(lambda _, key=key: window.open_page(key))
        masthead.addWidget(action, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
    panel.addLayout(masthead)
    overview = Qt.QGridLayout()
    overview.setSpacing(9)
    lead, lead_layout = card("lead")
    lead_layout.addWidget(label("Latest completed multiplier", "eyebrow"))
    last = label("—")
    last.setObjectName("studioPrimaryValue")
    lead_layout.addWidget(last)
    window.dashboard_live = label("Waiting for verified results.")
    window.dashboard_live.setObjectName("studioContext")
    window.dashboard_live.setWordWrap(True)
    window.dashboard_live.setMinimumWidth(0)
    lead_layout.addWidget(window.dashboard_live)
    overview.addWidget(lead, 0, 0, 2, 1)
    window.dashboard_values = [last]
    metrics = []
    for index, title in enumerate(("Captured rounds", "WebSocket messages", "Messages / sec", "Historical rounds",
                                   "Formula catalog", "Validated in archive")):
        widget, value = metric(title)
        overview.addWidget(widget, index // 3, 1 + index % 3)
        metrics.append(value)
    window.dashboard_values.extend(metrics[:3])
    window.dashboard_history_count, window.dashboard_formula_count, window.dashboard_validated_count = metrics[3:]
    overview.setColumnStretch(0, 2)
    for index in range(1, 4):
        overview.setColumnStretch(index, 1)
    panel.addLayout(overview)

    middle = Qt.QSplitter()
    middle.setChildrenCollapsible(False)
    chart_card, chart_layout = card()
    chart_top = Qt.QHBoxLayout()
    chart_top.addWidget(label("Multiplier history", "section"), 1)
    window.dashboard_scale = Qt.QComboBox()
    window.dashboard_scale.setAccessibleName("Multiplier history scale")
    window.dashboard_scale.addItems(("Log scale", "Linear scale"))
    window.dashboard_scale.currentIndexChanged.connect(lambda: draw_history(window))
    chart_top.addWidget(window.dashboard_scale)
    chart_layout.addLayout(chart_top)
    window.trend_caption = label("Waiting for completed rounds", "muted")
    chart_layout.addWidget(window.trend_caption)
    window.round_trend = TraceChart("History of completed multipliers")
    window.round_trend.picked.connect(lambda index: window.trend_caption.setText(
        f"Round {window.dashboard_rounds[index][0]}  ·  {window.dashboard_rounds[index][1]:.6g}×"))
    chart_layout.addWidget(window.round_trend, 1)
    window.trend_pattern = label("", "muted")
    window.trend_pattern.setWordWrap(True)
    window.trend_pattern.hide()
    chart_layout.addWidget(window.trend_pattern)
    middle.addWidget(chart_card)

    latest_card, latest_layout = card()
    latest_layout.addWidget(label("Latest results", "section"))
    window.recent_empty = label("Waiting for completed rounds", "muted")
    latest_layout.addWidget(window.recent_empty)
    window.recent_rows = []
    for _ in range(6):
        row = Qt.QWidget()
        row.setStyleSheet("background:transparent")
        cells = Qt.QHBoxLayout(row)
        cells.setContentsMargins(0, 4, 0, 4)
        round_id, multiplier = label("", "muted"), label("", "success")
        cells.addWidget(round_id, 1)
        cells.addWidget(multiplier)
        latest_layout.addWidget(row)
        row.hide()
        window.recent_rows.append((row, round_id, multiplier))
    latest_layout.addStretch()
    rounds = Qt.QPushButton("View completed rounds")
    rounds.clicked.connect(lambda: window.open_page("Round Tracker"))
    latest_layout.addWidget(rounds)
    middle.addWidget(latest_card)
    middle.setStretchFactor(0, 7)
    middle.setStretchFactor(1, 3)
    panel.addWidget(middle, 1)

    summary = Qt.QHBoxLayout()
    for title, action, open_page in (("Historical formula evaluation", "Leaderboard", "Leaderboard"),
                                      ("Database and capture", "Database", "Database Intelligence")):
        tile, body = card()
        row = Qt.QHBoxLayout()
        row.addWidget(label(title, "section"), 1)
        link = Qt.QPushButton(action)
        link.clicked.connect(lambda _, key=open_page: window.open_page(key))
        row.addWidget(link)
        body.addLayout(row)
        detail = label("Reading saved archive…" if action == "Leaderboard" else "Connecting to SQLite…", "muted")
        detail.setWordWrap(True)
        body.addWidget(detail)
        if action == "Leaderboard":
            window.dashboard_research = label("Waiting for research status", "muted")
            window.dashboard_research.setWordWrap(True)
            body.addWidget(window.dashboard_research)
            window.dashboard_archive = detail
        else:
            window.feed_summary = label("Waiting for capture diagnostics", "muted")
            body.addWidget(window.feed_summary)
            window.dashboard_db = detail
        summary.addWidget(tile, 1)
    panel.addLayout(summary)
    window.dashboard_rounds = ()


def draw_history(window):
    history = window.dashboard_rounds
    logarithmic = window.dashboard_scale.currentIndex() == 0
    mode = "logarithmic" if logarithmic else "linear"
    window.trend_caption.setText(f"{len(history)} recent results · {mode} scale" if history
                                 else "Waiting for completed rounds")
    window.round_trend.plot((("Completed multiplier", BLUE, [score for _, score in history]),),
                            [identifier for identifier, _ in history], logarithmic=logarithmic)
