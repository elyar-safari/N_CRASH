"""Temporal scanner and archived research views in the Mathematics workspace."""

from dataclasses import asdict, replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from PySide6 import QtCore, QtGui, QtWidgets as Qt

from .. import experiments
from ..datasets import create_dataset, list_datasets
from ..temporal_research import METHOD, STAGES, Study
from ..temporal_stability import pattern_history, rerun
from ..time_research import INTERVALS, WEEKDAYS, clock, local_time
from ..v4_reports import export
from ..v4_verification import receipt
from .components import table
from .v4_data import dataset_choices
from .v4_widgets import Panel, Plot, choice, distribution_steps, export_target, fill, number, replace_choices, save_plot, write_data


def display_number(value):
    return "—" if value is None else f"{value:.4g}"


class ResearchIntelligence(Panel):
    def __init__(self, desktop, time_research):
        super().__init__(desktop, "Scan frozen development observations and track the evidence across chronological partitions.",
                         result_tab="Saved research")
        self.time_research = time_research
        self.archive = None
        self.history = []
        self.tracking = None
        self.datasets = {}
        self.dataset = choice((("Select a frozen development dataset", None),))
        self.dataset.currentIndexChanged.connect(self.default_dates)
        self.form.addRow("Development dataset", self.dataset)
        self.dates = [Qt.QDateEdit(calendarPopup=True, displayFormat="yyyy-MM-dd") for _ in range(4)]
        for i, names in enumerate((("Discovery starts", "Validation starts"), ("Holdout starts", "End date (exclusive)"))):
            row = Qt.QHBoxLayout()
            for label, field in zip(names, self.dates[2*i:2*i+2], strict=True):
                row.addWidget(Qt.QLabel(label))
                row.addWidget(field, 1)
            self.form.addRow(row)
        self.widths = Qt.QLineEdit(", ".join(map(str, INTERVALS)))
        self.endpoints = choice((("Strict threshold-rate contrast", "tail_rate"), ("Median log-multiplier contrast", "median_log")))
        self.minimum = number(4, 50_000, 30)
        self.alpha = number(.005, .1, .05, decimals=3)
        self.weekly = Qt.QCheckBox("Include repeated weekday periods", checked=True)
        self.form.addRow("Window lengths in minutes", self.widths)
        self.form.addRow("Comparison", self.endpoints)
        row = Qt.QHBoxLayout()
        row.addWidget(self.minimum)
        row.addWidget(Qt.QLabel("Significance level"))
        row.addWidget(self.alpha)
        row.addWidget(self.weekly)
        self.form.addRow("Minimum observations", row)
        self.settings = Qt.QLabel("The batch uses the Time Research clock selections, custom periods and thresholds. Set the partition dates here.", wordWrap=True)
        self.controls.addWidget(self.settings)
        self.button("Freeze development capture", self.freeze)
        self.button("Save draft", lambda: self.create(False))
        self.button("Queue batch", lambda: self.create(True))
        self.button("Refresh", self.refresh)
        self.reset_tracking = self.button("Clear pattern", self.clear_tracking)
        self.reset_tracking.hide()

        row = Qt.QHBoxLayout()
        self.studies = choice((("Select a saved temporal study", None),))
        self.studies.currentIndexChanged.connect(self.open_study)
        row.addWidget(self.studies, 1)
        self.button("Refresh", self.refresh, row)
        self.button("Experiment Manager", self.open_manager, row)
        self.button("Verification", self.open_verification, row)
        self.results.addLayout(row)
        row = Qt.QHBoxLayout()
        self.button("Run again", self.replay, row)
        self.button("Export report…", self.export_archive, row)
        self.button("Research plans / Codex", self.open_plans, row)
        self.button("Formula holdout", lambda: self.time_research.tabs.setCurrentWidget(self.time_research.formula_tab), row)
        self.results.addLayout(row)
        self.summary = Qt.QLabel(wordWrap=True)
        self.results.addWidget(self.summary)
        self.views = Qt.QTabWidget()
        self.results.addWidget(self.views, 1)
        briefing = self.tab("Briefing")
        self.briefing = Qt.QPlainTextEdit(readOnly=True)
        briefing.addWidget(self.briefing, 1)
        scan = self.tab("Pattern scan")
        self.patterns = table(("Clock window", "Weekday", "Threshold", "Discovery n", "Validation n", "Holdout n", "Holdout effect", "Status"))
        self.patterns.cellClicked.connect(self.show_pattern)
        scan.addWidget(self.patterns, 2)
        self.pattern_detail = Qt.QPlainTextEdit(readOnly=True)
        self.pattern_detail.setMaximumHeight(90)
        scan.addWidget(self.pattern_detail, 1)
        self.button("Track selected pattern…", self.start_tracking, scan)
        stability = self.tab("Stability")
        self.stable = table(("Archived", "Study period ends", "Discovery n", "Validation n", "Holdout n", "Holdout effect",
                             "Holm p", "Status"))
        stability.addWidget(self.stable, 1)
        self.stability_plot = Plot("Archived holdout effects")
        stability.addWidget(self.stability_plot, 1)
        row = Qt.QHBoxLayout()
        self.button("Export history…", self.export_stability, row)
        self.button("Save chart…", lambda: save_plot(self, self.stability_plot, "temporal-stability.png"), row)
        stability.addLayout(row)

        sequences = self.tab("Sequence")
        self.sequence_summary = Qt.QLabel(wordWrap=True)
        sequences.addWidget(self.sequence_summary)
        self.transitions = table(("Threshold", "Low → low", "Low → high", "High → low", "High → high", "Holdout n",
                                  "Brier", "Discovery baseline Brier"))
        self.transitions.cellClicked.connect(self.transition_detail)
        sequences.addWidget(self.transitions, 1)
        self.sequence_plot = Plot("Verified consecutive run")
        sequences.addWidget(self.sequence_plot, 1)
        self.button("Save chart…", lambda: save_plot(self, self.sequence_plot, "temporal-sequence.png"), sequences)
        regime = self.tab("Regime")
        self.regime_summary = Qt.QLabel(wordWrap=True)
        regime.addWidget(self.regime_summary)
        self.regime_view = choice((("Before and after distribution", "distribution"), ("Daily frequency and alarms", "timeline")))
        self.regime_view.currentIndexChanged.connect(self.refresh_regime_chart)
        regime.addWidget(self.regime_view)
        self.regime_chart = Plot("Discovery and holdout distributions")
        regime.addWidget(self.regime_chart, 1)
        row = Qt.QHBoxLayout()
        self.button("Open historical regime comparison", self.open_regime, row)
        self.button("Save chart…", lambda: save_plot(self, self.regime_chart, "temporal-regime.png"), row)
        regime.addLayout(row)
        calendar = self.tab("Calendar")
        self.calendar = table(("Date", *(f"{hour:02d}" for hour in range(24))))
        self.calendar.cellClicked.connect(self.inspect_calendar)
        self.calendar.horizontalHeader().setSectionResizeMode(Qt.QHeaderView.ResizeMode.Interactive)
        self.calendar.setColumnWidth(0, 120)
        for col in range(1, 25):
            self.calendar.setColumnWidth(col, 53)
        calendar.addWidget(self.calendar, 1)
        self.calendar_info = Qt.QLabel(wordWrap=True)
        calendar.addWidget(self.calendar_info)
        self.button("Save chart…", lambda: save_plot(self, self.calendar, "temporal-calendar.png"), calendar)

    def tab(self, name):
        pane = Qt.QWidget()
        self.views.addTab(pane, name)
        return Qt.QVBoxLayout(pane)

    def refresh(self, *_args, selected_dataset=None, selected_job=None, message=None):
        path = self.desktop.research

        def done(data):
            datasets, jobs = data
            self.datasets = {item["id"]: item for item in datasets}
            old = self.dataset.currentData()
            replace_choices(self.dataset, [("Select a frozen development dataset", None), *dataset_choices(datasets)])
            if selected_dataset:
                self.dataset.setCurrentIndex(self.dataset.findData(selected_dataset))
            if old != self.dataset.currentData() or any(not widget.date().isValid() for widget in self.dates):
                self.default_dates()
            replace_choices(self.studies, [("Select a saved temporal study", None), *[
                (f"{job['name']} · {job['state']} · {job['id'][:8]}", job["id"]) for job in jobs if job["method"] == METHOD]])
            if selected_job:
                with QtCore.QSignalBlocker(self.studies):
                    self.studies.setCurrentIndex(self.studies.findData(selected_job))
            if self.studies.currentData():
                self.open_study()
            if message:
                self.status.setText(message)

        self.submit(lambda: (list_datasets(path, include_start=True), experiments.jobs(path)), done)

    def default_dates(self):
        data = self.datasets.get(self.dataset.currentData())
        if not data or data["first_start_us"] is None:
            return
        try:
            zone = ZoneInfo(self.time_research.zone.currentText().strip())
        except (ValueError, KeyError):
            zone = ZoneInfo("Europe/Istanbul")
        start = local_time(data["first_start_us"], zone).date()
        end = datetime.fromisoformat(data["research_cutoff"]).astimezone(zone).date()
        span = (end - start).days
        for field, offset in zip(self.dates, (0, max(1, span // 2), max(2, span * 3 // 4), span), strict=True):
            value = start + timedelta(days=offset)
            field.setDate(QtCore.QDate(value.year, value.month, value.day))

    def freeze(self):
        self.submit(lambda: create_dataset(self.desktop.capture, self.desktop.research),
                    lambda frozen: self.refresh(selected_dataset=frozen["id"]), message="Freezing eligible development rounds…")

    def create(self, queue):
        selected = self.dataset.currentData()
        if not selected:
            self.status.setText("Select a frozen development dataset first.")
            return
        try:
            filters = self.time_research.filters()
            widths = tuple(int(value.strip()) for value in self.widths.text().split(",") if value.strip())
            first, validation, holdout, end = (field.date().toPython().isoformat() for field in self.dates)
            # The standard display periods are optional scanner windows. Persist their exact definitions.
            config = Study(first, validation, holdout, end, filters.zone, widths, filters.thresholds,
                           self.minimum.value(), self.alpha.value(), self.endpoints.currentData(), self.weekly.isChecked(),
                           filters.periods, filters.hours or ((filters.hour,) if filters.hour >= 0 else ()), filters.minute_marks,
                           (filters.weekday,) if filters.weekday >= 0 else (), filters.start, filters.end)
            if self.tracking:
                pattern, source, digest = self.tracking
                config = replace(config, tracked_pattern=pattern, tracking_experiment=source, tracking_result_sha256=digest,
                                 endpoint=pattern["endpoint"], zone=pattern["zone"], thresholds=(pattern["threshold"],),
                                 hours=(), minute_marks=(), weekdays=(), periods=(), clock_start=0, clock_end=1439)
            config.validate()
            config.boundaries(self.datasets[selected]["research_cutoff"])
        except (ValueError, TypeError, KeyError) as error:
            self.status.setText(str(error))
            return
        name = f"Temporal study {first} to {end}"
        path = self.desktop.research

        def work():
            job = experiments.create(path, name, METHOD, dataset=selected,
                                     config=experiments.Configuration(temporal_study=asdict(config), numerical_threads=1))
            if queue:
                experiments.request(path, job, "queued")
            return job

        def done(job):
            self.tabs.setCurrentIndex(1)
            self.refresh(selected_job=job, message="Queued in Experiment Manager." if queue else
                         "Draft saved. Select it in Experiment Manager or add it to a Research Coordinator plan.")

        self.submit(work, done)

    def open_study(self):
        identifier = self.studies.currentData()
        self.archive = None
        self.history = []
        if not identifier:
            self.summary.clear()
            self.briefing.clear()
            fill(self.patterns, ())
            return

        def work():
            archive = experiments.read(self.desktop.research, identifier)
            return archive, receipt(self.desktop.research, identifier) if archive["result"] else None

        def done(value):
            if identifier != self.studies.currentData():
                return
            self.archive, proof = value
            job = self.archive["experiment"]
            result = self.archive["result"]
            self.pattern_detail.clear()
            self.briefing.clear()
            fill(self.stable, ())
            if not result:
                self.summary.setText(f"{job['name']} · {job['state']} · {job['detail']}")
                fill(self.patterns, ())
                fill(self.transitions, ())
                fill(self.calendar, ())
                self.sequence_summary.clear()
                self.regime_summary.clear()
                self.sequence_plot.draw([], "", "")
                self.regime_chart.draw([], "", "")
                self.stability_plot.draw([], "", "")
                return
            findings = result["calculation"]["findings"]
            counts = " · ".join(f"{name.title()} {findings['partitions'][name]['n']:,}" for name in STAGES)
            verification = "Independent replay passed" if proof and proof["passed"] else "Independent verification available"
            self.summary.setText(f"{findings['conclusion']} {findings['grid_count']:,} tested definitions considered · "
                                 f"{len(findings['patterns'])} locked candidates · {counts} · {verification}")
            by_id = {row["id"]: row for row in findings["patterns"]}
            self.visible_patterns = [by_id[key] for key in findings.get("evidence_order", by_id)]
            fill(self.patterns, [
                (row["window"], WEEKDAYS[other] if (other := row["definition"]["weekday"]) >= 0 else "All",
                 row["definition"]["threshold"], row["discovery"]["n"], row["validation"]["n"], row["holdout"]["n"],
                 display_number(row["holdout"]["effect"]), row["status"]) for row in self.visible_patterns])
            self.show_briefing(findings, verification)
            self.show_sequence(findings["sequences"])
            self.show_regime(findings["regimes"])
            self.show_calendar(findings["calendar"])

        self.submit(work, done)



    def current_result(self):
        result = self.archive["result"] if self.archive else None
        return (result, result["calculation"]["findings"]) if result else (None, None)

    def show_pattern(self, row, _column):
        result, findings = self.current_result()
        if not result:
            return
        pattern = self.visible_patterns[row]
        spec = pattern["definition"]
        lines = [f"{pattern['id']} · {spec['zone']} · first observed {pattern['discovery']['first_observed_date']}",
                 f"Neighboring reference starts at {clock((spec['start_minute'] + spec['width']) % 1440)}."]
        for name in STAGES:
            stage = pattern[name]
            inference = stage.get("inference", {})
            ci = inference.get("block_ci95")
            lines.append(f"{name.title()} · {stage['dates']} dates · {stage['baseline_n']} reference rounds · "
                         f"observed effect {display_number(stage['effect'])} · Holm p {display_number(inference.get('holm_p'))}"
                         + (f" · block 95% {ci}" if ci else f" · {inference.get('reason', 'Discovery selection')}"))
        self.pattern_detail.setPlainText("\n".join(lines))
        identifier = pattern["id"]
        job = self.studies.currentData()

        def done(history):
            if self.studies.currentData() != job or self.patterns.currentRow() != row:
                return
            self.history = history
            fill(self.stable, [(run["archived_at"][:19], run["period_end"], run["discovery_n"], run["validation_n"],
                                run["holdout_n"], display_number(run["holdout_effect"]), display_number(run["holdout_holm_p"]),
                                run["status"]) for run in history])
            self.stability_plot.draw([("Holdout effect", range(len(history)), [run["holdout_effect"] for run in history])],
                                     "Archived run", "Observed effect",
                                     x_ticks=[(i, item["period_end"][:10]) for i, item in enumerate(history) if i % max(1, len(history)//8) == 0])

        self.submit(lambda: pattern_history(self.desktop.research, identifier), done)

    def start_tracking(self):
        result, _ = self.current_result()
        row = self.patterns.currentRow()
        if not result or row < 0:
            self.status.setText("Select a pattern in a saved temporal batch.")
            return
        pattern = self.visible_patterns[row]
        self.tracking = pattern["definition"], self.archive["experiment"]["id"], self.archive["result_sha256"]
        self.dataset.setCurrentIndex(self.dataset.findData(self.archive["experiment"]["dataset"]))
        start = datetime.fromisoformat(result["calculation"]["findings"]["partitions"]["holdout"]["end_exclusive"])
        start = start.astimezone(ZoneInfo(pattern["definition"]["zone"])).date()
        for field, offset in zip(self.dates, range(4), strict=True):
            day = start + timedelta(days=offset)
            field.setDate(QtCore.QDate(day.year, day.month, day.day))
        self.settings.setText(f"Tracking {pattern['id']} · {pattern['window']}. Choose unused later development dates. "
                              "The archived clock definition and endpoint are locked.")
        self.reset_tracking.show()
        self.tabs.setCurrentIndex(0)

    def clear_tracking(self):
        self.tracking = None
        self.reset_tracking.hide()
        self.settings.setText("The batch uses the Time Research clock selections, custom periods and thresholds. Set the partition dates here.")

    def show_briefing(self, findings, verification):
        from ..temporal_research import review_summary

        review = review_summary(findings)
        examples = [" · ".join((row["window"], f"Threshold {row['definition']['threshold']:g}×", row["status"],
                                 f"{row['discovery']['n']} discovery / {row['holdout']['n']} holdout rounds"))
                    for row in findings["patterns"][:4]]
        parts = [findings["conclusion"], verification, findings["holdout_scope"],
                 "", "Discovery and validation", *examples,
                 " · ".join(f"{status} {n}" for status, n in review["pattern_status_counts"].items()),
                 f"Verified adjacent pairs {findings['sequences']['pairs']:,}",
                 f"Observed distribution distance (KS) {display_number(findings['regimes']['ks_distance'])}",
                 f"Change detector availability {review['detector_availability']}", ""]
        formulas = self.time_research.formula_result
        if formulas:
            overall = [row for row in formulas["results"] if row["dimension"] == "all"]
            parts.append("Formula Laboratory · current matched archive (separate from this saved study)")
            parts.extend(f"{row['formula']} · n={row['n']} · MAE {row['mae']:.4g} · baseline MAE {row['baseline_mae']:.4g}"
                         for row in overall[:5])
        else:
            parts.append("Open Formula holdout to inspect matched performance by minute, hour or other clock window.")
        parts.extend(("", "Follow-up experiments", "Check capture continuity before testing a sequence hypothesis. "
                      "Use a separately defined later cohort for replication when eligible. "
                      "Record unsupported and failed runs through Research plans."))
        self.briefing.setPlainText("\n".join(parts))

    def show_sequence(self, sequence):
        pairs = sequence["pairs"]
        self.sequence_summary.setText(sequence.get("unavailable", f"{pairs:,} verified adjacent pairs. "
            f"Longest run {sequence['longest_verified_run']} · previous/current log correlation "
            f"{display_number(sequence.get('previous_vs_current_log_correlation'))} · recent median correlation "
            f"{display_number(sequence.get('recent_log_median_correlation', {}).get('correlation'))}. {sequence['scope']}"))
        fill(self.transitions, [(item["threshold"], *item["counts"][0], *item["counts"][1],
                                 item["scores"]["holdout"]["n"], display_number(item["scores"]["holdout"]["brier"]),
                                 display_number(item["scores"]["holdout"]["baseline_brier"]))
                                for item in sequence["transitions"]])
        trace = sequence.get("trace", ())
        self.sequence_plot.draw([("Multiplier", range(len(trace)), [value for _, value in trace])],
                                "Observed rounds in a verified run", "Multiplier ×")

    def transition_detail(self, row, _column):
        _, findings = self.current_result()
        if findings:
            item = findings["sequences"]["transitions"][row]
            Qt.QMessageBox.information(self, "Threshold sequence evidence",
                "\n".join((f"Threshold {item['threshold']:g}×",
                           f"Observed run lengths, low and high {item['run_lengths']}",
                           f"Conditional medians {[group.get('median') for group in item['conditional_outcomes']]}",
                           *(f"{entry['prior']} history · n={entry['n']} · above={entry['above']} · median {entry['median']:g}×"
                             for entry in item["conditional_on_two"]),
                           f"Discovery pairs {item['training_pairs']}",
                           f"Validation {item['scores']['validation']}",
                           f"Holdout {item['scores']['holdout']}")))

    def show_regime(self, regime):
        detector = regime["exploratory_detectors"]
        if detector.get("detectors"):
            details = " · ".join(f"{key} {data['count']} exploratory changes" for key, data in detector["detectors"].items())
        else:
            details = detector.get("reason", detector["status"])
        self.regime_summary.setText(f"Discovery {regime['reference']['valid']:,} · holdout {regime['comparison']['valid']:,} · "
                                   f"Empirical KS {display_number(regime['ks_distance'])}. {details}")
        self.refresh_regime_chart()

    def refresh_regime_chart(self):
        _, findings = self.current_result()
        if not findings:
            return
        regime = findings["regimes"]
        if self.regime_view.currentData() == "timeline":
            calendar = findings["calendar"]
            days = calendar["days"]
            dates = [day["date"] for day in days]
            rates = [100 * day["hits"] / day["n"] for day in days]
            curves = [("Observed frequency", range(len(dates)), rates)]
            zone = ZoneInfo(self.archive["result"]["configuration"]["temporal_study"]["zone"])
            for name, events in regime["exploratory_detectors"].get("detectors", {}).items():
                locations = {datetime.fromisoformat(when).astimezone(zone).date().isoformat()
                             for when in events["first_observed_utc"]}
                points = [i for i, day in enumerate(dates) if day in locations]
                if points:
                    curves.append((name, points, [rates[i] for i in points]))
            self.regime_chart.draw(curves, "Local day", f"Strictly above {calendar['threshold']:g}× (%)",
                                  x_ticks=[(i, day) for i, day in enumerate(dates) if i % max(1, len(dates)//8) == 0])
            for series in self.regime_chart.figure.series():
                series.setPointsVisible(True)
            return
        curves = []
        for label, sample in (("Discovery", regime["reference"]), ("Holdout", regime["comparison"])):
            x, y = distribution_steps(sample)
            curves.append((label, x, y))
        self.regime_chart.draw(curves, "Observed multiplier ×", "Empirical cumulative frequency")

    def show_calendar(self, calendar):
        days = calendar["days"]
        self.calendar.setRowCount(len(days))
        self.calendar_info.setText(f"Strictly above {calendar['threshold']:g}× · select an hour to inspect the archived observations.")
        for row, day in enumerate(days):
            self.calendar.setItem(row, 0, Qt.QTableWidgetItem(day["date"]))
            cells = {cell["hour"]: cell for cell in day["hours"]}
            for hour in range(24):
                entry = cells.get(hour)
                value = entry["hits"] / entry["n"] if entry else None
                item = Qt.QTableWidgetItem(f"{value:.0%}" if value is not None else "—")
                item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                if value is not None:
                    item.setBackground(QtGui.QColor.fromRgbF(.09 + .09 * value, .19 + .32 * value, .27 + .21 * value))
                    item.setToolTip(f"{day['stage']} · {entry['n']} rounds · {entry['occupied_minutes']} occupied minutes")
                self.calendar.setItem(row, hour + 1, item)

    def inspect_calendar(self, row, column):
        result, findings = self.current_result()
        if not result:
            return
        day = findings["calendar"]["days"][row]["date"]
        hour = column - 1
        stage_name = findings["calendar"]["days"][row]["stage"]
        stage = findings["partitions"][stage_name]
        settings = result["configuration"]["temporal_study"]
        from ..datasets import load_dataset
        from ..research_data import microseconds
        from ..time_research import local_time

        def work():
            _, rounds = load_dataset(self.desktop.research, result["dataset"]["id"])
            zone = ZoneInfo(settings["zone"])
            start, end = (microseconds(stage[key]) for key in ("start", "end_exclusive"))
            rows = []
            for round_ in rounds:
                if start <= round_.start <= round_.crash <= round_.available < end:
                    local = local_time(round_.start, zone)
                    if local.date().isoformat() == day and hour in (-1, local.hour):
                        rows.append((round_.identifier, local.isoformat(), round_.multiplier))
            return rows

        def done(rows):
            from .components import TableRows

            dialog = Qt.QDialog(self, windowTitle=f"Frozen observations · {day}")
            dialog.resize(740, 510)
            box = Qt.QVBoxLayout(dialog)
            model = TableRows(("Round ID", "Exact local start", "Multiplier ×"), dialog)
            model.replace(rows)
            box.addWidget(table(model=model))
            dialog.exec()

        self.submit(work, done)

    def open_manager(self):
        self.desktop.window.open_page("Experiment Manager")
        if identifier := self.studies.currentData():
            self.desktop.experiments.open_study(identifier)

    def open_verification(self):
        self.desktop.window.open_page("Scientific Verification")
        self.desktop.science.refresh(selected=self.studies.currentData())

    def open_regime(self):
        self.desktop.window.open_page("Experiment Manager")
        identifier = self.dataset.currentData()
        if self.archive:
            identifier = self.archive["experiment"]["dataset"]
        if identifier:
            from ..historical_regimes import METHOD as REGIME

            self.desktop.experiments.configure_historical(REGIME, identifier)
        else:
            self.desktop.experiments.configure_regime()

    def open_plans(self):
        identifier = self.dataset.currentData()
        if self.archive:
            identifier = self.archive["experiment"]["dataset"]
        coordinator = self.desktop.coordinator
        self.desktop.window.open_page("Research Coordinator")

        def done(datasets):
            replace_choices(coordinator.dataset, [("Select an immutable development dataset", None), *dataset_choices(datasets)])
            if identifier:
                coordinator.dataset.setCurrentIndex(coordinator.dataset.findData(identifier))
            coordinator.workspace.setCurrentWidget(coordinator.plans)
            coordinator.plans.refresh()

        self.submit(lambda: list_datasets(self.desktop.research), done)

    def replay(self):
        if identifier := self.studies.currentData():
            self.submit(lambda: rerun(self.desktop.research, identifier),
                        lambda saved: self.refresh(selected_job=saved, message="Queued a new run on the same frozen configuration."))

    def export_archive(self):
        if identifier := self.studies.currentData():
            target = export_target(self, "Export temporal research", "temporal-study.json", "JSON (*.json);;CSV (*.csv);;Markdown (*.md)")
            if target:
                self.submit(lambda: export(self.desktop.research, identifier, target),
                            lambda _: self.status.setText(f"Saved {target.name}."))

    def export_stability(self):
        if not self.history:
            self.status.setText("Select a pattern in an archived batch first.")
            return
        target = export_target(self, "Export pattern history", "pattern-history.json", "JSON (*.json)")
        history = self.history
        if target:
            self.submit(lambda: write_data(target, history), lambda _: self.status.setText(f"Saved {target.name}."))

