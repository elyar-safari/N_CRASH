"""Browse the existing formula library and the expressions in a saved run."""

from PySide6 import QtCore, QtWidgets as Qt

from ..formula_registry import candidate_metadata, definitions
from ..ui_theme import card, label
from .components import table


class Registry(Qt.QWidget):
    def __init__(self, start_discovery):
        super().__init__()
        self.entries = ()
        layout = Qt.QVBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 0)
        tools = Qt.QHBoxLayout()
        self.family = Qt.QComboBox()
        self.family.addItems(["All families", *sorted({row.family for row in definitions().values()} | {"Symbolic"})])
        self.family.setAccessibleName("Formula family")
        self.family.currentIndexChanged.connect(self.populate)
        tools.addWidget(self.family)
        self.size = label("", "muted")
        tools.addWidget(self.size, 1)
        discover = self.configure_discovery = Qt.QPushButton("Configure discovery")
        discover.setProperty("role", "primary")
        discover.clicked.connect(start_discovery)
        tools.addWidget(discover)
        layout.addLayout(tools)
        split = Qt.QSplitter()
        split.setChildrenCollapsible(False)
        self.grid = table(("Formula", "Family", "Status"))
        self.grid.horizontalHeader().setSectionResizeMode(0, Qt.QHeaderView.ResizeMode.Stretch)
        self.grid.currentCellChanged.connect(self.inspect)
        split.addWidget(self.grid)
        data, details = card()
        self.title = label("Choose a formula", "section")
        details.addWidget(self.title)
        self.expression = Qt.QPlainTextEdit()
        self.expression.setReadOnly(True)
        self.expression.setAccessibleName("Formula expression")
        self.expression.setMinimumWidth(215)
        details.addWidget(self.expression, 1)
        split.addWidget(data)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        layout.addWidget(split, 1)
        self.load(None)

    def load(self, record):
        archive = {row.get("live_key"): row for row in (record or {}).get("candidates", ())}
        registry = definitions()
        entries = [(entry.name, entry.family, archive.get(entry.key, {}),
                    f"{entry.description}\nDefinition version: {entry.version}") for entry in registry.values()]
        entries.extend((row["method"], "Symbolic", row, candidate_metadata(row, record, registry)[1])
                       for key, row in archive.items()
                       if key and key.startswith("symbol:"))
        self.entries = tuple(entries)
        self.populate()

    def populate(self):
        family = self.family.currentText()
        self.filtered = [entry for entry in self.entries if family == "All families" or entry[1] == family]
        with QtCore.QSignalBlocker(self.grid):
            self.grid.clearContents()
            self.grid.setRowCount(len(self.filtered))
            for i, (name, kind, record, _) in enumerate(self.filtered):
                for j, value in enumerate((name, kind, record.get("status", "Registered"))):
                    self.grid.setItem(i, j, Qt.QTableWidgetItem(value))
            if self.filtered:
                self.grid.setCurrentCell(0, 0)
        self.size.setText(f"{len(self.filtered):,} formulas")
        self.inspect(self.grid.currentRow())

    def inspect(self, index):
        if not 0 <= index < len(self.filtered):
            self.title.setText("Choose a formula")
            self.expression.clear()
            return
        name, family, result, definition = self.filtered[index]
        self.title.setText(name)
        detail = [result.get("expression") or definition, f"Family: {family}"]
        if result and result.get("expression"):
            detail.append(f"Definition / archive: {definition}")
        if result:
            holdout = result.get("holdout", {})
            numerical = holdout.get("numerical", {})
            detail.extend((f'Validation: {result.get("status", "Unavailable")}', result.get("reason", "")))
            if numerical:
                detail.append(f'Protected outputs: {numerical.get("protected_rows", 0)}\n'
                              f'Constant raw output: {"yes" if numerical.get("constant_raw") else "no"}')
            if (scored := holdout.get("metrics", {}).get("rounds")) is not None:
                detail.append(f"Original holdout: {scored:,} scored rounds")
        self.expression.setPlainText("\n\n".join(detail))
