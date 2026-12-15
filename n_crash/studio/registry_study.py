"""Formula Registry job and matched-result controls."""

import json

from PySide6 import QtCore, QtWidgets as Qt

from .. import experiments
from ..datasets import list_datasets
from ..registry_adaptive_bayes import KEY as ADAPTIVE_BAYES_KEY
from ..registry_calendar import (AFFINE_MODELS as AFFINE_CALENDAR_MODELS, MODELS as CALENDAR_MODELS,
                                 POLYNOMIAL as CALENDAR_POLYNOMIAL_KEY)
from ..registry_conditionals import MODELS as CONDITIONAL_MODELS
from ..registry_eval import (ADAPTIVE_BAYES_EVALUATIONS, ADAPTIVE_BAYES_VERSION, AFFINE_CALENDAR_EVALUATIONS,
                             AFFINE_CALENDAR_VERSION, CALENDAR_EVALUATIONS, CALENDAR_LEVEL_EVALUATIONS,
                             CALENDAR_LEVEL_VERSION, CALENDAR_VERSION, CONDITIONAL_EVALUATIONS, CONDITIONAL_VERSION,
                             Configuration, DAMPED_TREND_EVALUATIONS, DAMPED_TREND_VERSION, DIRECT_EVALUATIONS, DIRECT_VERSION,
                             FEATURE_VERSION, FIXED_LAB_EVALUATIONS, FIXED_LAB_VERSION, GEOMETRIC_BLOCK_EVALUATIONS,
                             GEOMETRIC_BLOCK_VERSION, MEDIAN_EVALUATIONS, MEDIAN_VERSION, METHOD,
                             POINT_SEQUENCE_EVALUATIONS, POINT_SEQUENCE_VERSION, RETROSPECTIVE_EVALUATIONS, RETROSPECTIVE_VERSION,
                             SEQUENCE_EVALUATIONS, SEQUENCE_VERSION, TIME_VALIDATION_VERSION,
                             TAIL_MEAN_EVALUATIONS, TAIL_MEANS_VERSION, VERSION, VERSIONED_EVALUATIONS, WINDOW_VERSION,
                             capability, comparison, formula_identity, matched)
from ..registry_features import GROUP_LABELS, incompatibility
from ..registry_benchmark import MODELS as RETROSPECTIVE_BENCHMARKS, required_groups as benchmark_groups
from ..registry_context import MODELS as ANNOUNCEMENT_MODELS
from ..registry_lab_fixed import METHODS as FIXED_LAB_MODELS, LIKELIHOOD as FIXED_LIKELIHOOD
from ..registry_preview import QUICK_KEYS as PREVIEW_MODELS
from ..registry_time_validation import MODELS as TIME_VALIDATION_MODELS
from ..registry_rolling import DAMPED_TREND, DIRECT_OPERATIONS, GEOMETRIC_BLOCK_MODELS, MEDIAN_MODELS, TAIL_MEAN_MODELS
from ..registry_level import KEY as LEVEL_KEY
from ..registry_models import METHODS as EXTENDED_MODELS
from ..registry_point_sequences import MODELS as POINT_SEQUENCE_MODELS
from ..registry_sequences import HMM_KEY, MODELS as SEQUENCE_MODELS
from ..research import BENCHMARK_VERSION
from ..v4_verification import receipt
from .components import table
from .v4_widgets import choice, export_target, fill, number, replace_choices, textbox, write_data


ACTIVE = {"queued", "preparing", "running", "paused", "cancelling", "verification pending"}
CALENDAR_LEVEL_MODELS = (CALENDAR_POLYNOMIAL_KEY, LEVEL_KEY)
ROW_COLUMNS = ("formula", "round_id", "started", "actual", "estimate", "absolute_error",
               "relative_error_pct", "within_tolerance")


class RegistryStudy(Qt.QWidget):
    def __init__(self, desktop, dialog, selected):
        super().__init__(dialog)
        self.desktop, self.dialog, self.selected = desktop, dialog, selected
        self.identifier = None
        self.archive = self.verification = self.compared = None
        self.pending = False
        self.closed = False
        self.comparison_request = 0
        self.parameter_overrides = {}
        self.evaluation_window = {}
        self.window_coverage = None
        layout = Qt.QVBoxLayout(self)
        form = Qt.QGridLayout()
        dataset_label = Qt.QLabel("Immutable dataset")
        self.datasets = choice((("Choose a frozen development dataset", None),))
        self.threshold = number(1.01, 1000, 2, decimals=2)
        self.seed = number(0, 2**31 - 1, 42)
        self.budget = number(15, 600, 120)
        self.window_minutes = number(1, 60, 15)
        self.recent_days = number(1, 14, 3)
        self.datasets.setAccessibleName(dataset_label.text())
        dataset_label.setBuddy(self.datasets)
        form.addWidget(dataset_label, 0, 0)
        form.addWidget(self.datasets, 0, 1, 1, 3)
        for index, (title, widget) in enumerate((
                ("Outcome threshold", self.threshold), ("Seed", self.seed),
                ("Formula Lab budget (seconds)", self.budget), ("Calendar window (minutes)", self.window_minutes),
                ("Recent calendar days", self.recent_days))):
            row, column = divmod(index, 2)
            widget.setAccessibleName(title)
            label = Qt.QLabel(title)
            label.setBuddy(widget)
            form.addWidget(label, row + 1, column * 2)
            form.addWidget(widget, row + 1, column * 2 + 1)
        form.setColumnStretch(1, 1)
        form.setColumnStretch(3, 1)
        layout.addLayout(form)
        groups = Qt.QHBoxLayout()
        groups.addWidget(Qt.QLabel("Versioned inputs"))
        self.features = {}
        for key, title in GROUP_LABELS.items():
            box = self.features[key] = Qt.QCheckBox(title)
            box.setAccessibleName(f"Registry feature group {title}")
            box.toggled.connect(self.selection_changed)
            groups.addWidget(box)
        groups.addStretch()
        layout.addLayout(groups)
        window_row = Qt.QHBoxLayout()
        self.button(window_row, "Evaluation window", self.configure_window)
        self.window_note = Qt.QLabel("Entire locked holdout", wordWrap=True)
        window_row.addWidget(self.window_note, 1)
        self.datasets.currentIndexChanged.connect(self.dataset_changed)
        layout.addLayout(window_row)
        self.status = Qt.QLabel(wordWrap=True)
        self.status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.selection_status = Qt.QLabel(wordWrap=True)
        layout.addWidget(self.selection_status)
        controls = Qt.QHBoxLayout()
        self.run_button = self.button(controls, "Run evaluation", lambda: self.create(True))
        self.button(controls, "Configure parameters", self.configure_parameters)
        self.button(controls, "Create Experiment Manager job", lambda: self.create(False))
        self.cancel_button = self.button(controls, "Cancel evaluation", self.cancel)
        self.cancel_button.setEnabled(False)
        layout.addLayout(controls)
        reopen = Qt.QHBoxLayout()
        self.job_id = textbox("Experiment Manager job ID")
        reopen.addWidget(self.job_id, 1)
        self.button(reopen, "Open saved evaluation", self.reopen)
        self.button(reopen, "Open Experiment Manager", self.open_manager)
        layout.addLayout(reopen)
        layout.addWidget(self.status)

        results = Qt.QHBoxLayout()
        self.domain = choice((("Multiplier", "multiplier"), ("Threshold probability", "probability")))
        self.unit = choice((("Absolute", "absolute"), ("Relative percent", "relative")))
        self.limit = number(0, 10_000_000, .20, decimals=5)
        self.limit.setAccessibleName("Evaluation tolerance")
        for widget in (self.domain, self.unit, self.limit):
            results.addWidget(widget)
        self.domain.setAccessibleName("Registry result domain")
        self.unit.setAccessibleName("Tolerance unit")
        self.button(results, "Apply tolerance", self.refresh_results)
        self.button(results, "Open Formula Comparison", self.open_comparison)
        layout.addLayout(results)
        actions = Qt.QHBoxLayout()
        self.button(actions, "Open in Formula Laboratory", self.open_lab)
        self.button(actions, "Open Scientific Verification", self.open_science)
        self.button(actions, "Export matched results", self.export)
        self.button(actions, "Export fitted evidence", self.export_fit)
        self.button(actions, "Open research leaderboard", self.open_rankings)
        layout.addLayout(actions)
        self.summary = table(("Formula", "Version", "Stage", "Matched", "MAE", "Within tolerance"))
        self.summary.setAccessibleName("Registry formula performance")
        self.summary.setSelectionBehavior(Qt.QAbstractItemView.SelectionBehavior.SelectRows)
        self.summary.itemSelectionChanged.connect(self.show_fit)
        self.summary.setMinimumHeight(105)
        self.fits = Qt.QPlainTextEdit(readOnly=True)
        self.fits.setAccessibleName("Registry fitted parameters and verification")
        self.history = table(("Formula", "Round", "Started UTC", "Actual", "Estimate", "Absolute error",
                              "Relative error (%)", "Within tolerance"))
        self.history.setAccessibleName("Registry matched historical results")
        self.page = number(1, 1, 1)
        self.page.setAccessibleName("Registry historical results page")
        self.page.valueChanged.connect(self.show_history)
        history_panel = Qt.QWidget()
        history_layout = Qt.QVBoxLayout(history_panel)
        history_layout.addWidget(self.page)
        history_layout.addWidget(self.history)
        tabs = Qt.QTabWidget()
        tabs.addTab(history_panel, "Estimated and actual")
        tabs.addTab(self.fits, "Fit and verification")
        layout.addWidget(self.summary)
        layout.addWidget(tabs, 1)
        self.domain.currentIndexChanged.connect(self.refresh_results)
        self.timer = QtCore.QTimer(self, interval=700)
        self.timer.timeout.connect(self.poll)
        dialog.finished.connect(self.close_study)
        self.submit(lambda: list_datasets(self.desktop.research), self.show_datasets)

    def button(self, layout, title, action):
        button = Qt.QPushButton(title)
        button.clicked.connect(action)
        layout.addWidget(button)
        return button

    def close_study(self):
        self.closed = True
        self.timer.stop()

    def submit(self, work, complete, *, pool=None):
        def displayed(value):
            if not self.closed:
                complete(value)

        return self.desktop.submit(self, work, displayed, pool=pool)

    def show_datasets(self, items):
        replace_choices(self.datasets, [("Choose a frozen development dataset", None), *(
            (f"{row['count']:,} rounds · {row['id'][:12]} · {row['research_cutoff'][:10]}", row["id"]) for row in items)])

    def selection_changed(self):
        choices = self.selected()
        groups = self.feature_groups()
        evaluation = self.evaluation_version(choices, groups)
        reasons = [self.unavailable(item, groups, evaluation) for item in choices]
        supported = sum(reason is None for reason in reasons)
        scope = "Versioned temporal inputs" if groups else "Registered default inputs or a candidate's frozen inputs"
        self.selection_status.setText(f"{len(choices)} selected · {supported} supported · {scope}")
        if not self.archive:
            fill(self.summary, [(item["name"], item["version"], reason or "Registered · Not fitted",
                                 None, None, None) for item, reason in zip(choices, reasons, strict=True)])

    def feature_groups(self):
        return tuple(key for key, widget in self.features.items() if widget.isChecked())

    def evaluation_version(self, choices, groups):
        if any(item["key"] in TIME_VALIDATION_MODELS for item in choices):
            return TIME_VALIDATION_VERSION
        if any(item["key"] in ANNOUNCEMENT_MODELS for item in choices):
            return RETROSPECTIVE_VERSION
        if any(item["key"] in RETROSPECTIVE_BENCHMARKS and not benchmark_groups(item["key"]) for item in choices):
            return RETROSPECTIVE_VERSION
        if (groups or self.evaluation_window) and any(item["key"] in (*PREVIEW_MODELS, *RETROSPECTIVE_BENCHMARKS)
                                                      for item in choices):
            return RETROSPECTIVE_VERSION
        if any(item["key"] == FIXED_LIKELIHOOD for item in choices) or ((groups or self.evaluation_window)
                and any(item["key"] in FIXED_LAB_MODELS for item in choices)):
            return FIXED_LAB_VERSION
        if (groups or self.evaluation_window) and any(item["key"] in DIRECT_OPERATIONS for item in choices):
            return DIRECT_VERSION
        if (groups or self.evaluation_window) and any(item["key"] == DAMPED_TREND for item in choices):
            return DAMPED_TREND_VERSION
        if (groups or self.evaluation_window) and any(item["key"] in GEOMETRIC_BLOCK_MODELS for item in choices):
            return GEOMETRIC_BLOCK_VERSION
        if (groups or self.evaluation_window) and any(item["key"] in TAIL_MEAN_MODELS for item in choices):
            return TAIL_MEANS_VERSION
        if (groups or self.evaluation_window) and any(item["key"] in MEDIAN_MODELS for item in choices):
            return MEDIAN_VERSION
        if (groups or self.evaluation_window) and any(item["key"] in CONDITIONAL_MODELS for item in choices):
            return CONDITIONAL_VERSION
        if (groups or self.evaluation_window) and any(item["key"] in CALENDAR_LEVEL_MODELS for item in choices):
            return CALENDAR_LEVEL_VERSION
        if (groups or self.evaluation_window) and any(item["key"] in AFFINE_CALENDAR_MODELS for item in choices):
            return AFFINE_CALENDAR_VERSION
        if (groups or self.evaluation_window) and any(item["key"] == ADAPTIVE_BAYES_KEY for item in choices):
            return ADAPTIVE_BAYES_VERSION
        if (groups or self.evaluation_window) and any(item["key"] in CALENDAR_MODELS for item in choices):
            return CALENDAR_VERSION
        if (groups or self.evaluation_window) and any(item["key"] in POINT_SEQUENCE_MODELS for item in choices):
            return POINT_SEQUENCE_VERSION
        if ((len(choices) == 1 and choices[0]["key"] == HMM_KEY) or
                ((groups or self.evaluation_window) and any(item["key"] in SEQUENCE_MODELS for item in choices))):
            return SEQUENCE_VERSION
        if self.evaluation_window or (groups and any(item["key"] in EXTENDED_MODELS for item in choices)):
            return WINDOW_VERSION
        return FEATURE_VERSION if groups or any(capability(item) == "discovery" for item in choices) else VERSION

    def unavailable(self, item, groups, evaluation):
        if item["key"].startswith("discovery:"):
            return incompatibility(item, groups)
        availability = item.get("research_availability", {})
        if availability.get("category") == "Optional dependency unavailable":
            return availability["explanation"]
        if not capability(item):
            explanation = availability.get("explanation", "Open archived evidence when available.")
            return f"This registered definition has no offline evaluator. {explanation}"
        if item["key"] in TIME_VALIDATION_MODELS and evaluation == TIME_VALIDATION_VERSION:
            return incompatibility(item, groups, time_validation=True)
        if item["key"] in (*PREVIEW_MODELS, *RETROSPECTIVE_BENCHMARKS, *ANNOUNCEMENT_MODELS) and evaluation in RETROSPECTIVE_EVALUATIONS:
            return incompatibility(item, groups, retrospective=True)
        if item["key"] in FIXED_LAB_MODELS and evaluation in FIXED_LAB_EVALUATIONS:
            return incompatibility(item, groups, fixed_lab=True)
        if item["key"] in DIRECT_OPERATIONS and evaluation in DIRECT_EVALUATIONS:
            return incompatibility(item, groups, direct=True)
        if item["key"] == DAMPED_TREND and evaluation in DAMPED_TREND_EVALUATIONS:
            return incompatibility(item, groups, damped_trend=True)
        if item["key"] in GEOMETRIC_BLOCK_MODELS and evaluation in GEOMETRIC_BLOCK_EVALUATIONS:
            return incompatibility(item, groups, geometric_block=True)
        if item["key"] in TAIL_MEAN_MODELS and evaluation in TAIL_MEAN_EVALUATIONS:
            return incompatibility(item, groups, tail_means=True)
        if item["key"] in MEDIAN_MODELS and evaluation in MEDIAN_EVALUATIONS:
            return incompatibility(item, groups, medians=True)
        if item["key"] in CONDITIONAL_MODELS and evaluation in CONDITIONAL_EVALUATIONS:
            return incompatibility(item, groups, conditionals=True)
        if item["key"] in CALENDAR_LEVEL_MODELS and evaluation in CALENDAR_LEVEL_EVALUATIONS:
            return incompatibility(item, groups, calendar_level=True)
        if item["key"] in AFFINE_CALENDAR_MODELS and evaluation in AFFINE_CALENDAR_EVALUATIONS:
            return incompatibility(item, groups, affine_calendar=True)
        if item["key"] == ADAPTIVE_BAYES_KEY and evaluation in ADAPTIVE_BAYES_EVALUATIONS:
            return incompatibility(item, groups, adaptive_bayes=True)
        if item["key"] in CALENDAR_MODELS and evaluation in CALENDAR_EVALUATIONS:
            return incompatibility(item, groups, calendar=True)
        if item["key"] in POINT_SEQUENCE_MODELS and evaluation in POINT_SEQUENCE_EVALUATIONS:
            return incompatibility(item, groups, point_sequences=True)
        if item["key"] in SEQUENCE_MODELS and evaluation in SEQUENCE_EVALUATIONS:
            return incompatibility(item, groups, sequences=True)
        if not groups and not self.evaluation_window:
            return None
        return incompatibility(item, groups)

    def dataset_changed(self):
        if self.evaluation_window and (not self.window_coverage
                                       or self.window_coverage["dataset"] != self.datasets.currentData()):
            self.window_note.setText("Preview the window for the selected dataset.")

    def set_window(self, window, coverage):
        self.evaluation_window, self.window_coverage = window, coverage
        self.window_note.setText(f"{coverage['matched_rows']:,} of {coverage['locked_holdout']:,} holdout rounds · "
                                 f"{coverage['missing_timestamps']:,} missing clocks" if coverage else "Entire locked holdout")
        self.selection_changed()

    def configure_window(self):
        if identifier := self.datasets.currentData():
            from .registry_window import WindowPicker

            WindowPicker(self, identifier).show()
        else:
            self.status.setText("Choose an immutable development dataset before configuring its window.")

    def create(self, queued):
        choices = self.selected()
        dataset = self.datasets.currentData()
        groups = self.feature_groups()
        evaluation = self.evaluation_version(choices, groups)
        try:
            reasons = [self.unavailable(item, groups, evaluation) for item in choices]
            if reasons and all(reasons):
                raise ValueError(" ".join(dict.fromkeys(reasons)))
            if dataset is None:
                raise ValueError("Choose an immutable development dataset.")
            if self.evaluation_window and (not self.window_coverage or self.window_coverage["dataset"] != dataset):
                raise ValueError("Preview the selected window on this immutable dataset before running it.")
            overrides = {key: self.parameter_overrides[key] for item in choices if
                         (key := formula_identity(item)) in self.parameter_overrides}
            config = Configuration(tuple((item["key"], item["version"]) for item in choices), self.threshold.value(),
                                   self.seed.value(), self.budget.value(), self.window_minutes.value(),
                                   self.recent_days.value(), overrides, evaluation, groups, self.evaluation_window)
            config.validate()
        except (TypeError, ValueError) as error:
            self.status.setText(str(error))
            return
        path = self.desktop.research
        name = "Formula Registry · " + ", ".join(item["name"] for item in choices)

        def make():
            identifier = experiments.create(path, name[:120], METHOD, dataset=dataset, config=config)
            if queued:
                experiments.request(path, identifier, "queued")
            return identifier

        self.submit(make, self.watch)

    def configure_parameters(self):
        selected = [item for item in self.selected() if capability(item) == "authored" and item["parameter_definitions"]]
        if not selected:
            self.status.setText("Use the evaluation settings for registered fits. Select an authored version to change declared coefficients.")
            return
        dialog = Qt.QDialog(self, windowTitle="Configure authored parameters")
        dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        form = Qt.QFormLayout(dialog)
        entries = {}
        for item in selected:
            key = formula_identity(item)
            entries[key] = {}
            for parameter in item["parameter_definitions"]:
                name = parameter["name"]
                value = self.parameter_overrides.get(key, {}).get(name, parameter["value"])
                field = number(parameter["minimum"], parameter["maximum"], value, decimals=10)
                label = f"{item['name']} v{item['version']} · {name}"
                field.setAccessibleName(label)
                form.addRow(label, field)
                entries[key][name] = field

        def apply():
            self.parameter_overrides.update({key: {name: field.value() for name, field in parameters.items()}
                                             for key, parameters in entries.items()})
            self.status.setText("Formula parameters configured for the next evaluation.")
            dialog.accept()

        actions = Qt.QHBoxLayout()
        self.button(actions, "Apply parameters", apply)
        self.button(actions, "Cancel", dialog.reject)
        form.addRow(actions)
        dialog.show()

    def watch(self, identifier):
        self.comparison_request += 1
        self.identifier = identifier
        self.archive = self.verification = self.compared = None
        self.fits.clear()
        fill(self.history, [])
        self.job_id.setText(identifier)
        self.poll()
        self.timer.start()

    def reopen(self):
        if identifier := self.job_id.text().strip():
            self.watch(identifier)
        else:
            self.status.setText("Enter a saved registry job ID.")

    def poll(self):
        if self.pending or self.closed or self.identifier is None:
            return
        identifier = self.identifier

        def read():
            archive = experiments.read(self.desktop.research, identifier)
            current = archive["experiment"]
            if current["method"] != METHOD:
                raise ValueError("Choose a Formula Registry evaluation job.")
            return archive, receipt(self.desktop.research, identifier) if current["state"] in ("verified", "rejected", "archived") else None

        def complete(result):
            self.pending = False
            if identifier != self.identifier:
                return
            self.archive, self.verification = result
            state = self.archive["experiment"]
            feature_groups = json.loads(state["config"]).get("feature_groups", ())
            for key, widget in self.features.items():
                with QtCore.QSignalBlocker(widget):
                    widget.setChecked(key in feature_groups)
            active = state["state"] in ACTIVE
            if not active:
                self.timer.stop()
            self.cancel_button.setEnabled(state["state"] in {"draft", "queued", "preparing", "running", "paused"})
            self.status.setText(f"{state['state'].title()} · {state['progress']:.0%} · {identifier}")
            if self.archive["result"]:
                findings = self.archive["result"]["calculation"]["findings"]
                if coverage := findings.get("evaluation_window"):
                    none = coverage["settings"]
                    self.set_window(none, coverage)
                groups = self.groups()
                replace_choices(self.domain, [(key.title(), key) for key in groups])
                self.refresh_results()

        def safely_read():
            try:
                return read(), None
            except (ValueError, OSError) as error:
                return None, str(error)

        def finish(result):
            value, error = result
            if error:
                self.pending = False
                self.timer.stop()
                self.status.setText(error)
            else:
                complete(value)

        self.pending = self.submit(safely_read, finish)

    def cancel(self):
        if identifier := self.identifier:
            self.submit(lambda: experiments.request(self.desktop.research, identifier, "cancelling"),
                        lambda _: self.timer.start())

    def groups(self):
        result = (self.archive or {}).get("result")
        return result["calculation"]["findings"]["comparisons"] if result else {}

    def refresh_results(self):
        kind = self.domain.currentData()
        group = self.groups().get(kind)
        if group is None:
            return
        self.comparison_request += 1
        requested = self.comparison_request
        unit, limit = self.unit.currentData(), self.limit.value()

        def display(data):
            if requested == self.comparison_request:
                self.display_comparison(group, data)

        self.submit(lambda: comparison(group, kind, unit, limit), display)

    def display_comparison(self, group, data):
        self.compared = data
        profiles = self.compared["profiles"]
        fill(self.summary, [(row["method"], row["formula_version"], self.stage(row),
                             profiles.get(row["id"], {}).get("matched_rows"),
                             profiles.get(row["id"], {}).get("mean_absolute_error"),
                             profiles.get(row["id"], {}).get("within_tolerance")) for row in group["candidates"]])
        self.page.setMaximum(max(1, (len(self.compared["rows"]) + 99) // 100))
        self.page.setValue(1)
        self.show_history()
        if self.summary.rowCount():
            self.summary.selectRow(0)
            self.show_fit()

    def stage(self, row):
        if not row.get("holdout"):
            return "Unavailable"
        fixed = row["live_key"].startswith(("user:", "discovery:")) or row.get("negative_control")
        fitted = "Fitted" if row.get("parameters") and not fixed else "Evaluated"
        if row["status"] in ("Rejected", "Invalid") or (self.verification and not self.verification["passed"]):
            return "Rejected"
        if self.verification and self.verification.get("passed"):
            return "Scientifically validated" if row["status"] == "Validated" else "Reproducible"
        return f"{fitted} · Evaluated" if fitted == "Fitted" else fitted

    def show_history(self):
        rows = (self.compared or {}).get("rows", ())
        start = (self.page.value() - 1) * 100
        fill(self.history, [[row[key] for key in ROW_COLUMNS] for row in rows[start:start + 100]])

    def show_fit(self):
        group = self.groups().get(self.domain.currentData())
        index = self.summary.currentRow()
        if group is None or not 0 <= index < len(group["candidates"]):
            return
        row = group["candidates"][index]
        summary = {key: row.get(key) for key in ("method", "formula_version", "expression", "parameters",
                                                "parameter_sha256", "reason", "training_inputs", "convergence",
                                                "feature_contract", "feature_groups", "source_result_sha256",
                                                "model_objective", "sequence_settings")}
        if predictive := row.get("holdout", {}).get("posterior_predictive"):
            summary["holdout_uncertainty"] = {key: predictive[key] for key in
                ("posterior_sha256", "calibration", "conditional_prior_sensitivity", "scope")}
        summary["verification"] = self.verification
        self.fits.setPlainText(json.dumps(summary, indent=2, ensure_ascii=False))

    def export_fit(self):
        from ..v4_reports import export

        if not (self.archive or {}).get("result"):
            self.status.setText("Complete an evaluation before exporting fitted evidence.")
            return
        if target := export_target(self, "Export fitted evidence", "registry-fitted-evidence.json", "JSON (*.json)"):
            identifier = self.identifier
            self.submit(lambda: export(self.desktop.research, identifier, target),
                        lambda _: self.status.setText("Fitted evidence exported."))

    def open_rankings(self):
        if self.archive is None or self.archive["result"] is None:
            self.status.setText("Complete an evaluation before opening the leaderboard.")
            return
        self.desktop.open_registry_rankings(identifier=self.identifier)
        self.dialog.hide()

    def open_comparison(self):
        domain = self.domain.currentData()
        group = self.groups().get(domain)
        if group is None:
            self.status.setText("Complete an evaluation before opening Formula Comparison.")
            return
        pairing = matched(group, domain)
        if not pairing[0]:
            self.status.setText("The selected formulas have no common scored rounds.")
            return
        window = self.desktop.window
        window.replay.load(dict(group, registry_job_id=self.identifier), pairing,
                           tolerance={"unit": self.unit.currentData(), "limit": self.limit.value()})
        window.open_page("Formula Comparison")
        self.dialog.hide()

    def open_lab(self):
        panel = self.desktop.window.research_panel
        result = (self.archive or {}).get("result") or {}
        findings = result.get("calculation", {}).get("findings", {})
        replay = findings.get("formula_lab")
        if replay and "multiplier" in self.groups():
            view = panel.adaptive if replay["configuration"]["adaptive"] else panel.formulas
            view.render(dict(self.groups()["multiplier"], **replay))
        elif result.get("calculation", {}).get("version") in VERSIONED_EVALUATIONS and "multiplier" in self.groups():
            view = panel.formulas
            view.render(dict(self.groups()["multiplier"], version=result["calculation"]["version"],
                             message="Archived Formula Registry point evaluation.", registry_job_id=self.identifier))
        else:
            view = panel.formulas
            view.target.setValue(self.threshold.value())
            view.seed.setValue(self.seed.value())
            view.seconds.setValue(self.budget.value())
        if "probability" in self.groups() and self.domain.currentData() == "probability":
            if benchmark := findings.get("benchmark"):
                panel.render(dict(benchmark, id=self.identifier, status="completed", version=BENCHMARK_VERSION,
                                  seconds=result["elapsed_seconds"], configuration=result["configuration"],
                                  dataset=self.groups()["probability"]["dataset"]))
            panel.tabs.setCurrentIndex(0)
        else:
            panel.tabs.setCurrentWidget(view)
        self.desktop.window.open_page("Research Lab")
        self.dialog.hide()

    def open_manager(self):
        manager = self.desktop.experiments
        self.desktop.window.open_page("Experiment Manager")
        if self.identifier:
            manager.submit(lambda: experiments.read(self.desktop.research, self.identifier), manager.result)
        self.dialog.hide()

    def open_science(self):
        if not self.identifier or not (self.archive or {}).get("result"):
            self.status.setText("Complete an evaluation before scientific verification.")
            return
        science = self.desktop.science
        identifier = self.identifier

        def select(rows):
            replace_choices(science.job, [(row["name"], row["id"]) for row in rows
                                          if row["state"] in ("completed", "verified", "rejected", "archived")])
            science.job.setCurrentIndex(science.job.findData(identifier))

        self.desktop.window.open_page("Scientific Verification")
        science.submit(lambda: experiments.jobs(self.desktop.research), select)
        self.dialog.hide()

    def export(self):
        if not self.compared or not self.archive:
            self.status.setText("Complete and compare an evaluation before exporting.")
            return
        target = export_target(self, "Export matched Formula Registry results", "registry-results.json",
                               "JSON (*.json);;CSV (*.csv)")
        if target:
            group = self.groups()[self.compared["domain"]]
            data = dict(self.compared, job_id=self.identifier, result_sha256=self.archive["result_sha256"],
                        dataset=group["dataset"], configuration=self.archive["result"]["configuration"],
                        formulas=[{k: v for k, v in row.items() if k != "holdout"} for row in group["candidates"]],
                        verification=self.verification)
            self.submit(lambda: write_data(target, data, columns=ROW_COLUMNS,
                                           rows=([row[key] for key in ROW_COLUMNS] for row in data["rows"])),
                        lambda _: self.status.setText("Matched registry results exported."))
