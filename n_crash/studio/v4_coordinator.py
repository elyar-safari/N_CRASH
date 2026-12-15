"""One retrospective entry point for existing research workspaces."""

import json

from PySide6 import QtCore, QtWidgets as Qt

from .. import ai_research, experiments, research_coordinator as registry
from ..automatic_discovery import METHOD as DISCOVERY
from ..datasets import list_datasets
from ..observation_likelihood import METHOD as LIKELIHOOD, SELECTION_METHOD
from ..hierarchical_bayes_sampling import METHOD as HIERARCHY
from ..registry_eval import METHOD as FORMULA_REGISTRY
from ..v4_math import METHODS, SIMULATION_METHODS
from ..temporal_research import METHOD as TEMPORAL_RESEARCH
from ..v4_verification import receipt
from .components import scroll
from .v4_data import dataset_choices, qualification_lines
from .v4_research_plans import Plans
from .v4_widgets import Panel, choice, replace_choices, textbox


METHODS_FOR_HISTORY = tuple(key for key in METHODS if key not in (*SIMULATION_METHODS, LIKELIHOOD, SELECTION_METHOD, HIERARCHY))
FIELDS = {"question": "Research question", "assumptions": "Mathematical assumptions", "relationship": "Proposed relationship",
          "supporting_evidence": "Supporting evidence", "alternatives": "Alternative explanations", "limitations": "Known limitations"}
ENDPOINTS = (("Difference in median log multiplier", "median_log"), ("Difference in exceedance frequency", "tail_rate"),
             ("Empirical distribution distance (KS)", "ks"))


def version_key(row):
    return f"{row['id']}:{row['version']}"


class Coordinator(Panel):
    def __init__(self, desktop):
        super().__init__(desktop, "Coordinate offline research on an immutable development dataset. Scientific conclusions require independent evidence.")
        self.history_path = desktop.home / "hypotheses.sqlite3"
        self.ai_path = desktop.home / "ai-research.sqlite3"
        self.dataset = choice((("Select an immutable development dataset", None),))
        self.form.addRow("Dataset", self.dataset)
        self.button("Refresh research", self.refresh)
        self.button("Data Intelligence", lambda: desktop.window.open_page("V4 Data Intelligence"))
        self.button("Formula Laboratory", lambda: desktop.window.open_page("Research Lab"))
        self.workspace = Qt.QTabWidget()
        self.layout.addWidget(self.workspace)
        self.activity = None
        self.loaded_dataset = None

        method_page = self.add_tab("Qualification and methods")
        self.method = choice(tuple((METHODS[key].title, key) for key in METHODS_FOR_HISTORY))
        self.method.setCurrentIndex(self.method.findData(registry.REGIME))
        method_page.addWidget(self.method)
        self.method_status = Qt.QLabel(wordWrap=True)
        method_page.addWidget(self.method_status)
        self.configure_button = self.button("Configure selected method", self.configure, method_page)
        self.quality_output = self.text_view(method_page, "Frozen dataset qualification")

        study_page = self.add_tab("Studies and verification")
        self.study = choice((("Select a study on this dataset", None),))
        study_page.addWidget(self.study)
        actions = Qt.QHBoxLayout()
        study_page.addLayout(actions)
        self.button("Open in Experiment Manager", self.open_study, actions)
        self.button("Scientific Verification", self.science, actions)
        self.button("Review regime aggregate with Codex", self.review_study, actions)
        self.study_output = self.text_view(study_page, "Numerical evidence and resource use")

        hypothesis_page = self.add_tab("Hypotheses")
        hypothesis_page.addWidget(Qt.QLabel("A registered assessment covers the selected endpoint and direction on its frozen draft. "
                                            "It leaves other parts of the proposal untested.", wordWrap=True))
        self.hypothesis = choice((("Select a saved version", None),))
        hypothesis_page.addWidget(self.hypothesis)
        actions = Qt.QHBoxLayout()
        hypothesis_page.addLayout(actions)
        self.button("New hypothesis", self.new_hypothesis, actions)
        self.button("Revise hypothesis", self.revise_hypothesis, actions)
        self.button("Assess verified test", self.assess, actions)
        self.button("Record rejection", self.reject, actions)
        self.hypothesis_output = self.text_view(hypothesis_page, "Hypothesis history and evidence")

        ai_page = self.add_tab("Codex archive")
        self.review = choice((("Select an archived interpretation", None),))
        ai_page.addWidget(self.review)
        actions = Qt.QHBoxLayout()
        ai_page.addLayout(actions)
        self.button("Review dataset quality with Codex", self.review_quality, actions)
        self.button("Open in AI Research Center", self.open_review, actions)
        self.button("Draft hypothesis from report", self.hypothesis_from_review, actions)
        self.review_output = self.text_view(ai_page, "Archived AI findings and provider usage")

        self.plans = Plans(desktop, self)
        self.workspace.addTab(self.plans, "Research plans")
        self.workspace.currentChanged.connect(lambda _: self.plans.refresh() if self.workspace.currentWidget() is self.plans else None)
        self.dataset.currentIndexChanged.connect(lambda _: self.load_dataset())
        self.method.currentIndexChanged.connect(self.show_method)
        self.study.currentIndexChanged.connect(self.load_study)
        self.hypothesis.currentIndexChanged.connect(self.show_hypothesis)
        self.review.currentIndexChanged.connect(self.load_review)
        self.show_method()

    def add_tab(self, title):
        page = Qt.QWidget()
        self.workspace.addTab(page, title)
        return Qt.QVBoxLayout(page)

    def text_view(self, layout, name):
        view = Qt.QPlainTextEdit(readOnly=True, undoRedoEnabled=False)
        view.setMinimumHeight(240)
        view.setAccessibleName(name)
        layout.addWidget(view, 1)
        return view

    def refresh(self):
        def display(datasets):
            replace_choices(self.dataset, [("Select an immutable development dataset", None), *dataset_choices(datasets)])
            self.load_dataset()

        self.submit(lambda: list_datasets(self.desktop.research), display)

    def load_dataset(self, *, selected_version=None):
        identifier = self.dataset.currentData()
        if self.workspace.currentWidget() is self.plans:
            self.plans.refresh()
        if self.loaded_dataset != identifier:
            self.loaded_dataset = identifier
            self.activity = None
            self.show_method()
            for widget, label, view in ((self.study, "Select a study on this dataset", self.study_output),
                                        (self.hypothesis, "Select a saved version", self.hypothesis_output),
                                        (self.review, "Select an archived interpretation", self.review_output)):
                replace_choices(widget, [(label, None)])
                view.clear()
            self.quality_output.clear()
        if not identifier:
            self.quality_output.setPlainText("Select a frozen development dataset or create one in Data Intelligence.")
            return

        def display(activity):
            if identifier != self.dataset.currentData():
                return
            self.activity = activity
            quality, jobs, hypotheses, reviews = activity
            self.quality_output.setPlainText("\n".join(qualification_lines(quality)))
            replace_choices(self.study, [("Select a study on this dataset", None), *(
                (f"{job['name']} · {job['state']}", job['id']) for job in jobs)])
            replace_choices(self.hypothesis, [("Select a saved version", None), *(
                (f"{row['wording']['question'][:90]} · v{row['version']} · {registry.STATUSES[(row['assessment'] or {}).get('status', 'proposed')]}",
                 version_key(row)) for row in hypotheses)])
            replace_choices(self.review, [("Select an archived interpretation", None), *(
                (f"{row['title']} · {row['state']}", row['id']) for row in reviews)])
            self.show_method()
            if selected_version:
                self.hypothesis.setCurrentIndex(self.hypothesis.findData(selected_version))
            self.show_hypothesis()

        self.submit(lambda: registry.dataset_activity(self.desktop.research, self.history_path, self.ai_path, identifier), display)

    def show_method(self):
        method = self.method.currentData()
        spec = METHODS[method]
        count = self.activity[0]["observations"]["valid_completed"] if self.activity else None
        available = count is not None and spec.minimum <= count <= 50_000
        self.configure_button.setEnabled(available)
        if count is None:
            status = "Select a dataset to check availability."
        elif not available:
            status = f"Unavailable. This design requires {spec.minimum:,} to 50,000 completed observations."
        elif method == registry.REGIME:
            status = "Available for descriptive research. Choose two windows to see whether matched-block inference is available."
        else:
            status = "Sample count meets the registered minimum. Verification and the method’s assumptions determine the scope of inference."
        self.method_status.setText(f"{status}\n{spec.assumption}")

    def configure(self):
        dataset, method = self.dataset.currentData(), self.method.currentData()
        if method == FORMULA_REGISTRY:
            lab = self.desktop.window.research_panel
            self.desktop.window.open_page("Research Lab")
            lab.tabs.setCurrentWidget(lab.registry_view)
        elif method == DISCOVERY:
            self.desktop.open_discovery()
        elif method == TEMPORAL_RESEARCH and dataset:
            panel = self.desktop.time_research
            self.desktop.window.open_page("Time Research")
            panel.tabs.setCurrentWidget(panel.intelligence)
            panel.intelligence.refresh(selected_dataset=dataset)
        elif dataset:
            self.desktop.window.open_page("Experiment Manager")
            self.desktop.experiments.configure_historical(method, dataset)

    def load_study(self):
        identifier = self.study.currentData()
        if not identifier:
            self.study_output.clear()
            return

        def read_study():
            archive = experiments.read(self.desktop.research, identifier)
            return archive, receipt(self.desktop.research, identifier) if archive["result"] else None

        def display(data):
            if identifier != self.study.currentData():
                return
            archive, proof = data
            job, output = archive["experiment"], archive["result"] or {}
            spec = METHODS[job["method"]]
            lines = [job["name"], f"{spec.title} · {job['state']}", spec.assumption]
            if output:
                if proof and proof["passed"] and proof["result_sha256"] == archive["result_sha256"]:
                    lines.append("Mathematical calculation independently verified.")
                else:
                    lines.append("No passing independent calculation receipt is available.")
                inference = output["calculation"].get("findings", {}).get("inference", {}) if job["method"] == registry.REGIME else {}
                if inference:
                    lines.append(f"Historical inference · {inference['status'].replace('_', ' ')} · {inference['reason']}")
                lines.extend((f"Numerical elapsed seconds · {output.get('elapsed_seconds', 'Unavailable')}",
                              json.dumps(output.get("resource_allocation", {}), ensure_ascii=False)))
            self.study_output.setPlainText("\n\n".join(lines))

        self.submit(read_study, display)

    def _selected(self, widget, message):
        value = widget.currentData()
        if not value:
            self.status.setText(message)
        return value

    def open_study(self):
        if identifier := self._selected(self.study, "Select a saved study."):
            self.desktop.window.open_page("Experiment Manager")
            self.desktop.experiments.open_study(identifier)

    def science(self):
        if identifier := self._selected(self.study, "Select a completed study."):
            self.desktop.window.open_page("Scientific Verification")
            self.desktop.science.refresh(selected=identifier)

    def review_study(self):
        from .v4_ai_research import open_center

        if identifier := self._selected(self.study, "Select an independently verified regime comparison."):
            job = next((job for job in self.activity[1] if job["id"] == identifier), None) if self.activity else None
            if not job or job["method"] != registry.REGIME or job["state"] not in ("verified", "archived"):
                self.status.setText("Independently verify a historical regime comparison first.")
                return
            open_center(self.desktop, historical_experiment=identifier, propose_hypotheses=True)

    def review_quality(self):
        from .v4_ai_research import open_center

        if dataset := self._selected(self.dataset, "Select an immutable development dataset."):
            open_center(self.desktop, quality_dataset=dataset, propose_hypotheses=True)

    def open_review(self):
        from .v4_ai_research import open_center

        if identifier := self._selected(self.review, "Select an archived interpretation."):
            open_center(self.desktop, archived_session=identifier)

    def load_review(self):
        identifier = self.review.currentData()
        if not identifier:
            self.review_output.clear()
            return

        def display(value):
            if identifier != self.review.currentData():
                return
            lines = ["Archived historical interpretation · scientific hypotheses are unverified"]
            for item in value["reports"]:
                report = item["report"]
                lines.extend((report["finding"], report["limitations"], report["unresolved_questions"],
                              f"Provider usage · {json.dumps(item.get('usage', {}))}",
                              f"Process-tree memory · {json.dumps(item.get('provider_memory') or 'Unavailable')}"))
            self.review_output.setPlainText("\n\n".join(lines))

        self.submit(lambda: ai_research.read(self.ai_path, identifier), display)

    def hypothesis_from_review(self):
        if identifier := self._selected(self.review, "Select an archived interpretation."):
            self.submit(lambda: ai_research.read(self.ai_path, identifier),
                        lambda saved: self.edit_hypothesis(ai=saved) if identifier == self.review.currentData() else None)

    def selected_version(self):
        key = self.hypothesis.currentData()
        return next((row for row in self.activity[2] if version_key(row) == key), None) if self.activity else None

    def show_hypothesis(self):
        current = self.selected_version()
        if not current:
            self.hypothesis_output.clear()
            return
        assessment = current["assessment"]
        state = registry.STATUSES[assessment["status"]] if assessment else registry.STATUSES["proposed"]
        self.hypothesis_output.setPlainText(f"{state}\n\n" + json.dumps(current, ensure_ascii=False, indent=2))

    def new_hypothesis(self):
        if self.activity:
            self.edit_hypothesis()
        else:
            self.status.setText("Select a frozen dataset and allow its qualification to load.")

    def revise_hypothesis(self):
        if current := self.selected_version():
            self.edit_hypothesis(current=current)
        else:
            self.status.setText("Select a hypothesis version.")

    def edit_hypothesis(self, *, current=None, ai=None):
        if self.activity is None:
            return
        dataset = self.dataset.currentData()
        initial = current["wording"] if current else {}
        source = (current.get("ai_source") or {}).get("session") if current else None
        if ai:
            report = ai["reports"][-1]["report"]
            source = ai["id"]
            initial = {"supporting_evidence": report["finding"], "assumptions": report["assumptions"],
                       "alternatives": report["unresolved_questions"], "limitations": report["limitations"]}
        dialog = Qt.QDialog(self, windowTitle="Register a historical hypothesis")
        dialog.setObjectName("historyHypothesisDialog")
        dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.resize(730, 640)
        layout = Qt.QVBoxLayout(dialog)
        content = Qt.QWidget()
        form = Qt.QFormLayout(content)
        fields = {key: textbox(value=initial.get(key, "")) for key in FIELDS}
        for key, name in FIELDS.items():
            fields[key].setMaxLength(2000)
            fields[key].setAccessibleName(name)
            form.addRow(name, fields[key])
        drafts = choice((("Document a proposal without a registered test", None), *(
            (job["name"], job["id"]) for job in self.activity[1] if job["method"] == registry.REGIME and job["state"] == "draft")))
        endpoint = choice(ENDPOINTS)
        direction = choice((("Any difference", "different"), ("Comparison higher", "higher"), ("Comparison lower", "lower")))
        form.addRow("Unqueued regime draft", drafts)
        form.addRow("Registered endpoint", endpoint)
        form.addRow("Proposed direction", direction)
        if source:
            form.addRow(Qt.QLabel("Includes an unverified archived AI interpretation as provenance.", wordWrap=True))
        layout.addWidget(scroll(content))
        actions = Qt.QDialogButtonBox(Qt.QDialogButtonBox.StandardButton.Save | Qt.QDialogButtonBox.StandardButton.Cancel)
        layout.addWidget(actions)

        def save():
            words = {field: control.text() for field, control in fields.items()}
            choice_id, endpoint_id, bound_direction = drafts.currentData(), endpoint.currentData(), direction.currentData()
            prior = (current["id"], current["version"]) if current else None
            dialog.accept()
            self.submit(lambda: registry.register(self.history_path, self.desktop.research, dataset, words,
                                                  experiment=choice_id, endpoint=endpoint_id, direction=bound_direction,
                                                  prior=prior, ai_archive=self.ai_path, ai_session=source),
                        lambda saved: self.load_dataset(selected_version=version_key(saved)))

        actions.accepted.connect(save)
        actions.rejected.connect(dialog.reject)
        dialog.open()

    def assess(self):
        if current := self.selected_version():
            self.save_assessment(current)
        else:
            self.status.setText("Select a hypothesis version with an independently verified test.")

    def reject(self):
        if not (current := self.selected_version()):
            self.status.setText("Select a hypothesis version to reject.")
            return
        reason, accepted = Qt.QInputDialog.getText(self, "Record hypothesis rejection", "Reason for rejection")
        if accepted:
            self.save_assessment(current, rejection=reason)

    def save_assessment(self, current, *, rejection=None):
        self.submit(lambda: registry.assess(self.history_path, self.desktop.research, current["id"], current["version"],
                                            rejection=rejection), lambda _: self.load_dataset())
