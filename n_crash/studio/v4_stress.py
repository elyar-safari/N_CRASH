"""Run a sustained local chart, SQLite and offline research workload."""

import argparse
from contextlib import closing
from hashlib import file_digest
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sys
from statistics import quantiles
from threading import Event, Thread
from time import perf_counter, sleep


FINAL_JOB_GRACE_SECONDS = 15


def research_workload(home, stop, status):
    from n_crash import ai_research
    from n_crash.research_providers import REPLY_FIELDS, ProviderError, Response

    class SyntheticProvider:
        def __init__(self, provider, profile, *, model):
            self.provider = provider

        def submit(self, prompt, timeout, cancel):
            start = perf_counter()
            evidence = json.loads(prompt)
            materials = evidence["evidence"]
            if (evidence["previous_report"] is not None or materials["fixture"]["identity"] != "rational"
                    or len(materials["tool_results"]) != 2):
                raise ProviderError("failed", "The independent stress fixture received different evidence.")
            if cancel.wait(.12):
                raise ProviderError("cancelled", "The packaged workload ended.")
            result = dict.fromkeys(REPLY_FIELDS, "Synthetic provider acceptance.")
            result["expression"] = "(x^2-1)/(x-1)" if self.provider == "codex" else "x+1"
            return Response(result, {"input_tokens": 21, "output_tokens": 12}, perf_counter() - start)

    archive = home / "ai-research.sqlite3"
    profile = home / "research-cli-profiles"
    while not stop.is_set():
        task = ai_research.Task("Stress independent synthetic review", "independent", "rational", daily_calls=100,
                               tool_requests=({"tool": "mathematical_specification", "arguments": {"fixture": "rational"}},
                                              {"tool": "numerical_stability", "arguments": {}}))
        identifier = ai_research.create(archive, task)
        evidence = ai_research.read(archive, identifier)["evidence"]
        receipt = ai_research.start(archive, identifier, ai_research.approval_fingerprint(task, evidence),
                                    stop, profile, provider_factory=SyntheticProvider)
        if stop.is_set():
            break
        restored = ai_research.read(archive, identifier)
        independent = ai_research.verify_archive(archive, identifier)
        if (receipt != restored or restored["state"] != "completed"
                or independent["status"] != "independently_reconstructed"
                or [item["verification"]["status"] for item in restored["reports"]] != ["verified", "rejected"]
                or not restored["disagreements"][0]["resolved_by_reference"]):
            raise RuntimeError("The mock provider review did not preserve its independent domain verification.")
        if not status["sessions_verified"]:
            (home / "mock-research-receipt.json").write_text(json.dumps(restored, indent=2), encoding="utf-8")
        status["sessions_verified"] += 1
        stop.wait(290)


def seed_temporal_bets(path):
    from n_crash.storage import connect, save_message

    clock = "2025-01-01T10:00:00.000000+00:00"
    with closing(connect(path)) as db, db:
        session = db.execute("INSERT INTO capture_sessions(source,started,status) VALUES ('live',?,'synthetic betting fixture')",
                             (clock,)).lastrowid
        db.execute("INSERT INTO connections VALUES (?,'temporal-load',NULL,'http://127.0.0.1/',?,NULL)", (session, clock))
        for seq in range(1, 257):
            payload = json.dumps({"type": 1, "target": "OnBets", "arguments": [{"n": seq, "bid": 10 * seq}]})
            save_message(db, session, "temporal-load", seq, clock, "incoming", payload)


def temporal_workload(path, research, stop, simulation_ids, timings, status, *, integration=False):
    from n_crash import experiments
    from n_crash.betting_activity import activity_report
    from n_crash.calendar_features import historical_matrix
    from n_crash.datasets import create_dataset
    from n_crash.historical_temporal import Match, align_sequences, load_timeline, match_rounds
    from n_crash.istanbul import istanbul
    from n_crash.research_data import utc_text
    from n_crash.temporal_ablation import METHOD

    def timed(name, action):
        started = perf_counter()
        result = action()
        timings.setdefault(name, []).append((perf_counter() - started) * 1000)
        return result

    while not simulation_ids:
        if stop.wait(.1):
            return
    dataset = create_dataset(path, research)
    ablation = experiments.create(research, "Matched temporal features", METHOD, dataset=dataset["id"])
    cancelled = experiments.create(research, "Active cancellation control", "simulation",
                                   config=experiments.Configuration(draws=1999, size=1024))
    status.update(ablation=ablation, cancellation=cancelled, cancellation_requested_while_running=False)
    experiments.request(research, ablation, "queued")
    experiments.request(research, cancelled, "queued")
    if integration:
        from n_crash import automatic_discovery, registry_eval
        from n_crash.registry_features import POINT, PROBABILITY

        configuration = registry_eval.Configuration(((POINT, "1"), (PROBABILITY, "offline-research-2"),
            ("model:Huber regression", "1"), ("probability:random-forest", "offline-research-2"),
            ("model:Arithmetic mean", "1"), ("model:Damped log trend", "1"), ("model:Exponential regression", "1"),
            ("probability:weighted-average", "offline-research-2"),
            ("time-probability:logistic-regression:istanbul-time", "istanbul-time-replay-1")),
            evaluation_version=registry_eval.TIME_VALIDATION_VERSION, feature_groups=("multipliers", "calendar"),
            evaluation_window={"timestamp": "completion"})
        status["registry"] = experiments.create(research, "Stress matched Registry fit", registry_eval.METHOD,
                                                 dataset=dataset["id"], config=configuration)
        status["discovery_cancel"] = experiments.create(research, "Stress discovery cancellation", automatic_discovery.METHOD,
                config=automatic_discovery.Configuration(engine="gplearn", fixture="polynomial"))
        status["discovery_jobs"] = []
        status["statistics_jobs"] = []
        status["statistics_verified"] = []
        status["advanced_distribution_references"] = {"log_student_t_references": 0, "log_gaussian_mixture_references": 0}
        status["discovery_cancel_requested"] = False
        for identifier in (status["registry"], status["discovery_cancel"]):
            experiments.request(research, identifier, "queued")
    if integration:
        instrument = experiments.create(research, "Stress synthetic joint instrument likelihood",
                                         "synthetic-observation-likelihood",
                                         config=experiments.Configuration(seed=161803))
        tail = experiments.create(research, "Stress historical tail intervals", "historical-tail-uncertainty",
                                   dataset=dataset["id"], config=experiments.Configuration(seed=43, draws=20, size=16))
        status["new_mathematics_jobs"] = {instrument: "instrument_likelihood_references",
                                          tail: "tail_uncertainty_references"}
        new_jobs = (
            ("parametric-copula", dataset["id"], "parametric_copula_references"),
            ("hierarchical-bayes-sampling", None, "hierarchical_sampling_references"),
            ("temporal-recurrence", dataset["id"], "temporal_recurrence_references"),
            ("synthetic-instrument-model-selection", None, "instrument_selection_references"),
        )
        for method, cohort, criterion in new_jobs:
            identifier = experiments.create(research, f"Stress {method}", method, dataset=cohort,
                                             config=experiments.Configuration(seed=161803, draws=20, size=16,
                                                                              synthetic_count=400))
            status["new_mathematics_jobs"][identifier] = criterion
        status["new_mathematics_verified"] = []
        for identifier in status["new_mathematics_jobs"]:
            experiments.request(research, identifier, "queued")
    discovery_at = perf_counter()
    registry_archive = None
    next_sweep = 0.
    while not stop.is_set():
        if integration and perf_counter() >= discovery_at:
            fixture = ("polynomial", "random", "multiple", "missing")[len(status["discovery_jobs"]) % 4]
            identifier = experiments.create(research, f"Stress discovery {fixture}", automatic_discovery.METHOD,
                                            config=automatic_discovery.Configuration(fixture=fixture))
            experiments.request(research, identifier, "queued")
            status["discovery_jobs"].append(identifier)
            statistical = experiments.create(research, "Stress chronological distribution verification", "distribution",
                                             dataset=dataset["id"], config=experiments.Configuration(draws=20))
            experiments.request(research, statistical, "queued")
            status["statistics_jobs"].append(statistical)
            discovery_at += 290.
        if integration and not status["discovery_cancel_requested"]:
            job = experiments.read(research, status["discovery_cancel"])
            if job["experiment"]["state"] == "running" and any(
                    event["detail"].startswith("Searching with the local gplearn") for event in job["events"]):
                experiments.request(research, status["discovery_cancel"], "cancelling")
                status["discovery_cancel_requested"] = True
        if perf_counter() >= next_sweep:
            timeline = timed("timestamp_query", lambda: load_timeline(path))
            first = istanbul(utc_text(timeline.observations[0].round.start))
            last = istanbul(utc_text(timeline.observations[-1].round.start))
            clock = timed("date_clock_match", lambda: match_rounds(timeline, Match(group="clock", reference_time=first.time(),
                          start_date=first.date(), end_date=last.date(), tolerance_seconds=600)))
            keys = tuple(row.key for row in timeline.observations[1:3])
            sequences = timed("sequence_alignment", lambda: align_sequences(timeline, keys, 50, "both"))
            bets = timed("betting_receipts", lambda: activity_report(path))
            features, _ = timed("feature_calculation", lambda: historical_matrix([row.round for row in timeline.observations],
                                                                                lambda: None))
            if not clock or not sequences or bets["target_counts"]["OnBets"] < 256 or not len(features["calendar"]):
                raise RuntimeError("The temporal load returned incomplete fixture observations.")
            if integration:
                from n_crash.historical_diagnostics import diagnose
                from n_crash.registry_history import formula_errors, groups
                from n_crash.v4_verification import verify

                for identifier, criterion in status["new_mathematics_jobs"].items():
                    if (criterion not in status["new_mathematics_verified"]
                            and experiments.read(research, identifier)["experiment"]["state"] == "completed"):
                        verified = timed(criterion, lambda: verify(research, identifier, cancel=stop))
                        if not verified["passed"] or not verified["checks"].get(criterion):
                            raise RuntimeError("A new archived mathematics workload failed verification.")
                        status["new_mathematics_verified"].append(criterion)
                for identifier in status["statistics_jobs"]:
                    if identifier in status["statistics_verified"]:
                        continue
                    if experiments.read(research, identifier)["experiment"]["state"] == "completed":
                        verified = timed("statistical_verification", lambda: verify(research, identifier, cancel=stop))
                        if not verified["passed"] or not verified["checks"]["distribution_archive_references"]:
                            raise RuntimeError("The archived statistical workload failed independent verification.")
                        for key in status["advanced_distribution_references"]:
                            if not verified["checks"].get(key):
                                raise RuntimeError(f"The archived statistical workload omitted {key}.")
                            status["advanced_distribution_references"][key] += 1
                        status["statistics_verified"].append(identifier)
                if registry_archive is None:
                    candidate = experiments.read(research, status["registry"])
                    if candidate["experiment"]["state"] == "completed":
                        registry_archive = candidate
                        report = timed("registry_mathematical_verification", lambda: verify(research, status["registry"]))
                        status["registry_verified"] = report["passed"]
                        status["registry_methods"] = {row["method"]: row["status"]
                                                      for domain in groups(registry_archive).values()
                                                      for row in domain["candidates"]}
                if registry_archive is not None:
                    formula = groups(registry_archive)["multiplier"]["candidates"][0]["id"]
                    rows = timed("historical_error_coordinates", lambda: match_rounds(timeline, Match()))
                    evidence = timed("archived_formula_error_join", lambda: formula_errors(registry_archive, rows, formula))
                    errors = evidence["rows"]
                    if errors and "error_trace" not in status:
                        status["error_trace"] = [row["signed_error"] for row in errors[::max(1, (len(errors) + 499)//500)]]
                    if len(timings.get("archived_formula_error_join", ())) % 10 == 1:
                        receipt = timed("retrospective_diagnostics", lambda: diagnose(rows, cancel=stop))
                        status["descriptive_rows"] = receipt["rows"]
            next_sweep = perf_counter() + 29
        if not status["cancellation_requested_while_running"]:
            phase = experiments.read(research, cancelled)["experiment"]["state"]
            if phase == "running":
                experiments.request(research, cancelled, "cancelling")
                status["cancellation_requested_while_running"] = True
        stop.wait(.05)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--without-jobs", action="store_true")
    parser.add_argument("--require-frozen", action="store_true")
    parser.add_argument("--loopback", action="store_true")
    parser.add_argument("--exercise-recovery", action="store_true")
    parser.add_argument("--report-formats", action="store_true", help="Also export Markdown, HTML, CSV and PDF.")
    parser.add_argument("--temporal-workload", action="store_true", help="Exercise frozen temporal queries and feature studies.")
    parser.add_argument("--integration-workload", action="store_true", help="Add discovery, Registry fitting and error overlays.")
    parser.add_argument("--ai-research-workload", action="store_true", help="Add local mock provider review and archive verification.")
    args = parser.parse_args(argv)
    if args.seconds < 5:
        parser.error("Choose at least five seconds.")
    if args.require_frozen and not getattr(sys, "frozen", False):
        parser.error("Run this benchmark from the exact packaged Windows executable.")
    if args.exercise_recovery and (args.baseline or args.without_jobs or args.seconds < 150):
        parser.error("Lease recovery needs an active research worker and at least 150 seconds.")
    if args.temporal_workload and (args.baseline or args.without_jobs):
        parser.error("The temporal workload requires an active V4 research worker.")
    if args.integration_workload and (not args.temporal_workload or args.seconds < 180):
        parser.error("Integration coverage requires the temporal workload and at least 180 seconds.")
    if args.ai_research_workload and not args.integration_workload:
        parser.error("AI research coverage requires the integration workload.")
    args.output.mkdir(parents=True, exist_ok=False)

    from multiprocessing import freeze_support
    import os
    import sqlite3

    import psutil
    from PySide6 import QtCore, QtWidgets

    freeze_support()
    os.environ["N_CRASH_DATA_DIR"] = str(args.output.resolve())
    from n_crash import experiments, gui
    from n_crash.model_provenance import software_identity
    from n_crash.research_control import ResearchCancelled
    from n_crash.reliability import browser_usage
    from n_crash.storage import connect, utc
    from n_crash.studio.v4_acceptance import FixtureHTTP
    from n_crash.v4_health import gpu_status, sha256, verify_database
    from n_crash.v4_reports import export

    folder = args.output / "databases"
    folder.mkdir()
    target = folder / "capture.sqlite3"
    with closing(connect(args.fixture, read_only=True)) as source, closing(sqlite3.connect(target)) as copy:
        source.backup(copy)
    if args.temporal_workload:
        seed_temporal_bets(target)
    with args.fixture.open("rb") as stream:
        fixture_hash = file_digest(stream, "sha256").hexdigest()
    app = QtWidgets.QApplication([])
    start = perf_counter()
    window = gui.Window(v4=not args.baseline)
    window.show()
    loopback = args.require_frozen or args.loopback
    while "SQLite connected" not in window.stats_header.text() or (not loopback and not window.replay.indices) or (
            window.v4 and not window.v4.ready):
        app.processEvents()
        if perf_counter() - start >= 35:
            raise RuntimeError("The local baseline chart archive could not be loaded.")
        sleep(.005)
    startup = perf_counter() - start
    local_browser = None
    if loopback:
        local_browser = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHTTP)
        Thread(target=local_browser.serve_forever, daemon=True).start()
        window.embedded_browser.address.setText(f"http://127.0.0.1:{local_browser.server_port}")
        window.open_page("Built-in Browser")
        deadline = perf_counter() + 25
        while window.embedded_browser.navigation != "Loaded" and perf_counter() < deadline:
            app.processEvents()
            sleep(.01)
        if window.embedded_browser.navigation != "Loaded":
            raise RuntimeError("The disposable browser fixture did not load.")
    replay_chart = bool(window.replay.indices)
    if replay_chart:
        window.open_page("Formula Comparison")
        chart_view = window.replay.chart
    else:
        window.open_page("V4 Data Intelligence")
        quality = window.v4.quality
        quality.audit()
        deadline = perf_counter() + 30
        while quality.last is None and perf_counter() < deadline:
            app.processEvents()
            sleep(.01)
        if quality.last is None:
            raise RuntimeError("The disposable quality chart fixture did not load.")
        quality.tabs.setCurrentWidget(quality.timeline)
        chart_view = quality.timeline.chart
    with closing(connect(target, read_only=True)) as db:
        initial_errors = db.execute("SELECT count(*) FROM application_errors").fetchone()[0]
    running = Event()
    writes, failures, latencies, chart, samples, job_ids, reports = [], [], [], [], [], [], []
    queued_at = {}
    additional_exports = {suffix: [] for suffix in ("md", "html", "csv", "pdf")} if args.report_formats else {}
    proc = psutil.Process()
    proc.cpu_percent()
    psutil.cpu_percent()
    temporal_timings, temporal_status = {}, {}
    research_status = {"provider_execution": "local mocks", "network_requests": 0, "sessions_verified": 0}

    def run_temporal():
        try:
            temporal_workload(target, window.v4.research, running, job_ids, temporal_timings, temporal_status,
                              integration=args.integration_workload)
        except ResearchCancelled:
            if not running.is_set():
                failures.append("The temporal workload was interrupted.")
                running.set()
        except (RuntimeError, ValueError, OSError, sqlite3.Error) as error:
            failures.append(f"Temporal workload {type(error).__name__}: {error}")
            running.set()

    def run_research():
        try:
            research_workload(args.output, running, research_status)
        except (RuntimeError, ValueError, OSError, sqlite3.Error) as error:
            failures.append(f"AI research workload {type(error).__name__}: {error}")
            running.set()

    def writer():
        try:
            with closing(connect(target)) as db:
                index = 0
                while not running.wait(.035):
                    begin = perf_counter()
                    with db:
                        db.execute("""INSERT INTO capture_sessions(source,started,status)
                                      VALUES ('synthetic stress fixture',?,'ended')""", (utc(),))
                    writes.append((perf_counter() - begin) * 1000)
                    index += 1
                    if index % 8 == 0:
                        window.rounds_committed.emit()
                    if window.v4 and not args.without_jobs and index % 850 == 1:
                        identifier = experiments.create(window.v4.research, f"Stress trial {index}", "simulation",
                                                        config=experiments.Configuration(seed=index, draws=(
                                                            800 if args.exercise_recovery and index == 1 else 160)))
                        job_ids.append(identifier)
                        experiments.request(window.v4.research, identifier, "queued")
                        queued_at[identifier] = perf_counter()
                    if window.v4 and index % 128 == 0 and len(reports) < len(job_ids):
                        identifier = job_ids[len(reports)]
                        if experiments.read(window.v4.research, identifier)["experiment"]["state"] == "completed":
                            begin = perf_counter()
                            export(window.v4.research, identifier, args.output / f"report-{len(reports) + 1}.json")
                            reports.append((perf_counter() - begin) * 1000)
                            if additional_exports:
                                suffix = tuple(additional_exports)[(len(reports) - 1) % len(additional_exports)]
                                begin = perf_counter()
                                export(window.v4.research, identifier, args.output / f"report-{len(reports)}.{suffix}")
                                additional_exports[suffix].append((perf_counter() - begin) * 1000)
        except Exception as error:
            failures.append(type(error).__name__)
            running.set()

    def percentile(values, level=95):
        return quantiles(values, n=100, method="inclusive")[level - 1] if len(values) > 1 else next(iter(values), None)

    def snapshot(elapsed):
        return {"fixture_sha256": fixture_hash, "v4": not args.baseline, "seconds": elapsed,
                "research_workload": bool(window.v4 and not args.without_jobs),
                "startup_seconds": startup, "gui_heartbeat_p50_ms": percentile(latencies, 50),
                "gui_heartbeat_p95_ms": percentile(latencies),
                "gui_heartbeat_p99_ms": percentile(latencies, 99),
                "gui_heartbeat_samples": len(latencies), "chart_update_p95_ms": percentile(chart),
                "chart_interactions": len(chart), "writes": len(writes), "write_p95_ms": percentile(writes),
                "writes_per_second": len(writes) / elapsed if elapsed else None,
                "report_exports": len(reports), "report_export_p95_ms": percentile(reports),
                "additional_report_formats": {suffix: {"exports": len(durations), "p95_ms": percentile(durations)}
                                              for suffix, durations in additional_exports.items()},
                "worker_errors": failures.copy(), "samples": samples.copy(), "experiments_queued": len(job_ids)}

    worker = Thread(target=writer, name="sqlite-stress", daemon=True)
    loop = QtCore.QEventLoop()
    timer = QtCore.QTimer(interval=20, timerType=QtCore.Qt.TimerType.PreciseTimer)
    started = previous = perf_counter()
    last_progress = 0
    injected = window_closed_early = False
    error_chart_loaded = False
    error_chart_interactions = []

    def heartbeat():
        nonlocal previous, last_progress, injected, window_closed_early, error_chart_loaded
        now = perf_counter()
        if not window.isVisible() or (window.v4 and window.v4.closing.is_set()):
            window_closed_early = True
            loop.quit()
            return
        latencies.append((now - previous) * 1000)
        previous = now
        if len(latencies) % 10 == 0:
            at = perf_counter()
            if replay_chart:
                window.replay.seek.setValue((len(latencies) // 10) % 20)
            else:
                metric = quality.timeline.metric
                metric.setCurrentIndex((len(latencies) // 10) % metric.count())
            chart_view.grab()
            chart.append((perf_counter() - at) * 1000)
            if args.exercise_recovery and not injected and job_ids and window.v4.process.is_alive():
                first = experiments.read(window.v4.research, job_ids[0])["experiment"]
                if first["state"] == "running" and 0 < first["progress"] < 1 and first["checkpoint"]:
                    window.v4.process.kill()
                    injected = True
        if args.integration_workload and len(latencies) % 250 == 0 and (trace := temporal_status.get("error_trace")):
            plot = window.v4.historical.error_chart
            before = perf_counter()
            if not error_chart_loaded:
                plot.draw([("Signed archived error", range(1, len(trace) + 1), trace)], "Matched observation", "Error (×)")
                error_chart_loaded = True
            plot.grab()
            error_chart_interactions.append((perf_counter() - before) * 1000)
        seconds = now - started
        if int(seconds) // 30 > last_progress:
            last_progress = int(seconds) // 30
            app_memory = proc.memory_info()
            memory = psutil.virtual_memory()
            info = {"elapsed": seconds, "cpu_percent": proc.cpu_percent(), "rss_bytes": app_memory.rss,
                    "private_commit_bytes": getattr(app_memory, "private", None), "browser": browser_usage(proc),
                    "system_cpu_percent": psutil.cpu_percent(), "system_ram_percent": memory.percent,
                    "system_ram_available_bytes": memory.available}
            if window.v4 and window.v4.last_health:
                info["worker"] = window.v4.last_health.get("worker")
                info["worker_limit_status_mib"] = window.v4.last_health.get("worker_limit_status_mib")
                info["gpu"] = window.v4.last_health.get("gpu")
            samples.append(info)
            if last_progress % 10 == 0:
                (args.output / "progress.json").write_text(json.dumps(snapshot(seconds), indent=2), encoding="utf-8")
        if seconds >= args.seconds or failures:
            loop.quit()

    timer.timeout.connect(heartbeat)
    worker.start()
    temporal_thread = Thread(target=run_temporal, daemon=True) if args.temporal_workload else None
    research_thread = Thread(target=run_research, daemon=True) if args.ai_research_workload else None
    if temporal_thread is not None:
        temporal_thread.start()
    if research_thread is not None:
        research_thread.start()
    timer.start()
    try:
        loop.exec()
    finally:
        timer.stop()
        running.set()
        worker.join(timeout=10)
        if temporal_thread is not None:
            temporal_thread.join(timeout=10)
        if research_thread is not None:
            research_thread.join(timeout=10)
        if not window_closed_early:
            window.close()
        app.processEvents()
        if local_browser is not None:
            local_browser.shutdown()
            local_browser.server_close()
    receipt = snapshot(previous - started)
    with closing(connect(target, read_only=True)) as db:
        application_errors = db.execute("SELECT count(*) FROM application_errors").fetchone()[0] - initial_errors
    receipt.update({"gpu": gpu_status(), "capture_integrity_schema": verify_database(target),
                    "application_errors": application_errors, "build": software_identity(),
                    "window_closed_early": window_closed_early,
                    "scope": "Disposable synthetic database, loopback browser and offline simulations"})
    if args.require_frozen:
        receipt.update(executable_sha256=sha256(Path(sys.executable)), loopback_browser_loaded=True)
    if research_thread is not None:
        research_status["archive_integrity"] = verify_database(args.output / "ai-research.sqlite3")
        receipt["ai_research_workload"] = research_status
        if research_thread.is_alive() or research_status["sessions_verified"] < (6 if args.seconds >= 1800 else 1):
            failures.append("The sustained mock provider and independent verification workload did not complete.")
    if window.v4:
        jobs = {job["id"]: job["state"] for job in experiments.jobs(window.v4.research)}
        states = [jobs.get(identifier) for identifier in job_ids]
        eligible = [identifier for identifier, at in queued_at.items() if previous - at >= FINAL_JOB_GRACE_SECONDS]
        exported = set(job_ids[:len(reports)])
        receipt["experiments_completed"] = states.count("completed")
        receipt["experiment_failures"] = states.count("failed")
        receipt["experiment_acceptance"] = {
            "final_job_grace_seconds": FINAL_JOB_GRACE_SECONDS,
            "eligible": len(eligible),
            "unfinished_eligible": sum(jobs.get(identifier) != "completed" for identifier in eligible),
            "unexported_eligible": sum(identifier not in exported for identifier in eligible),
        }
        recovered = experiments.read(window.v4.research, job_ids[0]) if job_ids else None
        receipt["recovery"] = {"worker_exit_injected": injected,
                               "lease_expired_events": sum("lease expired" in event["detail"]
                                                           for event in recovered["events"]) if recovered else 0,
                               "job_completed": bool(recovered and recovered["experiment"]["state"] == "completed")}
        receipt["research_integrity_schema"] = verify_database(window.v4.research)
        if args.temporal_workload:
            ablation = jobs.get(temporal_status.get("ablation"))
            cancelled = jobs.get(temporal_status.get("cancellation"))
            receipt["temporal_workload"] = {"latencies": {name: {"count": len(values), "p95_ms": percentile(values)}
                                                           for name, values in temporal_timings.items()},
                                            "ablation_state": ablation, "cancellation_state": cancelled,
                                            "cancellation_requested_while_running": temporal_status.get("cancellation_requested_while_running")}
            if ablation != "completed" or cancelled != "cancelled" or not temporal_status.get("cancellation_requested_while_running"):
                failures.append("Temporal experiment or active cancellation did not finish.")
            if args.integration_workload:
                keys = temporal_status.get("discovery_jobs", ())
                evaluated = [experiments.read(window.v4.research, key) for key in keys if jobs.get(key) == "completed"]
                unsupported = sum(item["result"]["calculation"]["findings"]["status"] == "no_supported_relationship"
                                  for item in evaluated)
                integration = {"registry_state": jobs.get(temporal_status.get("registry")),
                               "registry_mathematically_verified": temporal_status.get("registry_verified"),
                               "registry_methods": temporal_status.get("registry_methods", {}),
                               "descriptive_rows": temporal_status.get("descriptive_rows", 0),
                               "statistical_jobs_verified": len(temporal_status.get("statistics_verified", ())),
                               "new_mathematics_verified": temporal_status.get("new_mathematics_verified", []),
                               "advanced_distribution_references": temporal_status.get("advanced_distribution_references", {}),
                               "discovery_queued": len(keys), "discovery_completed": len(evaluated),
                               "discovery_no_supported_relationship": unsupported,
                               "discovery_cancellation_state": jobs.get(temporal_status.get("discovery_cancel")),
                               "discovery_cancel_requested_while_searching": temporal_status.get("discovery_cancel_requested"),
                               "archived_error_chart_interactions": len(error_chart_interactions),
                               "archived_error_chart_p95_ms": percentile(error_chart_interactions)}
                receipt["integration_workload"] = integration
                if (integration["registry_state"] != "verified" or not integration["registry_mathematically_verified"]
                        or list(integration["registry_methods"].values()).count("Evaluated") != 9
                        or len(integration["new_mathematics_verified"]) != len(temporal_status["new_mathematics_jobs"])
                        or not integration["descriptive_rows"] or not integration["statistical_jobs_verified"] or not evaluated
                        or (args.seconds >= 600 and not unsupported)
                        or integration["discovery_cancellation_state"] != "cancelled"
                        or not integration["discovery_cancel_requested_while_searching"] or not error_chart_interactions):
                    failures.append("An integration study, active discovery cancellation or archived error chart did not complete.")
            receipt["worker_errors"] = failures.copy()
    (args.output / "benchmark.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    queue_acceptance = receipt.get("experiment_acceptance", {})
    heartbeat_p95 = receipt["gui_heartbeat_p95_ms"]
    if (failures or worker.is_alive() or window_closed_early or application_errors
            or receipt["seconds"] < args.seconds or heartbeat_p95 is None or heartbeat_p95 >= 100
            or receipt.get("experiment_failures") or queue_acceptance.get("unfinished_eligible")
            or queue_acceptance.get("unexported_eligible")
            or (args.exercise_recovery and (not injected or receipt["recovery"]["lease_expired_events"] != 1
                                           or not receipt["recovery"]["job_completed"]))):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
