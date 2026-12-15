"""Interactive historical and observation charts for the Studio pages."""

import math
from contextlib import nullcontext

from PySide6 import QtCore, QtGui, QtWidgets as Qt

from .theme import AMBER, BLUE, BORDER, GREEN, MUTED, TEXT

SERIES = (BLUE, GREEN, AMBER, "#A78BFA", "#22D3EE", "#FB7185", "#E5E75E", "#F0ABFC")


class TraceChart(Qt.QWidget):
    picked = QtCore.Signal(int)
    zoomed = QtCore.Signal(int)
    panned = QtCore.Signal(int)

    def __init__(self, name):
        super().__init__()
        self.setAccessibleName(name)
        self.setMinimumHeight(145)
        self.setMouseTracking(True)
        self.series, self.times, self.bounds = (), (), ()
        self.logarithmic = True
        self.probability = False
        self.highlight = None
        self.cross_y = None
        self.drag_x = None
        self.dragged = False
        self.timings = None

    def plot(self, series, times, *, logarithmic=True, bounds=(), probability=False):
        logarithmic = logarithmic and not probability
        series = tuple((name, color, tuple(values)) for name, color, values in series)
        times = tuple(times)
        bounds = tuple(tuple(values) for values in bounds)
        if (self.series, self.times, self.bounds, self.logarithmic, self.probability) == (
                series, times, bounds, logarithmic, probability):
            return
        self.series, self.times, self.bounds = series, times, bounds
        self.logarithmic, self.probability = logarithmic, probability
        self.highlight = None
        self.cross_y = None
        self.update()

    def area(self):
        return QtCore.QRectF(self.rect()).adjusted(51, 19, -18, -34)

    def mouseMoveEvent(self, event):
        plot = self.area()
        if self.drag_x is not None and len(self.times) > 1:
            distance = plot.width() / (len(self.times) - 1)
            shift = int((self.drag_x - event.position().x()) / max(1., distance))
            if shift:
                self.dragged = True
                self.drag_x -= shift * max(1., distance)
                self.panned.emit(shift)
            event.accept()
            return
        if self.times and plot.contains(event.position()):
            self.highlight = round((event.position().x() - plot.left()) / plot.width() * (len(self.times) - 1))
            self.cross_y = event.position().y()
            text = [self.times[self.highlight]]
            unit = "" if self.probability else "×"
            for name, _, values in self.series:
                text.append(f"{name}  {values[self.highlight]:.6g}{unit}")
            Qt.QToolTip.showText(event.globalPosition().toPoint(), "\n".join(text), self)
        else:
            self.highlight = None
            self.cross_y = None
        self.update()

    def leaveEvent(self, event):
        self.highlight = None
        self.cross_y = None
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.MouseButton.LeftButton and self.times and self.area().contains(event.position()):
            self.drag_x = event.position().x()
            self.dragged = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == QtCore.Qt.MouseButton.LeftButton and self.drag_x is not None:
            self.drag_x = None
            plot = self.area()
            if not self.dragged and self.times and plot.contains(event.position()):
                self.picked.emit(round((event.position().x() - plot.left()) / plot.width() * (len(self.times) - 1)))
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        if self.times and self.isSignalConnected(QtCore.QMetaMethod.fromSignal(self.zoomed)) and event.angleDelta().y():
            self.zoomed.emit(event.angleDelta().y())
            event.accept()
        else:
            event.ignore()

    def paintEvent(self, event):
        timing = self.timings.measure("chart-paint") if self.timings else nullcontext()
        with timing, QtGui.QPainter(self) as painter:
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            painter.setPen(QtGui.QColor(MUTED))
            if not self.series or not self.times:
                painter.drawText(self.rect(), QtCore.Qt.AlignmentFlag.AlignCenter, "No observations to chart")
                return
            plot = self.area()
            if plot.width() <= 0 or plot.height() <= 0:
                return
            self.draw_plot(painter, plot)

    def draw_plot(self, painter, plot):
        scale = math.log2 if self.logarithmic else float
        sequences = [values for _, _, values in self.series]
        maximum = max(max(sequence) for sequence in (*sequences, *self.bounds))
        floor = 0. if self.probability else 1.
        if self.probability:
            markers = [index / 4 for index in range(5)]
        elif self.logarithmic:
            span = max(1, math.ceil(scale(maximum)))
            step = max(1, math.ceil(span / 5))
            span = math.ceil(span / step) * step
            markers = [2. ** x for x in range(0, span + 1, step)]
        else:
            step = max(.25, math.ceil((maximum - 1.) / 5 * 4) / 4)
            markers = [1. + step * x for x in range(6)]
        limit = scale(markers[-1]) - scale(floor)

        def px(index):
            if len(self.times) == 1:
                return plot.center().x()
            return plot.left() + plot.width() * index / (len(self.times) - 1)

        def py(value):
            return plot.bottom() - plot.height() * (scale(max(floor, value)) - scale(floor)) / limit

        def points(values):
            return [QtCore.QPointF(px(index), py(value)) for index, value in enumerate(values)]

        align = QtCore.Qt.AlignmentFlag
        for marker in markers:
            y = py(marker)
            painter.setPen(QtGui.QColor(BORDER))
            painter.drawLine(QtCore.QPointF(plot.left(), y), QtCore.QPointF(plot.right(), y))
            painter.setPen(QtGui.QColor(MUTED))
            marker_text = f"{marker:g}" if self.probability else f"{marker:g}×"
            painter.drawText(QtCore.QRectF(0, y - 8, 43, 16), align.AlignRight | align.AlignVCenter, marker_text)
        tick_count = min(5, len(self.times), max(2, int(plot.width() / 80)))
        for index in range(tick_count):
            position = round(index * (len(self.times) - 1) / max(1, tick_count - 1))
            x = px(position)
            painter.setPen(QtGui.QColor(BORDER))
            painter.drawLine(QtCore.QPointF(x, plot.top()), QtCore.QPointF(x, plot.bottom()))
            painter.setPen(QtGui.QColor(MUTED))
            caption = self.times[position].split(" · ")[-1]
            width = painter.fontMetrics().horizontalAdvance(caption) + 6
            left = min(self.width() - width, max(0, x - width / 2))
            painter.drawText(QtCore.QRectF(left, plot.bottom() + 7, width, 20), align.AlignHCenter, caption)
        if self.bounds:
            low, high = self.bounds
            wash = QtGui.QColor(BLUE)
            wash.setAlpha(40)
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            painter.setBrush(wash)
            painter.drawPolygon(QtGui.QPolygonF(points(low) + list(reversed(points(high)))))
        elif len(self.series) == 1:
            trace = points(sequences[0])
            color = QtGui.QColor(self.series[0][1])
            wash = QtGui.QLinearGradient(0, plot.top(), 0, plot.bottom())
            color.setAlpha(97)
            wash.setColorAt(0, color)
            color.setAlpha(7)
            wash.setColorAt(1, color)
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            painter.setBrush(wash)
            painter.drawPolygon(QtGui.QPolygonF(trace + [QtCore.QPointF(trace[-1].x(), plot.bottom()),
                                                         QtCore.QPointF(trace[0].x(), plot.bottom())]))
        for _, color, values in reversed(self.series):
            trace = points(values)
            painter.setPen(QtGui.QPen(QtGui.QColor(color), 1.7))
            painter.drawPolyline(QtGui.QPolygonF(trace))
            painter.setBrush(QtGui.QColor(color))
            painter.drawEllipse(trace[-1], 3, 3)
        if self.highlight is not None:
            x = px(self.highlight)
            painter.setPen(QtGui.QPen(QtGui.QColor(TEXT), 1, QtCore.Qt.PenStyle.DotLine))
            painter.drawLine(QtCore.QPointF(x, plot.top()), QtCore.QPointF(x, plot.bottom()))
            if self.cross_y is not None:
                painter.drawLine(QtCore.QPointF(plot.left(), self.cross_y), QtCore.QPointF(plot.right(), self.cross_y))
