"""Read the project's saved verification evidence in Research Lab."""

from collections import Counter
import csv
import json

from PySide6 import QtWidgets as Qt

from .storage import ROOT


MATRIX = ROOT / "reports" / "FEATURE_VERIFICATION_MATRIX.json"
WINDOWS_MATRIX = ROOT / "N_CRASH_WINDOWS_FINAL_AUDIT" / "REQUIREMENT_TRACEABILITY_MATRIX.csv"
STATUSES = (
    "VERIFIED", "IMPLEMENTED_UNTESTED", "PARTIAL", "BROKEN", "PLACEHOLDER", "MISSING", "BLOCKED", "NOT_APPLICABLE",
)


def completion(features):
    counts = Counter(row["status"] for row in features)
    counts = {status: counts[status] for status in STATUSES}
    applicable = len(features) - counts["NOT_APPLICABLE"]
    return counts, applicable, 100 * counts["VERIFIED"] / applicable if applicable else None


class AuditView(Qt.QWidget):
    def __init__(self, path=None):
        super().__init__()
        self.path = path
        self.features = []
        layout = Qt.QVBoxLayout(self)
        controls = Qt.QHBoxLayout()
        refresh = Qt.QPushButton("Load audit")
        refresh.clicked.connect(self.load)
        self.filter = Qt.QComboBox()
        self.filter.addItems(("All statuses", *STATUSES))
        self.filter.setAccessibleName("Audit status filter")
        self.filter.currentTextChanged.connect(self.fill)
        controls.addWidget(refresh)
        controls.addWidget(self.filter)
        controls.addStretch()
        layout.addLayout(controls)
        self.summary = Qt.QLabel("Load the saved audit to inspect feature evidence.")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.table = Qt.QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(("ID", "Feature", "Status"))
        self.table.horizontalHeader().setSectionResizeMode(1, Qt.QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(Qt.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(Qt.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.currentCellChanged.connect(self.evidence)
        layout.addWidget(self.table, 2)
        self.detail = Qt.QPlainTextEdit(readOnly=True)
        self.detail.setAccessibleName("Selected audit evidence")
        layout.addWidget(self.detail, 1)

    def load(self):
        try:
            path = self.path or (WINDOWS_MATRIX if WINDOWS_MATRIX.is_file() else MATRIX)
            if path.suffix.lower() == ".csv":
                with path.open(encoding="utf-8-sig", newline="") as stream:
                    record = {"audited_at": "Windows engineering", "features": [
                        {"id": row["requirement_id"], "feature": row["original_requirement"],
                         "status": "NOT_APPLICABLE" if row.get("windows_scope") == "deferred" else
                         row["current_status"].replace("NOT IMPLEMENTED", "MISSING"),
                         "source": row.get("windows_final_source", "") or row.get("relevant_source_file", ""),
                         "evidence": row.get("windows_final_result", "") or row.get("windows_final_evidence", ""),
                         "scope": row.get("windows_scope", ""),
                         "limitation": row.get("windows_final_limitation", "")}
                        for row in csv.DictReader(stream)
                        if row.get("coverage_scope", "").startswith("Current audit brief")]}
            else:
                record = json.loads(path.read_text(encoding="utf-8"))
            features = record["features"]
            if (not isinstance(features, list) or any(row["status"] not in STATUSES for row in features)
                    or len({row["id"] for row in features}) != len(features)):
                raise ValueError("Invalid verification matrix.")
            counts, applicable, percentage = completion(features)
            coverage = record.get("test_coverage", {}).get("display", "unmeasured")
            verified = "—" if percentage is None else f"{percentage:.1f}%"
            headline = (f"{len(features)} requirements · {applicable} applicable · {verified} verified"
                        f"\nAudit {record['audited_at']} · Test coverage {coverage}")
        except (OSError, TypeError, ValueError, KeyError):
            self.features = []
            self.fill()
            self.summary.setText("Audit report unavailable. Check the saved verification matrix.")
            return
        self.features = features
        states = " · ".join(f"{name.replace('_', ' ').title()} {count}" for name, count in counts.items())
        self.summary.setText(f"{headline}\n{states}")
        self.fill()

    def fill(self):
        status = self.filter.currentText()
        self.visible_features = [row for row in self.features if status == "All statuses" or status == row["status"]]
        self.table.clearContents()
        self.table.setRowCount(len(self.visible_features))
        for index, row in enumerate(self.visible_features):
            for column, key in enumerate(("id", "feature", "status")):
                self.table.setItem(index, column, Qt.QTableWidgetItem(row[key]))
        self.detail.clear()
        if self.visible_features:
            self.table.selectRow(0)
            self.evidence(0)

    def evidence(self, row, *_):
        if not 0 <= row < len(self.visible_features):
            return
        feature = self.visible_features[row]
        self.detail.setPlainText("\n".join(f"{key.replace('_', ' ').capitalize()}  {value}"
                                           for key, value in feature.items()))
