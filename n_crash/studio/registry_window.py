"""Retrospective window controls for one frozen Registry dataset."""

from PySide6 import QtCore, QtWidgets as Qt

from ..registry_window import preview, settings
from .v4_widgets import choice, number, textbox


class WindowPicker(Qt.QDialog):
    def __init__(self, study, dataset):
        super().__init__(study, windowTitle="Retrospective evaluation window")
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        self.study, self.dataset = study, dataset
        self.checked = None
        self.active = True
        self.finished.connect(lambda _: setattr(self, "active", False))
        layout = Qt.QVBoxLayout(self)
        layout.addWidget(Qt.QLabel(f"Frozen dataset {dataset[:12]} · dates and clock in Europe/Istanbul", wordWrap=True))
        form = Qt.QFormLayout()
        self.timestamp = choice((("Round start", "start"), ("Round completion", "completion"),
                                 ("Local result receipt", "receipt"), ("Verified announcement", "announcement")))
        self.first = textbox("YYYY-MM-DD")
        self.last = textbox("YYYY-MM-DD")
        self.dates = textbox("Comma-separated dates")
        self.clock = textbox("HH:MM:SS, optional")
        self.tolerance = number(0, 86399, 0)
        self.tolerance.setSuffix(" s")
        for label, widget in (("Timestamp type", self.timestamp), ("Start date", self.first), ("End date", self.last),
                              ("Selected dates", self.dates), ("Clock time", self.clock), ("Time tolerance", self.tolerance)):
            form.addRow(label, widget)
            widget.setAccessibleName(label)
        layout.addLayout(form)
        self.summary = Qt.QLabel("Preview the number of eligible rounds before applying the window.", wordWrap=True)
        layout.addWidget(self.summary)
        actions = Qt.QHBoxLayout()
        for label, action in (("Preview holdout coverage", self.preview), ("Apply evaluation window", self.apply),
                              ("Use entire locked holdout", self.reset)):
            button = Qt.QPushButton(label)
            button.clicked.connect(action)
            actions.addWidget(button)
            if action == self.apply:
                self.apply_button = button
        layout.addLayout(actions)
        self.apply_button.setEnabled(False)
        stored = study.evaluation_window
        self.timestamp.setCurrentIndex(self.timestamp.findData(stored.get("timestamp", "start")))
        self.first.setText(stored.get("first_date") or "")
        self.last.setText(stored.get("last_date") or "")
        self.dates.setText(", ".join(stored.get("dates", ())))
        self.clock.setText(stored.get("clock") or "")
        self.tolerance.setValue(stored.get("tolerance_seconds", 0))
        for widget in (self.first, self.last, self.dates, self.clock):
            widget.textChanged.connect(self.changed)
        self.timestamp.currentIndexChanged.connect(self.changed)
        self.tolerance.valueChanged.connect(self.changed)

    def changed(self):
        self.apply_button.setEnabled(False)
        self.summary.setText("Preview the edited window to refresh holdout coverage.")

    def selected(self):
        return {"timestamp": self.timestamp.currentData(), "first_date": self.first.text().strip() or None,
                "last_date": self.last.text().strip() or None,
                "dates": [value.strip() for value in self.dates.text().split(",") if value.strip()],
                "clock": self.clock.text().strip() or None, "tolerance_seconds": self.tolerance.value()}

    def preview(self):
        chosen = self.selected()
        try:
            settings(chosen)
        except (ValueError, TypeError) as error:
            self.summary.setText(str(error))
            return
        self.apply_button.setEnabled(False)

        def show(result):
            if not self.active or chosen != self.selected():
                return
            self.checked = result
            total = result["locked_holdout"]
            missing = result["missing_timestamps"]
            self.summary.setText(f"{result['matched_rows']:,} of {total:,} locked holdout rounds match · "
                                 f"{missing:,} missing clocks · {result['training_rows']:,} unchanged training rows.")
            self.apply_button.setEnabled(result["matched_rows"] >= 2)

        self.study.submit(lambda: preview(self.study.desktop.research, self.dataset, chosen), show)

    def apply(self):
        if self.checked and self.checked["settings"] == self.selected() and self.checked["matched_rows"] >= 2:
            self.study.set_window(self.selected(), self.checked)
            self.accept()

    def reset(self):
        self.study.set_window({}, None)
        self.accept()
