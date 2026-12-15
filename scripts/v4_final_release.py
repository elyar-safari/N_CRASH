"""Consolidate the final Windows V4 candidate release evidence."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
from pathlib import Path
import re
from shutil import copy2
from statistics import median
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import pefile

from n_crash.comparison_diagnostics import build_receipt
from n_crash.storage import SCHEMA_VERSION
from n_crash.v4_store import MIGRATIONS
from n_crash.v4_verification import DEVELOPMENT_END, PROTOCOL_SHA256, reference_checks, supplementary_references
from scripts.v4_audit import (NATIVE_NAMES, ROLLBACK, ROOT, bundle_inventory, checks, digest, git, info,
                              markdown, tests, write_csv, write_json)
from scripts.v4_completion_audit import PENDING_ITEMS


NAME = "N_CRASH_V4_FINAL_RELEASE_AUDIT"
BASELINE = "N_CRASH_V4_OPTIMIZER_EVIDENCE_AUDIT"
REVISION = "v4-final-release-candidate-20261130"
PREFLIGHT = "v4-final-release-preflight-20261130"
AUDITS = {
    "N_CRASH_V4_COMPLETE_AUDIT": "7e689de1e0ffddedd82607f0d3f66ade2e81241b8298d3d800fcb3cb45b1fa48",
    "N_CRASH_V4_FOLLOWUP_AUDIT": "648e6b3c1f8ca2bc709170b8d0d3f6c538a3b97bee9caf25a8d6c6f4352cb418",
    "N_CRASH_V4_WORKER_CHARTS_AUDIT": "aee10a42d52542b74d1ec47a1ab3dddc03a447c0adf2992117b41dbd9c4dc60b",
    "N_CRASH_V4_COMPLETION_AUDIT": "03e151317617617d8fc38b6707450247f3a9eecc154887b7db1bcad0de54c3a8",
    "N_CRASH_V4_COMPARISON_AUDIT": "8483cb3156b4a205c8db2ab3c0ade838624ce140456aaf373e9348d58f20b286",
    "N_CRASH_V4_SYMBOLIC_AUDIT": "363b39b6986e29b819c7bc6022a0e67a0cb628e8c297388f5cf35b03fb120fc4",
    "N_CRASH_V4_BENCHMARK_REPLAY_AUDIT": "62265c789cddd87877cf70939a6ddfa4ff0d2ab80509575e7ee8a2ed630b01ee",
    "N_CRASH_V4_SEQUENCE_REPLAY_AUDIT": "6726a57b65fb85da59f8d44a710fa968f101003fe783cf15b6eb51ad73a8c345",
    BASELINE: "ebba38a576dec115107d32c60b5597a83680cc8186400c5c71c95a31e7516c59",
}
BLOCKERS = {
    "V4-40-003": "Verify a publisher-patched and compatible Windows Qt WebEngine binding and DLL closure.",
    "V4-40-004": "Verify a compatible patched OpenSSL 3.5 LTS Windows runtime for the frozen CPython ABI.",
    "V4-51-017": "Promote the desktop shortcut after the native security gates and release acceptance pass.",
}
CATEGORIES = (
    (1, "External dependency blockers", "03-005 30-002 30-003 30-004 30-005 30-006 30-007 35-001 40-002 40-003 40-004 51-012 51-017"),
    (2, "Missing regression coverage", "08-018 11-015 39-016 40-011 40-012 40-014"),
    (3, "Missing numerical verification", "12-032 14-009 15-005 15-007 16-011 16-012 17-010 18-004 19-007 24-011 28-009 34-001 34-003 34-007 34-012 34-013 35-004 35-007"),
    (4, "Missing implementation", "11-009 12-022 12-028 19-001 20-012 29-013 33-003 36-009 36-013 36-014 36-015 45-001"),
    (5, "Missing GUI verification", "27-022 29-018 41-001 41-013 42-016 42-017 42-019 43-003 43-006 43-007 43-011 43-017 43-018 46-011 46-012"),
    (6, "Missing packaged executable evidence", "40-001 40-005 47-001 47-002 47-006 47-011 50-001 50-004 50-009 50-010 50-011 50-012"),
)
RESOLVED = {
    "V4-11-015": ("n_crash/v4_store.py", "evidence/release-controls.json; evidence/final-controls.xml",
                   "Failures at all three remaining boundaries of a version-1 sidecar rolled back the full transaction. Clean retries preserved schema integrity and archived rows."),
    "V4-12-022": ("n_crash/v4_math.py; scripts/v4_dependency_benchmark.py", "evidence/dependency-benchmark.json",
                   "Pandas and NumPy were measured on identical distribution summary vectors. The selected production NumPy path agrees with all reference values."),
    "V4-12-028": ("n_crash/v4_math.py; scripts/v4_dependency_benchmark.py", "evidence/dependency-benchmark.json; evidence/optional-wheel-provenance.json",
                   "An isolated compatible Numba kernel reproduced strict threshold counting and measured cold compilation and warm calls against NumPy."),
    "V4-15-012": ("n_crash/v4_diagnostics.py; n_crash/v4_reports.py", "evidence/final-controls.xml",
                   "Bayesian diagnostics and exports identify retrospective conditional exchangeability and provide no forecast."),
    "V4-18-004": ("n_crash/v4_diagnostics.py", "evidence/final-controls.xml; evidence/scientific-fixture.json",
                   "The measured leakage outside a common peak band matches a separate one-sided DFT on an off-grid signal."),
    "V4-19-014": ("n_crash/v4_math.py; n_crash/experiments.py; n_crash/v4_store.py", "evidence/release-controls.json",
                   "The seeded Monte Carlo job reproduces in the research sidecar, refuses historical attachment, and leaves capture storage byte-identical."),
    "V4-27-001": ("n_crash/comparison_diagnostics.py; n_crash/studio/v4_desktop.py", "evidence/matched-comparison.json; evidence/desktop.json; evidence/release-controls.json",
                   "The exact workspace and archived numeric and protected symbolic fixtures verify residuals, intervals and export for matched historical replay."),
    "V4-27-022": ("n_crash/comparison_diagnostics.py; n_crash/studio/v4_desktop.py", "evidence/matched-comparison.json; evidence/comparison-audit.json",
                   "The exact synthetic series is labeled, and its values and receipt recompute from the pinned immutable archive."),
    "V4-31-004": ("n_crash/ai_assistant.py; n_crash/studio/v4_services.py", "evidence/desktop.json; evidence/final-controls.xml",
                   "The exact desktop fixture selected two archived experiments and streamed both permitted citation IDs."),
    "V4-31-005": ("n_crash/ai_assistant.py; n_crash/v4_verification.py", "evidence/release-controls.json",
                   "A controlled local response cited the rejected experiment and both matching verification findings. The HTTP request omitted the private title and left the archive byte-identical."),
    "V4-31-007": ("n_crash/ai_assistant.py", "evidence/assistant-intervals.json; evidence/final-controls.xml",
                   "The local protocol fixture distinguished posterior credible, IID bootstrap and Wilson simulation intervals."),
    "V4-34-007": ("n_crash/v4_math.py; scripts/v4_dependency_benchmark.py", "evidence/dependency-benchmark.json; DEPENDENCY_BENCHMARK_REPORT.md",
                   "The JIT measurement includes cold cost, warm cost, exact output and break-even call counts for the evaluated V4 kernel."),
    "V4-40-011": ("n_crash/storage.py; n_crash/v4_store.py; n_crash/experiments.py", "evidence/release-controls.json; evidence/preservation-final.json",
                   "Read-only capture queries and negative DDL, misrouted experiment write and future version controls passed without state changes."),
    "V4-50-001": ("n_crash/studio/v4_stress.py", "evidence/matched-performance.json",
                   "Startup was measured for two exact builds on the same host and disposable fixture."),
    "V4-50-009": ("n_crash/studio/v4_stress.py", "evidence/matched-performance.json",
                   "Application process CPU was sampled in a matched local chart and SQLite workload."),
    "V4-50-010": ("n_crash/studio/v4_stress.py", "evidence/matched-performance.json",
                   "Application RSS and private commit were recorded for both exact builds in the matched workload."),
    "V4-50-012": ("n_crash/studio/v4_stress.py", "evidence/matched-performance.json",
                   "Both exact builds report SQLite writes per second under the matched chart and SQLite workload."),
}
SCOPED = {
    "V4-15-005": "Exact posterior predictive checks cover the conjugate threshold fit. Independent predictive checks for other historical Bayesian fits remain open.",
    "V4-15-007": "Conjugate predictive moments and intervals have independent references. Model-specific sensitivity, calibration and convergence coverage remains open.",
    "V4-26-001": "Fitted replay and benchmark receipts are verified. Complete the remaining fitting and optimizer paths.",
    "V4-26-007": "Benchmark solver and tree settings are covered. Complete the remaining Formula Laboratory and Phase 2 settings.",
    "V4-26-008": "Benchmark stopping receipts distinguish tolerance, iteration limits and fixed budgets. Extend all fit and search paths.",
    "V4-24-011": "The verification receipt now records gaps, distinct values and lag-one dependence. Formal applicability checks remain.",
    "V4-30-012": "A loopback fixture verifies the configured context limit. Provider-specific token budgeting remains open.",
    "V4-31-015": "The assistant rejects citation IDs outside approved evidence. Numeric or narrative claims still require review.",
    "V4-39-002": "Connected uptime is measured in a controlled fixture. Sustained uptime in an authorized provider session remains open.",
    "V4-39-008": "The clock-controlled fixture recovers from a five-second interruption. Authorized provider recovery remains open.",
    "V4-47-006": "Exact sustained testing measures JSON export. Matched Markdown, HTML, CSV and PDF load measurements remain open.",
}

OPTIMIZER_PATHS = (
    ("Benchmark probabilities", "n_crash/research_models.py; n_crash/sequence_models.py", "Logistic, HMM and AdamW sequence", "Verified versioned receipts", "Read stored setup, scope, objective history where available, stopping and held-out output."),
    ("Benchmark trees", "n_crash/research_models.py", "CatBoost, LightGBM, XGBoost and two forests", "Verified scoped versioned receipts", "Effective settings and round counts recorded. CatBoost provides objective history. Other histories retain explicit unavailability."),
    ("Benchmark calibration and diagnostics", "n_crash/research_models.py", "Platt, isotonic, weighted and stacked ensembles, Isolation Forest", "Mixed", "Logistic paths share the optimizer receipt. Archive categorical no-iteration, out-of-bounds policy and remaining Isolation Forest provenance."),
    ("Symbolic native and adapters", "n_crash/formula_search.py; n_crash/formula_lab.py", "Native grid, random, evolution and optional Optuna/PySR/gplearn", "Search receipts and protected fitted replay", "Archive each provider's effective initialization, objective progression and exact termination path, including cancellations and unavailable fields."),
    ("Symbolic coefficient fit", "n_crash/formula_library.py", "Centered formula calibration and affine symbolic coefficients", "Deterministic fitted state and replay", "Record direct computation and precision policy with near-singular controls."),
    ("Point ARIMA and event models", "n_crash/formula_library.py", "ARIMA/SARIMA least squares and point HMM", "Fitted parameters and scoped diagnostics", "Archive initial values, bounds, tolerances and optimizer termination through both point readers."),
    ("Other point estimators", "n_crash/formula_library.py; n_crash/round_context.py", "Ridge, BayesianRidge, quantile/HiGHS, Huber and gradient boosting", "Partial settings and fitted replay", "Distinguish direct solvers, iterative limits and configured fixed boosting iterations with family-specific precision."),
    ("Calendar and regime fits", "n_crash/adaptive_time.py", "Switching BFGS, spline/Ridge and fixed-kernel Gaussian process", "Partial settings and fitted replay", "Record BFGS initialization and status, closed-form fit roles, and explicit disabled kernel search."),
    ("Phase 2 and transfer diagnostics", "n_crash/phase2.py; n_crash/phase2_models.py; n_crash/time_validation.py", "Nested bounded/Optuna tuning, ablations, transfer forests and temporal stacking", "Partitions and mixed optimizer evidence", "Use versioned receipts for direct fitting calls. Distinguish budget, patience, cancel and exhaustion in tuning."),
    ("Formula Builder minimum", "n_crash/formula_builder.py", "Sampled bracket followed by bounded minimization", "Local result and evaluation count", "Persist bounds, tolerance, bracket fallback and solver messages if the result is archived."),
    ("Distribution fits and diagnostics", "n_crash/v4_math.py; n_crash/formula_library.py; n_crash/research_statistics.py", "SciPy positive distribution fits and finite covariance/linear algebra", "Parameters and descriptive verification", "Record family-specific solver versus direct solution and underlying numerical precision."),
    ("Observation-scoped estimates", "n_crash/high_threshold.py; n_crash/live_formula_models.py", "Closed-form shrinkage and existing Formula Laboratory kernel reuse", "Scoped archive evidence", "Record direct estimators as non-iterative and carry upstream optimizer evidence where a causal fit is archived."),
    ("Change points and historical inference", "n_crash/temporal_diagnostics.py; n_crash/v4_diagnostics.py; n_crash/v4_math.py", "PELT, stationarity diagnostics, Beta-binomial and simulation", "Selected scope and numerical controls", "Record search penalty/constraints and deterministic, analytic or seeded sampling classification as applicable."),
)


def baseline_rows():
    with (ROOT / BASELINE / "REQUIREMENT_TRACEABILITY_MATRIX.csv").open(encoding="utf-8-sig", newline="") as stream:
        source = csv.DictReader(stream)
        fields, rows = source.fieldnames, list(source)
    if Counter(row["status"] for row in rows) != {"Verified": 776, "Partially implemented": 139, "Blocked": 3,
                                                   "Deferred": 7, "Not applicable": 48}:
        raise ValueError("Unexpected baseline requirement totals.")
    return fields, rows


def queue(row):
    identifier = row["id"]
    short = identifier.removeprefix("V4-")
    priority, category = next(((number, label) for number, label, items in CATEGORIES if short in items.split()),
                              (4, "Incomplete integration"))
    pending = SCOPED.get(identifier, BLOCKERS.get(identifier, PENDING_ITEMS.get(short)))
    if not pending:
        raise ValueError(f"No scoped work recorded for {identifier}.")
    return {"priority": priority, "category": category, "id": identifier, "section": row["section"],
            "description": row["description"], "previous_status": row["status"], "next_evidence": pending}


def write_queue(path, rows):
    selected = sorted((queue(row) for row in rows if row["status"] in ("Partially implemented", "Blocked")),
                      key=lambda row: (row["priority"], row["id"]))
    write_csv(path, tuple(selected[0]), selected)
    return selected


def pe_versions(path):
    with pefile.PE(str(path), fast_load=True) as module:
        module.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]])
        values = {}
        for blocks in getattr(module, "FileInfo", ()):
            for block in blocks:
                for table in getattr(block, "StringTable", ()):
                    values.update(table.entries)
        result = {}
        for name in ("FileVersion", "ProductVersion", "ProductName", "CompanyName"):
            value = values.get(name.encode())
            result[name] = value.decode("utf-8", "replace") if value else None
        return result


def candidate_checks(receipts, executable):
    folder = receipts / "packaged-acceptance"
    desktop = info(folder / "desktop.json")
    smoke = info(receipts / "packaged-smokes.json")
    performance = info(receipts / "stress/benchmark.json")
    source = info(receipts / "package-source.json")
    checksum = digest(executable)
    identity = desktop["build"]
    revision = git("rev-parse", REVISION)
    if (identity["revision"] != revision or identity["origin"] != "embedded-build-identity"
            or performance["build"] != identity or executable.name != "N_CRASH_RESEARCH_STUDIO_V4.exe"
            or any(receipt["executable_sha256"] != checksum for receipt in (performance, smoke, source))):
        raise ValueError("The exact candidate receipts or benchmark identify a different executable.")
    if any(module["status"] == "different" for module in source["modules"].values()):
        raise ValueError("The packaged bytecode differs from the audited source.")
    if any(module["status"] == "absent" and not name.startswith(("n_crash.mobile_", "n_crash.companion"))
           for name, module in source["modules"].items()):
        raise ValueError("The frozen package is missing an application module.")
    if (len(set(desktop["checks"])) < 67 or len(desktop["screenshots"]) != 15
            or not {"AI Assistant offered both archived experiments", "Loopback inference streamed bounded research context"}
            <= set(desktop["checks"]) or len(smoke["tests"]) != 7
            or any(row["exit_code"] for row in smoke["tests"])):
        raise ValueError("The exact Windows acceptance receipt is incomplete.")
    for item in desktop["screenshots"]:
        if digest(folder / "screenshots" / item["file"]) != item["sha256"]:
            raise ValueError(f"The native screenshot does not match its receipt: {item['file']}")
    for row in smoke["tests"]:
        if "renderers_observed" in row and (not row["renderers_observed"] or row["sandbox_disabling_flags"]):
            raise ValueError("The native browser acceptance requires sandboxed renderer evidence.")
    if (performance["seconds"] < 1800 or performance["gui_heartbeat_p95_ms"] >= 100
            or performance["application_errors"] or performance["worker_errors"] or performance["experiment_failures"]
            or performance["recovery"] != {"worker_exit_injected": True, "lease_expired_events": 1, "job_completed": True}
            or performance["experiments_completed"] != performance["experiments_queued"]
            or not performance["report_exports"] or not performance["loopback_browser_loaded"]):
        raise ValueError("The sustained exact candidate did not pass the documented performance or recovery controls.")
    if (performance["capture_integrity_schema"] != SCHEMA_VERSION
            or performance["research_integrity_schema"] != len(MIGRATIONS)):
        raise ValueError("The benchmark database integrity checks returned unexpected schemas.")
    if len(performance["samples"]) < 60 or not any(
            sample.get("worker", {}).get("private_commit_bytes") and sample["browser"]["rss_bytes"]
            for sample in performance["samples"] if sample.get("worker")):
        raise ValueError("The sustained workload is missing resource observations.")
    return identity, checksum, desktop, smoke, performance, source


def earlier_evidence(stage):
    baselines = []
    allowed = {".md", ".json", ".csv", ".png", ".xml", ".pdf", ".txt", ".log"}
    for name, expected in AUDITS.items():
        archive = ROOT / f"{name}.zip"
        if digest(archive) != expected:
            raise ValueError(f"The earlier audited archive differs: {name}")
        label = name.removeprefix("N_CRASH_V4_").removesuffix("_AUDIT").lower()
        destination = stage / "baseline" / label
        with ZipFile(archive) as bundle:
            if bundle.testzip() is not None:
                raise ValueError(f"The earlier audit ZIP is corrupt: {name}")
            for member in bundle.infolist():
                relative = Path(member.filename)
                if member.is_dir() or relative.suffix.lower() not in allowed:
                    continue
                if relative.parts[0] == name:
                    relative = Path(*relative.parts[1:])
                if relative.is_absolute() or ".." in relative.parts or ":" in member.filename:
                    raise ValueError(f"Invalid evidence filename in {name}")
                target = destination / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(bundle.read(member))
        baselines.append({"archive": archive.name, "sha256": expected, "evidence": destination.relative_to(stage).as_posix()})
    return baselines


def write_matrix(stage, baselines):
    fields, rows = baseline_rows()
    resolution, comparison = [], []
    for row in rows:
        identifier, before = row["id"], row["status"]
        historical = []
        for pointer in row["verification_evidence"].split("; "):
            for baseline in reversed(baselines):
                candidate = f"{baseline['evidence']}/{pointer}"
                if (stage / candidate).is_file():
                    historical.append(candidate)
                    break
            else:
                historical.append(pointer)
        row["verification_evidence"] = "; ".join(historical)
        if identifier in RESOLVED:
            if before != "Partially implemented":
                raise ValueError(f"Unexpected prior status for {identifier}")
            source, evidence, details = RESOLVED[identifier]
            test_sources = [script for marker, script in (
                ("release-controls.json", "scripts/v4_release_controls.py"),
                ("final-controls.xml", "tests/test_v4_final_controls.py"),
                ("desktop.json", "n_crash/studio/v4_acceptance.py"),
                ("matched-performance.json", "n_crash/studio/v4_stress.py"),
                ("dependency-benchmark.json", "scripts/v4_dependency_benchmark.py"),
            ) if marker in evidence]
            row.update(status="Verified", source_files=source, verification_evidence=evidence, known_limitations=details,
                       test_references="; ".join(test_sources) or "scripts/v4_final_release.py")
        elif identifier in SCOPED:
            row["known_limitations"] = SCOPED[identifier]
            row["verification_evidence"] += "; OPTIMIZER_COVERAGE_REPORT.md" if identifier.startswith("V4-26-") else "; evidence/final-controls.xml"
        elif identifier in BLOCKERS:
            row["status"] = "Blocked"
            row["known_limitations"] = BLOCKERS[identifier]
            row["verification_evidence"] = "SECURITY_REPORT.md; REMAINING_BLOCKERS.md"
        comparison.append({"id": identifier, "section": row["section"], "previous_status": before,
                           "current_status": row["status"], "evidence": row["verification_evidence"]})
        if before in ("Partially implemented", "Blocked"):
            item = queue({**row, "status": before})
            item.update(current_status=row["status"], evidence=row["verification_evidence"])
            if row["status"] == "Verified":
                item["next_evidence"] = ""
            resolution.append(item)
    write_csv(stage / "REQUIREMENT_TRACEABILITY_MATRIX.csv", fields, rows)
    write_csv(stage / "REQUIREMENT_COMPLETION_COMPARISON.csv", tuple(comparison[0]), comparison)
    write_csv(stage / "PARTIAL_REQUIREMENTS_RESOLUTION.csv", tuple(resolution[0]),
              sorted(resolution, key=lambda row: (row["priority"], row["id"])))
    statuses = Counter(row["status"] for row in rows)
    if sum(statuses.values()) != 973 or sum(statuses[key] for key in ("Verified", "Partially implemented", "Blocked")) != 918:
        raise ValueError("The requirement denominator changed.")
    return statuses, rows


def reports(stage, identity, checksum, desktop, smoke, performance, matched, regression, backup, preservation, dependencies,
            optional, native, inventory, statuses, rows, executable):
    verified = statuses["Verified"]
    partial, blocked = statuses["Partially implemented"], statuses["Blocked"]
    score = 100 * verified / 918
    metrics = (f"The fresh workload ran {performance['seconds']:.2f} seconds. GUI heartbeat p50, p95 and p99 were "
               f"{performance['gui_heartbeat_p50_ms']:.2f}, {performance['gui_heartbeat_p95_ms']:.2f} and "
               f"{performance['gui_heartbeat_p99_ms']:.2f} ms. Chart p95 was {performance['chart_update_p95_ms']:.2f} ms. "
               f"SQLite committed {performance['writes']:,} writes at {performance['writes_per_second']:.2f}/s with "
               f"{performance['write_p95_ms']:.2f} ms p95 latency. The run completed {performance['experiments_completed']} "
               f"experiments and exported {performance['report_exports']} reports with {performance['report_export_p95_ms']:.2f} ms p95. "
               f"It recorded {performance['application_errors']} application errors, {performance['experiment_failures']} "
               "failed experiments and one recovered worker lease.")
    samples = performance["samples"]
    workers = [sample["worker"] for sample in samples if sample.get("worker")]
    mib = 1024 ** 2
    resources = (f"Across {len(samples)} snapshots, median host CPU was "
                 f"{median(sample['system_cpu_percent'] for sample in samples):.1f}% and median host RAM use was "
                 f"{median(sample['system_ram_percent'] for sample in samples):.1f}%. The worker peaked at "
                 f"{max(worker['private_commit_bytes'] for worker in workers if worker['private_commit_bytes']) / mib:.1f} MiB "
                 f"private commit and {max(worker['rss_bytes'] for worker in workers) / mib:.1f} MiB RSS. Browser children "
                 f"peaked at {max(sample['browser']['rss_bytes'] for sample in samples) / mib:.1f} MiB total RSS. "
                 "The benchmark JSON retains application, worker, browser, host and GPU samples.")
    markdown(stage / "EXECUTIVE_SUMMARY.md", "N_CRASH V4 final release verification", f"""
The audit verifies {verified} of 918 applicable requirements ({score:.2f}%), up from 776 (84.53%).
{verified - 776} requirements were newly verified. {partial} remain partial and {blocked} remain blocked.
The 95% target requires 873 verified rows. The audit records a gap of {max(0, 873 - verified)} rows.
The Windows candidate passed local acceptance. Production promotion is blocked by the native security gates.

The candidate passed {regression['results']['passed']} Python tests, four JavaScript tests, {len(desktop['checks'])} exact
desktop checks across 15 workspaces and {len(smoke['tests'])} executable invocations. The verified backup and read-only
preservation comparison checked the historical baseline and SQLite integrity.

{metrics}

{resources}

Candidate `{executable}`. Build `{identity['build_sha256']}`. SHA-256 `{checksum}`.
""".strip())
    markdown(stage / "AI_HANDOVER_CONTEXT.md", "V4 release handover", f"""
The candidate source is `{identity['revision']}` and the build fingerprint is `{identity['build_sha256']}`.
The pre-development Git tag is `{PREFLIGHT}`. The exact Windows executable is `{executable}`.
Use the matrix, prioritized completion queue and resolution ledger as the verified continuation state.
The first open code task is to add optimizer receipts to Formula Laboratory conditional ARIMA and seasonal ARIMA. Pin
least-squares initialization, bounds, precision, evaluations and termination. Verify ordinary termination and an evaluation
limit on immutable candidate archives before extending the other Formula Laboratory and Phase 2 paths.
The release gates need a publisher-verified patched Qt WebEngine wheel closure and compatible OpenSSL library.
Future verification keeps evaluation cohorts sealed. Local fixtures and the restored backup serve separate purposes.
""".strip())
    markdown(stage / "MATHEMATICAL_VERIFICATION_REPORT.md", "Mathematical verification", """
The independent tests compare Beta-binomial moments, interval endpoints and cumulative probability against a finite integer
reference. Off-grid spectral leakage matches a separate one-sided DFT. The assumption receipt reproduces known lag-one
alternation and an observed five-second gap. These sample diagnostics describe coverage and dependence. Independence and
exchangeability still require external scientific evidence.

The Monte Carlo isolation control reproduced a seeded research job, rejected a historical dataset attachment and verified
that the separate capture database remained byte-identical with zero manufactured rows.

The bundled scientific fixture returns retrospective diagnostics, and the exact desktop passed the independent and negative
controls. Existing immutable benchmark, symbolic and sequence replays passed the full source regression. Prior CPU and CUDA
receipts give the exact tested scope. There is no independent forecasting advantage in this audit.

[Current numerical fixtures](evidence/final-controls.xml) · [Native scientific fixture](evidence/scientific-fixture.json) · [Release controls](evidence/release-controls.json) · [Prior evidence](PREVIOUS_AUDITS.json)
""".strip())
    comparison_table = ["| Rows | NumPy summary µs | pandas summary µs | NumPy count µs | Numba warm count µs | Numba cold µs |",
                        "| ---: | ---: | ---: | ---: | ---: | ---: |"]
    for pandas, jit in zip(optional["pandas"]["tests"], optional["numba"]["tests"], strict=True):
        comparison_table.append(f"| {pandas['rows']:,} | {pandas['numpy_median_us']:.2f} | {pandas['pandas_median_us']:.2f} | "
                                f"{jit['numpy_median_us']:.2f} | {jit['numba_warm_median_us']:.2f} | "
                                f"{jit['cold_compile_and_first_call_us']:,.2f} |")
    markdown(stage / "DEPENDENCY_BENCHMARK_REPORT.md", "Optional numerical dependency comparison", f"""
The isolated Windows source benchmark used NumPy {optional['numpy_version']}, pandas {optional['pandas']['pandas_version']}
and Numba {optional['numba']['numba_version']}. The pandas fixture reproduced the V4 summary and the JIT fixture
matched exact strict counts, including values immediately below, at and above the threshold. Median times are from
interleaved calls on identical seeded float64 vectors. Cold JIT includes the first call and excludes process import time.

{chr(10).join(comparison_table)}

The archived candidate retains its existing NumPy path. The threshold count runs once per Bayesian experiment. The
optional evaluation records the measured number of warm calls needed to repay compilation. These are kernel comparisons
with a separate package and measurement scope from the frozen executable benchmark.

[Numerical measurements](evidence/dependency-benchmark.json) · [Publisher wheel checks](evidence/optional-wheel-provenance.json) · [Numba compatibility reference](https://numba.readthedocs.io/en/stable/user/installing.html)
""".strip())
    markdown(stage / "OPTIMIZER_COVERAGE_REPORT.md", "Optimizer coverage", """
The benchmark archives logistic solver parameters and warnings, HMM priors and likelihood changes, and AdamW state, losses
and update counts for the four neural architectures. CatBoost, LightGBM, XGBoost, Random Forest and Extra Trees now archive
effective settings, completed rounds and available training history. The fixtures independently reproduce saved holdout
probabilities and count each round. CatBoost exposes training history on this path. The other boosters can report history
as unavailable. Fixed budgets, reported early stopping and reduced backend round counts have distinct statuses.

V4-26-007 and V4-26-008 retain partial status across the project. The path inventory records the reviewed Formula
Laboratory, Phase 2, calendar, distribution, context and other fitting and search paths and their remaining fields.
Older immutable archives expose the evidence that was recorded at creation.

[Path inventory](OPTIMIZER_PATH_INVENTORY.csv) · [Tree fixture](evidence/tree-optimizer-evidence.json) · [Prior optimizer archive](baseline/optimizer_evidence/AUDIT_SUMMARY.md)
""".strip())
    markdown(stage / "REPRODUCIBILITY_REPORT.md", "Archive reproducibility", """
The ordered cohort, configuration, estimator state, solver evidence and probability trace are bound to immutable results.
Versioned readers compare the stored outputs with regenerated diagnostics when the source inputs and fit are available.
Reconstructed traces are scoped to the recorded preprocessing and runtime. Contradictory stopping receipts are rejected
even when their archive checksum is internally valid. The preserved baseline retains legacy gaps explicitly.

[Current fitted-state evidence](evidence/tree-optimizer-evidence.json) · [Replay history](PREVIOUS_AUDITS.json)
""".strip())
    capture = backup["restore"]["capture"]["counts"]
    saved = backup["verified_backup"]["databases"]["capture"]
    markdown(stage / "DATABASE_PRESERVATION_REPORT.md", "Database preservation", f"""
The online snapshot `{backup['verified_backup']['id']}` is {saved['bytes']:,} bytes at schema {saved['schema']}.
Its SHA-256 is `{saved['sha256']}`. A disposable restore passed integrity and foreign-key checks and matched every table count.
The restored baseline contains {capture['rounds']:,} rounds, {capture['raw_messages']:,} raw messages,
{capture['research_runs']:,} research runs and {capture['candidate_features']:,} feature rows.
The final production read-only comparison preserved {preservation['tables']['rounds']['preserved']:,} round identities and all
archived feature fields checked against that snapshot. Injected sidecar failures at all three remaining boundaries after
schema 1 rolled back atomically and preserved the disposable records through a clean retry.

[Backup and restore receipt](evidence/backup.json) · [Final historical comparison](evidence/preservation-final.json) · [Migration controls](evidence/release-controls.json)
""".strip())
    markdown(stage / "RESEARCH_PROTOCOL_STATUS.md", "Research protocol status", f"""
The preregistered protocol SHA-256 is `{PROTOCOL_SHA256}`. Development data remains constrained by the exclusive cutoff
`{DEVELOPMENT_END}`. Neither sealed evaluation cohort was opened during development. Production preservation used opaque
backups, counts, checksums and read-only historical comparisons. Exact executable testing used disclosed synthetic fixtures.

[Preregistered protocol](STABILIZATION_RESEARCH_PROTOCOL.md)
""".strip())
    qt = next((item["FileVersion"] for item in native if Path(item["path"]).name.casefold() == "qt6webenginecore.dll"), None)
    ssl = next((item["FileVersion"] for item in native if Path(item["path"]).name.casefold() == "libssl-3-x64.dll"), None)
    markdown(stage / "SECURITY_REPORT.md", "Security gates", f"""
The package contains Qt WebEngine `{qt}` and OpenSSL `{ssl}`. CVE-2026-111497 affects the bundled WebEngine. The latest
published Windows x64 PySide6-WebEngine wheel checked is `6.12.0.140`, uploaded on October 8. Its compatibility and patch
provenance for the November advisories could not be established. Qt's framework 6.12.1 announcement and the Python binding
development notes document separate release schedules. The compatible OpenSSL 3.5 LTS release index lists 3.5.9, while the
November advisories identify fixes in 3.5.10.
The audit retains both native gates and the shortcut gate. [Qt Brotli advisory](https://www.qt.io/blog/security-advisory-cve-2026-111497-qt-webengine) ·
[Qt Chromium advisory](https://www.qt.io/blog/security-advisory-chrome-153-0-8010-48-webengine) ·
[Qt framework release](https://www.qt.io/blog/qt-6.12.1-released) · [Qt Python binding notes](https://wiki.qt.io/Qt_for_Python_Development_Notes) ·
[PySide6](https://pypi.org/project/PySide6/) · [Windows WebEngine wheel](https://pypi.org/project/PySide6-WebEngine/) ·
[OpenSSL LTS advisory list](https://openssl-library.org/news/vulnerabilities-3.5/) · [OpenSSL downloads](https://openssl-library.org/source/)

The package PE properties also identify CPython 3.11.18, SQLite 3.54.1 and Node.js 26.13.1. The bundled Node CLI agrees.
The separate Qt Multimedia and Qt Quick November notices affect specific feature and hardware paths. Compatible Qt
remediation must account for those bundled components. [CPython release](https://www.python.org/downloads/release/python-31118/) ·
[SQLite releases](https://sqlite.org/changes.html) · [Node.js release](https://nodejs.org/en/blog/release/v26.13.1/) ·
[Qt Multimedia advisory](https://www.qt.io/blog/security-advisory-cve-2026-118968-denial-of-service-vulnerability-in-wav-audio-decoding-impacts-qt) ·
[Qt Quick advisory](https://www.qt.io/blog/security-advisory-cve-2026-123706-qt)

Isolated `pip check` exit code was {dependencies['pip_check']['exit_code']}. OSV queried {dependencies['osv']['queries']}
Python package versions and its status was `{dependencies['osv']['status']}`. The native tests observed loopback Chromium
renderers with no sandbox-disabling arguments. HTTPS verification and one-request consent remain in the external inference
path. Local tests exercised context bounds, citations, streaming cancellation, timeouts, HTTP recovery and credential handling.
No external provider session was exercised. Database authority controls rejected writes through a read-only connection and
the wrong database type, and rejected a future sidecar schema.

[Native package inventory](NATIVE_RUNTIME_INVENTORY.json) · [Native publisher checks](evidence/native-session.json) · [Python advisory check](evidence/dependencies.json) · [Database authority](evidence/release-controls.json)
""".strip())
    markdown(stage / "TEST_RESULTS.md", "Regression and failure-injection results", f"""
The browser-enabled regression passed {regression['results']['passed']} Python cases including every one of the 305 baseline
test identities. JavaScript passed four cases. The exact candidate passed {len(desktop['checks'])} desktop checks and
all {len(smoke['tests'])} Windows invocations. Failure injection covered an interrupted worker lease, sidecar migration
rollback, loopback browser recovery and inference timeout and HTTP failures.

[Full regression](evidence/python-regression.json) · [Exact smokes](evidence/packaged-smokes.json) · [Source controls](evidence/final-controls.xml) · [Independent release controls](evidence/release-controls.json)
""".strip())
    markdown(stage / "GUI_VERIFICATION_REPORT.md", "GUI workspace verification", f"""
The exact frozen application completed {len(desktop['checks'])} control checks and captured all 15 workspaces.
The fixture exercised Formula Builder and Registry, Data Intelligence, Formula Comparison, experimental charts, first-party
local capture storage, scientific verification, optional loopback inference and System Health backup controls. The PDF
review confirmed seven rendered pages, the embedded chart and the exact archived result fingerprint.
The checklist distinguishes exact workspace navigation from functional control checks.

[Control ledger](GUI_CONTROL_COVERAGE.csv) · [Native receipts](evidence/desktop.json) · [Report PDF review](evidence/pdf-verification.json) · [Actual captures](screenshots)
""".strip())
    markdown(stage / "EXECUTABLE_VERIFICATION.md", "Exact Windows executable", f"""
Executable `{executable}`. Source revision `{identity['revision']}`. Build `{identity['build_sha256']}`.
Executable SHA-256 `{checksum}`. The package inventory records {inventory[0]} files, {inventory[1]} Python modules,
{inventory[2]} native files and {inventory[3]} associated Python distribution versions.
The frozen application bytecode matched the audited source. Deferred companion modules reside outside the desktop bundle.

[Source consistency](evidence/package-source.json) · [SBOM](SOFTWARE_BILL_OF_MATERIALS.json) · [Native versions](NATIVE_RUNTIME_INVENTORY.json)
""".strip())
    markdown(stage / "EXACT_EXECUTABLE_ACCEPTANCE.md", "Exact executable acceptance and sustained workload", f"""
{metrics}

{resources}

The exact candidate authenticated its fingerprint in native startup, SQLite connectivity, chart and PDF export, formula
laboratory, experimentation, and a sandboxed loopback browser session. The performance fixture used synthetic writes,
archived outputs, offline jobs and report export. It did not measure a real provider session.

The matched 95-second instrument comparison measured startup at {matched['before']['startup_seconds']:.2f} seconds for the
Formula Comparison build and {matched['after']['startup_seconds']:.2f} seconds for this candidate. SQLite throughput was
{matched['before']['writes_per_second']:.2f}/s and {matched['after']['writes_per_second']:.2f}/s respectively. The short
comparison used the same host and fixture with offline jobs omitted.

[Performance receipt](FRESH_30_MINUTE_BENCHMARK.json) · [Native test receipt](evidence/packaged-smokes.json)
""".strip())
    markdown(stage / "REMAINING_LIMITATIONS.md", "Remaining limitations", f"""
The unchanged denominator is 918 and {partial} rows remain partial. The prioritized resolution ledger records the exact
next evidence for each row. Remaining gaps include all-family provenance, provider-specific validation, resource tuning,
advanced estimator verification and complete workspaces and control coverage. The latest optimizer evidence covers the
benchmark paths documented in the scoped report. Historical archives omit fields that were never captured.

[Prioritized resolution](PARTIAL_REQUIREMENTS_RESOLUTION.csv) · [Current matrix](REQUIREMENT_TRACEABILITY_MATRIX.csv)
""".strip())
    markdown(stage / "REMAINING_BLOCKERS.md", "Release blockers", "\n".join(
        f"- `{identifier}`. {detail}" for identifier, detail in BLOCKERS.items()) + "\n\n[Security evidence](SECURITY_REPORT.md)")
    markdown(stage / "DEFERRED_REQUIREMENTS.md", "Deferred functionality", "\n".join(
        f"- `{row['id']}`. {row['description']}" for row in rows if row["status"] == "Deferred"))
    markdown(stage / "USER_GUIDE.md", "Windows verification candidate guide", """
The delivered executable and its `_internal` directory form one Windows package. This candidate is for isolated local
verification while publisher security gates remain open. Launch it with an empty disposable `N_CRASH_DATA_DIR` and use
the built-in browser with a trusted loopback fixture. The retained V3 shortcut points to the audited rollback package.

Start with Data Intelligence, freeze a development dataset, create an offline experiment, and verify its archived result.
Formula Comparison exports matched residual and uncertainty evidence. AI Assistant uses selected archive references and
requires consent for external requests. System Health provides verified backup and restore to a new destination.

[Exact acceptance](EXACT_EXECUTABLE_ACCEPTANCE.md) · [Release gates](REMAINING_BLOCKERS.md)
""".strip())


def publish(receipts, executable, output):
    if output.exists() or output.with_suffix(".zip").exists():
        raise FileExistsError("Choose a new destination for the consolidated audit.")
    baseline_files = ROOT / BASELINE / "evidence"
    regression = checks(tests(receipts / "regression.xml"), info(baseline_files / "python-regression.json")["cases"])
    node = (receipts / "node.log").read_text(encoding="utf-8-sig")
    focus = tests(receipts / "final-controls.xml")
    booster = tests(receipts / "optimizer.xml")
    if (regression["results"] != {"passed": 312} or regression["baseline_preserved"] != 305
            or len(focus) != 21 or len(booster) != 9 or any(item["status"] != "passed" for item in (*focus.values(), *booster.values()))
            or not re.search(r"\bpass 4\s", node) or not re.search(r"\bfail 0\s", node)):
        raise ValueError("The accepted source regression evidence is incomplete.")
    fixture, = (receipts / "optimizer-fixtures").glob("*/tree-optimizer-evidence.json")
    tree = info(fixture)
    if (tree["fixture_sha256_before"] != tree["fixture_sha256_after"]
            or digest(fixture.with_name("tree-optimization.sqlite3")) != tree["fixture_sha256_before"]
            or set(tree["holdout_max_difference"]) != {"CatBoost", "LightGBM", "XGBoost", "Random forest", "Extra trees"}
            or any(value > 1e-12 for value in tree["holdout_max_difference"].values())):
        raise ValueError("The immutable tree optimizer evidence did not reproduce.")
    identity, checksum, desktop, smoke, performance, source = candidate_checks(receipts, executable)
    matched = info(receipts / "matched-performance.json")
    before, after = (matched[side]["receipt"] for side in ("before", "after"))
    if (before["executable_sha256"] != "7c6e35310dc81373a99f71f56d6418984f1e10ea44e2455803dc0bf6a21ffda1"
            or after["executable_sha256"] != checksum or before["fixture_sha256"] != after["fixture_sha256"]
            or after["fixture_sha256"] != performance["fixture_sha256"] or min(before["seconds"], after["seconds"]) < 95
            or any(run["research_workload"] or run["application_errors"] for run in (before, after))):
        raise ValueError("The matched performance comparison does not use the recorded exact candidates and identical inputs.")
    assistant = info(receipts / "assistant-intervals.json")
    if len(assistant["verified_interval_types"]) != 3 or assistant["citations_verified"] != 3:
        raise ValueError("The local assistant interval evidence is incomplete.")
    release = info(receipts / "release-controls.json")
    if ([row["failure_after_schema_version"] for row in release["database_migration_rollback"]] != [2, 3, 4]
            or any(row["rolled_back_to"] != 1 or row["integrity"] != ["ok"] or row["foreign_key_violations"]
                   for row in release["database_migration_rollback"])):
        raise ValueError("The migration controls do not cover all pending versions from schema 1.")
    if (set(item["archive_version"] for item in release["comparison"]) != {"formula-catalog-1", "formula-lab-1"}
            or any(item["fixture_sha256_before"] != item["fixture_sha256_after"] or not item["synthetic"]
                   or {row["unit"] for row in item["replays"]} != {"absolute", "relative"} for item in release["comparison"])):
        raise ValueError("The independent comparison archive checks are incomplete.")
    simulation = release["simulation_isolation"]
    rejected = release["rejected_assistant_context"]
    authority = release["database_authority"]
    if (simulation["capture_sha256_before"] != simulation["capture_sha256_after"] or any(simulation["capture_rows"].values())
            or not simulation["historical_attachment_rejected"] or not simulation["independent_verification"]
            or rejected["fixture_sha256_before"] != rejected["fixture_sha256_after"]
            or rejected["request_checks"]["passed"] is not False or rejected["request_checks"]["private_title_sent"]
            or set(rejected["request_checks"]["findings"]) != {"configuration_identity", "reproduced_calculation"}
            or not authority["read_only_ddl_rejected"] or not authority["capture_experiment_write_rejected"]
            or authority["future_version_rejected"] != len(MIGRATIONS) + 1):
        raise ValueError("The simulation, assistant and database authority controls are incomplete.")
    pdf = info(receipts / "pdf-verification.json")
    if (pdf["pdf_sha256"] != digest(receipts / "packaged-acceptance/experiment-fixture.pdf")
            or pdf["immutable_result_sha256"] != desktop["result"] or not all(pdf["text_and_fingerprint_checks"].values())
            or pdf["page_count"] != pdf["visual_review"]["rendered_pages_examined"]
            or not pdf["visual_review"]["no_observed_overlap_or_clipping"]
            or pdf["visual_review"]["screenshot_contact_sheet_reviewed"] != 15):
        raise ValueError("The exported candidate PDF is missing independent text or rendering checks.")
    backup = info(receipts / "backup.json")
    preservation = info(receipts / "preservation-after-workload.json")
    dependencies = info(receipts / "dependencies.json")
    optional = info(receipts / "dependency-benchmark.json")
    wheels = info(receipts / "optional-wheel-provenance.json")
    if ({wheel["name"]: wheel["version"] for wheel in wheels} != {"numba": "0.68.1", "llvmlite": "0.50.0"}
            or any(digest(receipts / "optional-wheels" / item["wheel"]) != item["sha256"] for item in wheels)
            or any([test["rows"] for test in optional[name]["tests"]] != [80, 4096, 50_000]
                   for name in ("pandas", "numba"))
            or any(row["absolute_max_difference"] >= 5e-12 or row["pairs"] != 71 for row in optional["pandas"]["tests"])
            or any(row["pairs"] != 401 or not 0 < row["exact_hits"] < row["rows"] or row["cold_compile_and_first_call_us"] <= 0
                   for row in optional["numba"]["tests"])):
        raise ValueError("The isolated dependency benchmark or publisher verification is incomplete.")
    rounds = preservation["tables"]["rounds"]
    if (preservation["schema_version"] != 13 or preservation["integrity"] != ["ok"] or not preservation["foreign_key_check"]
            or rounds["same_completed_evidence"] != rounds["preflight_completed"]
            or any(table["preflight"] != table["preserved"] for table in preservation["tables"].values())
            or rounds["preflight"] != backup["restore"]["capture"]["counts"]["rounds"]
            or preservation["preflight_sha256"] != backup["restore"]["capture"]["restored"]["sha256"]):
        raise ValueError("Production preservation evidence differs from the verified final-preflight restore.")
    protocol = ROOT / "docs/STABILIZATION_RESEARCH_PROTOCOL.md"
    if PROTOCOL_SHA256 not in (digest(protocol), sha256(protocol.read_bytes().replace(b"\r\n", b"\n")).hexdigest()):
        raise ValueError("The preregistered protocol fingerprint changed.")
    references = reference_checks() + supplementary_references()
    if not all(row["passed"] for row in references):
        raise ValueError("The independent mathematical references failed.")

    capture = receipts / "packaged-acceptance"
    comparison = info(capture / "matched-comparison.json")
    replayed = build_receipt(receipts / "packaged-acceptance-data/databases/capture.sqlite3", comparison["source_run"],
                             comparison["selected_indices"], comparison["formula_ids"], comparison["reference"],
                             unit=comparison["unit"], limit=comparison["limit"], version=comparison["version"])
    if comparison != replayed or comparison["source_scope"] != "Synthetic fixture":
        raise ValueError("The exact comparison values or synthetic scope label did not reproduce.")
    with TemporaryDirectory(dir=output.parent, prefix=".v4-final-release-") as scratch:
        stage = Path(scratch) / output.name
        evidence = stage / "evidence"
        screenshots = stage / "screenshots"
        evidence.mkdir(parents=True)
        screenshots.mkdir()
        previous = earlier_evidence(stage)
        write_json(stage / "PREVIOUS_AUDITS.json", previous)
        statuses, rows = write_matrix(stage, previous)
        inventory = bundle_inventory(executable, evidence)
        native = []
        for path in sorted(executable.parent.rglob("*")):
            if path.is_file() and path.name.casefold() in NATIVE_NAMES | {"sqlite3.dll", "qt6multimedia.dll", "qt6quickvectorimage.dll"}:
                native.append({"path": path.relative_to(executable.parent).as_posix(), "sha256": digest(path), **pe_versions(path)})
        if not {"qt6webenginecore.dll", "qtwebengineprocess.exe", "libssl-3-x64.dll", "python311.dll"} <= {
                Path(item["path"]).name.casefold() for item in native}:
            raise ValueError("The native Windows runtime inventory is incomplete.")
        write_json(stage / "NATIVE_RUNTIME_INVENTORY.json", {"executable_sha256": checksum, "build": identity,
                   "version_source": "Windows PE file properties of the actual bundled files", "native_components": native,
                   "isolated_python_runtime": {key: dependencies[key] for key in ("python", "sqlite", "openssl")},
                   "verified_rollback_sha256": digest(ROLLBACK)})
        changed = git("diff", "--name-only", PREFLIGHT, REVISION).splitlines()
        embedded = info(executable.parent / "_internal/build-identity.json")
        write_json(stage / "SOURCE_CHANGE_MANIFEST.json", {"candidate": identity, "preflight": git("rev-parse", PREFLIGHT),
                   "changes": changed, "packaged_source_manifest": embedded["modules"], "build_inputs": embedded["build_inputs"],
                   "audit_scripts": {path: digest(ROOT / path) for path in
                                     ("scripts/v4_final_release.py", "scripts/v4_release_controls.py", "scripts/v4_dependency_benchmark.py")}})
        optimizer_fields = ("scope", "source", "fit_or_search", "current_evidence", "next_evidence")
        write_csv(stage / "OPTIMIZER_PATH_INVENTORY.csv", optimizer_fields,
                  [dict(zip(optimizer_fields, path, strict=True)) for path in OPTIMIZER_PATHS])
        write_json(stage / "FRESH_30_MINUTE_BENCHMARK.json", performance)
        write_json(evidence / "mathematical-references.json", references)
        write_json(evidence / "python-regression.json", regression)
        write_json(evidence / "comparison-audit.json", {"scope": comparison["source_scope"],
                   "source_record_sha256": comparison["source_record_sha256"], "receipt_sha256": comparison["receipt_sha256"],
                   "selected_round_ids": comparison["selected_round_ids"], "reproduced": True})
        for name in ("backup.json", "preservation-start.json", "dependencies.json", "node.log",
                     "optimizer.xml", "final-controls.xml", "packaged-smokes.json", "package-source.json",
                     "matched-performance.json", "assistant-intervals.json", "release-controls.json", "native-session.json",
                     "pdf-verification.json", "rollback-shortcut.json", "dependency-benchmark.json", "optional-wheel-provenance.json"):
            copy2(receipts / name, evidence / name)
        copy2(receipts / "preservation-after-workload.json", evidence / "preservation-final.json")
        copy2(receipts / "preservation-final.json", evidence / "preservation-before-package.json")
        copy2(fixture, evidence / fixture.name)
        for name in ("desktop.json", "experiment-fixture.pdf", "feature-evidence.json", "historical-calendar.png",
                     "fitted-reconstruction.json", "matched-comparison.json", "matched-comparison.png",
                     "quality-timeline.json", "quality-timeline.png", "rolling-quantiles.png", "scientific-fixture.json"):
            copy2(capture / name, evidence / name)
        for item in desktop["screenshots"]:
            copy2(capture / "screenshots" / item["file"], screenshots / item["file"])
        copy2(receipts / "COMPLETION_QUEUE.csv", stage / "COMPLETION_QUEUE.csv")
        copy2(ROOT / "V4_PROGRESS.md", stage / "V4_PROGRESS.md")
        copy2(protocol, stage / protocol.name)
        controls = [{"workspace": item["workspace"], "check": "Navigation and native workspace capture", "status": "Verified",
                     "evidence": f"screenshots/{item['file']}"} for item in desktop["screenshots"]]
        control_groups = (("Database", 1), ("Formula Builder", 1), ("Formula Laboratory", 4), ("Data Intelligence", 7),
                          ("Experiment Manager", 19), ("Scientific Verification", 4), ("Experiment Manager", 2),
                          ("AI Assistant", 4), ("System Health", 5), ("Browser", 1), ("Formula Comparison", 3),
                          ("Fitted-state replay", 1))
        destinations = [workspace for workspace, count in control_groups for _ in range(count)]
        functional_checks = (check for check in desktop["checks"] if not check.startswith("Navigate workspace "))
        controls += [{"workspace": workspace, "check": check, "status": "Verified", "evidence": "evidence/desktop.json"}
                     for workspace, check in zip(destinations, functional_checks, strict=True)]
        write_csv(stage / "GUI_CONTROL_COVERAGE.csv", tuple(controls[0]), controls)
        reports(stage, identity, checksum, desktop, smoke, performance, matched, regression, backup, preservation, dependencies,
                optional, native, inventory, statuses, rows, executable)
        for row in rows:
            for relative in row["verification_evidence"].split("; "):
                if relative and not (stage / relative).is_file():
                    raise ValueError(f"Missing matrix evidence for {row['id']}: {relative}")
        manifest = {path.relative_to(stage).as_posix(): digest(path) for path in sorted(stage.rglob("*")) if path.is_file()}
        if any(Path(name).suffix.lower() in (".sqlite3", ".sqlite", ".db", ".wal", ".shm") or
               any(part.casefold() in ("browser-profile", "chrome-profile", "edge-profile", "credentials")
                   for part in Path(name).parts) for name in manifest):
            raise ValueError("The audit includes an excluded data or profile artifact.")
        write_json(stage / "FILE_SHA256.json", manifest)
        members = {**manifest, "FILE_SHA256.json": digest(stage / "FILE_SHA256.json")}
        target = output.with_suffix(".zip")
        staged_zip = Path(scratch) / target.name
        with ZipFile(staged_zip, "x", compression=ZIP_DEFLATED, compresslevel=6) as bundle:
            for name in sorted(members):
                bundle.write(stage / name, name)
        with ZipFile(staged_zip) as bundle:
            if bundle.testzip() or set(bundle.namelist()) != members.keys() or any(
                    sha256(bundle.read(name)).hexdigest() != expected for name, expected in members.items()):
                raise ValueError("The consolidated audit differs from its verified file index.")
        stage.rename(output)
        staged_zip.rename(target)
    print(f"{target.name} SHA-256 {digest(target)}. Verified {len(members)} entries. {statuses['Verified']}/918 requirements verified.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipts", type=Path)
    parser.add_argument("executable", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / NAME)
    args = parser.parse_args()
    publish(args.receipts.resolve(strict=True), args.executable.resolve(strict=True), args.output.resolve())
