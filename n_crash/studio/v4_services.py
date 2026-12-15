"""Assistant and health controls for the desktop."""

from dataclasses import asdict
from collections import deque
from datetime import timedelta
import json
from threading import Event

from PySide6 import QtCore, QtWidgets as Qt

from .. import ai_assistant as ai, experiments
from ..datasets import QUALITY
from ..formula_registry import definitions
from ..istanbul import istanbul
from ..storage import utc
from ..v4_health import (Resources, create_backup, list_backups, load_resource_profile, observation_summary, resources,
                         restore, save_resource_profile, verify_database)
from .components import scroll, table
from .v4_experiments import job_choices
from .v4_widgets import Panel, Plot, choice, export_target, fill, number, replace_choices, textbox


class CodexWorkspace(Qt.QTabWidget):
    def __init__(self, desktop):
        super().__init__()
        self.desktop = desktop
        self.center = self.endpoint = None
        research, endpoint = Qt.QWidget(), Qt.QWidget()
        self.research_layout = Qt.QVBoxLayout(research)
        self.endpoint_layout = Qt.QVBoxLayout(endpoint)
        self.addTab(research, "Research")
        self.addTab(endpoint, "Advanced endpoint")
        self.currentChanged.connect(self.refresh)

    def research(self, *, load_archive=True):
        if self.center is None:
            from .v4_ai_research import ResearchCenter

            self.center = ResearchCenter(self.desktop, load_archive=load_archive)
            self.research_layout.addWidget(self.center, 1)
        return self.center

    def refresh(self):
        if self.currentIndex() == 0:
            self.research()
            return
        if self.endpoint is None:
            self.endpoint = Assistant(self.desktop)
            self.endpoint_layout.addWidget(scroll(self.endpoint), 1)
        self.endpoint.refresh()

    def cancel(self):
        if self.center is not None:
            self.center.cancel()
        if self.endpoint is not None:
            self.endpoint.cancel()


class Assistant(Panel):
    response_preview = QtCore.Signal(object, str)

    def __init__(self, desktop):
        super().__init__(desktop, "Ask an optional inference endpoint to explain method assumptions and saved experiments.")
        self.endpoint_path = desktop.home / "ai-endpoint.json"
        self.enabled = Qt.QCheckBox("Enable AI Assistant")
        self.provider = textbox("Provider name")
        self.url = textbox("Base URL, e.g. http://127.0.0.1:1234/v1")
        self.model = textbox("Provider model ID")
        self.timeout = number(2, 120, 30)
        self.context = number(1000, 50000, 12000)
        self.output_tokens = number(32, 4096, 512)
        self.stream = Qt.QCheckBox("Stream a response when supported")
        self.include_quality = Qt.QCheckBox("Include current quality counts")
        self.include_diagnostics = Qt.QCheckBox("Include sanitized recent errors")
        self.formula_context = choice((("No selected formula", None), *(
            (entry.name, entry.key) for entry in sorted(definitions().values(), key=lambda row: row.name.casefold()))))
        self.request = None
        self.response_preview.connect(self.preview)
        self.key = textbox("Enter only to save a new key")
        self.key.setEchoMode(Qt.QLineEdit.EchoMode.Password)
        self.experiment = choice((("Method catalog only", None),))
        self.comparison = choice((("No second experiment", None),))
        self.authorized = Qt.QCheckBox("Authorize sending the question and selected context to this external endpoint once")
        self.question = Qt.QPlainTextEdit()
        self.question.setPlaceholderText("Ask about a method, a saved result, or verification.")
        self.question.setMaximumHeight(94)
        for title, widget in (("", self.enabled), ("Provider", self.provider), ("Base URL", self.url),
                              ("Model identifier", self.model), ("Timeout (seconds)", self.timeout),
                              ("Context character limit", self.context), ("Response token limit", self.output_tokens),
                              ("API key", self.key), ("Research context", self.experiment),
                              ("Compare with", self.comparison), ("Registered formula", self.formula_context),
                              ("Question", self.question), ("", self.include_quality), ("", self.include_diagnostics), ("", self.stream),
                              ("", self.authorized)):
            self.form.addRow(title, widget)
        research_center = Qt.QPushButton("Open AI Research Center")
        research_center.clicked.connect(self.open_center)
        self.form.insertRow(0, research_center)
        self.button("Save settings", self.save)
        self.button("Remove saved key", self.remove)
        self.button("Test connection", lambda: self.ask(test=True))
        self.button("Discover models", self.discover)
        self.button("Ask", self.ask)
        self.button("Summarize local evidence", self.summarize)
        self.cancel_button = self.button("Cancel inference", self.cancel)
        self.cancel_button.setEnabled(False)
        self.layout.addWidget(self.output)
        self.load()

    def open_center(self):
        from .v4_ai_research import open_center

        open_center(self.desktop)

    def load(self):
        try:
            endpoint = ai.read_settings(self.endpoint_path)
        except (OSError, ValueError, TypeError):
            endpoint = ai.Endpoint()
            self.status.setText("AI settings could not be loaded.")
        self.enabled.setChecked(endpoint.enabled)
        self.provider.setText(endpoint.provider)
        self.url.setText(endpoint.url)
        self.model.setText(endpoint.model)
        self.timeout.setValue(endpoint.timeout)
        self.context.setValue(endpoint.context_chars)
        self.output_tokens.setValue(endpoint.output_tokens)

    def endpoint(self):
        return ai.Endpoint(self.provider.text().strip(), self.url.text().strip(), self.model.text().strip(),
                           self.timeout.value(), self.context.value(), self.output_tokens.value(), self.enabled.isChecked())

    def save(self):
        endpoint, key = self.endpoint(), self.key.text()

        def work():
            ai.save_settings(self.endpoint_path, endpoint)
            if key:
                ai.save_key(endpoint.credential_target, key)

        self.key.clear()
        self.submit(work, lambda _: self.status.setText("Saved AI endpoint settings."), pool=self.desktop.ai_tasks)

    def remove(self):
        endpoint = self.endpoint()
        self.key.clear()
        self.submit(lambda: ai.delete_key(endpoint.credential_target),
                    lambda _: self.status.setText("Removed the saved key."), pool=self.desktop.ai_tasks)

    def selected_evidence(self):
        selected = tuple(item for item in (self.experiment.currentData(), self.comparison.currentData()) if item)
        current = self.desktop.quality.last if self.include_quality.isChecked() else None
        quality = ({"citation": "quality:active-audit", "cutoff": current["cutoff"],
                    "counts": {key: current["quality"][key] for key in QUALITY}} if current else None)
        diagnostics = self.desktop.last_health.get("recent_errors", ()) if self.include_diagnostics.isChecked() else ()
        return selected, self.formula_context.currentData(), diagnostics, quality

    def context_for(self, evidence):
        selected, formula, diagnostics, quality = evidence
        context = ai.research_context(self.desktop.research, selected, formula=formula, diagnostics=diagnostics)
        if quality:
            context["quality"] = quality
        return context

    def summarize(self):
        if self.request is not None:
            self.status.setText("An inference request is still active.")
            return
        evidence = self.selected_evidence()
        self.submit(lambda: ai.evidence_summary(self.context_for(evidence)), self.report, pool=self.desktop.ai_tasks)

    def ask(self, test=False):
        if self.request is not None:
            self.status.setText("An inference request is still active.")
            return
        endpoint, question = self.endpoint(), self.question.toPlainText()
        approved = self.authorized.isChecked()
        self.authorized.setChecked(False)
        key = self.key.text() or None
        self.key.clear()
        streaming = self.stream.isChecked() and not test
        evidence = None if test else self.selected_evidence()
        token = Event()
        self.request = token
        self.output.clear()
        self.cancel_button.setEnabled(True)

        def work():
            try:
                context = None if test else self.context_for(evidence)
                return ai.ask(endpoint, question, context=context, key=key, external_authorized=approved, test=test,
                              stream=streaming, cancel=token, on_preview=lambda value: self.response_preview.emit(token, value)), None
            except (OSError, ValueError) as error:
                return None, str(error) if isinstance(error, ValueError) else "Local research context is unavailable."

        def finish(result):
            value, error = result
            self.request = None
            self.cancel_button.setEnabled(False)
            if token.is_set() or error:
                if error:
                    self.output.clear()
                self.status.setText("AI request cancelled." if token.is_set() else error)
            else:
                self.report(value)

        if not self.submit(work, finish, pool=self.desktop.ai_tasks, message="Waiting for inference…"):
            self.request = None
            self.cancel_button.setEnabled(False)

    def discover(self):
        if self.request is not None:
            self.status.setText("An inference request is still active.")
            return
        endpoint, approved, key = self.endpoint(), self.authorized.isChecked(), self.key.text() or None
        self.authorized.setChecked(False)
        self.key.clear()
        token = Event()
        self.request = token
        self.cancel_button.setEnabled(True)

        def work():
            try:
                return ai.discover_models(endpoint, external_authorized=approved, key=key, cancel=token), None
            except ValueError as error:
                return (), str(error)

        def finish(result):
            self.request = None
            self.cancel_button.setEnabled(False)
            models, error = result
            if token.is_set() or error or not models:
                self.status.setText("Model discovery cancelled." if token.is_set() else error or "No compatible model IDs returned.")
                return
            self.report("\n".join(models))
            if len(models) == 1:
                self.model.setText(models[0])
            self.status.setText(f"Discovered {len(models)} models. Enter a listed identifier.")

        if not self.submit(work, finish, pool=self.desktop.ai_tasks, message="Discovering models…"):
            self.request = None
            self.cancel_button.setEnabled(False)

    def preview(self, token, value):
        if self.request is token and not token.is_set():
            self.report(value)

    def cancel(self):
        if self.request is not None:
            self.request.set()
            self.cancel_button.setEnabled(False)
            self.status.setText("Cancellation requested…")

    def refresh(self):
        def display(rows):
            options = job_choices([row for row in rows if row["state"] in ("completed", "verified", "rejected")])
            replace_choices(self.experiment, [("Method catalog only", None), *options])
            replace_choices(self.comparison, [("No second experiment", None), *options])

        self.submit(lambda: experiments.jobs(self.desktop.research), display)


class SystemHealth(Panel):
    def __init__(self, desktop):
        super().__init__(desktop, "Inspect measured resources, collector health and recovery snapshots.",
                         result_tab="Health and recovery")
        self.profile = choice([(name, name) for name in ("Balanced", "Performance", "Low resource", "Custom")])
        self.workers = number(1, 128, 2)
        self.ram = number(128, 262144, 512)
        self.cache = number(16, 65536, 128)
        self.gpu = number(0, 4096, 0)
        self.gpu.setToolTip("Saved policy metadata only. Windows enforces the research worker RAM limit above.")
        self.profile.currentIndexChanged.connect(self.preset)
        self.cadence = choice([(name, name) for name in ("Off", "Daily", "Weekly")])
        self.retention = number(1, 30, 5)
        self.backup = choice((("Choose a verified snapshot", None),))
        self.restore_kind = choice((("Capture history", "capture"), ("V4 research archive", "research")))
        for title, widget in (("Research resource profile", self.profile), ("Numerical threads", self.workers),
                              ("Windows worker commit limit (MiB)", self.ram),
                              ("SQLite cache target per worker connection (MiB)", self.cache),
                              ("GPU budget metadata (MiB)", self.gpu), ("Automatic backups", self.cadence),
                              ("Snapshots to retain", self.retention), ("Backup to restore", self.backup),
                              ("Database to restore", self.restore_kind)):
            self.form.addRow(title, widget)
        self.button("Save policies", self.save)
        self.controls.addStretch()
        actions = Qt.QHBoxLayout()
        self.results.addLayout(actions)
        self.button("Refresh health", self.desktop.sample, actions)
        self.button("Check database", self.integrity, actions)
        self.button("Back up now", self.snapshot, actions)
        self.button("Restore to new file", self.restore, actions)
        self.button("Observation week", self.observation, actions)
        self.measurements = table(("Measurement", "Value"))
        self.measurements.horizontalHeader().setStretchLastSection(True)
        self.measurements.setMinimumHeight(400)
        self.failures = table(("Time (Istanbul)", "Source", "Code", "Description"))
        self.failures.setAccessibleName("Sanitized diagnostic history")
        self.failures.horizontalHeader().setStretchLastSection(True)
        self.failure_note = Qt.QLabel("Waiting for a health sample.", wordWrap=True)
        failure_panel = Qt.QWidget()
        failure_layout = Qt.QVBoxLayout(failure_panel)
        failure_layout.addWidget(self.failure_note)
        failure_layout.addWidget(self.failures)
        self.telemetry = Qt.QPlainTextEdit(readOnly=True)
        self.memory_history = deque(maxlen=180)
        self.memory_chart = Plot("Measured process resident memory")
        self.memory_chart.setToolTip("Tracked RSS adds process resident memory. Shared pages may be counted more than once.")
        self.views = Qt.QTabWidget()
        self.views.addTab(self.measurements, "Measurements")
        self.views.addTab(self.memory_chart, "Memory history")
        self.views.addTab(failure_panel, "Failure history")
        self.views.addTab(self.telemetry, "Raw samples")
        self.views.addTab(self.output, "Completed actions")
        self.views.currentChanged.connect(self.draw_memory)
        self.results.addWidget(self.views)
        self.load()

    def display_measurements(self, report):
        def memory(bytes_count):
            return f"{bytes_count / 2**20:,.1f} MiB"

        def stamp(value):
            return f"{istanbul(value):%d %b %Y %H:%M:%S}" if value else "Unavailable"

        gpu, worker = report["gpu"], report["worker"] or {}
        states = report["experiments"]
        chart = report["timings"].get("timings", {}).get("chart-paint", {})
        heartbeat = report.get("gui_heartbeat", {})
        worker_limit = report["worker_limit_status_mib"]
        cap_text = {None: "Unavailable", 0: "Waiting for worker", -1: "Queue held because enforcement is unavailable",
                    -2: "Queue held because current commit exceeds the budget"}
        rows = [
            ("Collector", report["collector"]),
            ("Uptime", str(timedelta(seconds=round(report["uptime_seconds"])))),
            ("Application CPU / memory", f"{report['cpu_percent']:.1f}% / {memory(report['process_rss_bytes'])}"),
            ("Tracked resident memory sum", memory(report["tracked_rss_sum_bytes"])),
            ("Embedded Chromium resident memory", memory(report["browser_children"].get("rss_bytes", 0))),
            ("Research worker CPU / memory", f"{worker['cpu_percent']:.1f}% / {memory(worker['rss_bytes'])}"
             if worker else "Unavailable"),
            ("Research worker private commit", memory(worker["private_commit_bytes"])
             if worker.get("private_commit_bytes") is not None else "Unavailable"),
            ("Windows worker commit limit", f"{worker_limit:,} MiB active" if worker_limit and worker_limit > 0
             else cap_text[worker_limit]),
            ("Research queue", f"{states['queued']} queued · {states['running']} running · {states['verified']} verified"),
            ("GUI heartbeat p95", f"{heartbeat['p95']:.2f} ms · {heartbeat['count']:,} samples"
             if heartbeat else "Waiting for samples"),
            ("Chart paint p95", f"{chart['wall_p95_ms']:.2f} ms" if chart else "Waiting for a chart"),
            ("NVIDIA GPU", f"{gpu['name']} · driver {gpu['driver']}" if gpu["available"] else "Unavailable"),
            ("NVIDIA device utilization", f"{gpu['utilization_percent']}%" if gpu.get("utilization_percent") is not None
             else "Unavailable from device telemetry"),
            ("NVIDIA device memory", f"{gpu['used_mib']} of {gpu['capacity_mib']} MiB used"
             if gpu.get("used_mib") is not None and gpu.get("capacity_mib") is not None else "Unavailable from device telemetry"),
            ("GPU sample time (Istanbul)", stamp(report.get("gpu_sampled_at"))),
            ("Benchmark compute controls", "Formula Laboratory → Benchmark → Sequence compute"),
            ("SQLite", f"Schema {report['database_schema']} · {memory(report['database_bytes'])}"),
            ("SQLite read probe", f"{report['database_read_probe_ms']:.2f} ms"),
            ("Disk space available", f"{report['disk_free_bytes'] / 2**30:,.1f} GiB"),
            ("Latest completed observation (Istanbul)", stamp(report["latest_completed_receipt"])),
            ("Latest verified backup (Istanbul)", stamp(report["last_backup"])),
            ("Recent application errors sampled", len(report["recent_errors"])),
        ]
        fill(self.measurements, rows)
        failures = report["failure_history"]
        self.failure_note.setText(f"{len(failures)} recent recorded events." if failures else "No recent failure events recorded.")
        fill(self.failures, [(stamp(row["at"]), row["source"], row["code"], row["detail"]) for row in failures])
        self.telemetry.setPlainText(json.dumps(report, ensure_ascii=False, indent=2))
        self.memory_history.append((report["uptime_seconds"], report["process_rss_bytes"],
                                    worker.get("rss_bytes"), report["browser_children"].get("rss_bytes")))
        self.draw_memory()

    def draw_memory(self):
        if self.views.currentWidget() is not self.memory_chart or not self.memory_history:
            return
        x, app, worker, browser = zip(*self.memory_history, strict=True)
        curves = [(name, x, [amount / 2**20 if amount is not None else None for amount in series])
                  for name, series in (("Application", app), ("Research worker", worker), ("Embedded Chromium", browser))]
        self.memory_chart.draw(curves, "Application uptime (seconds)", "Resident MiB")

    def values(self, profile):
        self.workers.setValue(profile.workers)
        self.ram.setValue(profile.ram_mib)
        self.cache.setValue(profile.cache_mib)
        self.gpu.setValue(profile.gpu_mib)

    def load(self):
        try:
            current = load_resource_profile(self.desktop.resource_path)
            self.values(current)
            name = next((name for name in ("Balanced", "Performance", "Low resource") if resources(name) == current),
                        "Custom")
            self.profile.setCurrentIndex(self.profile.findData(name))
            policy = self.desktop.backup_policy()
            self.cadence.setCurrentIndex(self.cadence.findData(policy["cadence"]))
            self.retention.setValue(policy["retention"])
        except (OSError, KeyError, TypeError, ValueError):
            self.status.setText("Could not load saved system policies.")

    def preset(self):
        name = self.profile.currentData()
        if name != "Custom":
            self.values(resources(name))

    def save(self):
        resource = Resources(self.workers.value(), self.ram.value(), self.cache.value(), self.gpu.value())
        policy = {"cadence": self.cadence.currentData(), "retention": self.retention.value()}

        def work():
            save_resource_profile(self.desktop.resource_path, resource)
            path = self.desktop.backup_policy_path
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(policy), encoding="utf-8")
            temp.replace(path)
            return asdict(resource)

        self.submit(work, lambda _: self.status.setText("Saved policies. Worker limit applies before the next job."))

    def refresh(self):
        self.submit(lambda: list_backups(self.desktop.backups), lambda rows: replace_choices(
            self.backup, [("Choose a verified snapshot", None), *((str(istanbul(row["created"])), row["id"]) for row in rows)]))

    def integrity(self):
        self.submit(lambda: verify_database(self.desktop.capture),
                    lambda schema: self.status.setText(f"SQLite integrity and foreign keys passed · schema {schema}"),
                    pool=self.desktop.health_tasks)

    def snapshot(self):
        def complete(result):
            self.report(result)
            self.refresh()
            self.status.setText("Verified snapshot saved.")

        self.submit(lambda: create_backup(self.desktop.backups, self.desktop.capture, self.desktop.research), complete,
                    pool=self.desktop.health_tasks)

    def restore(self):
        identifier, kind = self.backup.currentData(), self.restore_kind.currentData()
        if not identifier:
            self.status.setText("Select a backup before restoring.")
            return
        target = export_target(self, "Restore to a new database", f"restored-{kind}.sqlite3", "SQLite (*.sqlite3)")
        if target:
            self.submit(lambda: restore(self.desktop.backups, identifier, kind, target), self.report,
                        pool=self.desktop.health_tasks)

    def observation(self):
        first = (istanbul(utc()).date() - timedelta(days=6)).isoformat()
        self.submit(lambda: observation_summary(self.desktop.capture, self.desktop.data / "reliability", first),
                    pool=self.desktop.health_tasks)
