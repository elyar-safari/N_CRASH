"""Local proposal and review attestations inside the Research Center."""

import subprocess

from PySide6 import QtCore, QtWidgets as Qt

from .. import research_review
from .components import scroll
from .v4_widgets import Panel, choice, export_target, textbox, write_data


class SourceReview(Panel):
    def __init__(self, desktop):
        super().__init__(desktop, "Record a proposal, independent review and separate approval at an exact Git checkpoint.",
                         result_tab="Review artifact")
        self.artifact = None
        self.title_field = textbox("Proposal title")
        self.files = textbox("Select source from the checkout")
        self.files.setReadOnly(True)
        self.selected_files = set()
        self.proposed = Qt.QPlainTextEdit(placeholderText="Proposed implementation")
        self.justification = Qt.QPlainTextEdit(placeholderText="Mathematical justification")
        self.tests = Qt.QPlainTextEdit(placeholderText="One suggested regression test per line")
        self.reviewer = textbox("Independent reviewer name")
        self.verdict = choice((("Recommend approval", "recommend_approval"), ("Request changes", "changes_required")))
        self.findings = Qt.QPlainTextEdit(placeholderText="Independent technical findings")
        self.approver = textbox("Human approver name")
        self.confirm = Qt.QCheckBox("I approve the displayed review digest as a local attestation")
        source_buttons = Qt.QHBoxLayout()
        self.button("Select source files", self.select_files, source_buttons)
        self.button("Clear source files", self.clear_files, source_buttons)
        for label, widget in (
            ("Title", self.title_field), ("Affected files", self.files), ("", source_buttons),
            ("Proposed change", self.proposed), ("Justification", self.justification), ("Suggested tests", self.tests),
            ("Reviewer", self.reviewer), ("Verdict", self.verdict), ("Findings", self.findings),
            ("Approver", self.approver), ("", self.confirm),
        ):
            self.form.addRow(label, widget)
        self.button("Prepare proposal", self.prepare)
        self.review_button = self.button("Record independent review", self.record_review)
        self.approve_button = self.button("Record approval", self.approve)
        outputs = Qt.QHBoxLayout()
        self.results.addLayout(outputs)
        self.button("Open review artifact", self.load_artifact, outputs)
        self.export_button = self.button("Export review artifact", self.export, outputs)
        self.results.addWidget(self.output)
        self.confirm.stateChanged.connect(self.update_controls)
        for field in (self.title_field, self.proposed, self.justification, self.tests):
            field.textChanged.connect(self.invalidate)
        self.approver.textChanged.connect(self.reset_confirmation)
        for field in (self.reviewer, self.findings):
            field.textChanged.connect(self.reset_confirmation)
        self.verdict.currentIndexChanged.connect(self.reset_confirmation)
        self.update_controls()

    def reset_confirmation(self):
        self.confirm.setChecked(False)

    def invalidate(self):
        if self.artifact is not None:
            self.artifact = None
            self.output.clear()
            self.status.setText("Proposal changed. Prepare a new artifact.")
        self.reset_confirmation()
        self.update_controls()

    def update_controls(self):
        status = self.artifact["status"] if self.artifact else None
        self.review_button.setEnabled(status == "awaiting_independent_review")
        self.approve_button.setEnabled(status == "awaiting_human_decision" and self.confirm.isChecked())
        self.export_button.setEnabled(status is not None)

    def select_files(self):
        names, _ = Qt.QFileDialog.getOpenFileNames(
            self, "Select tracked Python source", str(research_review.ROOT), "Python files (*.py)")
        if not names:
            return
        try:
            from pathlib import Path

            paths = {Path(name).resolve().relative_to(research_review.ROOT.resolve()).as_posix() for name in names}
            if not all(map(research_review.code_path, paths)):
                raise ValueError
        except (ValueError, OSError):
            self.status.setText("Choose project Python files under n_crash or tests.")
            return
        self.selected_files = paths
        self.files.setText(", ".join(sorted(paths)))
        self.invalidate()

    def clear_files(self):
        self.selected_files.clear()
        self.files.clear()
        self.invalidate()

    def submit_artifact(self, operation):
        # Git can take time on a large checkout. Guard callbacks against later edits.
        revision = self.proposal()
        previous = self.artifact

        def work():
            try:
                return operation(), None
            except (ValueError, KeyError, TypeError) as error:
                return None, str(error)
            except (OSError, subprocess.SubprocessError):
                return None, "The source checkout or review artifact could not be opened."

        def display(result):
            if revision != self.proposal() or previous is not self.artifact:
                return
            artifact, error = result
            if error:
                self.status.setText(error)
            else:
                self.artifact = artifact
                self.reset_confirmation()
                self.update_controls()
                self.report(artifact)
                self.status.setText(artifact["status"].replace("_", " ").capitalize() + ".")
                self.tabs.setCurrentIndex(1)

        self.submit(work, display, pool=self.desktop.ai_tasks)

    def proposal(self):
        return {
            "title": self.title_field.text(),
            "affected_files": sorted(self.selected_files),
            "proposed_change": self.proposed.toPlainText(),
            "mathematical_justification": self.justification.toPlainText(),
            "suggested_tests": [line.strip() for line in self.tests.toPlainText().splitlines() if line.strip()],
        }

    def prepare(self):
        spec = self.proposal()
        self.submit_artifact(lambda: research_review.prepare(spec))

    def record_review(self):
        artifact = self.artifact
        if artifact and artifact["status"] == "awaiting_independent_review":
            name, verdict, notes = self.reviewer.text().strip(), self.verdict.currentData(), self.findings.toPlainText()
            self.submit_artifact(lambda: research_review.review(artifact, artifact["packet_sha256"], name, verdict, notes))

    def approve(self):
        artifact = self.artifact
        if artifact and artifact["status"] == "awaiting_human_decision" and self.confirm.isChecked():
            name = self.approver.text().strip()
            self.reset_confirmation()
            self.submit_artifact(lambda: research_review.approve(artifact, artifact["review_sha256"], name))

    def load_artifact(self):
        name, _ = Qt.QFileDialog.getOpenFileName(self, "Open a local source review artifact", "", "JSON (*.json)")
        if name:
            from pathlib import Path

            def load():
                artifact = research_review.read_json(Path(name))
                research_review.verify(artifact)
                return artifact

            self.submit_artifact(load)

    def export(self):
        if self.artifact and (target := export_target(self, "Export source review", "source-review.json", "JSON (*.json)")):
            artifact = self.artifact
            self.submit(lambda: write_data(target, artifact),
                        lambda _: self.status.setText("Source review artifact exported."), pool=self.desktop.ai_tasks)


def open_review(parent, desktop):
    if dialog := parent.findChild(Qt.QDialog, "localSourceReview"):
        dialog.raise_()
        dialog.activateWindow()
        return
    dialog = Qt.QDialog(parent)
    dialog.setObjectName("localSourceReview")
    dialog.setWindowTitle("Local source review")
    dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.resize(850, 790)
    Qt.QVBoxLayout(dialog).addWidget(scroll(SourceReview(desktop)))
    dialog.show()
