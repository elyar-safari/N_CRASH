"""Assemble requirement-closure evidence for the exact Windows candidate."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
from pathlib import Path, PurePosixPath
import re
from shutil import copy2
from statistics import median
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from packaging.utils import canonicalize_name

from scripts.v4_audit import (NATIVE_NAMES, ROOT, bundle_inventory, checks, digest, git, info,
                              markdown, tests, write_csv, write_json)
from scripts.v4_final_release import pe_versions


NAME = "N_CRASH_V4_REQUIREMENT_CLOSURE_AUDIT"
PREVIOUS = "N_CRASH_V4_FINAL_RELEASE_AUDIT"
PREVIOUS_SHA = "225b17701329d82bfb6b4a18e1529f9f55817f8804a27f8fdc349cf28aa73b5c"
TAG = "v4-closure-candidate-20261130"
SOURCE_LEDGER = ROOT / "V4_REQUIREMENT_CLOSURE_LEDGER.csv"
REQUIRED = set("""
EXECUTIVE_SUMMARY.md REQUIREMENT_TRACEABILITY_MATRIX.csv REQUIREMENT_CLOSURE_LEDGER.csv
BEFORE_AFTER_REQUIREMENTS.csv REMAINING_LIMITATIONS.md REMAINING_BLOCKERS.md OPTIMIZER_COVERAGE_REPORT.md
FORMULA_REGISTRY_VERIFICATION.md AI_ASSISTANT_VERIFICATION.md RESOURCE_MANAGER_VERIFICATION.md CPU_GPU_BENCHMARKS.csv
DATABASE_PRESERVATION_REPORT.md MATHEMATICAL_VERIFICATION_REPORT.md SECURITY_REPORT.md TEST_RESULTS.md
EXACT_EXECUTABLE_ACCEPTANCE.md EXECUTABLE_VERIFICATION.md FRESH_30_MINUTE_BENCHMARK.json
GUI_CONTROL_COVERAGE.csv V4_PROGRESS.md AI_HANDOVER_CONTEXT.md FILE_SHA256.json
""".split())
NEW_CONTROLS = {
    "Storage checks found the expected schema and valid foreign keys",
    "Read-only storage checks exported",
    "Verification shows expected checks and limitations alongside the archived receipt",
    "Assistant discovered the exact loopback model without a model ID",
    "Assistant cited the selected formula, dataset and quality audit",
    "Dashboard separates observation evidence, registry and protocol status",
    "Dashboard binds verified backup and a sanitized recent error",
}
RESOLVED = {
    "V4-09-011": ("n_crash/datasets.py; n_crash/studio/v4_data.py", "evidence/regression.xml; evidence/storage-checks.json",
                  "The read-only control identifies SQLite corruption and malformed parsed records. A future-cutoff row is excluded."),
    "V4-09-014": ("n_crash/datasets.py; n_crash/studio/v4_data.py", "evidence/regression.xml; evidence/storage-checks.json",
                  "The workspace reports observed schema, expected columns/indexes, integrity and foreign-key health. A missing index and schema mismatch were injected."),
    "V4-19-007": ("n_crash/formula_library.py; scripts/v4_closure_controls.py", "evidence/independent-closure-controls.json",
                  "Five controlled input offsets and 120 synthetic trials compare production float64 affine calibration to an independent 70-digit reference."),
    "V4-31-001": ("n_crash/ai_assistant.py; n_crash/studio/v4_services.py", "evidence/desktop.json; evidence/regression.xml",
                  "The assistant sends approved structured metadata for a selected formula and keeps its exact approved citation."),
    "V4-31-008": ("n_crash/studio/v4_services.py; n_crash/ai_assistant.py", "evidence/desktop.json",
                  "The packaged loopback fixture reports 80 approved quality observations from the audit counts. The request includes no row evidence."),
    "V4-31-011": ("n_crash/ai_assistant.py; n_crash/studio/v4_services.py", "evidence/regression.xml; evidence/desktop.json",
                  "Opt-in recent errors are sanitized before transport. A private fixture string is absent from the payload and the deterministic response cites the approved diagnostic."),
    "V4-34-003": ("n_crash/experiments.py; scripts/benchmark_v4_closure_hardware.py", "CPU_GPU_BENCHMARKS.csv",
                  "Matched serial and bounded BLAS-parallel execution agree on the same float64 fixture. Effective thread limits and runtimes are recorded."),
    "V4-34-012": ("scripts/benchmark_v4_closure_hardware.py", "CPU_GPU_BENCHMARKS.csv; evidence/hardware-benchmark.json",
                  "The i5-12450H fixture measures the same input at 1, 2, 4 and 12 threads with identical tolerance and timing conventions."),
    "V4-35-006": ("n_crash/sequence_models.py; scripts/benchmark_v4_closure_hardware.py", "CPU_GPU_BENCHMARKS.csv; evidence/hardware-benchmark.json",
                  "The tested backend matrix records the supported optional PyTorch CPU/CUDA paths and installed runtime, GPU capability and matching numerical output."),
    "V4-35-009": ("n_crash/sequence_models.py", "evidence/regression.xml",
                  "A simulated CUDA allocation refusal retried on CPU and recorded the actual device and failure reason in the fitted runtime."),
    "V4-36-014": ("n_crash/experiments.py; n_crash/v4_health.py", "evidence/independent-closure-controls.json",
                  "Eight concurrent durable submissions and simultaneous claims admitted one worker. The remaining seven jobs stayed queued."),
    "V4-43-006": ("n_crash/studio/v4_desktop.py; n_crash/studio/v4_data.py", "evidence/desktop.json",
                  "Exact desktop showed the current verified development count, exclusive cutoff and audit timestamp."),
    "V4-43-007": ("n_crash/formula_registry.py; n_crash/studio/v4_desktop.py", "evidence/desktop.json; evidence/regression.xml",
                  "Exact dashboard displayed built-in, authored and saved-version counts. The read-only API distinguished one author identity with two versions."),
    "V4-43-011": ("n_crash/studio/v4_desktop.py; n_crash/v4_verification.py", "evidence/desktop.json",
                  "The dashboard displays the pinned preregistered development cutoff and protocol fingerprint without reading evaluation outcomes."),
    "V4-43-017": ("n_crash/studio/v4_desktop.py; n_crash/v4_health.py", "evidence/desktop.json",
                  "A disposable error appeared on the dashboard with timestamp and sanitized content."),
    "V4-43-018": ("n_crash/studio/v4_desktop.py", "evidence/desktop.json; screenshots/01-dashboard.png",
                  "Exact dashboard independently displays observation receipt, archived research evidence and runtime/backup status."),
    "V4-46-011": ("n_crash/v4_verification.py; n_crash/studio/v4_experiments.py", "evidence/desktop.json",
                  "The selected archived study shows its design, assumptions and scope limitations with its verification result."),
    "V4-46-012": ("n_crash/v4_verification.py; n_crash/studio/v4_experiments.py", "evidence/desktop.json",
                  "Expected checks and their outcomes appear next to the numerical reference table and the auditable raw receipt."),
}
SCOPED = {
    "V4-08-018": "Static inspection found no eager import cycle in 119 Python modules. Five components still form cycles when function-local imports are included.",
    "V4-26-007": "Conditional and seasonal ARIMA now archive least-squares settings. Other Formula Laboratory and Phase 2 fits remain open.",
    "V4-26-008": "Conditional and seasonal ARIMA distinguish tolerance from budget exhaustion. Phase 2 and other optimizer families remain open.",
    "V4-30-012": "The complete chat message text is bounded. Provider-specific tokenization and context-window discovery remain open.",
    "V4-36-010": "Low resource uses a verified five-second idle poll. Matched long-duration overhead sampling across profiles remains open.",
    "V4-36-015": "The SQLite cache target is per connection. A shared hard aggregate cache limit remains unavailable.",
    "V4-39-009": "The observation flush dequeues events inside the SQLite transaction. Retain the batch until commit before proving safe replay after a write failure.",
    "V4-43-003": "Dashboard reads the existing relay status. A controlled reconnect and freshness test on the exact dashboard remains open.",
}


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def previous_release(stage):
    archive = ROOT / f"{PREVIOUS}.zip"
    if digest(archive) != PREVIOUS_SHA:
        raise ValueError("The previous release archive SHA-256 differs.")
    prefix = stage / "baseline" / "previous-release"
    with ZipFile(archive) as source:
        if source.testzip() is not None:
            raise ValueError("The previous release archive is corrupt.")
        for name in source.namelist():
            relative = PurePosixPath(name)
            if relative.is_absolute() or ".." in relative.parts or ":" in name:
                raise ValueError("The previous archive has an unsafe path.")
            target = prefix.joinpath(*relative.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read(name))
    return prefix


def matrix(stage, prior, hardware, lmstudio=None, python_binding=None):
    entries = read_csv(prior / "REQUIREMENT_TRACEABILITY_MATRIX.csv")
    if Counter(row["status"] for row in entries) != {"Verified": 793, "Partially implemented": 122, "Blocked": 3,
                                                    "Deferred": 7, "Not applicable": 48}:
        raise ValueError("The previous requirement baseline differs.")
    changes = dict(RESOLVED)
    if not hardware.get("cuda_device"):
        del changes["V4-35-006"]
    if lmstudio:
        changes["V4-30-002"] = (
            "n_crash/ai_assistant.py", "evidence/lmstudio-probe.json",
            "The installed LM Studio model was discovered and returned both ordinary JSON and SSE on loopback using synthetic prompts.")
    if python_binding and python_binding["all_matched"]:
        changes["V4-40-001"] = (
            "N_CRASH_STUDIO_V3.spec; scripts/v4_requirement_closure.py", "evidence/python-package-binding.json; evidence/isolated-python-dependencies.json",
            "Every packaged Python distribution and version is covered by the fresh isolated consistency and OSV scan. Recheck the same binding at the next frozen build.")
    ledger = read_csv(SOURCE_LEDGER)
    by_id = {row["id"]: row for row in ledger}
    expected = {row["id"] for row in entries if row["status"] in {"Partially implemented", "Blocked"}}
    if len(ledger) != 125 or set(by_id) != expected:
        raise ValueError("The closure ledger must cover all original open requirements.")
    before_after = []
    for row in entries:
        identifier = row["id"]
        before = row["status"]
        if identifier in changes:
            source, proof, rationale = changes[identifier]
            row.update(status="Verified", source_files=source, verification_evidence=proof, known_limitations=rationale)
            row["test_references"] = ("tests/test_v4_requirement_closure.py; n_crash/studio/v4_acceptance.py"
                                      if "CPU_GPU_BENCHMARKS.csv" not in proof else "scripts/benchmark_v4_closure_hardware.py")
            if "independent-closure-controls" in proof:
                row["test_references"] = "scripts/v4_closure_controls.py"
            if "lmstudio-probe" in proof:
                row["test_references"] = "scripts/probe_v4_lmstudio.py"
            if "python-package-binding" in proof:
                row["test_references"] = "scripts/v4_requirement_closure.py"
            entry = by_id[identifier]
            entry.update(status="Verified", relevant_source=source, existing_implementation_and_evidence=proof,
                         closure_evidence=rationale)
        else:
            original = row["verification_evidence"]
            row["verification_evidence"] = "; ".join(
                f"baseline/previous-release/{pointer}" for pointer in original.split("; ") if pointer)
            if identifier in SCOPED:
                row["known_limitations"] = SCOPED[identifier]
                by_id[identifier]["closure_evidence"] = SCOPED[identifier]
        before_after.append({"id": identifier, "section": row["section"], "before": before, "after": row["status"],
                             "verification_evidence": row["verification_evidence"]})
    totals = Counter(row["status"] for row in entries)
    if len(entries) != 973 or sum(totals[name] for name in ("Verified", "Partially implemented", "Blocked")) != 918:
        raise ValueError("The requirement denominator changed.")
    write_csv(stage / "REQUIREMENT_TRACEABILITY_MATRIX.csv", list(entries[0]), entries)
    write_csv(stage / "REQUIREMENT_CLOSURE_LEDGER.csv", list(ledger[0]), ledger)
    write_csv(stage / "BEFORE_AFTER_REQUIREMENTS.csv", list(before_after[0]), before_after)
    return entries, totals


def validate(receipts, executable):
    accepted = receipts / "packaged-acceptance"
    desktop = info(accepted / "desktop.json")
    previous = ROOT / PREVIOUS
    regression = checks(tests(receipts / "regression-full.xml"), info(previous / "evidence/python-regression.json")["cases"])
    if (regression["baseline_preserved"] != 312 or set(regression["results"]) != {"passed"}
            or regression["results"]["passed"] < 319):
        raise ValueError("The complete browser-enabled regression did not preserve the verified baseline.")
    js = (receipts / "node.log").read_text(encoding="utf-8-sig")
    if not re.search(r"\bpass 4\s", js) or not re.search(r"\bfail 0\s", js):
        raise ValueError("The published Chrome extension regression is incomplete.")
    stress = info(receipts / "stress/benchmark.json")
    before = info(previous / "FRESH_30_MINUTE_BENCHMARK.json")
    smoke = info(receipts / "packaged-smokes.json")
    package = info(receipts / "package-source.json")
    binary = digest(executable)
    if (desktop["build"]["revision"] != git("rev-parse", TAG) or stress["build"] != desktop["build"]
            or any(item["executable_sha256"] != binary for item in (smoke, stress, package))
            or any(item["status"] == "different" for item in package["modules"].values())
            or any(item["status"] == "absent" and not name.startswith(("n_crash.mobile_", "n_crash.companion"))
                   for name, item in package["modules"].items())):
        raise ValueError("The frozen candidate, source manifest and receipts identify different builds.")
    if (len(smoke["tests"]) != 7 or any(row["exit_code"] or row.get("sandbox_disabling_flags") for row in smoke["tests"])
            or not any(row.get("renderers_observed") for row in smoke["tests"])
            or len(desktop["screenshots"]) != 15 or len(set(desktop["checks"])) < 74
            or not NEW_CONTROLS <= set(desktop["checks"])):
        raise ValueError("The packaged acceptance proof is incomplete.")
    for image in desktop["screenshots"]:
        if digest(accepted / "screenshots" / image["file"]) != image["sha256"]:
            raise ValueError("A native screenshot does not match its receipt.")
    pdf = info(receipts / "pdf-report-verification.json")
    if (pdf["sha256"] != digest(accepted / "experiment-fixture.pdf") or pdf["result_sha256"] != desktop["result"]
            or not pdf["embedded_images"] or pdf["rendered_pages"] != pdf["page_count"]
            or not pdf["visual_review"]["no_observed_overlap"]):
        raise ValueError("The exact reported PDF lacks independent rendering and content checks.")
    if (stress["seconds"] < 1800 or stress["fixture_sha256"] != before["fixture_sha256"]
            or not stress["research_workload"] or not stress["loopback_browser_loaded"]
            or stress["gui_heartbeat_p95_ms"] >= 100 or stress["application_errors"] or stress["worker_errors"]
            or stress["experiment_failures"] or stress["experiments_completed"] != stress["experiments_queued"]
            or stress["recovery"] != {"worker_exit_injected": True, "lease_expired_events": 1, "job_completed": True}):
        raise ValueError("The sustained workload lacks matched or successful exact-candidate evidence.")
    preservation = info(receipts / "preservation.json")
    old_preservation = info(previous / "evidence/preservation-final.json")
    if (preservation["schema_version"] != 13 or preservation["integrity"] != ["ok"] or not preservation["foreign_key_check"]
            or preservation["preflight_sha256"] != old_preservation["preflight_sha256"]
            or any(row["preflight"] != row["preserved"] for row in preservation["tables"].values())
            or preservation["tables"]["rounds"]["preflight_completed"] != preservation["tables"]["rounds"]["same_completed_evidence"]):
        raise ValueError("The final historical comparison did not preserve all baseline evidence.")
    hardware = info(receipts / "hardware-benchmark.json")
    hardware_rows = read_csv(receipts / "CPU_GPU_BENCHMARKS.csv")
    if (any(row["input_sha256"] != hardware["input_sha256"] or float(row["maximum_difference"]) >= 1e-10
            for row in hardware_rows)
            or {int(row["threads"]) for row in hardware_rows if row["backend"] == "NumPy BLAS CPU"} != {1, 2, 4, hardware["logical_cpu"]}):
        raise ValueError("The CPU/GPU benchmark did not match its fixture and precision envelope.")
    independent = info(receipts / "independent-closure-controls.json")
    precision = independent["numerical_precision"]
    concurrency = independent["concurrent_admission"]
    security = info(receipts / "isolated-python-dependencies.json")
    rollback = info(receipts / "rollback.json")
    if (precision["reference_digits"] != 70 or len(precision["cases"]) != 5
            or sum(case["trials"] for case in precision["cases"]) != 120
            or concurrency["submitted"] != 8 or concurrency["admitted"] != 1 or concurrency["queued"] != 7
            or security["distributions"]["pip"] != "26.3" or security["pip_check"]["exit_code"] != 0
            or not rollback["v3_same_target"] or rollback["previous_v4_sha256"] != before["executable_sha256"]):
        raise ValueError("The independent controls or isolated Python dependency results are incomplete.")
    return desktop, regression, before, stress, preservation, hardware, binary


def reports(stage, executable, desktop, regression, before, stress, preservation, hardware, binary, totals, lmstudio,
            python_binding):
    build = desktop["build"]
    verified = totals["Verified"]
    gained = verified - 793
    remaining = totals["Partially implemented"]
    stats = (f"The fresh synthetic workload ran {stress['seconds']:.2f} seconds. GUI heartbeat p50, p95 and p99 were "
             f"{stress['gui_heartbeat_p50_ms']:.2f}, {stress['gui_heartbeat_p95_ms']:.2f} and {stress['gui_heartbeat_p99_ms']:.2f} ms. "
             f"Chart p95 was {stress['chart_update_p95_ms']:.2f} ms and SQLite commit p95 was {stress['write_p95_ms']:.2f} ms. "
             f"It committed {stress['writes']:,} writes, completed {stress['experiments_completed']} experiments and "
             f"exported {stress['report_exports']} reports. It recorded zero application errors and recovered one injected worker exit.")
    comparison = (f"The matched prior run used the same SQLite fixture hash and offline job and recovery workload. "
                  f"It measured GUI p95 {before['gui_heartbeat_p95_ms']:.2f} ms, chart p95 {before['chart_update_p95_ms']:.2f} ms, "
                  f"{before['writes']:,} writes and {before['experiments_completed']} completed experiments.")
    final_poll = stress["writes"] // 128 * 128
    final_submission = (stress["experiments_queued"] - 1) * 850 + 1
    if stress["report_exports"] == stress["experiments_completed"] - 1 and final_poll < final_submission:
        comparison += (" The final experiment was submitted after the last periodic report poll, "
                       "which accounts for one fewer JSON export at the benchmark cutoff.")
    markdown(stage / "EXECUTIVE_SUMMARY.md", "V4 requirement closure audit", f"""
Verified coverage is {verified}/918 ({100 * verified / 918:.2f}%), up from 793/918 (86.38%).
{gained} rows were newly verified, {remaining} remain partial, and three remain blocked.
The minimum target of 873 requires {max(0, 873 - verified)} additional verified rows.

{stats}

The frozen Windows candidate is for local verification. Native security gates block promotion.

[Closure ledger](REQUIREMENT_CLOSURE_LEDGER.csv) · [Performance receipt](FRESH_30_MINUTE_BENCHMARK.json)
""".strip())
    markdown(stage / "EXACT_EXECUTABLE_ACCEPTANCE.md", "Exact Windows acceptance", f"""
The candidate passed seven packaged invocations, {len(desktop['checks'])} desktop checks and native captures of all
15 workspaces. The scope includes the loopback browser with sandbox monitoring, Formula Builder and Registry, Data
Intelligence and storage export, Experiment Manager, Scientific Verification, AI Assistant and System Health.
The Chrome extension regression uses the local controlled integration fixtures.

{stats}

{comparison}

The browser used loopback traffic and the application used disposable observations. External provider sessions remain open.

[Native desktop receipt](evidence/desktop.json) · [GUI controls](GUI_CONTROL_COVERAGE.csv) · [PDF export verification](evidence/pdf-report-verification.json)
""".strip())
    markdown(stage / "EXECUTABLE_VERIFICATION.md", "Exact build and package source", f"""
Executable `{executable}`. Candidate revision `{build['revision']}`.
Build fingerprint `{build['build_sha256']}`. Executable SHA-256 `{binary}`.
The source comparison verifies every included desktop module and retains deferred companion code outside the package.
The adjacent `_internal` directory is part of the package. The previous frozen package remains the rollback candidate.

[Packaged modules](evidence/package-source.json) · [Native inventory](NATIVE_RUNTIME_INVENTORY.json) · [SBOM](SOFTWARE_BILL_OF_MATERIALS.json) · [Verified rollback targets](evidence/rollback.json)
""".strip())
    markdown(stage / "TEST_RESULTS.md", "Regression evidence", f"""
The complete browser-enabled run passed {regression['results']['passed']} Python cases, including all 312 previous cases.
JavaScript passed all four cases. The exact desktop passed {len(desktop['checks'])} checks across 15 workspaces and all seven packaged invocations.
Disposable failures exercised corrupted storage, a missing index, evaluation-budget exhaustion, conflicting optimizer receipts,
low available RAM, CUDA allocation refusal and worker lease interruption.

[Python cases](evidence/python-regression.json) · [JavaScript results](evidence/node.log) · [Packaged tests](evidence/packaged-smokes.json)
""".strip())
    preserve = preservation["tables"]
    markdown(stage / "DATABASE_PRESERVATION_REPORT.md", "Database preservation", f"""
A final read-only schema 13 comparison passed SQLite integrity and foreign-key checks against the previous verified restored backup.
It matched {preserve['rounds']['preserved']:,} round identities, {preserve['raw_messages']['preserved']:,} raw-message identities,
{preserve['research_runs']['preserved']:,} archived research records and {preserve['candidate_features']['preserved']:,} feature rows.
Storage acceptance used disposable SQLite files and counted malformed payloads before the preregistered cutoff.

[Post-workload preservation](evidence/preservation.json) · [Previous restored backup](baseline/previous-release/DATABASE_PRESERVATION_REPORT.md)
""".strip())
    markdown(stage / "OPTIMIZER_COVERAGE_REPORT.md", "Optimizer settings and convergence", """
Conditional and seasonal ARIMA archive the actual least-squares initialization, bounds, tolerances, precision, requested
evaluation budget, cost and final coefficients. The solver receipt distinguishes tolerance from evaluation exhaustion.
The reader links the receipt to fitted coefficients and accepts older archives that lack the new receipt. Per-evaluation
objective history remains unavailable from this configured backend. Other Formula Laboratory and Phase 2 fits still need
versioned evidence, so V4-26-007 and V4-26-008 remain partial.

[Focused tests](evidence/regression.xml) · [Remaining optimizer paths](baseline/previous-release/OPTIMIZER_PATH_INVENTORY.csv)
""".strip())
    markdown(stage / "FORMULA_REGISTRY_VERIFICATION.md", "Formula registry verification", """
The existing registry exposes parameter records, input definitions, selected method bounds and complexity measures,
plus source implementation references. All built-in display records were traversed. Immutable user entries retain their
original grammar and parameter values. Built-in definitions require an independently evaluated archive for validation.
Legacy records retain the available evidence. Full per-estimator precision, complexity, fitted-archive validation and
reproducibility descriptions remain partial.

[Exact GUI evidence](evidence/desktop.json) · [Source tests](evidence/regression.xml)
""".strip())
    local_result = ("The installed LM Studio model also returned standard JSON and SSE streams during a dedicated loopback "
                    "probe. [Actual local inference receipt](evidence/lmstudio-probe.json)" if lmstudio else
                    "The installed LM Studio runtime still needs a successful real local model session.")
    markdown(stage / "AI_ASSISTANT_VERIFICATION.md", "AI Assistant verification", f"""
Controlled loopback tests exercised model listing, formula selection, dataset and quality citations, bounded requests,
sanitized diagnostic context and one-request external consent. Previously audited timeout, cancellation and streaming
tests were preserved. The protocol covers supported OpenAI-compatible JSON and SSE responses. {local_result}
Actual llama.cpp, Ollama, RunPod, vLLM and other external-provider compatibility still need their scoped sessions.

[Exact desktop evidence](evidence/desktop.json) · [Regression cases](evidence/python-regression.json)
""".strip())
    workers = [sample["worker"] for sample in stress["samples"] if sample.get("worker")]
    peak = max(sample["private_commit_bytes"] for sample in workers) / (1024 ** 2)
    host_cpu = median(sample["system_cpu_percent"] for sample in stress["samples"])
    markdown(stage / "RESOURCE_MANAGER_VERIFICATION.md", "Resource manager verification", f"""
The research worker pauses admission under memory pressure. Low resource uses a verified five-second polling interval.
The scoped SQLite cache target belongs to each worker connection. Windows process commit is independently measured and
the active worker ceiling remains visible. The final workload measured median host CPU of {host_cpu:.1f}% and peak worker
private commit of {peak:.1f} MiB. Eight concurrent submissions and racing claim connections admitted one worker. The
resource receipts record browser RSS and host memory.

The matched numerical fixture used {hardware['cpu']} and {hardware.get('cuda_device', 'no CUDA device')}.
An injected optional CUDA allocation refusal retried on CPU. The timing fixture records end-to-end data transfers.
These measurements do not establish a global GPU memory ceiling or automatic device superiority for every model.

[Resource samples](FRESH_30_MINUTE_BENCHMARK.json) · [Matched numerical kernels](CPU_GPU_BENCHMARKS.csv) · [Concurrent admission](evidence/independent-closure-controls.json)
""".strip())
    markdown(stage / "MATHEMATICAL_VERIFICATION_REPORT.md", "Mathematical verification", """
Independent synthetic controls computed the initial conditional least-squares cost directly and checked archived
point outputs under both seasonal and ordinary ARIMA. The reference controls detect a contradictory fitted coefficient
receipt and an exhausted optimizer budget. Exact Scientific Verification renders assumptions, tolerances and expected
checks beside its raw receipt. A 120-trial precision control quantifies cancellation on high-offset affine inputs against
an independent 70-digit reference. Recorded development evidence remains retrospective.

[Independent source checks](evidence/regression.xml) · [Precision controls](evidence/independent-closure-controls.json) · [Exact scientific fixture](evidence/scientific-fixture.json)
""".strip())
    runtime = desktop["loaded_runtime"]
    binding = python_binding["all_matched"]
    markdown(stage / "SECURITY_REPORT.md", "Native security gates", f"""
The exact candidate loaded CPython {runtime['python']}, Qt {runtime['qt']}, WebEngine {runtime['webengine']},
Chromium {runtime['chromium']}, {runtime['openssl']} and SQLite {runtime['sqlite']}.
The current Windows x64 PySide6-WebEngine wheel entry remains 6.12.0.140 from October 8. Qt's 6.12.1 framework
publication and Python binding notes do not establish a compatible patched WebEngine closure. The OpenSSL 3.5 LTS
download index lists 3.5.9 and the November advisories identify fixes in 3.5.10.

The candidate was tested with sandbox monitoring and local loopback origins. HTTPS remains required for remote
assistant endpoints. Compatibility checks include Qt Multimedia and Qt Quick DLL properties.
The Python dependency receipt records a fresh isolated pip check and OSV query. The tooling pip wheel comes from
the publisher's verified 26.3 release. Pip is outside the frozen module inventory. The SBOM lists
{python_binding['packaged_python_distributions']} Python distributions. Coverage of every shipped package-version pair
is {'verified' if binding else 'incomplete'}. Repeat this check with the next candidate and on newly disclosed advisories.

[Qt advisory](https://www.qt.io/blog/security-advisory-cve-2026-111497-qt-webengine) ·
[Windows bindings](https://pypi.org/project/PySide6-WebEngine/) · [Qt binding notes](https://wiki.qt.io/Qt_for_Python_Development_Notes) ·
[Qt Multimedia](https://www.qt.io/blog/security-advisory-cve-2026-118968-denial-of-service-vulnerability-in-wav-audio-decoding-impacts-qt) ·
[Qt Quick](https://www.qt.io/blog/security-advisory-cve-2026-123706-qt) ·
[OpenSSL release index](https://openssl-library.org/source/) · [OpenSSL advisories](https://openssl-library.org/news/vulnerabilities-3.5/) ·
[Isolated Python receipt](evidence/isolated-python-dependencies.json) · [Python package binding](evidence/python-package-binding.json) ·
[Publisher pip release](https://pypi.org/project/pip/26.3/)
""".strip())
    markdown(stage / "REMAINING_LIMITATIONS.md", "Remaining requirements", f"""
{remaining} rows are partial. The ledger records missing implementation, independent acceptance and external dependencies.
Major open work covers project-wide fitting receipts, complete estimator metadata, authorized provider validation,
resource profiling across all budgets and unsupported legacy provenance. The minimum target still needs {max(0, 873-verified)} rows.
The architecture inventory records five deferred import cycles. Dashboard status and some expanded assistant controls
require vertical scrolling at the tested viewport.

[Item-by-item closure ledger](REQUIREMENT_CLOSURE_LEDGER.csv) · [Import inventory](evidence/architecture-inventory.json)
""".strip())
    markdown(stage / "REMAINING_BLOCKERS.md", "Open release blockers", """
- V4-40-003 requires a compatible publisher-patched Qt WebEngine Windows closure.
- V4-40-004 requires a compatible publisher-patched OpenSSL closure for frozen CPython.
- V4-51-017 requires the native security gates and exact acceptance before shortcut promotion.

[Security evidence](SECURITY_REPORT.md)
""".strip())
    markdown(stage / "AI_HANDOVER_CONTEXT.md", "V4 requirement closure handover", f"""
The frozen source checkpoint is `{build['revision']}`. Use the persistent ledger and V4 progress for all next tasks.
Add versioned receipts to the Phase 2 direct logistic/forest calls and nested search stopping paths. Verify ordinary,
budget-exhausted and cancelled tuning on a disposable development fixture. Keep the research cutoff and sealed cohorts intact.
The latest package is a local verification candidate.
""".strip())


def publish(receipts, executable, output):
    desktop, regression, before, stress, preservation, hardware, binary = validate(receipts, executable)
    provider_receipt = receipts / "lmstudio-probe.json"
    lmstudio = info(provider_receipt) if provider_receipt.is_file() else None
    if lmstudio and (not all(lmstudio[key] for key in ("model_discovered", "ordinary_json", "sse_stream",
                                                     "server_and_model_restored_to_initial_idle_state"))
                     or lmstudio["wire_sse_events"] < 1):
        raise ValueError("The actual local LM Studio receipt is incomplete.")
    if output.exists() or output.with_suffix(".zip").exists():
        raise FileExistsError("Choose an unpublished audit destination.")
    with TemporaryDirectory(dir=output.parent, prefix=".v4-closure-") as temporary:
        stage = Path(temporary) / output.name
        evidence = stage / "evidence"
        evidence.mkdir(parents=True)
        prior = previous_release(stage)
        bundle_inventory(executable, evidence)
        components = info(stage / "SOFTWARE_BILL_OF_MATERIALS.json")["components"]
        distributions = {canonicalize_name(item["name"]): item["version"] for item in components if "purl" in item}
        audit = info(receipts / "isolated-python-dependencies.json")
        missing = {name: version for name, version in distributions.items() if audit["distributions"].get(name) != version}
        advisories = [item for item in audit["matches"] if distributions.get(item["query"]["package"]["name"])
                      == item["query"]["version"]]
        python_binding = {"packaged_python_distributions": len(distributions), "unmatched_versions": missing,
                          "packaged_advisories": advisories, "all_matched": bool(distributions) and not missing and not advisories}
        write_json(evidence / "python-package-binding.json", python_binding)
        entries, totals = matrix(stage, prior, hardware, lmstudio, python_binding)
        acceptance = receipts / "packaged-acceptance"
        for path in ("desktop.json", "storage-checks.json", "feature-evidence.json", "fitted-reconstruction.json",
                     "scientific-fixture.json", "matched-comparison.json", "historical-calendar.png", "quality-timeline.png",
                     "rolling-quantiles.png", "matched-comparison.png", "experiment-fixture.pdf"):
            copy2(acceptance / path, evidence / path)
        screenshots = stage / "screenshots"
        screenshots.mkdir()
        for item in desktop["screenshots"]:
            copy2(acceptance / "screenshots" / item["file"], screenshots / item["file"])
        for path in ("node.log", "package-source.json", "packaged-smokes.json", "hardware-benchmark.json", "preservation.json",
                     "independent-closure-controls.json", "isolated-python-dependencies.json", "rollback.json",
                     "pdf-report-verification.json", "architecture-inventory.json"):
            copy2(receipts / path, evidence / path)
        if lmstudio:
            copy2(provider_receipt, evidence / provider_receipt.name)
        copy2(receipts / "regression-full.xml", evidence / "regression.xml")
        copy2(receipts / "CPU_GPU_BENCHMARKS.csv", stage / "CPU_GPU_BENCHMARKS.csv")
        progress = (ROOT / "V4_PROGRESS.md").read_text(encoding="utf-8-sig").rstrip()
        verified, partial = totals["Verified"], totals["Partially implemented"]
        (stage / "V4_PROGRESS.md").write_text(
            f"{progress}\n"
            f"- The completed exact workload ran {stress['seconds']:.2f} seconds with GUI heartbeat p95 "
            f"{stress['gui_heartbeat_p95_ms']:.2f} ms. It committed {stress['writes']:,} writes and completed "
            f"{stress['experiments_completed']} experiments, with one successful lease recovery. "
            "Post-workload production integrity, foreign keys and preserved records passed.\n"
            f"- The audited matrix verifies {verified}/918 ({100 * verified / 918:.2f}%), "
            f"with {verified - 793} newly verified, {partial} partial and 3 blocked. "
            f"The minimum target needs {max(0, 873 - verified)} additional rows.\n"
            "- Current phase is exact-candidate verification complete with production promotion blocked. "
            "The next implementation task is to archive Phase 2 direct logistic and forest fit settings and nested "
            "search stopping reasons, then verify normal, exhausted and cancelled runs on immutable development fixtures.\n",
            encoding="utf-8")
        write_json(evidence / "python-regression.json", regression)
        write_json(evidence / "previous-release.json", {"name": f"{PREVIOUS}.zip", "sha256": PREVIOUS_SHA})
        write_json(stage / "FRESH_30_MINUTE_BENCHMARK.json", stress)
        native_names = NATIVE_NAMES | {"sqlite3.dll", "qt6multimedia.dll", "qt6quickvectorimage.dll"}
        native = [{"path": path.relative_to(executable.parent).as_posix(), "sha256": digest(path), **pe_versions(path)}
                  for path in sorted(executable.parent.rglob("*")) if path.is_file() and path.name.casefold() in native_names]
        if not {"qt6webenginecore.dll", "qtwebengineprocess.exe", "libssl-3-x64.dll", "python311.dll"} <= {
                PurePosixPath(item["path"]).name.casefold() for item in native}:
            raise ValueError("The current native package inventory is incomplete.")
        write_json(stage / "NATIVE_RUNTIME_INVENTORY.json", {"loaded": desktop["loaded_runtime"], "inventory": native})
        controls = [{"scope": row["workspace"], "verified_control": "Native workspace capture", "evidence": f"screenshots/{row['file']}"}
                    for row in desktop["screenshots"]]
        controls.extend({"scope": "Exact desktop acceptance", "verified_control": check, "evidence": "evidence/desktop.json"}
                        for check in desktop["checks"] if not check.startswith("Navigate workspace"))
        write_csv(stage / "GUI_CONTROL_COVERAGE.csv", list(controls[0]), controls)
        reports(stage, executable, desktop, regression, before, stress, preservation, hardware, binary, totals, lmstudio,
                python_binding)
        for row in entries:
            for pointer in row["verification_evidence"].split("; "):
                if pointer and not (stage / pointer).is_file():
                    raise ValueError(f"Missing matrix evidence for {row['id']}: {pointer}")
        inventory = {path.relative_to(stage).as_posix(): digest(path) for path in sorted(stage.rglob("*")) if path.is_file()}
        for path in map(PurePosixPath, inventory):
            if (path.suffix.lower() in {".db", ".sqlite", ".sqlite3", ".wal", ".shm", ".pem", ".key"}
                    or {"browser-profile", "chrome-profile", "edge-profile", "credentials"} & set(path.parts)):
                raise ValueError("A prohibited file appeared in the audit inventory.")
        write_json(stage / "FILE_SHA256.json", inventory)
        target = output.with_suffix(".zip")
        provisional = Path(temporary) / target.name
        with ZipFile(provisional, "x", compression=ZIP_DEFLATED, compresslevel=6) as archive:
            for name in sorted({*inventory, "FILE_SHA256.json"}):
                archive.write(stage / name, name)
        with ZipFile(provisional) as archive:
            if (archive.testzip() is not None or not REQUIRED <= set(archive.namelist())
                    or set(archive.namelist()) != {*inventory, "FILE_SHA256.json"}
                    or any(sha256(archive.read(name)).hexdigest() != expected for name, expected in inventory.items())):
                raise ValueError("Audit CRC, required-report or per-file SHA-256 verification failed.")
        stage.rename(output)
        provisional.rename(target)
    print(f"{target.name} SHA-256 {digest(target)}. {totals['Verified']}/918 verified. {len(inventory) + 1} entries.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipts", type=Path)
    parser.add_argument("executable", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / NAME)
    args = parser.parse_args()
    publish(args.receipts.resolve(strict=True), args.executable.resolve(strict=True), args.output.resolve())
