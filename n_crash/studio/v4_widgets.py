"""Shared controls for the new research workspaces."""

import csv
from datetime import date
import json
from pathlib import Path

from PySide6 import QtCharts, QtCore, QtGui, QtWidgets as Qt

from ..export_io import open_export
from ..research_control import check_cancelled
from .theme import BLUE, CARD, MUTED, TEXT


def textbox(placeholder="", value=""):
    widget = Qt.QLineEdit(value)
    widget.setPlaceholderText(placeholder)
    return widget


def number(minimum, maximum, value, *, decimals=None):
    widget = Qt.QSpinBox() if decimals is None else Qt.QDoubleSpinBox()
    if decimals is not None:
        widget.setDecimals(decimals)
    widget.setRange(minimum, maximum)
    widget.setValue(value)
    return widget


def choice(items):
    widget = Qt.QComboBox()
    for label, value in items:
        widget.addItem(label, value)
    return widget


def replace_choices(widget, items):
    previous = widget.currentData()
    with QtCore.QSignalBlocker(widget):
        widget.clear()
        for label, value in items:
            widget.addItem(label, value)
        index = widget.findData(previous)
        if index >= 0:
            widget.setCurrentIndex(index)


def export_target(parent, title, default, filters):
    name, selected = Qt.QFileDialog.getSaveFileName(parent, title, default, filters)
    if not name:
        return None
    path = Path(name).resolve()
    if not path.suffix:
        path = path.with_suffix(selected.split("*", 1)[1].rstrip(")"))
    return path


def write_data(target, payload, *, columns=(), rows=(), cancel=None):
    if target.suffix.lower() == ".csv" and columns:
        with open_export(target, "x", encoding="utf-8-sig", newline="", cancel=cancel) as stream:
            writer = csv.writer(stream)
            writer.writerow(columns)
            for row in rows:
                check_cancelled(cancel)
                writer.writerow([f"'{value}" if isinstance(value, str) and value.startswith(("=", "+", "-", "@"))
                                 else value for value in row])
    else:
        with open_export(target, "x", encoding="utf-8", cancel=cancel) as stream:
            encoder = json.JSONEncoder(ensure_ascii=False, indent=2, allow_nan=False)
            for chunk in encoder.iterencode(payload):
                check_cancelled(cancel)
                stream.write(chunk)


def fill(widget, rows):
    widget.setUpdatesEnabled(False)
    try:
        widget.setRowCount(len(rows))
        for index, row in enumerate(rows):
            for column, value in enumerate(row):
                widget.setItem(index, column, Qt.QTableWidgetItem("" if value is None else str(value)))
    finally:
        widget.setUpdatesEnabled(True)


class Panel(Qt.QWidget):
    def __init__(self, desktop, description, *, side_by_side=False, result_tab=None):
        super().__init__()
        self.desktop = desktop
        self.layout = Qt.QVBoxLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 8)
        self.layout.setSpacing(9)
        intro = Qt.QLabel(description, wordWrap=True)
        intro.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        intro.setStyleSheet(f"color: {MUTED}")
        self.layout.addWidget(intro)
        self.controls = self.results = self.layout
        self.tabs = None
        if side_by_side:
            split = Qt.QSplitter()
            split.setChildrenCollapsible(False)
            self.layout.addWidget(split, 1)
            input_widget, result_widget = Qt.QWidget(), Qt.QWidget()
            self.controls, self.results = Qt.QVBoxLayout(input_widget), Qt.QVBoxLayout(result_widget)
            for section in (self.controls, self.results):
                section.setContentsMargins(0, 0, 0, 0)
            split.addWidget(input_widget)
            split.addWidget(result_widget)
            split.setStretchFactor(0, 2)
            split.setStretchFactor(1, 3)
            split.setSizes([430, 560])
        elif result_tab:
            self.tabs = Qt.QTabWidget()
            input_widget, result_widget = Qt.QWidget(), Qt.QWidget()
            self.controls, self.results = Qt.QVBoxLayout(input_widget), Qt.QVBoxLayout(result_widget)
            self.tabs.addTab(input_widget, "Configure")
            self.tabs.addTab(result_widget, result_tab)
            self.layout.addWidget(self.tabs)
        self.form = Qt.QFormLayout()
        self.form.setFieldGrowthPolicy(Qt.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.form.setRowWrapPolicy(Qt.QFormLayout.RowWrapPolicy.WrapLongRows)
        self.controls.addLayout(self.form)
        self.actions = Qt.QHBoxLayout()
        self.controls.addLayout(self.actions)
        self.status = Qt.QLabel("", wordWrap=True)
        self.status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        (self.layout if result_tab else self.controls).addWidget(self.status)
        self.output = Qt.QPlainTextEdit(readOnly=True, undoRedoEnabled=False)
        self.output.setMinimumHeight(190)
        self.output.setAccessibleName("Research result")

    def button(self, text, handler, layout=None):
        button = Qt.QPushButton(text)
        (self.actions if layout is None else layout).addWidget(button)
        button.clicked.connect(handler)
        return button

    def report(self, value):
        self.output.setPlainText(json.dumps(value, ensure_ascii=False, indent=2) if not isinstance(value, str) else value)

    def submit(self, action, complete=None, *, pool=None, message="Working…"):
        self.status.setText(message)
        return self.desktop.submit(self, action, complete or self.report, pool=pool)


class Plot(QtCharts.QChartView):
    def __init__(self, title):
        self.figure = QtCharts.QChart()
        super().__init__(self.figure)
        self.setMinimumHeight(250)
        self.setAccessibleName(title)
        self.setRubberBand(QtCharts.QChartView.RubberBand.RectangleRubberBand)
        self.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        self.figure.setBackgroundBrush(QtGui.QColor(CARD))
        self.figure.setTitleBrush(QtGui.QBrush(QtGui.QColor(TEXT)))
        self.figure.legend().setLabelColor(QtGui.QColor(TEXT))
        self.figure.setTitle(title)
        self.setMouseTracking(True)
        self.pan_origin = None
        self.uses_dates = False
        self.last_plot = None
        self.crosshair = Qt.QGraphicsLineItem(self.figure)
        self.crosshair.setPen(QtGui.QPen(QtGui.QColor(MUTED), 1, QtCore.Qt.PenStyle.DashLine))
        self.crosshair.setZValue(10)
        self.crosshair.hide()

    def draw(self, curves, x_label, y_label, *, x_ticks=()):
        curves = tuple((name, tuple(x), tuple(y)) for name, x, y in curves)
        x_ticks = tuple(x_ticks)
        description = (curves, x_label, y_label, x_ticks)
        if description == self.last_plot:
            return
        self.uses_dates = bool(x_ticks)
        self.crosshair.hide()
        self.figure.removeAllSeries()
        for axis in self.figure.axes():
            axis.setVisible(False)
            self.figure.removeAxis(axis)
            axis.deleteLater()
        plotted_x, plotted_y = [], []
        for index, (name, x, y) in enumerate(curves):
            series = None
            for a, b in zip(x, y, strict=True):
                if b is None:
                    series = None
                else:
                    if series is None:
                        series = QtCharts.QLineSeries()
                        series.setName(name)
                        series.setColor(QtGui.QColor((BLUE, "#22C55E", "#F59E0B")[index % 3]))
                        labeled = any(item.name() == name for item in self.figure.series())
                        self.figure.addSeries(series)
                        if labeled:
                            self.figure.legend().markers(series)[0].setVisible(False)
                    series.append(float(a), float(b))
                    plotted_x.append(float(a))
                    plotted_y.append(float(b))
        self.last_plot = description
        if not plotted_x:
            return
        for position, title, coordinates in ((QtCore.Qt.AlignmentFlag.AlignBottom, x_label, plotted_x),
                                               (QtCore.Qt.AlignmentFlag.AlignLeft, y_label, plotted_y)):
            lower, upper = min(coordinates), max(coordinates)
            if lower == upper:
                padding = max(.05, abs(lower) * .05)
                if x_ticks and position == QtCore.Qt.AlignmentFlag.AlignBottom:
                    padding = .5
                lower, upper = lower - padding, upper + padding
            if x_ticks and position == QtCore.Qt.AlignmentFlag.AlignBottom:
                axis = QtCharts.QCategoryAxis()
                axis.setStartValue(lower - 1)
                axis.setLabelsPosition(QtCharts.QCategoryAxis.AxisLabelsPosition.AxisLabelsPositionOnValue)
                for value, label in x_ticks:
                    axis.append(label, value)
            else:
                axis = QtCharts.QValueAxis()
            axis.setRange(lower, upper)
            axis.setTitleText(title)
            axis.setLabelsColor(QtGui.QColor(TEXT))
            axis.setGridLineColor(QtGui.QColor("#263244"))
            axis.setTitleBrush(QtGui.QBrush(QtGui.QColor(TEXT)))
            self.figure.addAxis(axis, position)
            for series in self.figure.series():
                series.attachAxis(axis)

    def mouseDoubleClickEvent(self, event):
        self.figure.zoomReset()
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.MouseButton.MiddleButton:
            self.pan_origin = event.position()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == QtCore.Qt.MouseButton.MiddleButton and self.pan_origin is not None:
            self.pan_origin = None
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def inspect_at(self, position):
        area = self.figure.plotArea()
        if not area.contains(position):
            self.crosshair.hide()
            return ""
        candidates = []
        for series in self.figure.series():
            if not series.count():
                continue
            target = self.figure.mapToValue(position, series).x()
            lo, hi = 0, series.count()
            while lo < hi:
                middle = (lo + hi) // 2
                if series.at(middle).x() < target:
                    lo = middle + 1
                else:
                    hi = middle
            for index in {max(0, lo - 1), min(lo, series.count() - 1)}:
                point = series.at(index)
                pixel = self.figure.mapToPosition(point, series)
                distance = (pixel.x() - position.x())**2 + (pixel.y() - position.y())**2
                candidates.append((distance, series.name(), point, pixel.x()))
        if not candidates:
            return ""
        _, name, point, x = min(candidates, key=lambda item: item[0])
        self.crosshair.setLine(x, area.top(), x, area.bottom())
        self.crosshair.setVisible(area.left() <= x <= area.right())
        coordinate = date.fromordinal(round(point.x())).isoformat() if self.uses_dates else repr(point.x())
        return f"{name} · {coordinate} · {point.y()!r}"

    def mouseMoveEvent(self, event):
        if self.pan_origin is not None:
            delta = event.position() - self.pan_origin
            self.pan_origin = event.position()
            self.figure.scroll(-delta.x(), delta.y())
            self.crosshair.hide()
            event.accept()
            return
        super().mouseMoveEvent(event)
        point = self.figure.mapFromScene(self.mapToScene(event.position().toPoint()))
        if value := self.inspect_at(point):
            Qt.QToolTip.showText(event.globalPosition().toPoint(), value, self)

    def leaveEvent(self, event):
        self.crosshair.hide()
        Qt.QToolTip.hideText()
        super().leaveEvent(event)


class FormulaHighlight(QtGui.QSyntaxHighlighter):
    def highlightBlock(self, text):
        import re

        for expression, color in ((r"\b\d+(?:\.\d+)?\b", "#F59E0B"), (r"[+*/^(),-]", "#94A3B8"),
                                  (r"\b[a-zA-Z_]\w*(?=\s*\()", "#60A5FA")):
            format = QtGui.QTextCharFormat()
            format.setForeground(QtGui.QColor(color))
            for match in re.finditer(expression, text):
                self.setFormat(match.start(), len(match[0]), format)


def save_plot(parent, widget, filename):
    target = export_target(parent, "Save research chart", filename, "PNG image (*.png)")
    if target is None:
        return
    payload = QtCore.QBuffer()
    payload.open(QtCore.QIODevice.OpenModeFlag.WriteOnly)
    if not widget.grab().save(payload, "PNG"):
        parent.status.setText("Could not render the selected chart.")
        return
    try:
        with open_export(target, "xb") as stream:
            stream.write(bytes(payload.data()))
    except FileExistsError:
        parent.status.setText("Choose a new destination filename.")
    except OSError as error:
        parent.status.setText(str(error))
    else:
        parent.status.setText(f"Saved {target.name}.")

def distribution_steps(sample, limit=240):
    points = sample["distribution"]
    if not points:
        return [], []
    ranks = (set(range(len(points))) if len(points) <= limit else
             {i * (len(points) - 1) // (limit - 1) for i in range(limit)})
    x, y, count = [], [], 0
    for i, (value, n) in enumerate(points):
        if i in ranks:
            x.extend((value, value))
            y.extend((count / sample["valid"], (count + n) / sample["valid"]))
        count += n
    return x, y
