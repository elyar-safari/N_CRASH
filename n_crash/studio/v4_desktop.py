"""Attach research workspaces to the existing desktop window."""

import json
import multiprocessing
import sqlite3
import sys
from threading import Event
from time import monotonic

from PySide6 import QtCore, QtWidgets as Qt
from shiboken6 import isValid

from .. import experiments
from ..comparison_diagnostics import build_receipt, build_registry_receipt, export_receipt
from ..desktop_workers import DesktopJobs
from ..datasets import list_datasets
from ..diagnostics import calculation_failure, record_renderer_failure
from ..experiment_worker import run_worker
from ..formula_registry import registry_counts
from ..istanbul import istanbul
from ..v4_verification import DEVELOPMENT_END, PROTOCOL_SHA256
from ..ui_theme import card, label
from ..v4_health import Health, maintain_backups
from ..v4_store import initialize, research_path
from .components import USER_ROLE, table
from .registry_rankings import RegistryRankings
from .v4_coordinator import Coordinator
from .v4_data import DataIntelligence, FormulaBuilder
from .v4_discovery import AutomaticDiscovery
from .v4_experiments import ExperimentManager, ScientificVerification
from .v4_services import CodexWorkspace, SystemHealth
from .v4_temporal import HistoricalComparison
from .v4_time_research import TimeResearch
from .v4_round_explorer import RoundExplorer
from .v4_round_id_research import RoundIDResearch
from .v4_widgets import Plot, choice, export_target, fill, replace_choices


class ResearchDesktop:
    def __init__(self, window, capture, data):
        self.window = window
        self.capture, self.data = capture, data
        self.research = research_path(capture)
        self.home = data / "research-v4"
        self.resource_path = self.home / "resources.json"
        self.backup_policy_path = self.home / "backup-policy.json"
        self.backups = self.home / "backups"
        self.context = multiprocessing.get_context("spawn")
        self.worker_stop = None
        self.worker_limit = self.context.RawValue("i", 0)
        self.process = None
        self.closing = Event()
        self.ready = False
        self.health = Health()
        self.health_tasks = DesktopJobs(capacity=4, timings=window.timings, name="v4-health")
        self.workspace_tasks = DesktopJobs(capacity=8, timings=window.timings, name="v4-workspace")
        self.ai_tasks = DesktopJobs(capacity=2, timings=window.timings, name="v4-ai")
        self.verification_tasks = DesktopJobs(capacity=2, timings=window.timings, name="v4-verification")
        self.pools = (self.workspace_tasks, self.health_tasks, self.ai_tasks, self.verification_tasks)
        self.formula = FormulaBuilder(self)
        self.quality = DataIntelligence(self)
        self.experiments = ExperimentManager(self)
        self.science = ScientificVerification(self)
        self.ai = CodexWorkspace(self)
        self.system = SystemHealth(self)
        self.coordinator = Coordinator(self)
        window.embedded_browser.renderer_failure.connect(self.record_renderer_failure)
        self.historical = HistoricalComparison(self)
        self.time_research = TimeResearch(self)
        self.round_explorer = RoundExplorer(self)
        self.round_id_research = RoundIDResearch(self)
        window.leaderboard.add_registry_rankings(self.open_registry_rankings)
        self.discovery = AutomaticDiscovery(self)
        laboratory = window.research_panel
        laboratory.tabs.insertTab(laboratory.tabs.indexOf(laboratory.formulas) + 1, self.discovery, "Automatic Discovery")
        laboratory.tabs.currentChanged.connect(
            lambda _: self.discovery.refresh() if laboratory.tabs.currentWidget() is self.discovery else None)
        laboratory.formulas.attach_discovery(self.open_discovery)
        laboratory.adaptive.attach_discovery(self.open_discovery)
        laboratory.registry_view.configure_discovery.clicked.disconnect()
        laboratory.registry_view.configure_discovery.clicked.connect(self.open_discovery)
        compare_scores = Qt.QPushButton("Compare rounds by start time")
        compare_scores.clicked.connect(self.open_round_comparison)
        window.pages["Historical Comparison"].addWidget(compare_scores)
        reference = Qt.QPushButton("Choose a reference round for time comparison…")
        reference.clicked.connect(self.choose_round_reference)
        window.pages["Historical Comparison"].addWidget(reference)
        compare_ids = Qt.QPushButton("Compare by exact Round ID")
        compare_ids.clicked.connect(self.open_round_id_history)
        window.pages["Historical Comparison"].addWidget(compare_ids)
        window.pages["Historical Comparison"].addWidget(self.historical, 1)
        self.views = {"Formula Builder": self.formula, "V4 Data Intelligence": self.quality,
                      "Experiment Manager": self.experiments, "Scientific Verification": self.science,
                      "AI Assistant": self.ai, "System Health": self.system, "Research Coordinator": self.coordinator,
                      "Time Research": self.time_research, "Round Explorer": self.round_explorer,
                      "Round ID Research": self.round_id_research}
        for route, panel in self.views.items():
            window.pages[route].addWidget(panel, 1)
        summary = Qt.QHBoxLayout()
        self.dashboard_sections = {}
        for title in ("Observation status", "Research status", "System status"):
            tile, body = card()
            body.addWidget(label(title, "section"))
            detail = Qt.QLabel("Preparing evidence…", wordWrap=True)
            detail.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            detail.setAccessibleName(title)
            body.addWidget(detail)
            if title == "Research status":
                coordinator = Qt.QPushButton("Open Research Coordinator")
                coordinator.clicked.connect(lambda: window.open_page("Research Coordinator"))
                body.addWidget(coordinator)
            body.addStretch()
            summary.addWidget(tile, 1)
            self.dashboard_sections[title] = detail
        window.pages["Dashboard"].addLayout(summary)
        self.last_health = {}
        self.health_pending = False
        self.tolerance_window = None
        self.ranking_dialog = None
        self.last_sample = self.last_queue = self.last_backup = 0.
        self.timer = QtCore.QTimer(window, interval=200)
        self.timer.timeout.connect(self.tick)

    def start(self):
        self.timer.start()
        self.submit(self.system, lambda: initialize(self.research), self._ready)

    def _ready(self, _):
        self.ready = True
        self.start_worker()
        self.sample()
        self.enter(self.window.shell.current_page)

    def start_worker(self):
        if self.closing.is_set() or (self.process and self.process.is_alive()):
            return
        if self.process:
            self.process.close()
        self.worker_stop = self.context.Event()
        self.worker_limit.value = 0
        self.process = self.context.Process(target=run_worker,
                                            args=(self.research, self.resource_path, self.worker_stop, self.worker_limit),
                                            name="N_CRASH Research", daemon=True)
        self.process.start()

    def enter(self, route):
        # Both routes share the same query, pending edits, results and worker.
        if route in ("Round Comparison", "Time Research"):
            panel = self.time_research
            host = (self.window.pages[route] if route == "Round Comparison"
                    else panel.comparison_tab.layout())
            if host.indexOf(panel.round_comparison) < 0:
                host.addWidget(panel.round_comparison)
                panel.round_comparison.show()
        if not self.ready:
            return
        if route in self.views:
            self.views[route].refresh()
        if route == "System Health":
            self.sample()
        if route == "Research Lab" and self.window.research_panel.tabs.currentWidget() is self.discovery:
            self.discovery.refresh()

    def open_discovery(self):
        self.window.open_page("Research Lab")
        self.window.research_panel.tabs.setCurrentWidget(self.discovery)

    def open_round_id_history(self):
        panel = self.time_research
        panel.tabs.setCurrentWidget(panel.round_id_history)
        self.window.open_page("Time Research")

    def open_round_comparison(self):
        panel = self.time_research
        comparison = panel.round_comparison
        comparison.mode.setCurrentIndex(comparison.mode.findData("score"))
        if comparison.filters.isHidden():
            comparison.toggle_filters()
        self.window.open_page("Round Comparison")

    def choose_round_reference(self):
        if self.time_research.round_comparison.pick():
            self.open_round_comparison()

    def open_registry_rankings(self, *, identifier=None):
        if not self.ready:
            return
        self.window.open_page("Leaderboard")
        if self.ranking_dialog is None:
            self.ranking_dialog = Qt.QDialog(self.window, windowTitle="Archived research leaderboard")
            self.ranking_dialog.resize(900, 680)
            layout = Qt.QVBoxLayout(self.ranking_dialog)
            self.rankings = RegistryRankings(self, initial=identifier)
            layout.addWidget(self.rankings)
        else:
            self.rankings.initial = identifier
            self.rankings.refresh()
        self.ranking_dialog.show()

    def submit(self, panel, action, complete, *, pool=None):
        if self.closing.is_set():
            return False
        status = panel.status

        def finish(future):
            if self.closing.is_set() or not isValid(status):
                return
            try:
                value = future.result()
                if status.text() in ("Working…", "Waiting for inference…"):
                    status.clear()
                complete(value)
            except FileExistsError:
                message = "Choose a new destination filename."
            except ValueError as error:
                message = str(error)
            except (OSError, sqlite3.Error, RuntimeError, TypeError, KeyError, StopIteration) as error:
                message = calculation_failure(error).detail
            else:
                return
            if isValid(status):
                status.setText(message)

        if not (pool or self.workspace_tasks).submit(action, finish):
            status.setText("Background tasks are busy.")
            return False
        return True

    def backup_policy(self):
        if not self.backup_policy_path.is_file():
            return {"cadence": "Off", "retention": 5}
        return json.loads(self.backup_policy_path.read_text(encoding="utf-8"))

    def record_renderer_failure(self, code):
        if self.ready:
            self.submit(self.system, lambda: record_renderer_failure(self.capture, code),
                        lambda _: self.sample(), pool=self.health_tasks)

    def sample(self):
        if not self.ready or self.health_pending:
            return
        self.last_sample = monotonic()
        capture_status = self.window.capture_state.text()
        worker_pid = self.process.pid if self.process and self.process.is_alive() else None
        worker_limit = self.worker_limit.value if sys.platform == "win32" and worker_pid else None

        def measure():
            try:
                report = self.health.sample(self.capture, self.research, self.backups, timings=self.window.timings,
                                            collector=capture_status, worker_pid=worker_pid, worker_limit=worker_limit)
                report["formula_registry"] = registry_counts(self.research)
                return report, None
            except (OSError, sqlite3.Error, ValueError):
                return None, "Health sample unavailable."

        self.health_pending = self.submit(self.system, measure, self.display_health, pool=self.health_tasks)

    def display_health(self, returned):
        self.health_pending = False
        report, error = returned
        if error:
            self.system.status.setText(error)
            return
        self.last_health = report
        reliability = self.window.reliability.latest if self.window.reliability else None
        if reliability:
            report["observation"] = reliability
        recorder = self.window.reliability
        if recorder is not None:
            with recorder.lock:
                samples = sorted(recorder.heartbeats)
            if samples:
                report["gui_heartbeat"] = {"p95": samples[int(.95 * (len(samples) - 1))], "count": len(samples)}
        self.system.display_measurements(report)
        self.update_dashboard()

    def update_dashboard(self):
        report = self.last_health
        if not report:
            return
        gpu = report["gpu"]["name"] if report["gpu"].get("available") else "Unavailable"
        states = report["experiments"]
        forms = report["formula_registry"]
        backup = (f"Verified backup {istanbul(report['last_backup']):%d %b %H:%M}"
                  if report["last_backup"] else "No managed backup")
        quality = self.quality.last
        if quality:
            evidence = (f"Quality audit {istanbul(self.quality.last_reviewed):%d %b %H:%M:%S}\n"
                        f"Exclusive cutoff {quality['cutoff']}\n"
                        + " · ".join(f"{name} {count:,}" for name, count in quality["quality"].items() if count))
        else:
            evidence = "Quality audit available in Data Intelligence."
        chrome = self.window.chrome_status.text()
        last = report["latest_completed_receipt"]
        received = f"Latest completed receipt {istanbul(last):%d %b %H:%M:%S}" if last else "Awaiting a completed receipt"
        self.dashboard_sections["Observation status"].setText(f"{report['collector']}\n{chrome}\n{received}")
        self.dashboard_sections["Research status"].setText(
            f"{states['queued']} queued · {states['running']} running · {states['completed']} awaiting verification · "
            f"{states['verified']} verified\nRegistry {forms['built_in']} built-in · {forms['authored']} authored "
            f"· {forms['versions']} saved versions\nPreregistered development cutoff {DEVELOPMENT_END} "
            f"· {PROTOCOL_SHA256[:12]}\n{evidence}")
        recent = report["recent_errors"]
        error = (f"Latest error {istanbul(recent[0]['at']):%d %b %H:%M} · {recent[0]['detail']}"
                 if recent else "No recorded errors")
        self.dashboard_sections["System status"].setText(
            f"{report['cpu_percent']:.1f}% CPU · {report['process_rss_bytes']/2**20:.0f} MiB RSS\n"
            f"{gpu} · SQLite v{report['database_schema']}\n{backup}\n{error}")

    def maintain_backup(self):
        def maintain():
            policy = self.backup_policy()
            return maintain_backups(self.backups, self.capture, self.research, policy["cadence"], policy["retention"])

        self.submit(self.system, maintain, lambda result: self.system.refresh() if result else None, pool=self.health_tasks)

    def compare_tolerance(self):
        replay = self.window.replay
        keys = [replay.visible.item(i).data(USER_ROLE) for i in range(replay.visible.count())
                if replay.visible.item(i).checkState() == QtCore.Qt.CheckState.Checked]
        identifier = (replay.record or {}).get("id")
        registry_job = (replay.record or {}).get("registry_job_id")
        if not replay.filtered or not keys or not (identifier or registry_job):
            self.window.status.setText("Select formulas with matched historical rounds.")
            return
        selected = tuple(replay.filtered)
        reference = replay.focus.currentData()
        if reference not in keys:
            reference = keys[0]
        options = replay.tolerance.settings()
        def calculate():
            if registry_job:
                return build_registry_receipt(self.research, registry_job, selected, keys, reference, **options)
            return build_receipt(self.capture, identifier, selected, keys, reference, **options)

        self.submit(self.experiments, calculate, self.tolerance_report)

    def tolerance_report(self, result):
        if self.tolerance_window is not None:
            self.tolerance_window.close()
        dialog = Qt.QDialog(self.window, windowTitle="Matched historical diagnostics")
        dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.destroyed.connect(lambda: setattr(self, "tolerance_window", None) if self.tolerance_window is dialog else None)
        dialog.resize(960, 700)
        self.tolerance_window = dialog
        body = Qt.QVBoxLayout(dialog)
        label = Qt.QLabel(f"{result['source_scope']} · {result['rounds']:,} matched observations"
                          f" · {result['cohort_sha256'][:12]}\n{result['assumption']}", wordWrap=True)
        body.addWidget(label)
        coverage, residuals, histogram = (Plot(title) for title in
                                           ("Tolerance sensitivity", "Signed residuals", "Residual histogram"))
        tabs = Qt.QTabWidget()
        for name, chart in (("Coverage", coverage), ("Residuals", residuals), ("Residual histogram", histogram)):
            tabs.addTab(chart, name)
        body.addWidget(tabs, 3)
        curves, errors, bins, intervals = [], [], [], []
        hist = result["histogram"]
        edges = [edge for edge in hist["edges"] for _ in range(2)]
        paired = result["paired_uncertainty"]
        names = {key: f"{name} · {key[:6]}" for key, name in result["names"].items()}
        if slices := result.get("historical_coverage"):
            tabs.addTab(self.historical_coverage_view(slices, names), "Historical coverage")

        def format_interval(values, scale=1.):
            return " – ".join(f"{value * scale:.6g}" for value in values) if values else "Unavailable"

        for key, form in result["formulas"].items():
            rows = form["coverage"]
            curves.append((names[key], [row["tolerance"] for row in rows], [row["coverage"] * 100 for row in rows]))
            step = max(1, len(form["residuals"]) // 500)
            errors.append((names[key], range(1, len(form["residuals"]) + 1, step), form["residuals"][::step]))
            bins.append((names[key], edges, [0, *(value for count in hist["counts"][key] for value in (count, count)), 0]))
            point = next(row for row in rows if row["tolerance"] == result["limit"])
            pair = paired["comparisons"].get(key)
            intervals.append((names[key], f"{point['within']}/{point['n']}", format_interval(point["wilson_95"], 100),
                              f"{pair['mae_difference']:.6g}" if pair else "Reference" if key == paired["reference"] else "Unavailable",
                              format_interval(pair["interval_95"] if pair else None)))
        coverage.draw(curves, "Tolerance (×)" if result["unit"] == "absolute" else "Tolerance (%)", "Coverage (%)")
        residuals.draw(errors, "Matched observation", "Estimate − actual (×)")
        histogram.draw(bins, "Estimate − actual (×)", "Count")
        tabs.setCurrentWidget(histogram)
        uncertainty = table(("Formula", "Within tolerance", "Pointwise Wilson 95% (%)", "Paired MAE difference (×)",
                             "Paired 95% interval (×)"))
        uncertainty.setAccessibleName("Matched uncertainty intervals")
        fill(uncertainty, intervals)
        body.addWidget(uncertainty, 2)
        note = paired.get("unavailable") or f"{paired['block_count']} blocks · Reference {names[paired['reference']]}."
        body.addWidget(Qt.QLabel(f"{note} {paired['assumption']}", wordWrap=True))
        export = Qt.QPushButton("Export verified diagnostics")
        body.addWidget(export)

        def save():
            target = export_target(dialog, "Export verified diagnostics", "matched-comparison.json", "JSON (*.json)")
            if target:
                self.submit(self.experiments, lambda: export_receipt(self.capture, target, result, research=self.research),
                            lambda _: self.window.status.setText("Verified matched diagnostics exported."))

        export.clicked.connect(save)
        dialog.show()

    def historical_coverage_view(self, slices, names):
        panel = Qt.QWidget()
        layout = Qt.QVBoxLayout(panel)
        filters = Qt.QFormLayout()
        dimension = choice((("Istanbul date", "date"), ("Actual multiplier", "multiplier")))
        selected = choice(())
        dimension.setAccessibleName("Historical coverage dimension")
        selected.setAccessibleName("Historical coverage slice")
        filters.addRow("Group by", dimension)
        filters.addRow("Slice", selected)
        layout.addLayout(filters)
        scope = Qt.QLabel(wordWrap=True)
        scope.setAccessibleName("Historical coverage cohort and exclusions")
        layout.addWidget(scope)
        results = table(("Formula", "Within selected tolerance", "Coverage (%)", "Wilson 95% (%)"))
        results.setAccessibleName("Historical slice coverage")
        layout.addWidget(results)

        def refresh_slice():
            index = selected.currentData()
            if index is None:
                return
            row = slices[dimension.currentData()][index]
            reasons = row["exclusions"]
            matched = row["matched_rows"]
            identity = row["cohort_sha256"] or "No matched cohort"
            scope.setText(f"{matched:,} matched of {row['archived_rows']:,} archived · {identity}\n"
                          f"Invalid outcome {reasons['invalid_outcome']:,} · Missing matched forecast "
                          f"{reasons['missing_matched_forecast']:,} · Outside current selection {reasons['outside_view']:,}")
            fill(results, [(names[key], f"{item['within']}/{matched}", f"{100 * item['coverage']:.2f}" if matched else "Unavailable",
                            " – ".join(f"{value * 100:.2f}" for value in item["wilson_95"]) if matched else "Unavailable")
                           for key, item in row["formulas"].items()])

        def refresh_dimension():
            rows = slices[dimension.currentData()]
            with QtCore.QSignalBlocker(selected):
                replace_choices(selected, [(row["label"], index) for index, row in enumerate(rows)])
                selected.setCurrentIndex(0 if rows else -1)
            refresh_slice()

        dimension.currentIndexChanged.connect(refresh_dimension)
        selected.currentIndexChanged.connect(refresh_slice)
        refresh_dimension()
        return panel

    def tick(self):
        for pool in self.pools:
            for future, finish in pool.ready():
                finish(future)
        if not self.ready:
            return
        now = monotonic()
        if now - self.last_sample >= 10:
            self.sample()
        if now - self.last_backup >= 120:
            self.last_backup = now
            self.maintain_backup()
        if now - self.last_queue >= 2:
            self.last_queue = now
            if not self.process or not self.process.is_alive():
                self.start_worker()
            if self.window.shell.current_page == "Experiment Manager" and not self.workspace_tasks.pending:
                self.submit(self.experiments, lambda: (experiments.jobs(self.research), list_datasets(self.research)),
                            self.experiments.display)
            elif (self.window.shell.current_page == "Research Coordinator" and not self.workspace_tasks.pending
                  and self.coordinator.workspace.currentWidget() is self.coordinator.plans):
                self.coordinator.plans.refresh()

    def close(self):
        self.ai.cancel()
        self.time_research.cancel_work()
        self.round_id_research.cancel()
        self.closing.set()
        self.timer.stop()
        if self.worker_stop:
            self.worker_stop.set()
        if self.process:
            self.process.join(timeout=.05)
        for pool in self.pools:
            pool.shutdown()
