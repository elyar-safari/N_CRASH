"""Experiment Manager and Scientific Verification workspace controls."""

import json

from PySide6 import QtCore, QtGui, QtWidgets as Qt

from .. import experiments
from ..istanbul import istanbul
from ..automatic_discovery import METHOD as DISCOVERY_METHOD
from ..v4_math import METHODS, SIMULATION_METHODS
from ..temporal_research import METHOD as TEMPORAL_RESEARCH
from ..extreme_values import METHOD as EXTREME_VALUES
from ..historical_coverage import METHOD as HISTORICAL_COVERAGE
from ..historical_coverage import GRID_DRAWS, GRID_DEFAULT_SIZE, GRID_LENGTHS, GRID_SEED, GRID_VERSION
from ..historical_regimes import BLOCKS as REGIME_BLOCKS, METHOD as REGIME_METHOD, MINIMUM as REGIME_MINIMUM
from ..hierarchical_bayes_sampling import METHOD as HIERARCHY_SAMPLING
from ..recurrence_study import METHOD as RECURRENCE
from ..parametric_copula import METHOD as PARAMETRIC_COPULA
from ..observation_likelihood import METHOD as OBSERVATION_LIKELIHOOD, SELECTION_METHOD
from ..registry_eval import METHOD as REGISTRY_METHOD
from ..tail_uncertainty import METHOD as TAIL_UNCERTAINTY
from ..temporal_ablation import METHOD as TEMPORAL_ABLATION
from ..v4_reports import compare, export
from ..research_data import microseconds
from ..research_statistics import randomness_limitations
from ..v4_diagnostics import chronological_diagnostics, supplementary_references
from ..sequence_references import chronological_change_references, chronological_spectral_references
from ..stationarity_references import stationarity_references
from ..research_control import check_cancelled
from ..v4_verification import receipt, reference_checks, verification_summary, verify
from ..v4_visuals import (HISTORICAL_SERIES, archived_inputs, calendar_pages, history_series, render_diagnostic,
                         saved_series)
from .components import TableRows, table
from .v4_data import dataset_choices, qualification_lines
from .v4_widgets import Panel, Plot, choice, export_target, fill, number, replace_choices, textbox
from ..datasets import list_datasets


def job_choices(rows):
    return [(f"{row['name']} · {row['state']}", row["id"]) for row in rows]


class DiagnosticImage(Qt.QLabel):
    """Fit the saved chart to the space allocated by the results layout."""

    def __init__(self):
        super().__init__()
        self.original = None
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(Qt.QSizePolicy.Policy.Ignored, Qt.QSizePolicy.Policy.Ignored)
        self.setMinimumHeight(138)
        self.setMaximumHeight(300)
        self.setAccessibleName("Experiment diagnostic plot")

    def setPixmap(self, pixmap):
        self.original = pixmap
        self.fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def fit(self):
        if self.original is not None and not self.contentsRect().isEmpty():
            target = self.contentsRect().size()
            scaled = self.original.scaled(target, QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                                          QtCore.Qt.TransformationMode.SmoothTransformation)
            super().setPixmap(scaled)


class ExperimentManager(Panel):
    def __init__(self, desktop):
        super().__init__(desktop, "Schedule offline research on exact datasets or seeded synthetic controls.",
                         result_tab="Queue and results")
        self.method = choice([(item.title, key) for key, item in METHODS.items()
                              if key not in (REGISTRY_METHOD, DISCOVERY_METHOD, TEMPORAL_RESEARCH)])
        self.method.currentIndexChanged.connect(self.method_changed)
        self.dataset = choice((("Synthetic control", None),))
        self.control = choice([(name.title(), name) for name in experiments.SYNTHETIC])
        self.name = textbox("Study title")
        self.objective = textbox("Question or property to verify")
        self.objective.setMaxLength(480)
        self.thread_limit = choice((("Use active resource profile", None), ("One numerical thread", 1),
                                    ("Up to two numerical threads", 2), ("Up to four numerical threads", 4),
                                    ("Up to six numerical threads", 6)))
        self.seed = number(0, 2**31 - 1, 42)
        self.draws = number(20, 1999, 199)
        self.threshold = number(1.01, 10000000., 2., decimals=2)
        self.block_size = number(8, 4096, 32)
        self.regime_block = choice(tuple((str(size), size) for size in REGIME_BLOCKS))
        self.regime_windows = tuple(textbox("2026-11-26T14:30:00+03:00") for _ in range(4))
        self.regime_guidance = Qt.QLabel(
            "Choose two chronological development windows. Results separate descriptive differences, conditional inference, "
            "and exploratory change-point alarms. The Bayesian alarm can fire in stationary skewed or heavy-tailed data.",
            wordWrap=True)
        self.coverage_grid = Qt.QCheckBox("Use preregistered grid (8, 16, 32, 64 rounds)")
        self.coverage_grid.setToolTip("199 draws per block length with seed 42.")
        self.coverage_grid.toggled.connect(self.method_changed)
        self.block_size.setToolTip("Complete consecutive blocks of observed rounds. A GEV fit requires at least 20 blocks.")
        self.schedule = textbox("Now, or ISO-8601 with UTC offset")
        self.options = textbox('Optional JSON, e.g. {"prior":[2,4],"synthetic_count":2048}')
        for title, widget in (("Title", self.name), ("Research objective", self.objective),
                              ("Research method", self.method), ("Dataset", self.dataset),
                              ("Synthetic generating process", self.control), ("Seed", self.seed), ("Draws", self.draws),
                              ("Threshold (×)", self.threshold), ("Observed rounds per block", self.block_size),
                              ("", self.coverage_grid),
                              ("Matched block length (rounds)", self.regime_block),
                              *zip(("Reference from", "Reference end (exclusive)", "Comparison from",
                                    "Comparison end (exclusive)"), self.regime_windows),
                              ("", self.regime_guidance), ("Scheduled time", self.schedule),
                              ("Numerical thread ceiling", self.thread_limit),
                              ("Advanced configuration", self.options)):
            self.form.addRow(title, widget)
        self.form.setRowVisible(self.block_size, False)
        self.form.setRowVisible(self.coverage_grid, False)
        for field in (self.regime_block, *self.regime_windows, self.regime_guidance):
            self.form.setRowVisible(field, False)
        self.button("Configure historical regime comparison", self.configure_regime)
        self.button("Create draft", self.create)
        self.button("Review draft", self.review_draft)
        self.button("Create and queue", lambda: self.create(queue=True))
        self.button("Refresh", self.refresh)
        self.controls.addStretch()
        actions = Qt.QHBoxLayout()
        self.results.addLayout(actions)
        for label, state in (("Queue / Resume", "queued"), ("Pause", "paused"),
                             ("Cancel", "cancelling"), ("Archive", "archived")):
            self.button(label, lambda checked=False, target=state: self.request(target), actions)
        self.button("Open result", self.open, actions)
        self.button("Compare selected", self.compare, actions)
        self.button("Export report", self.export, actions)
        self.queue = table(("Experiment", "Method", "State", "Complete", "Scheduled (Istanbul)", "Activity"))
        self.queue.setSelectionMode(Qt.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.queue.setMinimumHeight(185)
        self.queue.doubleClicked.connect(lambda: self.open())
        self.results.addWidget(self.queue)
        self.regime_review = Qt.QWidget()
        regime_actions = Qt.QHBoxLayout(self.regime_review)
        regime_actions.setContentsMargins(0, 0, 0, 0)
        self.button("Distribution comparison", lambda: self.show_regime_chart("regime-distributions"), regime_actions)
        self.button("Istanbul timeline", lambda: self.show_regime_chart("regime-timeline"), regime_actions)
        self.button("Scientific Verification", self.open_regime_verification, regime_actions)
        self.regime_ai = self.button("Review verified aggregate with Codex", self.open_regime_ai, regime_actions)
        self.regime_review.hide()
        self.results.addWidget(self.regime_review)
        self.regime_warning = Qt.QLabel(wordWrap=True)
        self.regime_warning.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.regime_warning.hide()
        self.results.addWidget(self.regime_warning)
        self.chart = Plot("Experiment result")
        self.chart.setMinimumHeight(290)
        self.chart.hide()
        self.plot_kind = choice((("Saved result", None), ("Multiplier histogram", "histogram"),
                                 ("Empirical cumulative distribution", "ecdf"), ("Normal Q–Q plot", "quantile"),
                                 ("Box plot", "box"), ("Violin plot", "violin"), ("Lag correlation matrix", "correlation"),
                                 ("Rolling quantiles", "rolling"), ("Historical calendar heatmap", "calendar"),
                                 ("Posterior diagnostic", "posterior"), ("Uncertainty intervals", "uncertainty"),
                                 ("Hierarchical predictive intervals", "hierarchical-uncertainty"),
                                 ("Threshold mean excess", "mean-excess"),
                                 ("Spectral windows", "spectrum"), ("Experiment state history", "progress"),
                                 ("Regime distribution comparison", "regime-distributions"),
                                 ("Regime timeline (Istanbul)", "regime-timeline")))
        self.plot_kind.setAccessibleName("Experiment visualization")
        self.plot_kind.currentIndexChanged.connect(self.draw_result)
        self.window_size = number(2, 500, 30)
        self.calendar_page = number(1, 1, 1)
        self.window_label = Qt.QLabel("Trailing observations")
        self.calendar_label = Qt.QLabel("Calendar page (latest first)")
        self.window_label.setBuddy(self.window_size)
        self.calendar_label.setBuddy(self.calendar_page)
        self.window_size.setAccessibleName("Trailing observations")
        self.calendar_page.setAccessibleName("Calendar page")
        self.window_size.editingFinished.connect(self.draw_result)
        self.calendar_page.editingFinished.connect(self.draw_result)
        options = Qt.QHBoxLayout()
        options.addWidget(self.plot_kind, 1)
        for widget in (self.window_label, self.window_size, self.calendar_label, self.calendar_page):
            options.addWidget(widget)
            widget.hide()
        self.regime_evidence = self.button("Collection quality and evidence", self.open_regime_evidence, options)
        self.regime_evidence.hide()
        self.button("Chronological diagnostics", self.diagnostics, options)
        self.results.addLayout(options)
        self.diagnostic = DiagnosticImage()
        self.diagnostic.hide()
        self.results.addWidget(self.chart)
        self.results.addWidget(self.diagnostic, 2)
        self.open_archive = None
        self.output.setMinimumHeight(126)
        self.results.addWidget(self.output, 1)
        self.rows = []
        self.tabs.currentChanged.connect(self.position_status)
        self.position_status(self.tabs.currentIndex())

    def position_status(self, index):
        if index == 0:
            self.controls.insertWidget(self.controls.indexOf(self.actions) + 1, self.status)
        else:
            self.results.insertWidget(0, self.status)

    def method_changed(self):
        key = self.method.currentData()
        simulation = key in SIMULATION_METHODS
        coverage = key == HISTORICAL_COVERAGE
        regime = key == REGIME_METHOD
        grid = coverage and self.coverage_grid.isChecked()
        instrument = key in (OBSERVATION_LIKELIHOOD, SELECTION_METHOD)
        synthetic_only = simulation or instrument or key == HIERARCHY_SAMPLING
        if synthetic_only:
            self.dataset.setCurrentIndex(0)
        self.dataset.setEnabled(not synthetic_only)
        self.dataset.setItemText(0, "Select an immutable development dataset" if key in (HISTORICAL_COVERAGE, TAIL_UNCERTAINTY, REGIME_METHOD) else "Synthetic control")
        self.control.setEnabled(not synthetic_only and key not in (TEMPORAL_ABLATION, HISTORICAL_COVERAGE,
                                                                   TAIL_UNCERTAINTY, PARAMETRIC_COPULA, RECURRENCE, REGIME_METHOD))
        self.form.setRowVisible(self.threshold, not (coverage or instrument or key in (HIERARCHY_SAMPLING, PARAMETRIC_COPULA, RECURRENCE)))
        self.form.setRowVisible(self.block_size, key in (EXTREME_VALUES, HISTORICAL_COVERAGE, TAIL_UNCERTAINTY, PARAMETRIC_COPULA, RECURRENCE) and not grid)
        self.form.setRowVisible(self.coverage_grid, coverage)
        for field in (self.regime_block, *self.regime_windows, self.regime_guidance):
            self.form.setRowVisible(field, regime)
        for control in (self.seed, self.draws):
            self.form.setRowVisible(control, not grid and (control is self.seed or not instrument))
        tooltip = ("Non-circular held-out blocks within a capture session."
                   if coverage or key == PARAMETRIC_COPULA else "Complete consecutive blocks of observed rounds. A GEV fit requires at least 20 blocks.")
        self.form.labelForField(self.block_size).setText("Seasonal period (rounds)" if key == RECURRENCE else "Observed rounds per block")
        self.block_size.setToolTip("Specify 8–128 rounds per seasonal cycle." if key == RECURRENCE else tooltip)

    def refresh(self):
        self.submit(lambda: (experiments.jobs(self.desktop.research), list_datasets(self.desktop.research)), self.display)

    def configure_regime(self):
        self.tabs.setCurrentIndex(0)
        self.method.setCurrentIndex(self.method.findData(REGIME_METHOD))
        self.dataset.setFocus()

    def configure_historical(self, method, dataset):
        self.tabs.setCurrentIndex(0)
        self.method.setCurrentIndex(self.method.findData(method))

        def display(datasets):
            if self.method.currentData() == method:
                replace_choices(self.dataset, [("Select an immutable development dataset", None), *dataset_choices(datasets)])
                self.dataset.setCurrentIndex(self.dataset.findData(dataset))

        self.submit(lambda: list_datasets(self.desktop.research), display)

    def display(self, data):
        rows, datasets = data
        selected = set(self.selected())
        if rows != self.rows:
            self.rows = rows
            fill(self.queue, [(r["name"], METHODS[r["method"]].title, r["state"],
                               None if r["method"] == DISCOVERY_METHOD else f"{r['progress']:.0%}",
                               str(istanbul(r["scheduled"])), r["detail"]) for r in rows])
            flags = QtCore.QItemSelectionModel.SelectionFlag.Select | QtCore.QItemSelectionModel.SelectionFlag.Rows
            for index, row in enumerate(rows):
                if row["id"] in selected:
                    self.queue.selectionModel().select(self.queue.model().index(index, 0), flags)
        placeholder = ("Select an immutable development dataset" if self.method.currentData() in (HISTORICAL_COVERAGE, TAIL_UNCERTAINTY, REGIME_METHOD)
                       else "Synthetic control")
        replace_choices(self.dataset, [(placeholder, None), *dataset_choices(datasets)])

    def selected(self):
        return [self.rows[index.row()]["id"] for index in self.queue.selectionModel().selectedRows()
                if index.row() < len(self.rows)]

    def current(self):
        selected = self.selected()
        if len(selected) != 1:
            self.status.setText("Select one experiment.")
            return None
        return selected[0]

    def draft_options(self):
        try:
            extra = json.loads(self.options.text()) if self.options.text().strip() else {}
            if not isinstance(extra, dict) or extra.keys() - {"size", "prior", "synthetic_count"}:
                raise ValueError("Advanced configuration accepts size, prior and synthetic_count.")
            method = self.method.currentData()
            grid = method == HISTORICAL_COVERAGE and self.coverage_grid.isChecked()
            if method in (EXTREME_VALUES, HISTORICAL_COVERAGE, TAIL_UNCERTAINTY, PARAMETRIC_COPULA, RECURRENCE):
                if "size" in extra:
                    raise ValueError("Set the block size with Observed rounds per block.")
                extra["size"] = GRID_DEFAULT_SIZE if grid else self.block_size.value()
            if method == REGIME_METHOD:
                if extra:
                    raise ValueError("Use the visible window, threshold, block and resampling controls for this method.")
                a, b, c, d = (field.text().strip() for field in self.regime_windows)
                extra.update(size=self.regime_block.currentData(), regime_windows=((a, b), (c, d)))
            settings = experiments.Configuration(seed=GRID_SEED if grid else self.seed.value(),
                                                draws=GRID_DRAWS if grid else self.draws.value(),
                                                threshold=self.threshold.value(), synthetic=self.control.currentData(),
                                                objective=self.objective.text().strip(),
                                                numerical_threads=self.thread_limit.currentData(),
                                                coverage_grid_version=GRID_VERSION if grid else None,
                                                **extra)
        except (TypeError, ValueError) as error:
            self.status.setText(str(error))
            return
        path, method, dataset = self.desktop.research, self.method.currentData(), self.dataset.currentData()
        name, stamp = self.name.text().strip(), self.schedule.text().strip() or None
        return (path, name, method), dict(dataset=dataset, config=settings, scheduled=stamp)

    def review_draft(self):
        if draft := self.draft_options():
            arguments, options = draft

            def inspect():
                report = experiments.validate_draft(*arguments, **options)
                if arguments[2] == REGIME_METHOD:
                    from ..research_coordinator import design_preview

                    report["collection_design"] = design_preview(arguments[0], options["dataset"], options["config"])
                return report

            self.submit(inspect, lambda report: self.show_draft(draft, report))

    def show_draft(self, draft, report):
        dialog = Qt.QDialog(self, windowTitle="Review experiment draft")
        dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setMinimumWidth(480)
        layout = Qt.QVBoxLayout(dialog)
        summary = Qt.QFormLayout()
        cohort = report["cohort"]
        scope = (f"{cohort['rounds']:,} rounds · {cohort['id'][:12]}" if "id" in cohort else
                 f"Synthetic control · {cohort['control']}")
        for title, value in (("Title", report["name"]), ("Method", report["method"]), ("Cohort", scope),
                             ("Assumptions", report["assumption"]),
                             ("Scheduled (Istanbul)", str(istanbul(report["scheduled"]))),
                             ("Research objective", report["objective"] or "Optional")):
            text = Qt.QLabel(value, wordWrap=True)
            text.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            summary.addRow(title, text)
        if draft[0][2] == EXTREME_VALUES:
            summary.addRow("Strict threshold (×)", Qt.QLabel(f"{draft[1]['config'].threshold:g}"))
        if draft[0][2] == REGIME_METHOD:
            for label, bounds in zip(("Reference window", "Comparison window"), cohort["windows"]):
                start, end = map(istanbul, bounds)
                summary.addRow(label, Qt.QLabel(f"{start} → {end} (exclusive)", wordWrap=True))
            config = draft[1]["config"]
            summary.addRow("Matched block length", Qt.QLabel(str(config.size)))
            summary.addRow("Tail threshold and draws", Qt.QLabel(f">{config.threshold:g}× · {config.draws} draws"))
            design = report["collection_design"]
            status = design["status"].replace("_", " ").capitalize()
            counts = " / ".join(map(str, design["window_counts"]))
            text = f"{status} · {counts} completed · {design['complete_block_pairs']} pairs. " + " ".join(design["reasons"])
            summary.addRow("Collection design", Qt.QLabel(text, wordWrap=True))
        if draft[0][2] in (EXTREME_VALUES, HISTORICAL_COVERAGE, TAIL_UNCERTAINTY, PARAMETRIC_COPULA):
            config = draft[1]["config"]
            if config.coverage_grid_version:
                summary.addRow("Registered block lengths", Qt.QLabel(", ".join(map(str, GRID_LENGTHS))))
                summary.addRow("Draws per length", Qt.QLabel(str(config.draws)))
                summary.addRow("Seed", Qt.QLabel(str(config.seed)))
            else:
                summary.addRow("Observed rounds per block", Qt.QLabel(str(config.size)))
        layout.addLayout(summary)
        actions = Qt.QDialogButtonBox(Qt.QDialogButtonBox.StandardButton.Cancel)
        actions.rejected.connect(dialog.reject)
        for label, queue in (("Save reviewed draft", False), ("Queue reviewed experiment", True)):
            button = actions.addButton(label, Qt.QDialogButtonBox.ButtonRole.AcceptRole)
            def confirmed(checked=False, enqueue=queue):
                arguments, options = draft
                dialog.accept()
                self.create(queue=enqueue, draft=(arguments, dict(options, scheduled=report["scheduled"])))
            button.clicked.connect(confirmed)
        layout.addWidget(actions)
        dialog.open()

    def create(self, queue=False, *, draft=None):
        draft = draft or self.draft_options()
        if not draft:
            return
        arguments, options = draft
        path = arguments[0]

        def create():
            identifier = experiments.create(*arguments, **options)
            if queue:
                experiments.request(path, identifier, "queued")
            return identifier

        def saved(identifier):
            self.refresh()
            self.tabs.setCurrentIndex(1)
            self.status.setText(f"{'Queued' if queue else 'Saved'} experiment {identifier[:12]}")

        self.submit(create, saved)

    def request(self, state):
        if identifier := self.current():
            self.submit(lambda: experiments.request(self.desktop.research, identifier, state), lambda _: self.refresh())

    def open(self):
        if identifier := self.current():
            self.open_study(identifier)

    def open_study(self, identifier):
        def load():
            archive = experiments.read(self.desktop.research, identifier)
            if archive["experiment"]["method"] == REGIME_METHOD and archive["result"]:
                archive["regime_verification"] = receipt(self.desktop.research, identifier)
            return archive

        self.tabs.setCurrentIndex(1)
        for index, row in enumerate(self.rows):
            if row["id"] == identifier:
                self.queue.selectRow(index)
                break
        self.submit(load, self.result)

    def result(self, archive):
        self.open_archive = archive
        payload = archive["result"]
        regime = bool(payload and payload["calculation"]["method"] == REGIME_METHOD)
        self.regime_review.setVisible(regime)
        self.regime_warning.setVisible(regime)
        self.regime_evidence.setVisible(regime)
        if regime:
            verified = archive.get("regime_verification") or {}
            evidence = payload["calculation"]["findings"]
            sufficient = all(window["count"] >= REGIME_MINIMUM for window in evidence["windows"])
            ready = (sufficient and verified.get("passed")
                     and verified.get("result_sha256") == archive["result_sha256"])
            self.regime_ai.setEnabled(bool(ready))
            self.regime_ai.setToolTip("Open the frozen aggregate and related archived interpretations." if ready else
                                     "Verify the report and reopen it. Both windows need at least 64 observations.")
            if self.plot_kind.currentData() not in (None, "regime-distributions", "regime-timeline"):
                self.plot_kind.setCurrentIndex(0)
        self.calendar_page.setValue(1)
        if payload is None:
            self.report({"state": archive["experiment"]["state"], "events": archive["events"]})
        else:
            recorded_dates = payload["dataset"].get("date_range")
            pages = (calendar_pages(istanbul(recorded_dates["first_start"]).date(),
                                    istanbul(recorded_dates["last_start"]).date()) if recorded_dates else 1)
            self.calendar_page.setMaximum(pages)
            self.window_size.setMaximum(max(2, min(500, payload["dataset"].get("count",
                                                                             payload["dataset"].get("rounds", 0)))))
            calculation = payload["calculation"]
            view = {"result_sha256": archive["result_sha256"], "dataset": payload["dataset"],
                    "configuration": payload["configuration"], "calculation": calculation,
                    "events": archive["events"]}
            if calculation["method"] == "randomness":
                view["test_assumptions"] = randomness_limitations(calculation["findings"])
            if calculation["method"] == REGIME_METHOD:
                view["research_resources"] = dict(elapsed_seconds=payload["elapsed_seconds"], **payload["resource_allocation"])
            self.report(view)
        self.draw_result()

    def show_regime_chart(self, kind):
        self.plot_kind.setCurrentIndex(self.plot_kind.findData(kind))

    def open_regime_verification(self):
        identifier = self.open_archive["experiment"]["id"]
        self.desktop.window.open_page("Scientific Verification")
        self.desktop.science.refresh(selected=identifier)

    def open_regime_ai(self):
        from .v4_ai_research import open_center

        open_center(self.desktop, historical_experiment=self.open_archive["experiment"]["id"])

    def open_regime_evidence(self):
        from ..dataset_qualification import qualify
        from .. import ai_research
        from ..regime_quality import collection_evidence

        archive = self.open_archive
        if not archive or archive["experiment"]["method"] != REGIME_METHOD or archive["result"] is None:
            self.status.setText("Open an archived historical regime comparison.")
            return

        def load():
            evidence = collection_evidence(self.desktop.research, archive)
            path = self.desktop.home / "ai-research.sqlite3"
            identifier = ai_research.latest_historical_review(path, archive["experiment"]["id"]) if path.is_file() else None
            related = ai_research.read(path, identifier) if identifier else None
            job = archive["experiment"]
            return evidence, related, qualify(self.desktop.research, job["dataset"], comparison=job["id"])

        def display(value):
            if self.open_archive is archive:
                self.show_regime_evidence(archive, *value)

        self.submit(load, display)

    def show_regime_evidence(self, archive, evidence, related, qualification):
        from ..regime_quality import VALIDATED_BAYESIAN_NULL_ALARMS

        def text_tab(title, lines):
            box = Qt.QPlainTextEdit(readOnly=True)
            box.setPlainText("\n".join(lines))
            tabs.addTab(box, title)

        def stamp(value):
            return istanbul(value).strftime("%Y-%m-%d %H:%M:%S %z")

        dialog = Qt.QDialog(self)
        dialog.setObjectName("regimeEvidenceDialog")
        dialog.setWindowTitle("Historical regime evidence")
        dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowModality(QtCore.Qt.WindowModality.WindowModal)
        dialog.resize(825, 650)
        layout = Qt.QVBoxLayout(dialog)
        tabs = Qt.QTabWidget()
        layout.addWidget(tabs)

        inference = evidence["inference"]
        pairs = " · ".join(f"{length} rounds: {count}" for length, count in evidence["matched_complete_pairs"].items())
        lines = [inference["reason"], "",
                 f"Matched complete pairs by block size · {pairs}",
                 f"Shared capture sessions · {evidence['shared_sessions']}",
                 "Blocks require uninterrupted observations in the same session on both sides of the comparison.",
                 "Provider identifier gaps describe the retained stream. Historical missing-round counts are unknown."]
        for label, window in zip(("Reference window", "Comparison window"), evidence["windows"], strict=True):
            lines.extend(("", label, f"{stamp(window['start'])} to {stamp(window['end_exclusive'])} (exclusive)",
                          f"{window['count']:,} retained · {window['unfinished_at_window_end']} unavailable at window end · "
                          f"Longest uninterrupted run {window['longest_run']}",
                          f"Identifier discontinuities {window['identifier_discontinuities']} · "
                          f"Long or overlapping intervals {window['long_or_overlapping_intervals']}",
                          f"Repeated retained identities {window['repeated_retained_identities']} · "
                          f"Invalid retained chronology {window['invalid_retained_chronology']}"))
            if window["median_receipt_lag_seconds"] is not None:
                lines.append(f"Receipt lag median {window['median_receipt_lag_seconds']:.3f} s · "
                             f"Maximum {window['maximum_receipt_lag_seconds']:.3f} s")
            lines.extend(f"Session {item['session']} · {item['count']:,} rounds · First start "
                         f"{stamp(item['observed_first_start'])} · Last receipt {stamp(item['observed_last_receipt'])}"
                         for item in window["sessions"])
        counts = evidence["cohort_quality"]
        exclusions = evidence["cohort_exclusions"]
        lines.extend(("", "Entire frozen development cohort",
                      f"{evidence['dataset_count']:,} eligible observations · Exclusive cutoff {stamp(evidence['cutoff'])}",
                      "\n".join(f"{key.capitalize()} · {value:,}" for key, value in counts.items()),
                      "Recorded exclusion reasons across the cohort",
                      *(f"{key.replace('_', ' ').capitalize()} · {value:,}" for key, value in exclusions.items())))
        text_tab("Collection quality", lines)

        findings = archive["result"]["calculation"]["findings"]
        detector_lines = ["Change-point alarms are exploratory. The Bayesian alarm is sensitive to skew, heavy tails and dependence.",
                          "", "Bayesian null-window alarms in the previous V4.2 validation",
                          *(f"{family} · {hits}/192" for family, hits in VALIDATED_BAYESIAN_NULL_ALARMS.items()),
                          "The rejected calibration reported 0/768 null rejections and 0/768 planted detections.",
                          "", "Saved detector evidence for these two windows"]
        change = findings["change_points"]
        if change["status"] == "unavailable":
            detector_lines.append(change["reason"])
        else:
            detector_lines.extend(f"{key.upper() if key != 'bayesian' else 'Bayesian'} · {item['count']} alarms"
                                  for key, item in change["detectors"].items())
            detector_lines.append(f"PELT · {change['pelt']}")
        detector_lines.extend(("", evidence["assumptions"],
                               "Repeated window selection and block-size comparisons are outside the registered Holm family."))
        text_tab("Detector reliability", detector_lines)

        verified = archive.get("regime_verification") or {}
        current = verified.get("result_sha256") == archive["result_sha256"]
        measured = "Independently reconstructed" if current and verified.get("passed") else "No passing independent receipt available"
        reference_lines = ["Descriptive measurements", measured, f"Result SHA-256 · {archive['result_sha256']}",
                           f"Frozen dataset SHA-256 · {evidence['dataset_sha256']}",
                           "", "Conditional statistical inference", inference["reason"],
                           "", "Synthetic mathematical references",
                           "These check declared calculations under synthetic conditions. Historical exchangeability remains an assumption.",
                           "", "Archived AI research"]
        if related:
            reference_lines.append(f"Research session · {related['id']}")
            for item in related["reports"]:
                state = item["verification"]["status"]
                reference_lines.append("Unsupported claim rejected." if state == "rejected" else
                                       "Provider explanation archived. Its statistical hypotheses remain untested.")
        else:
            reference_lines.append("No interpretation is archived for this study.")
        reference_lines.append("Provider execution and archive integrity verify the research record. Scientific verification requires separate evidence.")
        text_tab("Verification and AI", reference_lines)
        text_tab("Dataset qualification", qualification_lines(qualification))

        actions = Qt.QDialogButtonBox(Qt.QDialogButtonBox.StandardButton.Close)
        actions.rejected.connect(dialog.close)
        layout.addWidget(actions)
        dialog.show()

    def draw_result(self):
        archive = self.open_archive
        payload = archive["result"] if archive else None
        kind = self.plot_kind.currentData()
        window, page = self.window_size.value(), self.calendar_page.value()
        for widget in (self.window_label, self.window_size):
            widget.setVisible(kind == "rolling")
        for widget in (self.calendar_label, self.calendar_page):
            widget.setVisible(kind == "calendar")
        self.diagnostic.hide()
        self.chart.hide()
        self.chart.setToolTip("")
        if archive and kind == "progress":
            events = archive["events"]
            beginning = microseconds(events[0]["created"])
            if (archive["experiment"]["method"] != DISCOVERY_METHOD
                    and (progress := archive.get("progress_history"))):
                stamps = [(microseconds(item["created"]) - beginning) / 1_000_000 for item in progress]
                self.chart.draw([("Recorded progress", stamps, [100 * item["fraction"] for item in progress])],
                                "Seconds since draft", "Percent complete")
                self.chart.show()
                caption = f"{len(progress)} archived progress samples · {events[-1]['new_state']}"
                self.chart.setToolTip(caption)
                self.status.setText(caption)
                return
            stamps = [(microseconds(event["created"]) - beginning) / 1_000_000 for event in events]
            states = list(dict.fromkeys(event["new_state"] for event in events))
            positions = [states.index(event["new_state"]) + 1 for event in events]
            self.chart.draw([("State transitions", stamps, positions)], "Seconds since draft",
                             "Recorded state index")
            self.chart.show()
            caption = " · ".join(f"{index}. {label}" for index, label in enumerate(states, 1))
            self.chart.setToolTip(caption)
            self.status.setText(caption)
            return
        if payload is None:
            self.chart.draw([], "", "")
            if kind is not None:
                self.status.setText("Open an archived result for this visualization.")
            return
        result = payload["calculation"]
        if result["method"] == REGIME_METHOD:
            self.draw_regime(result["findings"], kind)
            return
        if kind in ("regime-distributions", "regime-timeline"):
            self.status.setText("Open a historical regime comparison from the experiment archive.")
            return
        new_study = result["method"] in (OBSERVATION_LIKELIHOOD, SELECTION_METHOD, HIERARCHY_SAMPLING, PARAMETRIC_COPULA, RECURRENCE)
        interval_plot = kind == "uncertainty" and result["method"] in (HIERARCHY_SAMPLING, PARAMETRIC_COPULA)
        if new_study and kind is not None and not interval_plot:
            self.status.setText("Choose Saved result for this study's registered output.")
            return
        if kind is None and result["method"] == PARAMETRIC_COPULA:
            curves = [(f"{case} · {name}", [row["q"] for row in model["finite_upper_tail"]],
                       [row["p_y_gt_q_given_x_gt_q"] for row in model["finite_upper_tail"]])
                      for case, item in result["findings"].items()
                      for name, model in item.get("models", {}).items()]
            self.chart.draw(curves, "Marginal quantile", "Conditional upper-tail probability")
            self.chart.setVisible(bool(curves))
            return
        if kind is None and result["method"] == HIERARCHY_SAMPLING:
            curves = [(f"{case} · {prior}", range(1, len(item["groups"])+1),
                       [group["posterior_mean"] for group in item["groups"]])
                      for case, priors in result["findings"]["cases"].items() for prior, item in priors.items()]
            self.chart.draw(curves, "Synthetic group", "Posterior mean probability")
            self.chart.setVisible(bool(curves))
            return
        if kind is not None:
            self.chart.draw([], "", "")

            def current():
                return (self.open_archive is archive and self.plot_kind.currentData() == kind
                        and self.window_size.value() == window and self.calendar_page.value() == page)

            if kind in HISTORICAL_SERIES:
                def display_series(rendered):
                    if current():
                        curves, x_label, y_label, caption = rendered
                        self.chart.draw(curves, x_label, y_label)
                        self.chart.setVisible(bool(self.chart.figure.series()))
                        self.chart.setToolTip(caption)
                        self.status.setText(caption)

                self.submit(lambda: history_series(self.desktop.research, archive, kind, window), display_series)
                return

            def display(rendered):
                if not current():
                    return
                image, caption = rendered
                pixmap = QtGui.QPixmap()
                if pixmap.loadFromData(image):
                    self.diagnostic.setPixmap(pixmap)
                    self.diagnostic.setToolTip(caption)
                    self.status.setText(caption)
                    self.diagnostic.show()

            self.submit(lambda: render_diagnostic(self.desktop.research, archive, kind, page), display)
            return
        if kind is None and result["method"] == RECURRENCE:
            curves = [(label, [row["scale"] for row in case["recurrence"]],
                       [row["recurrence_rate"] for row in case["recurrence"]])
                      for label, case in result["findings"].items() if case["rounds"] >= 3]
            self.chart.draw(curves, "Tolerance (log MAD units)", "Recurrence rate")
            self.chart.setVisible(bool(curves))
            return
        if kind is None and result["method"] == SELECTION_METHOD:
            curves = [(name, range(1, len(case["ranking"]["bic"])+1),
                       [case["models"][model]["delta_bic"] for model in case["ranking"]["bic"]])
                      for name, case in result["findings"]["cases"].items() if case["eligible_count"]]
            self.chart.draw(curves, "Model rank", "Difference in BIC")
            self.chart.setVisible(bool(curves))
            return
        series = saved_series(result)
        if series:
            x, y, x_label, y_label = series
            self.chart.draw([(METHODS[result["method"]].title, x, y)], x_label, y_label)
        elif result["method"] == "randomness":
            findings = result["findings"]
            self.chart.draw([("Autocorrelation", range(1, 11), findings["acf"]),
                             ("Partial autocorrelation", range(1, 11), findings["pacf"])], "Lag (rounds)", "Correlation")
        else:
            self.chart.draw([], "", "")
        self.chart.setVisible(bool(self.chart.figure.series()))

    def draw_regime(self, findings, kind):
        labels = ("Reference", "Comparison")
        windows = findings["windows"]
        if kind == "regime-timeline":
            origin = microseconds(windows[0]["start"])

            def elapsed(stamp):
                return (microseconds(stamp) - origin) / 60_000_000

            curves = [(label, [elapsed(item["start"]), elapsed(item["end_exclusive"])], [position, position])
                      for position, (label, item) in enumerate(zip(labels, windows), 1)]
            for position, (detector, result) in enumerate(findings["change_points"].get("detectors", {}).items(), 3):
                x, y = [], []
                for stamp in result["first_observed_utc"]:
                    x.extend([elapsed(stamp)] * 3)
                    y.extend((position - .3, position + .3, None))
                if x:
                    curves.append((detector.upper() if detector != "bayesian" else "Bayesian", x, y))
            ticks = {elapsed(item[key]): istanbul(item[key]).strftime("%b %d %H:%M")
                     for item in windows for key in ("start", "end_exclusive")}
            self.chart.draw(curves, "Istanbul time", "Window / detector",
                            x_ticks=sorted(ticks.items()))
        elif kind in (None, "regime-distributions"):
            curves = [(label, [point[0] for point in item.get("ecdf", ())], [point[1] for point in item.get("ecdf", ())])
                      for label, item in zip(labels, windows) if item.get("ecdf")]
            self.chart.draw(curves, "Observed multiplier (×)", "Cumulative probability")
        else:
            self.status.setText("Choose Regime timeline or Regime distribution comparison.")
            return
        self.chart.setVisible(bool(curves))
        inference = findings["inference"]
        counts = " · ".join(f"{label} {item['count']:,}" for label, item in zip(labels, windows))
        conclusions = {"descriptive_only": "Descriptive only", "insufficient_evidence": "Insufficient statistical evidence",
                       "synthetic_control_warning": "Synthetic controls withheld statistical support",
                       "supported_under_assumptions": "Differences supported under the declared assumptions"}
        self.status.setText(f"{counts} · {conclusions[inference['status']]}")
        self.chart.setToolTip(inference["reason"])
        controls = inference.get("synthetic_controls", {})
        bayesian = controls.get("detectors", {}).get("bayesian")
        observed = (f" The archived skewed null control produced {bayesian['null_window_alarms']} alarms "
                    f"in {controls['trials']} windows." if bayesian else "")
        self.regime_warning.setText(
            f"{inference['reason']} Repeated window selections fall outside the three-test Holm family. "
            "Change-point alarms are exploratory. The Bayesian detector can flag stationary skewed or heavy-tailed data."
            + observed)

    def diagnostics(self):
        archive = self.open_archive
        if not archive or not archive["result"]:
            self.status.setText("Open an archived result first.")
            return

        if archive["experiment"]["method"] in (OBSERVATION_LIKELIHOOD, SELECTION_METHOD, HIERARCHY_SAMPLING, PARAMETRIC_COPULA, RECURRENCE):
            self.status.setText("Choose Saved result for diagnostics defined by this study.")
            return

        def work():
            values, _ = archived_inputs(self.desktop.research, archive)
            config = archive["result"]["configuration"]
            draws, seed = min(config["draws"], 199), config["seed"]
            result = chronological_diagnostics(values, draws, seed)

            def cancel():
                check_cancelled(self.desktop.closing)

            rows = chronological_change_references(values, result["change_point"], draws, seed, cancel)
            result["change_point_verification"] = {"passed": all(row["passed"] for row in rows), "references": rows}
            result["stationarity_verification"] = stationarity_references(values, result["stationarity"], cancel)
            result["spectral_window_verification"] = chronological_spectral_references(
                values, result["spectral_leakage"], cancel)
            return result

        self.submit(work, lambda result: self.report(result) if self.open_archive is archive else None)

    def compare(self):
        selected = self.selected()
        if len(selected) != 2:
            self.status.setText("Select two archived experiments.")
            return
        self.submit(lambda: compare(self.desktop.research, *selected))

    def export(self):
        if not (identifier := self.current()):
            return
        target = export_target(self, "Export experiment report", "experiment.md",
                               "Markdown (*.md);;HTML (*.html);;JSON (*.json);;CSV (*.csv);;PDF (*.pdf)")
        if target:
            self.submit(lambda: export(self.desktop.research, identifier, target),
                        lambda _: self.status.setText("Experiment report exported."))


class ScientificVerification(Panel):
    def __init__(self, desktop):
        super().__init__(desktop, "Replay saved inputs and compare numerical kernels with independent controls.")
        self.job = choice((("Select an archived experiment", None),))
        self.form.addRow("Experiment", self.job)
        self.button("Verify experiment", self.verify)
        self.button("Read archived receipt", self.read)
        self.button("Run independent references", self.run_references)
        self.button("Run negative controls", self.run_controls)
        self.button("Refresh history", self.refresh)
        self.reference_rows = TableRows(
            ("Method", "Reference calculation", "Actual", "Expected", "Tolerance", "Result"), self)
        self.references = table(model=self.reference_rows)
        self.references.horizontalHeader().setResizeContentsPrecision(100)
        self.references.setMinimumHeight(200)
        self.layout.addWidget(self.references)
        self.receipt_tabs = Qt.QTabWidget()
        self.raw_receipt = Qt.QPlainTextEdit(readOnly=True)
        self.receipt_tabs.addTab(self.output, "Verification explanation")
        self.receipt_tabs.addTab(self.raw_receipt, "Archived receipt")
        self.layout.addWidget(self.receipt_tabs)

    def refresh(self, selected=None):
        def display(rows):
            replace_choices(self.job, [("Select an archived experiment", None),
                                       *job_choices([row for row in rows if row["state"] in
                                                     ("completed", "verified", "rejected", "archived")])])
            if selected:
                self.job.setCurrentIndex(self.job.findData(selected))

        self.submit(lambda: experiments.jobs(self.desktop.research), display)

    def run_references(self):
        self.submit(reference_checks, self.display_references, pool=self.desktop.verification_tasks)

    def run_controls(self):
        self.submit(supplementary_references, self.display_references, pool=self.desktop.verification_tasks)

    def verify(self):
        if identifier := self.job.currentData():
            self.submit(lambda: verify(self.desktop.research, identifier, cancel=self.desktop.closing),
                        self.display_receipt, pool=self.desktop.verification_tasks)
        else:
            self.status.setText("Select a completed experiment first.")

    def read(self):
        if identifier := self.job.currentData():
            self.submit(lambda: receipt(self.desktop.research, identifier), self.display_receipt)
        else:
            self.status.setText("Select an archived experiment first.")

    def display_references(self, rows):
        self.reference_rows.replace([
            (METHODS[row["method"]].title, row["check"], f"{row['actual']:.7g}", f"{row['reference']:.7g}",
             f"{row['absolute_tolerance']:.3g} abs / {row.get('relative_tolerance', 0.):.3g} rel",
             "Passed" if row["passed"] else "Failed")
            for row in rows
        ])
        self.status.setText(f"{sum(row['passed'] for row in rows)} of {len(rows)} numerical checks passed.")

    def display_receipt(self, result):
        if result is None:
            self.status.setText("No verification receipt is available yet.")
            return
        self.report(verification_summary(result))
        self.raw_receipt.setPlainText(json.dumps(result, indent=2))
        self.receipt_tabs.setCurrentWidget(self.output)
        self.display_references(result.get("references", []))
        self.status.setText("Verification passed." if result["passed"] else "Verification rejected this result.")
