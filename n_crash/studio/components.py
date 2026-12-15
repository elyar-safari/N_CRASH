"""Reusable Studio page controls."""

from PySide6 import QtCore, QtWidgets as Qt

from ..ui_theme import label

USER_ROLE = QtCore.Qt.ItemDataRole.UserRole


def heading(layout, title, description=""):
    name = label(title)
    name.setObjectName("studioTitle")
    layout.addWidget(name)
    if description:
        subtitle = label(description, "muted")
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)


def scroll(widget):
    pane = Qt.QScrollArea()
    pane.setWidgetResizable(True)
    pane.setWidget(widget)
    return pane


class TableRows(QtCore.QAbstractTableModel):
    def __init__(self, headers, parent):
        super().__init__(parent)
        self.headers = headers
        self.rows = ()

    def replace(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def data(self, index, role=QtCore.Qt.ItemDataRole.DisplayRole):
        if index.isValid() and role == QtCore.Qt.ItemDataRole.DisplayRole:
            return self.rows[index.row()][index.column()]

    def headerData(self, section, orientation, role=QtCore.Qt.ItemDataRole.DisplayRole):
        if orientation == QtCore.Qt.Orientation.Horizontal and role == QtCore.Qt.ItemDataRole.DisplayRole:
            return self.headers[section]
        return super().headerData(section, orientation, role)


def table(headers=(), *, model=None):
    if model is None:
        grid = Qt.QTableWidget(0, len(headers))
        grid.setHorizontalHeaderLabels(headers)
    else:
        grid = Qt.QTableView()
        grid.setModel(model)
    grid.setAlternatingRowColors(True)
    grid.setShowGrid(False)
    grid.setWordWrap(False)
    grid.setSelectionBehavior(Qt.QAbstractItemView.SelectionBehavior.SelectRows)
    grid.setEditTriggers(Qt.QAbstractItemView.EditTrigger.NoEditTriggers)
    grid.verticalHeader().hide()
    grid.verticalHeader().setDefaultSectionSize(27)
    grid.horizontalHeader().setSectionResizeMode(Qt.QHeaderView.ResizeMode.ResizeToContents)
    return grid


class NumberItem(Qt.QTableWidgetItem):
    def __init__(self, value, display):
        super().__init__(display)
        self.setData(USER_ROLE, value)

    def __lt__(self, other):
        left, right = self.data(USER_ROLE), other.data(USER_ROLE)
        return (left is None, left or 0) < (right is None, right or 0)
