"""Research plan controls in the existing coordinator."""

from PySide6 import QtCore, QtWidgets as Qt

from .. import ai_research, research_plans
from ..v4_math import METHODS
from .v4_widgets import Panel, choice, export_target, number, replace_choices, textbox, write_data


class Plans(Panel):
    def __init__(self, desktop, coordinator):
        super().__init__(desktop, "Build a plan from saved Experiment Manager drafts. A plan runs one study at a time.")
        self.coordinator = coordinator
        self.selected_dataset = None
        self.drafts = []
        self.current = None
        self.plan = choice((("Select a research plan", None),))
        self.study = choice((("Select a plan study", None),))
        self.form.addRow("Research plan", self.plan)
        self.form.addRow("Study", self.study)
        self.button("New plan…", self.new_plan)
        self.transitions = {action: self.button(title, lambda _, action=action: self.change(action))
                            for action, title in (("start", "Start"), ("pause", "Pause"),
                                                  ("resume", "Resume"), ("cancel", "Cancel"))}
        self.button("Refresh", self.refresh)
        links = Qt.QHBoxLayout()
        self.layout.addLayout(links)
        self.button("Open study", self.open_study, links)
        self.button("Verification receipt", self.open_verification, links)
        self.button("Export summary…", self.export, links)
        self.button("Review with Codex…", self.review, links)
        self.layout.addWidget(self.output, 1)
        self.output.setAccessibleName("Research plan evidence and resources")
        self.plan.currentIndexChanged.connect(self.select)
        self.study.currentIndexChanged.connect(self.show_selected)
        self.show_selected()

    def refresh(self, *, selected=None):
        dataset = self.coordinator.dataset.currentData()
        if dataset != self.selected_dataset:
            self.selected_dataset = dataset
            self.drafts = []
            replace_choices(self.plan, [("Select a research plan", None)])
            self.select()
        if not dataset:
            return

        def display(value):
            if dataset != self.coordinator.dataset.currentData():
                return
            plans, self.drafts = value
            replace_choices(self.plan, [("Select a research plan", None), *(
                (f"{p['specification']['objective'][:75]} · {p['state']}", p["id"]) for p in plans)])
            if selected:
                self.plan.setCurrentIndex(self.plan.findData(selected))
            self.select()

        self.desktop.submit(self, lambda: research_plans.overview(self.desktop.research, dataset), display)

    def select(self, *_):
        identifier = self.plan.currentData()
        if self.current and self.current["id"] != identifier:
            self.current = None
            self.show_selected()
        if not identifier:
            self.current = None
            replace_choices(self.study, [("Select a plan study", None)])
            self.show_selected()
            return

        def display(plan):
            if identifier != self.plan.currentData():
                return
            self.current = plan
            replace_choices(self.study, [("Select a plan study", None), *(
                (f"{spec['name']} · {item['state'].replace('_', ' ')}", item["experiment"])
                for item, spec in zip(plan["studies"], plan["specification"]["studies"]))])
            self.show_selected()

        self.desktop.submit(self, lambda: research_plans.summary(self.desktop.research, identifier), display)

    def show_selected(self, *_):
        current = self.current
        for action, widget in self.transitions.items():
            widget.setEnabled(current is not None and action in research_plans.ACTIONS.get(current["state"], ()))
        if not current:
            self.report("Select a saved plan. Configure new studies with the existing Qualification and methods tab.")
            return
        spec = current["specification"]
        rows = current["studies"]
        done = sum(row["state"] in (*research_plans.TERMINAL, "verification_unavailable") for row in rows)
        verified = sum(row["calculation_verified"] for row in rows)
        worker = self.desktop.process
        limits = self.desktop.worker_limit.value
        hypotheses = self.coordinator.activity[2] if self.coordinator.activity else ()
        rejected = sum((row["assessment"] or {}).get("status") == "rejected" for row in hypotheses)
        lines = [
            spec["objective"], f"Plan {current['state']} · {done} recorded outcomes · {len(rows) - done} pending · {verified} verified calculations",
            f"Worker {'online' if worker and worker.is_alive() else 'offline'} · "
            f"{limits if limits > 0 else 'Unavailable'} MiB applied limit · {spec['budget']['phase_seconds']} seconds per phase",
            f"Frozen dataset {spec['dataset']['fingerprint'][:16]} · {spec['eligible_observations']:,} observations · {rejected} rejected · "
            f"{sum(row['assessment'] is None for row in hypotheses)} unverified hypothesis versions",
            f"Known limitations · {spec['limitations']}", research_plans.COMPLETION,
        ]
        identifier = self.study.currentData()
        for row, item in zip(rows, spec["studies"]):
            if identifier and identifier != row["experiment"]:
                continue
            lines.extend(("", f"{item['name']} · {row['state'].replace('_', ' ')} · {row['progress']:.0%}",
                          item["assumptions"], row["detail"]))
            if row["seconds"] is not None:
                lines.append(f"Calculation {row['seconds']:.3f}s · replay {row['verification_seconds']}s")
            if row["finding"] is not None:
                lines.append(str(row["finding"]))
        self.report("\n".join(lines))

    def new_plan(self):
        dataset = self.coordinator.dataset.currentData()
        if not dataset or dataset != self.selected_dataset or len(self.drafts) < 2:
            self.status.setText("Select a frozen dataset and save at least two drafts in Experiment Manager. "
                                "Use Bayesian threshold rate, Distribution and inference, or Historical regime comparison.")
            return
        dialog = Qt.QDialog(self, windowTitle="Preregister research plan")
        dialog.setObjectName("preregisterResearchPlan")
        dialog.resize(640, 370)
        form = Qt.QFormLayout(dialog)
        objective, limitations = textbox("Retrospective research objective"), textbox("Known limitations and assumptions")
        objective.setMaxLength(1000)
        limitations.setMaxLength(1000)
        seconds = number(15, 120, 60)
        candidates = Qt.QListWidget()
        candidates.setAccessibleName("Saved drafts for this immutable dataset")
        for job in self.drafts:
            item = Qt.QListWidgetItem(f"{job['name']} · {METHODS[job['method']].title}", candidates)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, job["id"])
            item.setCheckState(QtCore.Qt.CheckState.Unchecked)
        form.addRow("Objective", objective)
        form.addRow("Known limitations", limitations)
        form.addRow("Seconds per calculation or verification", seconds)
        form.addRow("Select 2–6 existing drafts", candidates)
        feedback = Qt.QLabel(wordWrap=True)
        form.addRow(feedback)
        buttons = Qt.QDialogButtonBox(Qt.QDialogButtonBox.StandardButton.Save | Qt.QDialogButtonBox.StandardButton.Cancel)

        def chosen():
            return [candidates.item(i).data(QtCore.Qt.ItemDataRole.UserRole) for i in range(candidates.count())
                    if candidates.item(i).checkState() == QtCore.Qt.CheckState.Checked]

        def confirm():
            if objective.text().strip() and limitations.text().strip() and 2 <= len(chosen()) <= research_plans.MAX_STUDIES:
                dialog.accept()
            else:
                feedback.setText("Enter an objective and known limitations, and select two to six drafts.")

        buttons.accepted.connect(confirm)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != Qt.QDialog.DialogCode.Accepted:
            dialog.deleteLater()
            return
        ids = chosen()
        text, limits, budget = objective.text(), limitations.text(), seconds.value()
        dialog.deleteLater()
        self.submit(lambda: research_plans.create(self.desktop.research, dataset, text, limits, ids, phase_seconds=budget),
                    lambda identifier: self.refresh(selected=identifier))

    def change(self, action):
        identifier = self.plan.currentData()
        if identifier:
            self.submit(lambda: research_plans.request(self.desktop.research, identifier, action), lambda _: self.refresh())

    def open_study(self):
        if identifier := self.study.currentData():
            self.desktop.window.open_page("Experiment Manager")
            self.desktop.experiments.open_study(identifier)
        else:
            self.status.setText("Select a plan study.")

    def open_verification(self):
        if identifier := self.study.currentData():
            self.desktop.window.open_page("Scientific Verification")
            self.desktop.science.refresh(selected=identifier)
        else:
            self.status.setText("Select a plan study with an archived receipt.")

    def export(self):
        identifier = self.plan.currentData()
        if not identifier:
            self.status.setText("Select a saved research plan.")
            return
        target = export_target(self, "Export local research summary", f"research-plan-{identifier[:8]}.json", "JSON (*.json)")
        if target:
            self.submit(lambda: write_data(target, research_plans.summary(self.desktop.research, identifier)),
                        lambda _: self.status.setText("Research summary exported."))

    def review(self):
        from .v4_ai_research import open_center

        identifier = self.plan.currentData()
        if not identifier or not self.current or self.current["state"] not in ("finished", "cancelled"):
            self.status.setText("Select a completed plan with an independently verified calculation.")
            return
        if not any(row["calculation_verified"] for row in self.current["studies"]):
            self.status.setText("This plan has no passing independent result to attach.")
            return
        open_center(self.desktop, research_plan=identifier)
