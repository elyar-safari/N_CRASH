"""Styles and chart widgets for the desktop workspace."""

import math
import os
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets as Qt

STYLE = """
QWidget { color:#e9edf6; background:#0e1420; font-family:"Segoe UI"; font-size:13px; }
QWidget#sidebar { background:#141d2c; border-right:1px solid #222e42; }
QLabel#brand { font-size:19px; font-weight:750; letter-spacing:1px; background:transparent; }
QLabel#brandIcon { background:#65e6c7; color:#102b27; border-radius:10px;
 font-size:20px; font-weight:850; }
QLabel[role="muted"], QLabel#status { color:#a6b3c8; background:transparent; }
QLabel[role="eyebrow"] { color:#a6b3c8; font-size:12px; font-weight:650; background:transparent; }
QLabel[role="section"] { font-size:16px; font-weight:700; background:transparent; }
QLabel#heading { font-size:29px; font-weight:750; }
QFrame#statusBar { background:#111a28; border:1px solid #243147; border-radius:10px; }
QLabel#captureState { color:#c0cee3; background:#24334b; border-radius:7px; font-weight:650; padding:5px 9px; }
QLabel#captureState[state="live"] { color:#72ebce; background:#17382f; }
QLabel#captureState[state="waiting"] { color:#ffdda1; background:#3c3021; }
QLabel#captureState[state="error"] { color:#ffb2bd; background:#442630; }
QFrame[role="card"] { background:#151f30; border:1px solid #26354d; border-radius:12px; }
QFrame[role="lead"] { background:#142936; border:1px solid #295060; border-radius:12px; }
QLabel[role="metric"] { font-size:29px; font-weight:750; background:transparent; }
QLabel[role="score"] { color:#e9edf6; font-size:23px; font-weight:750; background:transparent; }
QLabel[role="forecast"] { color:#74ecd0; font-size:44px; font-weight:800; background:transparent; }
QLabel[role="success"] { color:#77e8cb; font-weight:700; background:transparent; }
QListWidget#navigation { border:none; background:transparent; outline:none; padding:0; }
QListWidget#navigation::item { color:#bdc9db; border:1px solid transparent;
 padding:8px 10px; border-radius:7px; margin:1px 0; }
QListWidget#navigation::item:selected { color:#9af0dd; background:#23394a; border-color:#304b5a; }
QListWidget#navigation::item:hover:!selected { background:#202d42; }
QTabWidget::pane { border:0; border-top:1px solid #26354d; }
QTabBar::tab { color:#b4c3d8; padding:8px 13px; margin-right:4px; border:1px solid transparent;
 border-top-left-radius:7px; border-top-right-radius:7px; font-weight:650; }
QTabBar::tab:hover { color:#eef4ff; background:#19283c; }
QTabBar::tab:selected { color:#a1f0df; background:#1b2e40; border-color:#355267; border-bottom-color:#65e6c7; }
QTabBar::tab:focus { border-color:#65e6c7; }
QLineEdit, QComboBox, QDoubleSpinBox, QTimeEdit, QPlainTextEdit {
 color:#e9edf6; background:#111b2b; border:1px solid #314158;
 border-radius:7px; padding:7px 9px; selection-background-color:#295c64;
}
QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus, QTimeEdit:focus, QPlainTextEdit:focus { border-color:#69dfc7; }
QComboBox QAbstractItemView { background:#192539; color:#e9edf6; selection-background-color:#27505b; }
QPlainTextEdit { font-family:"Consolas"; font-size:12px; }
QPushButton { background:#1d2c40; color:#e9edf6; border:1px solid #334963;
 border-radius:7px; padding:8px 13px; font-weight:650; }
QPushButton:hover { background:#293e58; }
QPushButton:focus { border:1px solid #75ecd0; }
QPushButton[role="primary"] { background:#76e6ca; color:#102823; border-color:#76e6ca; }
QPushButton[role="primary"]:hover { background:#a0f3df; }
QPushButton:disabled { background:#162131; color:#77869c; border-color:#263449; }
QTableWidget { background:#121c2b; alternate-background-color:#172234; border:1px solid #2b3a52;
 border-radius:8px; outline:none; selection-background-color:#254453; }
QTableWidget::item { padding:4px 8px; }
QTableCornerButton::section, QHeaderView::section { color:#bfcee2; background:#1c293d;
 padding:8px; border:none; border-bottom:1px solid #34435a; font-weight:700; }
QCheckBox { spacing:8px; background:transparent; }
QCheckBox::indicator { width:14px; height:14px; background:#121c2b; border:1px solid #5a708c; border-radius:3px; }
QCheckBox::indicator:checked { background:#76e6ca; border-color:#9af0dd; }
QCheckBox::indicator:hover { border-color:#9af0dd; }
QScrollBar:vertical, QScrollBar:horizontal { background:#121c2b; margin:0; }
QScrollBar:vertical { width:9px; }
QScrollBar:horizontal { height:9px; }
QScrollBar::handle { background:#3c536b; border-radius:4px; min-width:22px; min-height:22px; }
QScrollBar::add-line, QScrollBar::sub-line { width:0; height:0; }
QToolTip { background:#233349; color:#eef4ff; border:1px solid #425473; padding:4px; }
"""


def ensure_theme_fonts():
    fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    available = set(QtGui.QFontDatabase.families())
    for family, filenames in {
        "Segoe UI": ("segoeui.ttf", "seguisb.ttf", "segoeuib.ttf"),
        "Consolas": ("consola.ttf",),
    }.items():
        if family not in available:
            for filename in filenames:
                path = fonts / filename
                if path.is_file():
                    QtGui.QFontDatabase.addApplicationFont(str(path))



def label(text="", role=None):
    widget = Qt.QLabel(text)
    if role:
        widget.setProperty("role", role)
    return widget


def card(role="card"):
    widget = Qt.QFrame()
    widget.setProperty("role", role)
    layout = Qt.QVBoxLayout(widget)
    layout.setContentsMargins(16, 13, 16, 13)
    layout.setSpacing(6)
    return widget, layout


def metric(title, accent=False):
    widget, layout = card("lead" if accent else "card")
    layout.addWidget(label(title, "eyebrow"))
    value = label("—", "metric")
    layout.addWidget(value)
    return widget, value


class RoundTrend(Qt.QWidget):
    """Compact round trace with a logarithmic multiplier axis."""

    def __init__(self):
        super().__init__()
        self.values = ()
        self.log_values = ()
        self.setMinimumHeight(180)
        self.setAccessibleName("Recent completed round multipliers on a logarithmic scale")

    def set_values(self, values):
        values = tuple(values)
        if values != self.values:
            overlap = min(len(self.values), len(values))
            while overlap and self.values[-overlap:] != values[:overlap]:
                overlap -= 1
            retained = self.log_values[-overlap:] if overlap else ()
            self.log_values = retained + tuple(math.log2(value) for value in values[overlap:])
            self.values = values
            self.update()

    def paintEvent(self, event):
        del event
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        muted = QtGui.QColor("#a9b8cf")
        if not self.values:
            painter.setPen(muted)
            painter.drawText(self.rect(), QtCore.Qt.AlignmentFlag.AlignCenter, "Waiting for completed rounds")
            return
        area = QtCore.QRectF(self.rect()).adjusted(49, 14, -16, -27)
        if area.width() <= 0 or area.height() <= 0:
            return
        highest = max(2, math.ceil(max(self.log_values)))
        step = max(1, math.ceil(highest / 4))
        for power in range(0, highest + 1, step):
            y = area.bottom() - area.height() * power / highest
            painter.setPen(QtGui.QColor("#30425a"))
            painter.drawLine(QtCore.QPointF(area.left(), y), QtCore.QPointF(area.right(), y))
            painter.setPen(muted)
            painter.drawText(QtCore.QRectF(0, y - 8, 42, 16),
                             QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter,
                             f"{2 ** power:,}×")
        points = [
            QtCore.QPointF(area.left() + area.width() * index / max(1, len(self.values) - 1),
                           area.bottom() - area.height() * value / highest)
            for index, value in enumerate(self.log_values)
        ]
        line = QtGui.QPainterPath(points[0])
        for point in points[1:]:
            line.lineTo(point)
        fill = QtGui.QPainterPath(line)
        fill.lineTo(points[-1].x(), area.bottom())
        fill.lineTo(points[0].x(), area.bottom())
        fill.closeSubpath()
        gradient = QtGui.QLinearGradient(0, area.top(), 0, area.bottom())
        gradient.setColorAt(0, QtGui.QColor(101, 230, 199, 85))
        gradient.setColorAt(1, QtGui.QColor(101, 230, 199, 6))
        painter.fillPath(fill, gradient)
        painter.setPen(QtGui.QPen(QtGui.QColor("#72ebce"), 2))
        painter.drawPath(line)
        painter.setBrush(QtGui.QColor("#72ebce"))
        painter.drawEllipse(points[-1], 3, 3)
        painter.setPen(muted)
        painter.drawText(QtCore.QRectF(area.left(), area.bottom() + 7, area.width(), 17),
                         QtCore.Qt.AlignmentFlag.AlignRight, "Latest")
        if len(points) > 1:
            painter.drawText(QtCore.QRectF(area.left(), area.bottom() + 7, area.width(), 17),
                             QtCore.Qt.AlignmentFlag.AlignLeft, "Oldest")
