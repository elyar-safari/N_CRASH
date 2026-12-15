"""Desktop controls and archived evidence for Automatic Formula Discovery."""

from datetime import datetime, timezone
import json
import sqlite3

from PySide6 import QtCore, QtWidgets as Qt

from .. import experiments, v4_reports, v4_verification
from ..automatic_discovery import BACKENDS, FIXTURES, METHOD, Configuration, backend_info
from ..datasets import list_datasets
from ..diagnostics import calculation_failure
from ..discovery_archive import records, register
from ..istanbul import ISTANBUL
from .components import table
from .v4_data import dataset_choices
from .v4_widgets import Panel, choice, export_target, fill, number, replace_choices


ACTIVE = {"draft", "queued", "preparing", "running", "paused", "cancelling", "verification pending"}
GROUP_LABELS = {"multipliers": "Prior multipliers", "calendar": "Istanbul calendar", "round": "Round metadata"}
PAGE_SIZE = 100


def formatted(value):
    return f"{value:.10g}" if value is not None else None


class AutomaticDiscovery(Panel):
    def __init__(self, desktop):
        super().__init__(desktop, "Search for expressions on frozen development data or a versioned synthetic fixture.",
                         side_by_side=True)
        self.identifier = self.archive = self.verification = self.findings = None
        self.pending = self.active = self.busy = False
        self.last_state = None
        self.dataset = choice([("Select a frozen development dataset", None)])
        self.mode = choice([("Synthetic formula fixture", "synthetic"), ("Historical dataset", "historical")])
        self.fixture = choice([(title, key) for key, title in FIXTURES.items()])
        self.engine = choice([(name, name) for name in BACKENDS])
        self.groups = {}
        for name, title in GROUP_LABELS.items():
            self.groups[name] = Qt.QCheckBox(title, checked=name == "multipliers")
        group_panel = Qt.QWidget()
        group_row = Qt.QVBoxLayout(group_panel)
        group_row.setContentsMargins(0, 0, 0, 0)
        for box in self.groups.values():
            group_row.addWidget(box)
        self.betting = Qt.QCheckBox("Betting snapshots · unavailable")
        self.betting.setEnabled(False)
        self.betting.setToolTip("No timely betting snapshot has independently verified units and round linkage.")
        group_row.addWidget(self.betting)
        self.budget = number(1, 8000, 180)
        self.seconds = number(1, 120, 30)
        self.seed = Qt.QLineEdit("42")
        self.seed.setMaxLength(10)
        self.tolerance = number(1e-12, 1e6, .20, decimals=12)
        for title, widget in (("Data source", self.mode), ("Versioned fixture", self.fixture),
                              ("Immutable dataset", self.dataset), ("Historical inputs", group_panel),
                              ("Search backend", self.engine), ("Candidate budget", self.budget),
                              ("Search seconds", self.seconds), ("Reproducible seed", self.seed),
                              ("Absolute tolerance", self.tolerance)):
            self.form.addRow(title, widget)
            widget.setAccessibleName(title)
        self.group_panel = group_panel
        self.backend_summary = Qt.QLabel(wordWrap=True, textFormat=QtCore.Qt.TextFormat.PlainText)
        self.backend_summary.setAccessibleName("Selected discovery backend and requirements")
        self.controls.addWidget(self.backend_summary)
        self.pysr_profile_button = self.button("Configure PySR source runtime", self.configure_pysr, self.controls)
        self.start_button = self.button("Start discovery", self.start)
        self.cancel_button = self.button("Cancel discovery", self.cancel)
        self.reload_button = self.button("Reload data and archives", self.refresh)
        self.start_button.setProperty("role", "primary")
        self.jobs = choice([("Choose an archived search", None)])
        self.saved = choice([("Choose a saved research candidate", None)])
        archives = Qt.QFormLayout()
        archives.addRow("Archived search", self.jobs)
        archives.addRow("Research candidate", self.saved)
        self.controls.addLayout(archives)
        self.open_button = self.button("Open selected archive", self.open_archive, self.controls)
        self.controls.addStretch()
        self.summary = Qt.QLabel(wordWrap=True)
        self.summary.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.results.addWidget(self.summary)
        self.verification_status = Qt.QLabel("Independent verification · No result selected", wordWrap=True)
        self.verification_status.setAccessibleName("Discovery independent verification status")
        self.results.addWidget(self.verification_status)
        self.candidates = table(("Expression", "Holdout MAE", "Tolerance", "Retrospective evidence"))
        self.candidates.setAccessibleName("Discovered expressions")
        self.candidates.horizontalHeader().setSectionResizeMode(0, Qt.QHeaderView.ResizeMode.Stretch)
        self.candidates.setMaximumHeight(135)
        self.results.addWidget(self.candidates)
        self.detail = Qt.QPlainTextEdit(readOnly=True)
        self.detail.setAccessibleName("Discovery expression and parameters")
        self.diagnostics = Qt.QPlainTextEdit(readOnly=True)
        self.diagnostics.setAccessibleName("Discovery diagnostics and worker events")
        self.independent = Qt.QPlainTextEdit(readOnly=True)
        self.independent.setAccessibleName("Independent replay receipt")
        self.history = table(("Round", "Istanbul start", "Actual", "Estimate", "Absolute error", "Relative %", "Guarded"))
        self.history.setAccessibleName("Discovery matched holdout evaluation")
        self.page = number(1, 1, 1)
        self.page.setAccessibleName("Discovery holdout page")
        trace = Qt.QWidget()
        trace_box = Qt.QVBoxLayout(trace)
        trace_box.addWidget(self.page)
        trace_box.addWidget(self.history, 1)
        self.tabs = Qt.QTabWidget()
        self.tabs.addTab(self.detail, "Expression and fit")
        self.tabs.addTab(trace, "Estimated and actual")
        self.tabs.addTab(self.independent, "Independent verification")
        self.tabs.addTab(self.diagnostics, "Diagnostics")
        self.results.addWidget(self.tabs, 1)
        buttons = Qt.QHBoxLayout()
        self.verify_button = self.button("Run independent verification", self.verify, buttons)
        self.register_button = self.button("Save research candidate", self.save, buttons)
        self.export_button = self.button("Export discovery report", self.export, buttons)
        self.results.addLayout(buttons)
        self.candidates.currentCellChanged.connect(self.inspect)
        self.page.valueChanged.connect(self.show_history)
        self.mode.currentIndexChanged.connect(self.input_mode)
        self.engine.currentIndexChanged.connect(self.show_backend)
        self.saved.currentIndexChanged.connect(lambda: self.clear_other(self.saved, self.jobs))
        self.jobs.currentIndexChanged.connect(lambda: self.clear_other(self.jobs, self.saved))
        self.timer = QtCore.QTimer(self, interval=200)
        self.timer.timeout.connect(self.poll)
        self.input_mode()
        self.controls_state()

    @staticmethod
    def clear_other(selected, other):
        if selected.currentData():
            with QtCore.QSignalBlocker(other):
                other.setCurrentIndex(0)

    @staticmethod
    def show_json(widget, data):
        widget.setPlainText(json.dumps(data, ensure_ascii=False, indent=2) if not isinstance(data, str) else data)

    def task(self, work, display, *, pool=None, failure=None):
        def run():
            try:
                return work(), None
            except FileExistsError:
                return None, "Choose a new destination filename."
            except ValueError as error:
                return None, str(error)
            except (ArithmeticError, KeyError, TypeError, RuntimeError, OSError, sqlite3.Error) as error:
                return None, calculation_failure(error).detail

        def complete(outcome):
            value, error = outcome
            if error:
                self.status.setText(error)
                if failure:
                    failure()
            else:
                display(value)

        accepted = self.desktop.submit(self, run, complete, pool=pool)
        if not accepted and failure:
            failure()
        return accepted

    def input_mode(self):
        historical = self.mode.currentData() == "historical"
        for widget, visible in ((self.fixture, not historical), (self.dataset, historical), (self.group_panel, historical)):
            self.form.setRowVisible(widget, visible)
        self.show_backend()

    def show_backend(self):
        from ..pysr_source import JULIA, LIMIT, RESEARCH_LIMIT, VERSIONS, load

        pysr = self.engine.currentData() == "PySR"
        self.pysr_profile_button.setVisible(pysr)
        profile = load() if pysr else None
        info = backend_info(self.engine.currentData(), synthetic=self.mode.currentData() == "synthetic",
                            managed=profile if profile and any(profile) else None)
        availability = (info["dependency_error"] or ("Ready for startup checks" if pysr else "Available"))
        requirements = {"Native": "Synthetic or immutable historical data. Uses the existing research worker.",
                        "gplearn": "Synthetic or immutable historical data. Requires the local gplearn package."}
        if pysr:
            settings = "Saved local runtime profile" if profile[0] else "Local runtime profile required"
            detail = (f"{settings}. Synthetic fixtures only. Requires PySR {VERSIONS['pysr']}, Julia {JULIA}, "
                      f"JuliaCall {VERSIONS['juliacall']}, JuliaPkg {VERSIONS['juliapkg']} and cached packages. "
                      f"Worker RAM ≥ {RESEARCH_LIMIT:,} MiB. PySR process-tree cap {LIMIT:,} MiB.")
        else:
            detail = requirements[info["name"]]
        self.backend_summary.setText(f"{info['name']} · {availability}\n{detail}")
        self.engine.setToolTip(f"{info['name']} · {info['version'] or 'version unavailable'}\n"
                               f"{info['dependency_error'] or 'Available for initialization.'}\n{info['cancellation']}")
        if self.archive is None:
            self.show_json(self.diagnostics, info)
            self.summary.setText(f"{info['name']} · {info['version'] or 'version unavailable'} · "
                                 + (info["dependency_error"] or "Available for initialization"))

    def configure_pysr(self):
        from PySide6.QtWidgets import QDialogButtonBox

        from ..pysr_source import ERRORS, FIELDS, RESEARCH_LIMIT, Profile, detected, load, save

        profile = load()[0] or detected()
        dialog = Qt.QDialog(self, windowTitle="PySR source runtime")
        form = Qt.QFormLayout(dialog)
        dialog.resize(680, 240)
        fields = {}
        for key, title in zip(FIELDS, ("Python executable", "Julia executable", "Julia project",
                                       "Cached Julia depot", "Package directories separated by ;"), strict=True):
            value = getattr(profile, key) if profile else ""
            field = Qt.QLineEdit(";".join(value) if key == "packages" else value)
            field.setAccessibleName(title)
            fields[key] = field
            form.addRow(title, field)
        message = Qt.QLabel("Saving enables the selected local executables for offline synthetic discovery. "
                            f"Set at least {RESEARCH_LIMIT} MiB of worker RAM in System Health and choose "
                            "120 search seconds for a cold startup.", wordWrap=True)
        form.addRow(message)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        form.addRow(buttons)

        def submit():
            settings = {key: widget.text().strip() for key, widget in fields.items()}
            settings["packages"] = tuple(part.strip() for part in settings["packages"].split(";") if part.strip())
            try:
                save(Profile(**settings))
            except (OSError, ValueError):
                message.setText(ERRORS["profile_invalid"])
                return
            dialog.accept()

        buttons.accepted.connect(submit)
        buttons.rejected.connect(dialog.reject)
        if dialog.exec():
            self.show_backend()

    def refresh(self):
        if not self.desktop.ready:
            return
        self.controls_state()
        path = self.desktop.research

        def catalogs():
            jobs = [row for row in experiments.jobs(path) if row["method"] == METHOD]
            candidates = [(row["experiment"], row["identity"], row["key"], row["expression"]) for row in records(path)]
            return list_datasets(path), jobs, candidates

        def display(data):
            datasets, jobs, candidates = data
            replace_choices(self.dataset, [("Select a frozen development dataset", None), *dataset_choices(datasets)])
            replace_choices(self.jobs, [("Choose an archived search", None), *(
                (f"{row['name']} · {row['state']} · {row['id'][:8]}", row["id"]) for row in jobs)])
            replace_choices(self.saved, [("Choose a saved research candidate", None), *(
                (f"{expression} · {key[-8:]}", (experiment, identity, key))
                for experiment, identity, key, expression in candidates)])

        self.task(catalogs, display)

    def controls_state(self):
        enabled = self.desktop.ready and not (self.active or self.busy)
        for widget in (self.mode, self.engine, self.group_panel, self.dataset, self.fixture, self.seconds,
                       self.budget, self.seed, self.tolerance, self.start_button, self.open_button):
            widget.setEnabled(enabled)
        self.cancel_button.setEnabled(self.active and not self.busy and self.last_state in (
            "draft", "queued", "preparing", "running", "paused"))
        self.pysr_profile_button.setEnabled(enabled)
        selection = self.selected()
        self.verify_button.setEnabled(enabled and self.last_state == "completed" and bool(
            self.findings and self.findings["candidates"]))
        self.register_button.setEnabled(enabled and bool(self.verification and self.verification["passed"]
                                                         and selection and selection["supported"]))
        self.export_button.setEnabled(enabled and bool(self.findings))

    def idle(self):
        self.busy = False
        self.controls_state()

    def start(self):
        historical = self.mode.currentData() == "historical"
        dataset = self.dataset.currentData() if historical else None
        try:
            if historical and not dataset:
                raise ValueError("Choose an immutable historical dataset in Data Intelligence.")
            fixture = None if historical else self.fixture.currentData()
            groups = tuple(name for name, box in self.groups.items() if box.isChecked()) if historical else ("multipliers",)
            config = Configuration(self.engine.currentData(), fixture, groups, self.budget.value(), self.seconds.value(),
                                   int(self.seed.text()), self.tolerance.value())
            config.validate()
        except ValueError as error:
            self.status.setText(str(error))
            return
        path = self.desktop.research
        title = f"Discovery · {FIXTURES[fixture] if fixture else dataset[:12]} · {config.engine}"[:120]

        def queue():
            identifier = experiments.create(path, title, METHOD, dataset=dataset, config=config)
            experiments.request(path, identifier, "queued")
            return identifier

        self.busy = True
        self.status.setText("Waiting for the offline worker")
        self.controls_state()
        self.task(queue, self.watch, failure=self.idle)

    def watch(self, identifier):
        self.archive = self.findings = self.verification = None
        self.identifier = identifier
        self.last_state = "queued"
        self.active, self.busy = True, False
        fill(self.candidates, ())
        self.history.setRowCount(0)
        for widget in (self.detail, self.independent, self.diagnostics):
            widget.clear()
        self.summary.setText("Waiting for the offline worker")
        self.verification_status.setText("Independent verification · Waiting for the search")
        self.controls_state()
        self.timer.start()
        self.poll()

    def poll(self):
        if not self.identifier or self.pending:
            return
        path, identifier = self.desktop.research, self.identifier

        def done(outcome):
            self.pending = False
            if identifier != self.identifier:
                return
            self.display(*outcome)

        self.pending = self.task(lambda: (experiments.read(path, identifier), v4_verification.receipt(path, identifier)),
                                 done, failure=lambda: setattr(self, "pending", False))

    def cancel(self):
        path, identifier = self.desktop.research, self.identifier
        self.task(lambda: experiments.request(path, identifier, "cancelling"), lambda _: self.poll())

    def display(self, archive, verification, identity=None):
        previous, prior_verification = self.archive, self.verification
        self.archive, self.verification = archive, verification
        job, result = archive["experiment"], archive["result"]
        self.last_state = job["state"]
        self.active = self.last_state in ACTIVE
        state_title = {"queued": "Waiting", "preparing": "Initializing",
                       "verification pending": "Verifying"}.get(self.last_state, self.last_state.title())
        self.status.setText(f"{state_title} · {job['id'][:12]}")
        if result:
            self.findings = result["calculation"]["findings"]
            status = {"no_supported_relationship": "No supported relationship found", "failed": "Failed",
                      "completed": "Completed"}[self.findings["status"]]
            backend = self.findings["backend"]
            self.summary.setText(f"{backend['name']} · {status} · {self.findings['attempted']} expressions evaluated\n"
                                 f"{self.findings['reason']}")
            if previous is None or previous["result_sha256"] != archive["result_sha256"] or identity is not None:
                items = self.findings["candidates"]
                with QtCore.QSignalBlocker(self.candidates):
                    fill(self.candidates, [(item["expression"], formatted(item["mae"]), f"{item['tolerance_coverage']:.1%}",
                                            "Screen passed" if item["supported"] else "Unsupported") for item in items])
                    if items:
                        row = next((i for i, item in enumerate(items) if item["identity"] == identity), 0)
                        self.candidates.setCurrentCell(row, 0)
                self.inspect()
            elif verification != prior_verification:
                self.inspect()
        elif archive["events"]:
            selected = json.loads(job["config"]).get("engine", self.engine.currentData())
            self.summary.setText(f"{selected} · {archive['events'][-1]['detail']}")
        if verification:
            verification_state = "Reproduced" if verification["passed"] else "Rejected"
        elif self.findings and self.findings["candidates"]:
            verification_state = "Ready to run"
        else:
            verification_state = "Waiting for the search" if self.active else "No expressions available"
        self.verification_status.setText(f"Independent verification · {verification_state}")
        self.show_json(self.diagnostics, {"backend": self.findings["backend"] if self.findings else None,
                                    "warnings": self.findings["warnings"] if self.findings else {},
                                    "events": archive["events"]})
        self.show_json(self.independent, verification or "Independent verification requires a completed search with expressions.")
        if not self.active:
            self.timer.stop()
            if previous is None or previous["experiment"]["state"] in ACTIVE:
                self.refresh()
        self.controls_state()

    def selected(self):
        items = self.findings["candidates"] if self.findings else ()
        row = self.candidates.currentRow()
        return items[row] if 0 <= row < len(items) else None

    def inspect(self, *_):
        item = self.selected()
        if item:
            hidden = {"tree", "estimates", "protection", "abs_error", "relative_error"}
            view = {key: value for key, value in item.items() if key not in hidden}
            if self.verification:
                reference = next((row for row in self.verification.get("references", ())
                                  if row["identity"] == item["identity"]), None)
                view["independent_verification"] = ("Reproducible" if self.verification["passed"] and reference
                                                    and reference["passed"] else "Rejected")
            else:
                view["independent_verification"] = "Pending"
            view.update(input_contract=self.findings["inputs"], backend=self.findings["backend"]["name"],
                        dataset_fingerprint=self.archive["result"]["dataset"]["fingerprint"],
                        precision="IEEE 754 binary64", absolute_tolerance=self.archive["result"]["configuration"]["tolerance"])
            self.show_json(self.detail, view)
        else:
            self.detail.clear()
        with QtCore.QSignalBlocker(self.page):
            self.page.setRange(1, max(1, (len(item["estimates"]) + PAGE_SIZE - 1) // PAGE_SIZE) if item else 1)
            self.page.setValue(1)
        self.show_history()
        self.controls_state()

    def show_history(self):
        item = self.selected()
        rows = []
        if item:
            start = (self.page.value() - 1) * PAGE_SIZE
            for i, observed in enumerate(self.findings["observations"][start:start + PAGE_SIZE], start):
                date = (datetime.fromtimestamp(observed["start_us"] / 1e6, timezone.utc).astimezone(ISTANBUL)
                        if "start_us" in observed else None)
                relative = item["relative_error"][i]
                rows.append((observed.get("round_id", observed.get("fixture_index")),
                             date.isoformat(timespec="seconds") if date else None, formatted(observed["actual"]),
                             formatted(item["estimates"][i]), formatted(item["abs_error"][i]),
                             formatted(100 * relative) if relative is not None else None, item["protection"][i]))
        fill(self.history, rows)

    def open_archive(self):
        selected = self.saved.currentData()
        identifier, identity = (selected[0], selected[1]) if selected else (self.jobs.currentData(), None)
        if identifier:
            self.reopen(identifier, identity)
        else:
            self.status.setText("Select an archived search or candidate.")

    def reopen(self, identifier, identity=None):
        if self.active or self.busy:
            self.status.setText("Finish or cancel the current search before switching archives.")
            return
        path = self.desktop.research

        def display(outcome):
            self.identifier = identifier
            self.archive = self.findings = self.verification = None
            self.detail.clear()
            self.history.setRowCount(0)
            fill(self.candidates, ())
            self.busy = False
            self.display(*outcome, identity=identity)
            if self.active:
                self.timer.start()

        self.busy = True
        self.controls_state()
        self.task(lambda: (experiments.read(path, identifier), v4_verification.receipt(path, identifier)),
                  display, failure=self.idle)

    def verify(self):
        path, identifier = self.desktop.research, self.identifier
        self.busy = True
        self.status.setText("Verifying frozen holdout inputs and expressions")
        self.controls_state()

        def done(_):
            self.busy = False
            self.tabs.setCurrentWidget(self.independent)
            self.poll()

        self.task(lambda: v4_verification.verify(path, identifier, cancel=self.desktop.closing), done,
                  pool=self.desktop.verification_tasks, failure=self.idle)

    def save(self):
        path, identifier, identity = self.desktop.research, self.identifier, self.selected()["identity"]

        def done(key):
            self.status.setText(f"Saved unvalidated research candidate · {key}")
            self.refresh()

        self.task(lambda: register(path, identifier, identity), done)

    def export(self):
        if target := export_target(self, "Export discovery evidence", "automatic-discovery.json", "JSON (*.json)"):
            self.export_to(target)

    def export_to(self, target):
        path, identifier = self.desktop.research, self.identifier
        self.task(lambda: v4_reports.export(path, identifier, target),
                  lambda _: self.status.setText(f"Discovery report exported · {target.name}"))
