"""Structured provider research controls inside the existing AI Assistant."""

from dataclasses import asdict
import json
from pathlib import Path
import sqlite3
from threading import Event

from PySide6 import QtCore, QtGui, QtWidgets as Qt

from .. import ai_assistant, ai_research, mobile_reports, research_tools
from ..provider_resources import (
    MAX_ATTEMPTS, MAX_CONCURRENT_TASKS, MAX_ITERATIONS, MEMORY_PRESETS, ProviderMemoryMonitor,
    host_available_mib, read_memory, require_available, save_memory,
)
from ..research_mcp import LIMIT as MCP_CALL_LIMIT
from ..research_providers import PROVIDERS, CliProvider, claude_credential_target, codex_login_command
from ..storage import DATA
from ..windows_job import MIB
from .components import scroll
from .v4_widgets import Panel, choice, export_target, number, replace_choices, textbox, write_data


MODE_LABELS = ("Codex only", "Claude only", "Independent dual review", "Codex implementation and Claude review",
               "Claude analysis and Codex verification", "Iterative review")


class ResearchCenter(Panel):
    def __init__(self, desktop, *, load_archive=True):
        super().__init__(desktop, "Review synthetic claims or independently verified historical aggregates using an exact outbound preview.")
        self.path = desktop.home / "ai-research.sqlite3"
        self.profile = desktop.home / "research-cli-profiles"
        self.memory_path = desktop.home / "ai-provider-resources.json"
        self.provider_memory_mib = read_memory(self.memory_path)
        self.provider_memory = ProviderMemoryMonitor()
        self.prepared = None
        self.regime_experiment = None
        self.propose_hypotheses = False
        self.cancel_token = None
        self.configuration_revision = 0
        self.codex_executable = None
        self.codex_home = textbox(value=str(CliProvider("codex", self.profile).profile_directory))
        self.codex_home.setReadOnly(True)
        self.claude_executable = textbox("Auto-detect when blank")
        self.title = textbox("Local research title")
        self.mode = choice(tuple(zip(MODE_LABELS, ai_research.MODES, strict=True)))
        self.fixture = choice(tuple((item.title, key) for key, item in ai_research.FIXTURES.items()))
        self.codex = textbox("Optional Codex model ID")
        self.claude = textbox("Optional Claude model ID")
        self.claude_key = textbox("Claude Console API key")
        self.claude_key.setEchoMode(Qt.QLineEdit.EchoMode.Password)
        self.seconds = number(5, 600, 120)
        self.iterations = number(1, MAX_ITERATIONS, 1)
        self.calls = number(1, MAX_ATTEMPTS, 2)
        self.daily = number(1, 100, 12)
        self.archive = choice((("Choose a research session", None),))
        self.plan_material = choice((("No research plan", None),))
        self.approval = Qt.QCheckBox("Approve sending this preview and review messages to the selected providers")
        self.historical_material = choice((("No historical report", None),))
        self.quality_material = choice((("No dataset qualification", None),))
        self.plan_scope = Qt.QLabel(wordWrap=True)
        self.plan_scope.setAccessibleName("Selected MCP tools")
        self.authentication = Qt.QLabel("Run Codex diagnostics to check local sign-in.", wordWrap=True)
        self.authentication.setAccessibleName("Codex authentication")
        self.findings = Qt.QLabel(wordWrap=True)
        self.findings.setAccessibleName("Provider usage and independent verification")
        for label, widget in (("Codex authentication", self.authentication), ("Research title", self.title),
                              ("Synthetic fixture", self.fixture), ("Verified historical report", self.historical_material),
                              ("Frozen dataset qualification", self.quality_material),
                              ("Completed research plan", self.plan_material), ("Selected MCP tools", self.plan_scope),
                              ("Research archive", self.archive), ("", self.approval)):
            self.form.addRow(label, widget)
        self.button("Prepare research", self.prepare)
        self.start_button = self.button("Start approved preview", self.start)
        self.cancel_button = self.button("Cancel research", self.cancel)
        self.start_button.setEnabled(False)
        self.cancel_button.setEnabled(False)
        provider_setup = Qt.QHBoxLayout()
        self.layout.insertLayout(self.layout.indexOf(self.status), provider_setup)
        self.button("Codex diagnostics", self.probe, provider_setup)
        self.button("Refresh approved material choices", self.refresh_material_choices, provider_setup)
        self.button("Copy Codex login command", self.copy_codex_login, provider_setup)
        self.button("Prepare Codex connection test", lambda: self.prepare_connection("codex"), provider_setup)
        self.layout.addWidget(self.findings)
        self.layout.addWidget(self.output, 1)
        row = Qt.QHBoxLayout()
        self.layout.addLayout(row)
        self.button("Refresh archive", self.refresh, row)
        self.button("Open research session", self.open_archive, row)
        self.button("Verify archived claims", self.verify_archive, row)
        self.button("Export research report", self.export, row)
        self.button("Mobile reports…", self.open_mobile_reports, row)

        self.advanced = Qt.QCheckBox("Show advanced research settings")
        self.layout.addWidget(self.advanced)
        self.advanced_panel = Qt.QWidget()
        self.layout.addWidget(self.advanced_panel)
        self.advanced_form = Qt.QFormLayout(self.advanced_panel)
        self.advanced_form.setRowWrapPolicy(Qt.QFormLayout.RowWrapPolicy.WrapLongRows)
        for label, widget in (("Review mode", self.mode), ("Codex model", self.codex), ("Claude model", self.claude),
                              ("Codex profile (CODEX_HOME)", self.codex_home), ("Total seconds", self.seconds),
                              ("Iterations", self.iterations), ("Calls per task", self.calls), ("Daily local calls", self.daily)):
            self.advanced_form.addRow(label, widget)
        self.memory_preset = choice(tuple((f"{mib:,} MiB", mib) for mib in MEMORY_PRESETS))
        self.memory_preset.setCurrentIndex(self.memory_preset.findData(self.provider_memory_mib))
        self.memory_preset.setAccessibleName("AI provider memory limit")
        memory_controls = Qt.QHBoxLayout()
        memory_controls.addWidget(self.memory_preset)
        self.save_memory_button = self.button("Save provider memory limit", self.save_memory_limit, memory_controls)
        self.advanced_form.addRow("AI provider memory limit", memory_controls)
        self.memory_label = Qt.QLabel(wordWrap=True)
        self.advanced_form.addRow("Provider resources", self.memory_label)
        self.advanced_form.addRow("Concurrent provider tasks", Qt.QLabel(str(MAX_CONCURRENT_TASKS)))
        self.advanced_form.addRow("Maximum provider attempts / iterations", Qt.QLabel(f"{MAX_ATTEMPTS} / {MAX_ITERATIONS} per task"))
        self.advanced_form.addRow("MCP tool request limit", Qt.QLabel(f"{MCP_CALL_LIMIT} per provider request"))
        self.memory_timer = QtCore.QTimer(self, interval=1000)
        self.memory_timer.timeout.connect(self.update_memory_label)
        self.optional_context = self._material_controls()
        self.advanced_form.addRow("Optional context", self.optional_context)
        binary = Qt.QHBoxLayout()
        binary.addWidget(self.claude_executable, 1)
        self.button("Browse…", self.select_claude_executable, binary)
        self.advanced_form.addRow("Claude executable", binary)
        self.advanced_form.addRow("Claude API key", self.claude_key)
        credentials = Qt.QHBoxLayout()
        self.advanced_form.addRow(credentials)
        self.button("Save Claude key", self.save_claude_key, credentials)
        self.button("Remove Claude key", self.remove_claude_key, credentials)
        shortcuts = Qt.QHBoxLayout()
        self.advanced_form.addRow(shortcuts)
        self.button("Prepare Claude connection test", lambda: self.prepare_connection("claude"), shortcuts)
        self.button("Local source review", self.open_source_review, shortcuts)
        self.button("Codex sign-in help", self.open_codex_help, shortcuts)
        self.advanced_panel.hide()
        self.advanced.toggled.connect(self._toggle_advanced)
        self.material_inputs = (self.historical_material, self.quality_material, self.plan_material)
        for selector in self.material_inputs:
            selector.currentIndexChanged.connect(lambda _, control=selector: self._material_selected(control))
        self._configure_scope()
        self.approval.stateChanged.connect(self._start_state)
        for widget in (self.title, self.codex, self.claude, self.claude_executable):
            widget.textChanged.connect(self._configuration_changed)
        for widget in (self.mode, self.fixture):
            widget.currentIndexChanged.connect(self._configuration_changed)
        for widget in (self.seconds, self.iterations, self.calls, self.daily):
            widget.valueChanged.connect(self._configuration_changed)
        self.update_memory_label()
        if load_archive:
            self.refresh_material_choices(include_archive=True)

    def _toggle_advanced(self, visible):
        self.advanced_panel.setVisible(visible)
        if visible:
            self._show_scope()
            self.update_memory_label()
            self.memory_timer.start()
        else:
            self.memory_timer.stop()
            self._configure_scope()
            self._configuration_changed()

    def _material_selected(self, selector):
        if selector.currentData():
            for control in self.material_inputs:
                if control is not selector:
                    with QtCore.QSignalBlocker(control):
                        control.setCurrentIndex(0)
        self.propose_hypotheses = False
        self._configure_scope()
        self._configuration_changed()

    def _set_tool(self, tool):
        for key, item in self.tool_items.items():
            item.setCheckState(QtCore.Qt.CheckState.Checked if key == tool else QtCore.Qt.CheckState.Unchecked)
        self.interactive_tools.setChecked(True)

    def _configure_scope(self):
        plan = bool(self.plan_material.currentData())
        historical = any(control.currentData() for control in self.material_inputs)
        self.form.setRowVisible(self.fixture, not historical)
        self.advanced_form.setRowVisible(self.optional_context, not plan)
        self.optional_context.setEnabled(not plan)
        for control in (self.mode, self.iterations, self.calls):
            control.setEnabled(not plan)
        if plan or not self.advanced.isChecked():
            self.mode.setCurrentIndex(self.mode.findData("codex"))
            self.iterations.setValue(1)
            self.calls.setValue(1)
            self.review_material.setCurrentIndex(0)
            self._set_tool(ai_research.PLAN_REVIEW_TOOL if historical else "mathematical_specification")
        self._show_scope()

    def _show_scope(self):
        requests = self.selected_tools()
        self.plan_scope.setText(" · ".join(
            f"{research_tools.TOOL_LABELS[item['tool']]} ({item['tool']}) · Arguments {json.dumps(item['arguments'])}"
            for item in requests) or "No tool selected.")
        if requests and self.interactive_tools.isChecked():
            required = bool(self.plan_material.currentData()) or not self.advanced.isChecked()
            self.plan_scope.setText(self.plan_scope.text() + (" · Interactive and required" if required else " · Interactive"))

    def update_memory_label(self):
        sample = self.provider_memory.latest()
        committed = f"{sample.committed_bytes / MIB:,.1f} MiB" if sample and sample.committed_bytes is not None else "Awaiting a provider run"
        peak = f"{sample.peak_bytes / MIB:,.1f} MiB" if sample and sample.peak_bytes is not None else "Awaiting a provider run"
        self.memory_label.setText(f"Process-tree commit {committed} · Peak {peak} · "
                                  f"System available {host_available_mib():,} MiB · Saved limit {self.provider_memory_mib:,} MiB")

    def save_memory_limit(self):
        if self.cancel_token is not None:
            self.status.setText("Wait for the active provider task before changing its memory limit.")
            return
        selected = self.memory_preset.currentData()
        try:
            save_memory(self.memory_path, selected)
        except ValueError as error:
            self.status.setText(str(error))
            return
        except OSError:
            self.status.setText("The AI provider memory setting could not be saved. Check the research data folder.")
            return
        self.provider_memory_mib = selected
        self._configuration_changed()
        self.update_memory_label()
        self.status.setText(f"Saved the {selected:,} MiB AI provider limit. Prepare an outbound preview to use it.")

    def open_source_review(self):
        from .v4_source_review import open_review

        open_review(self, self.desktop)

    def _material_controls(self):
        section = Qt.QWidget()
        layout = Qt.QVBoxLayout(section)
        layout.setContentsMargins(0, 0, 0, 0)
        self.tools = Qt.QListWidget()
        self.tools.setAccessibleName("Research tool results")
        self.tools.setMaximumHeight(118)
        self.tool_items = {}
        for key, label in research_tools.TOOL_LABELS.items():
            item = Qt.QListWidgetItem(label, self.tools)
            item.setCheckState(QtCore.Qt.CheckState.Unchecked)
            self.tool_items[key] = item
        self.tools.itemChanged.connect(self._configuration_changed)
        layout.addWidget(self.tools)
        self.interactive_tools = Qt.QCheckBox("Allow provider calls to selected tools")
        self.interactive_tools.setToolTip("The outbound preview shows each tool, exact arguments and call limit.")
        self.interactive_tools.toggled.connect(self._configuration_changed)
        layout.addWidget(self.interactive_tools)
        self.registry_formula = choice(tuple((key.removeprefix("model:"), key)
                                              for key in sorted(research_tools.APPROVED_FORMULAS)))
        self.registry_formula.setAccessibleName("Formula Registry metadata selection")
        self.registry_formula.setToolTip("Chooses the formula described by the Formula Registry metadata tool.")
        self.registry_formula.currentIndexChanged.connect(self._configuration_changed)
        layout.addWidget(self.registry_formula)
        self.review_material = choice((("No source review attachment", None),))
        self.review_material.setAccessibleName("Approved source-review attachment")
        self.review_material.currentIndexChanged.connect(self._configuration_changed)
        layout.addWidget(self.review_material)
        row = Qt.QHBoxLayout()
        layout.addLayout(row)
        self.button("Import approved review", self.import_approved_review, row)
        return section

    def import_approved_review(self):
        selection, _ = Qt.QFileDialog.getOpenFileName(self, "Import an approved source review", "", "JSON (*.json)")
        if selection:
            def work():
                chosen = ai_research.import_source_review(self.path, Path(selection))
                return chosen, ai_research.source_review_choices(self.path)

            def ready(result):
                chosen, choices = result
                self.display_review_choices(choices)
                self.review_material.setCurrentIndex(self.review_material.findData(chosen))
                self.status.setText("Approved review attestation available for preview.")

            self.submit(work, ready, pool=self.desktop.ai_tasks)

    def display_review_choices(self, rows):
        replace_choices(self.review_material, [("No source review attachment", None),
                                              *((f"Approved review {digest[:12]}", digest) for digest in rows)])


    def refresh_material_choices(self, *, include_archive=False):
        from ..datasets import DEVELOPMENT_END, list_datasets
        from ..research_plans import completed_choices

        def work():
            path = self.desktop.research
            quality = [(f"{row['count']:,} observations · {row['id'][:12]}", row["id"])
                       for row in list_datasets(path) if row["research_cutoff"] == DEVELOPMENT_END]
            archive = ai_research.history(self.path) if include_archive else None
            return (research_tools.historical_candidates(path), quality, completed_choices(path),
                    ai_research.source_review_choices(self.path), archive)

        def display(result):
            historical, quality, plans, reviews, archive = result
            previous = tuple(control.currentData() for control in self.material_inputs)
            replace_choices(self.historical_material, [("No historical report", None), *historical])
            replace_choices(self.quality_material, [("No dataset qualification", None), *quality])
            replace_choices(self.plan_material, [("No research plan", None), *plans])
            self.display_review_choices(reviews)
            if previous != tuple(control.currentData() for control in self.material_inputs):
                self._configure_scope()
                self._configuration_changed()
            if archive is not None:
                self._archive(archive)
            self.status.setText(f"{len(historical)} verified reports, {len(quality)} qualified datasets and {len(plans)} completed plans.")

        self.submit(work, display)

    def select_regime_study(self, identifier, *, propose_hypotheses=False):
        if self.cancel_token is not None:
            self.status.setText("Wait for the active research session to finish before selecting another study.")
            return
        self.plan_material.setCurrentIndex(0)
        self._configuration_changed()
        revision = self.configuration_revision

        def work():
            return (research_tools.historical_candidates(self.desktop.research), ai_research.history(self.path),
                    ai_research.latest_historical_review(self.path, identifier))

        def display(result):
            if revision != self.configuration_revision:
                return
            rows, archive, related = result
            replace_choices(self.historical_material, [("No historical report", None), *rows])
            index = self.historical_material.findData(identifier)
            if index < 0:
                self.status.setText("Verify the historical report independently before preparing its aggregate.")
                return
            self.regime_experiment = identifier
            self.historical_material.setCurrentIndex(index)
            self.propose_hypotheses = propose_hypotheses
            self.quality_material.setCurrentIndex(0)
            self.mode.setCurrentIndex(self.mode.findData("codex"))
            self.calls.setValue(1)
            self.iterations.setValue(1)
            self.seconds.setValue(120)
            self.review_material.setCurrentIndex(0)
            self.interactive_tools.setChecked(True)
            self._set_tool(ai_research.PLAN_REVIEW_TOOL)
            self._archive(archive, related)
            self.status.setText("Frozen aggregate selected. Prepare the exact Codex preview, or open a related archived interpretation.")

        self.submit(work, display, pool=self.desktop.ai_tasks)

    def select_quality_dataset(self, identifier, *, propose_hypotheses=False):
        if self.cancel_token is not None:
            self.status.setText("Wait for the active research session to finish before selecting another dataset.")
            return
        self.plan_material.setCurrentIndex(0)
        self._configuration_changed()
        if self.quality_material.findData(identifier) < 0:
            self.quality_material.addItem(f"Dataset qualification · {identifier[:12]}", identifier)
        self.quality_material.setCurrentIndex(self.quality_material.findData(identifier))
        self.propose_hypotheses = propose_hypotheses
        self.historical_material.setCurrentIndex(0)
        self.mode.setCurrentIndex(self.mode.findData("codex"))
        self.calls.setValue(1)
        self.iterations.setValue(1)
        self.seconds.setValue(120)
        self.review_material.setCurrentIndex(0)
        self._set_tool(ai_research.PLAN_REVIEW_TOOL)
        revision = self.configuration_revision

        def work():
            return ai_research.history(self.path), ai_research.latest_quality_review(self.path, identifier)

        def display(result):
            if revision == self.configuration_revision:
                self._archive(*result)
                self.status.setText("Frozen quality summary selected. Prepare its exact Codex preview or open an archived interpretation.")

        self.submit(work, display, pool=self.desktop.ai_tasks)

    def select_plan(self, identifier):
        if self.cancel_token is not None:
            self.status.setText("Wait for the current research session to finish.")
            return
        with QtCore.QSignalBlocker(self.plan_material):
            if self.plan_material.findData(identifier) < 0:
                self.plan_material.addItem(f"Completed plan · {identifier[:12]}", identifier)
            self.plan_material.setCurrentIndex(self.plan_material.findData(identifier))
        self._material_selected(self.plan_material)
        self.seconds.setValue(120)
        revision = self.configuration_revision

        def work():
            return ai_research.history(self.path), ai_research.latest_attached_review(self.path, "$.research_plan", identifier)

        def display(result):
            if revision == self.configuration_revision:
                self._archive(*result)
                self.status.setText("Completed plan selected. Prepare the exact outbound summary or open a prior archived review.")

        self.submit(work, display)

    def selected_tools(self):
        requests = []
        for key, item in self.tool_items.items():
            if item.checkState() != QtCore.Qt.CheckState.Checked:
                continue
            arguments = {"fixture": self.fixture.currentData()} if key in research_tools.FIXTURE_TOOLS else {}
            if key == "formula_registry":
                arguments = {"key": self.registry_formula.currentData()}
            requests.append({"tool": key, "arguments": arguments})
        return tuple(requests)

    def save_claude_key(self):
        key = self.claude_key.text()
        self.claude_key.clear()
        self._configuration_changed()
        self.submit(lambda: ai_assistant.save_key(claude_credential_target(self.profile), key),
                    lambda _: self.status.setText("Claude API key saved in Windows Credential Manager."),
                    pool=self.desktop.ai_tasks)

    def remove_claude_key(self):
        self.claude_key.clear()
        self._configuration_changed()
        self.submit(lambda: ai_assistant.delete_key(claude_credential_target(self.profile)),
                    lambda _: self.status.setText("Claude API key removed."), pool=self.desktop.ai_tasks)

    def _configuration_changed(self):
        self._show_scope()
        self.configuration_revision += 1
        had_preview = self.prepared is not None
        self.prepared = None
        self.approval.setChecked(False)
        self._start_state()
        if had_preview:
            self.status.setText("Settings changed. Prepare a new outbound preview.")

    def _start_state(self):
        self.start_button.setEnabled(self.prepared is not None and self.approval.isChecked() and self.cancel_token is None)

    def _archive(self, rows, selected=None):
        replace_choices(self.archive, [("Choose a research session", None), *(
            (f"{title} · {status}", key) for key, title, status in rows)])
        if selected is not None:
            self.archive.setCurrentIndex(self.archive.findData(selected))

    def refresh(self):
        self.submit(lambda: ai_research.history(self.path), lambda rows: (
            self._archive(rows), self.status.setText("Research archive loaded.")), pool=self.desktop.ai_tasks)

    def copy_codex_login(self):
        command = codex_login_command(self.profile, self.codex_executable)
        Qt.QApplication.clipboard().setText(command)
        self.status.setText("Codex login command copied. Run it in PowerShell, then refresh Provider diagnostics.")

    def open_codex_help(self):
        if not QtGui.QDesktopServices.openUrl(QtCore.QUrl("https://developers.openai.com/codex/auth/")):
            self.status.setText("Could not open the official Codex authentication guide.")

    def select_claude_executable(self):
        path, _ = Qt.QFileDialog.getOpenFileName(self, "Select Claude Code", self.claude_executable.text(),
                                                 "Claude Code (claude.exe)")
        if path:
            self.claude_executable.setText(path)

    def probe(self):
        self._configuration_changed()
        revision = self.configuration_revision
        claude = self.claude_executable.text().strip() or None
        providers = tuple(PROVIDERS) if self.advanced.isChecked() else ("codex",)

        def work():
            return {PROVIDERS[key]: asdict(CliProvider(
                key, self.profile, executable=claude if key == "claude" else None
            ).probe(self.desktop.closing)) for key in providers}

        def display(results):
            codex_status = results[PROVIDERS["codex"]]
            self.codex_executable = codex_status["executable"]
            self.authentication.setText(str(codex_status["authentication"]).replace("_", " ").capitalize())
            if self.configuration_revision == revision:
                self.report(results)
                self.status.setText("Local installation and authentication diagnostics received.")

        self.submit(work, display, pool=self.desktop.ai_tasks)

    def prepare_round_id(self, report):
        if self.cancel_token is not None:
            self.status.setText("Wait for the current research session to finish.")
            return
        from ..round_id_research import archive_review

        task = ai_research.Task("Round ID methodology review", "codex", "linear", timeout_seconds=120,
                                max_calls=1, codex_model=self.codex.text().strip(), daily_calls=self.daily.value(),
                                round_id_review=archive_review(self.path, report))
        self._prepare(task)

    def prepare_connection(self, provider):
        self._prepare(ai_research.Task(
            f"{PROVIDERS[provider]} connection test", provider, "linear", timeout_seconds=self.seconds.value(),
            max_calls=1, codex_model=self.codex.text().strip() if provider == "codex" else "",
            claude_model=self.claude.text().strip() if provider == "claude" else "",
            daily_calls=self.daily.value()))

    def prepare(self):
        historical_experiment = self.historical_material.currentData() or ""
        quality_dataset = self.quality_material.currentData() or ""
        plan = self.plan_material.currentData() or ""
        regime = bool(historical_experiment and historical_experiment == self.regime_experiment)
        default_title = ("Retrospective research plan review" if plan else "Historical quality review" if quality_dataset
                         else "Historical regime review" if regime else "Synthetic mathematical review")
        self._prepare(ai_research.Task(
            self.title.text().strip() or default_title, self.mode.currentData(),
            self.fixture.currentData(), self.seconds.value(), self.iterations.value(),
            self.calls.value(), self.codex.text().strip(), self.claude.text().strip(), self.daily.value(),
            self.selected_tools(), historical_experiment, self.interactive_tools.isChecked(),
            self.review_material.currentData() or "",
            require_tool_call=bool(plan or regime or (not self.advanced.isChecked()) or
                                   (quality_dataset and self.interactive_tools.isChecked())),
            quality_dataset=quality_dataset, propose_hypotheses=bool(plan or (self.propose_hypotheses and (regime or quality_dataset))),
            research_plan=plan))

    def _prepare(self, task):
        if self.cancel_token is not None:
            self.status.setText("Wait for the active research session.")
            return
        try:
            task.validate()
            require_available(self.provider_memory_mib)
        except ValueError as error:
            self.status.setText(str(error))
            return
        self._configuration_changed()
        revision = self.configuration_revision
        claude = (self.claude_executable.text().strip() or None) if "claude" in task.schedule else None

        def work():
            identifier = ai_research.create(self.path, task, research_path=self.desktop.research)
            return ai_research.read(self.path, identifier), ai_research.history(self.path)

        def display(result):
            report, rows = result
            self._archive(rows, report["id"])
            if revision != self.configuration_revision:
                self.status.setText("Settings changed. Prepare a new outbound preview.")
                return
            digest = ai_research.approval_fingerprint(task, report["evidence"])
            self.prepared = (report["id"], digest, claude, self.provider_memory_mib)
            preview = {"prepared": report["task"], "outbound_evidence": report["evidence"],
                       "provider_order": task.schedule, "approval_sha256": digest, "local_claude_executable": claude,
                       "local_provider_memory_mib": self.provider_memory_mib,
                       "review_shares_prior_report": task.mode not in ("codex", "claude", "independent")}
            from ..research_providers import REPLY_SCHEMA

            saved_task = ai_research.Task(**report["task"])
            preview["exact_outbound_prompt"] = json.loads(ai_research.research_prompt(
                saved_task, report["id"], task.schedule[0], 1, report["evidence"], None))
            preview["response_schema"] = REPLY_SCHEMA
            self.findings.clear()
            self.report(preview)
            self.status.setText("Review the exact outbound evidence, then approve the prepared research session.")
            self._start_state()

        self.submit(work, display, pool=self.desktop.ai_tasks)

    def start(self):
        if not self.prepared or not self.approval.isChecked() or self.cancel_token is not None:
            self.status.setText("Approve the prepared outbound evidence first.")
            return
        identifier, digest, claude, memory_mib = self.prepared
        try:
            require_available(memory_mib)
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.cancel_token = cancel = Event()
        self.provider_memory.record(None)
        self.update_memory_label()
        self.save_memory_button.setEnabled(False)
        self.approval.setChecked(False)
        self.prepared = None
        self.cancel_button.setEnabled(True)
        self._start_state()

        def provider(key, profile, *, model):
            options = {"executable": claude} if key == "claude" and claude else {}
            return ai_research.CliProvider(key, profile, model=model, memory_mib=memory_mib,
                                           on_memory=self.provider_memory.record, **options)

        def work():
            try:
                report = ai_research.start(self.path, identifier, digest, cancel, self.profile,
                                           provider_factory=provider, research_path=self.desktop.research)
                return (report, ai_research.history(self.path), None)
            except ValueError as error:
                return (None, [], str(error))
            except (OSError, sqlite3.Error):
                return (None, [], "The local research archive could not be opened.")

        def display(result):
            report, rows, error = result
            self.cancel_token = None
            self.save_memory_button.setEnabled(True)
            self.update_memory_label()
            self.cancel_button.setEnabled(False)
            if report is not None:
                self._archive(rows, identifier)
                self._show_archived_report(report)
            if error:
                self.status.setText(error)
            elif report["state"] == "failed":
                self.status.setText(report["events"][-1]["detail"])
            else:
                self.status.setText(f"Research session {report['state'].replace('_', ' ')}.")
            self._start_state()

        if not self.submit(work, display, pool=self.desktop.ai_tasks):
            self.cancel_token = None
            self.save_memory_button.setEnabled(True)
            self.cancel_button.setEnabled(False)

            self._start_state()

    def cancel(self):
        if self.cancel_token:
            self.cancel_token.set()
            self.status.setText("Cancelling the provider process tree.")

    def open_archive(self):
        if not (identifier := self.archive.currentData()):
            self.status.setText("Choose a research session.")
            return

        def display(report):
            self._show_archived_report(report)
            historical = report["evidence"].get("historical_summary", {}).get("method") in research_tools.RETROSPECTIVE_REVIEW_METHODS
            self.status.setText("Archived research and independent references opened. AI hypotheses remain unverified."
                                if historical else "Archived research and independent references opened.")

        self.submit(lambda: ai_research.read(self.path, identifier), display, pool=self.desktop.ai_tasks)

    def _show_archived_report(self, report):
        self.report(report)
        summaries = []
        for reply in report["reports"]:
            usage = reply.get("usage") or {}
            tokens = " · ".join(f"{key.replace('_', ' ')} {count:,}" for key, count in usage.items())
            verification = (reply.get("verification") or {}).get("status", "unverified")
            summaries.append(f"{PROVIDERS[reply['provider']]} · {tokens or 'Token usage unavailable'} · {verification}")
        self.findings.setText("  |  ".join(summaries))

    def open_saved_session(self, identifier):
        def display(rows):
            self._archive(rows, identifier)
            self.open_archive()

        self.submit(lambda: ai_research.history(self.path), display, pool=self.desktop.ai_tasks)

    def verify_archive(self):
        if not (identifier := self.archive.currentData()):
            self.status.setText("Choose a research session.")
            return

        def work():
            result = ai_research.verify_archive(self.path, identifier, research_path=self.desktop.research)
            archived = ai_research.read(self.path, identifier)
            historical = archived["evidence"].get("historical_summary", {}).get("method") in research_tools.RETROSPECTIVE_REVIEW_METHODS
            return result, historical

        def display(value):
            result, historical = value
            self.report(result)
            scope = " Archive checks cover record integrity. AI hypotheses remain unverified." if historical else ""
            self.status.setText(result["status"].replace("_", " ").capitalize() + "." + scope)

        self.submit(work, display, pool=self.desktop.ai_tasks)

    def export(self):
        if not (identifier := self.archive.currentData()):
            self.status.setText("Choose a research session.")
            return
        if target := export_target(self, "Export research report", "research-report.json", "JSON (*.json)"):
            self.submit(lambda: write_data(target, ai_research.read(self.path, identifier)),
                        lambda _: self.status.setText("Research report exported."), pool=self.desktop.ai_tasks)

    def open_mobile_reports(self):
        dialog = Qt.QDialog(self)
        dialog.setObjectName("mobileReportPublication")
        dialog.setWindowTitle("Mobile research reports")
        dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowModality(QtCore.Qt.WindowModality.WindowModal)
        dialog.resize(680, 590)
        panel = MobilePublication(self.desktop, DATA / "mobile", self.path, self.archive.currentData())
        Qt.QVBoxLayout(dialog).addWidget(panel)
        dialog.show()


class MobilePublication(Panel):
    def __init__(self, desktop, state, archive_path, identifier):
        super().__init__(desktop, "Share a checked projection of the selected archived session with paired mobile devices.")
        self.state, self.archive_path, self.identifier = state, archive_path, identifier
        self.digest = None
        self.busy = False
        self.published = choice((("No published reports", None),))
        self.approval = Qt.QCheckBox("Approve this exact mobile projection")
        self.form.addRow("Published reports", self.published)
        self.form.addRow(self.approval)
        self.preview_button = self.button("Preview mobile report", self.preview)
        self.publish_button = self.button("Publish approved report", self.publish)
        self.refresh_button = self.button("Refresh published reports", self.refresh)
        self.withdraw_button = self.button("Withdraw selected report", self.withdraw)
        self.output.setAccessibleName("Exact mobile report projection")
        self.layout.addWidget(self.output, 1)
        self.approval.toggled.connect(self.update_controls)
        self.published.currentIndexChanged.connect(self.update_controls)
        self.refresh()

    def update_controls(self):
        self.preview_button.setEnabled(not self.busy and self.identifier is not None)
        self.approval.setEnabled(not self.busy and self.digest is not None)
        self.publish_button.setEnabled(self.approval.isEnabled() and self.approval.isChecked())
        self.refresh_button.setEnabled(not self.busy)
        self.withdraw_button.setEnabled(not self.busy and self.published.currentData() is not None)

    def run(self, work, display):
        def checked():
            try:
                return work(), None
            except ValueError as error:
                return None, str(error)
            except (OSError, sqlite3.Error):
                return None, "The local archive or mobile publication store could not be opened."

        def done(result):
            self.busy = False
            value, error = result
            if error:
                self.status.setText(error)
            else:
                display(value)
            self.update_controls()

        self.busy = True
        self.update_controls()
        if not self.submit(checked, done, pool=self.desktop.ai_tasks):
            self.busy = False
            self.update_controls()

    def review(self, digest=None):
        archive = ai_research.read(self.archive_path, self.identifier)
        raw = json.dumps(archive, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
        return mobile_reports.review_bytes(self.state, raw, digest)

    def reset_approval(self):
        self.digest = None
        self.approval.setChecked(False)

    def preview(self):
        self.reset_approval()
        self.output.clear()

        def display(value):
            self.digest = value["approval_sha256"]
            self.report(value)
            self.status.setText("Inspect the projection and approve its SHA-256 before publishing.")

        self.run(self.review, display)

    def published_rows(self):
        return mobile_reports.listing(self.state, mobile_reports.MAX_PUBLICATIONS, 2**63 - 1)["items"]

    def display_rows(self, rows, message):
        replace_choices(self.published, [("Select a published report" if rows else "No published reports", None),
                                         *((f"{row['task']} · {row['id'][:8]}", row["id"]) for row in rows)])
        self.status.setText(message)

    def refresh(self):
        def display(rows):
            self.display_rows(rows, f"{len(rows)} published mobile reports." if self.identifier else
                              "Select an archived research session in Research Center to preview it here.")

        self.run(self.published_rows, display)

    def publish(self):
        if self.busy or not self.approval.isChecked() or not self.digest:
            return
        digest = self.digest
        self.reset_approval()

        def work():
            return self.review(digest)["published"], self.published_rows()

        def display(result):
            identifier, rows = result
            self.display_rows(rows, "Approved mobile report published.")
            self.published.setCurrentIndex(self.published.findData(identifier))

        self.run(work, display)

    def withdraw(self):
        identifier = self.published.currentData()
        if self.busy or identifier is None:
            return

        def work():
            return mobile_reports.unpublish(self.state, identifier), self.published_rows()

        def display(result):
            removed, rows = result
            self.display_rows(rows, "Mobile report withdrawn." if removed else "That mobile report was already withdrawn.")

        self.run(work, display)


def open_center(desktop, *, historical_experiment=None, quality_dataset=None, archived_session=None,
                propose_hypotheses=False, research_plan=None):
    workspace = desktop.ai
    attached = historical_experiment or quality_dataset or archived_session or research_plan
    center = workspace.research(load_archive=not attached)
    workspace.setCurrentIndex(0)
    desktop.window.open_page("AI Assistant")
    if historical_experiment:
        center.select_regime_study(historical_experiment, propose_hypotheses=propose_hypotheses)
    elif quality_dataset:
        center.select_quality_dataset(quality_dataset, propose_hypotheses=propose_hypotheses)
    elif research_plan:
        center.select_plan(research_plan)
    elif archived_session:
        center.open_saved_session(archived_session)
