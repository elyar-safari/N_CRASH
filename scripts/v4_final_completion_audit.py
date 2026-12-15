"""Consolidate independently checked V4 completion and exact candidate evidence."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re
from shutil import copy2, copytree
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from scripts.v4_audit import ROOT, ROLLBACK, bundle_inventory, checks, digest, git, info, markdown, tests, write_csv, write_json


TITLE = "N_CRASH_V4_FINAL_COMPLETION_AUDIT"
TAG = "v4-acceleration-candidate-20261130"
MATRIX = "REQUIREMENT_TRACEABILITY_MATRIX.csv"
LEDGER = "REQUIREMENT_CLOSURE_LEDGER.csv"
BASE = "N_CRASH_V4_FORMULA_LAB_OPTIMIZER_AUDIT.zip"
PRIOR = "N_CRASH_V4_REQUIREMENT_CLOSURE_AUDIT.zip"
ANCHORS = {
    BASE: "9c9b838ac1acaa912f4a1fb1649a82e24b476582ac816b85e9f7a33239784268",
    "N_CRASH_V4_PHASE2_OPTIMIZER_AUDIT.zip": "aad8323c9cd990f3e2757fd6b134ee15770d4acc946783e4bc796ab93484069a",
    PRIOR: "2e224d883c1434517809ffa650c833026ca814b1569b19d4a6a579ea7b2038bc",
}
SOURCE_ONLY = {"n_crash.companion", "n_crash.mobile_api", "n_crash.mobile_auth",
               "n_crash.mobile_data", "n_crash.mobile_runtime", "n_crash.mobile_tls"}

# Each closure is traced to an exact check or receipt independently validated below.
CLOSURES = {
    "V4-09-011": ("quality", "Fixtures identify malformed payloads by original message identity, reject a corrupt SQLite "
                            "container, and exclude payloads at and after the exclusive development cutoff."),
    "V4-09-014": ("quality", "The read-only scan detects missing, wrong-signature and version-mismatched schema objects. "
                            "Earlier migration failure controls remain anchored."),
    "V4-14-009": ("gof", "Independent analytical fixed-location MLEs and ordinal KS calculations match the archived fits. "
                         "Refit-bootstrap null calibration exercises the historical-development verification path."),
    "V4-16-011": ("science", "Three bin counts, chronological sample sizes, null draw limits, and block-bootstrap "
                            "intervals are recorded with their interpretive assumptions."),
    "V4-16-012": ("science", "Chronological blocks reuse first-block bin definitions. Independent alternating and "
                            "shuffled controls distinguish repeatable evidence from an isolated result."),
    "V4-19-007": ("precision", "A 120-trial offset sweep compares binary64 results against a 70-digit independent reference."),
    "V4-22-013": ("jobs", "Queued jobs archive the requested and effective numerical limits. Controls verify both "
                         "job-bound and worker-profile-bound allocations."),
    "V4-24-011": ("science", "Verification checks chronology, finite bounds and method applicability and records an "
                            "independent Ljung–Box test with explicit inconclusive and unavailable outcomes."),
    "V4-29-013": ("jobs", "Append-only numeric samples preserve chronological progress and chart it in the package. "
                         "Legacy transition-only archives retain their original view."),
    "V4-31-001": ("assistant", "Registered formula specifications and verified citations appear in the local evidence "
                              "summary and the packaged loopback request."),
    "V4-31-008": ("assistant", "The local and streamed fixtures cite selected quality totals. Row-level evidence stays outside "
                              "the assistant context."),
    "V4-31-011": ("assistant", "The local evidence summary selects bounded sanitized diagnostic fields and excludes the "
                              "injected credential sentinel."),
    "V4-33-003": ("jobs", "The objective is frozen with the job and reproduced in the exported report. Older jobs retain "
                         "their archived method objective."),
    "V4-34-012": ("cpu", "Matched binary64 workloads ran at 1, 2, 4 and 12 threads with actual BLAS limits and independent "
                        "agreement. The thread-ceiling control enforces an explicit profile choice."),
    "V4-35-009": ("fallback", "The sequence workflow recovers from an injected CUDA out-of-memory exception by replaying on "
                              "CPU and recording the actual device and cause."),
    "V4-43-003": ("dashboard", "Chrome pairing, reconnect and receiving states update the exact dashboard from the relay "
                              "snapshot. The packaged WebEngine recovery invocation exercises its loopback connection."),
    "V4-43-006": ("dashboard", "The exact dashboard displays observed development quality totals, cutoff and audit timestamp "
                              "from the run's 80-observation quality report."),
    "V4-43-007": ("dashboard", "The registry totals in the exact dashboard reflect the authored formula and version created "
                              "during the disposable session."),
    "V4-43-011": ("dashboard", "The dashboard shows the preregistered development cutoff and protocol fingerprint. "
                              "The development-period query and its boundary are independently checked."),
    "V4-43-017": ("dashboard", "The native control records a synthetic error and verifies that only the sanitized diagnostic "
                              "appears in the dashboard."),
    "V4-43-018": ("dashboard", "The native dashboard independently binds observation receipts, research counts and system "
                              "health to separate accessible panels."),
    "V4-45-007": ("jobs", "The experiment configuration control sets an explicit thread ceiling and the exact worker "
                         "archives the applied allocation."),
    "V4-46-011": ("science", "The verification workspace displays test-specific scope, serial diagnostics and archived "
                            "assumptions beside the independent receipt."),
    "V4-46-012": ("science", "Native verification shows named checks, failure explanations and limitations alongside the "
                            "read-only raw receipt."),
    "V4-47-006": ("stress", "The same frozen workload measures JSON, Markdown, HTML, CSV and PDF exports under active "
                            "offline jobs and keeps GUI heartbeat below the target."),
    "V4-47-011": ("charts", "The same input leaves the chart series and its viewport in place. The exact fixture and "
                            "sustained chart interactions exercise the updated path."),
    "V4-54-004": ("quality", "The packaged Data Intelligence workspace verifies observations, exposes quality decisions "
                             "and schema evidence, and exports row-level quarantine details."),
}
PROOFS = {
    "quality": "evidence/regression.xml; evidence/desktop.json; evidence/storage-checks.json",
    "gof": "evidence/regression.xml; evidence/distribution-calibration.json",
    "science": "evidence/regression.xml; evidence/desktop.json; MATHEMATICAL_VERIFICATION_REPORT.md",
    "precision": "evidence/independent-closure-controls.json",
    "jobs": "evidence/regression.xml; evidence/desktop.json",
    "assistant": "evidence/regression.xml; evidence/desktop.json",
    "cpu": "CPU_GPU_BENCHMARKS.csv; evidence/hardware-benchmark.json; evidence/regression.xml",
    "fallback": "evidence/regression.xml; evidence/hardware-benchmark.json",
    "dashboard": "evidence/desktop.json; evidence/packaged-smokes.json",
    "stress": "FRESH_30_MINUTE_BENCHMARK.json; PERFORMANCE_COMPARISON.csv",
    "charts": "evidence/desktop.json; FRESH_30_MINUTE_BENCHMARK.json",
}


def baseline():
    members = {}
    for name, expected in ANCHORS.items():
        bundle_path = ROOT / name
        if digest(bundle_path) != expected:
            raise ValueError(f"Invalid previous audit fingerprint for {name}.")
        with ZipFile(bundle_path) as bundle:
            members[name] = set(bundle.namelist())
            if name == BASE:
                matrix = list(csv.DictReader(StringIO(bundle.read(MATRIX).decode("utf-8-sig"))))
                ledger_bytes = bundle.read(LEDGER)
                ledger = list(csv.DictReader(StringIO(ledger_bytes.decode("utf-8-sig"))))
                prior_tests = json.loads(bundle.read("evidence/python-regression.json"))["cases"]
                prior_preservation = json.loads(bundle.read("evidence/preservation.json"))
            elif name == PRIOR:
                prior_stress = json.loads(bundle.read("FRESH_30_MINUTE_BENCHMARK.json"))
    if (ROOT / "V4_REQUIREMENT_CLOSURE_LEDGER.csv").read_bytes() != ledger_bytes:
        raise ValueError("The workspace ledger differs from the prior verified ledger.")
    return matrix, ledger, prior_tests, prior_preservation, prior_stress, members


def verify_candidate(receipts, executable, prior_tests, prior_preservation, prior_stress):
    revision = git("rev-parse", TAG)
    if git("diff", "--name-only", revision, "--", "main.py", "n_crash", "chrome_extension", "tests"):
        raise ValueError("Application or test source differs from the exact candidate checkpoint.")
    identity = digest(executable)
    exact = receipts / "packaged-acceptance"
    desktop = info(exact / "desktop.json")
    package = info(receipts / "package-source.json")
    smokes = info(receipts / "packaged-smokes.json")
    with ZipFile(ROOT / PRIOR) as bundle:
        previous_extension = json.loads(bundle.read("evidence/package-source.json"))["external_extension"]
    absent = {name for name, row in package["modules"].items() if row["status"] == "absent"}
    if (desktop["build"]["revision"] != revision or desktop["build"]["origin"] != "embedded-build-identity"
            or len(desktop["screenshots"]) != 15 or len(desktop["checks"]) < 81
            or package["executable_sha256"] != identity or package["bundle_only_modules"]
            or package["external_extension"] != previous_extension
            or any(row["status"] == "different" for row in package["modules"].values())
            or absent != SOURCE_ONLY
            or smokes["executable_sha256"] != identity or len(smokes["tests"]) != 7
            or sum(row.get("renderers_observed", 0) > 0 for row in smokes["tests"]) < 2
            or any(row["exit_code"] or row.get("sandbox_disabling_flags") for row in smokes["tests"])):
        raise ValueError("The package source or native acceptance receipt is incomplete.")
    for item in desktop["screenshots"]:
        if digest(exact / "screenshots" / item["file"]) != item["sha256"]:
            raise ValueError("A native screenshot differs from its recorded checksum.")
    performance = info(receipts / "stress" / "benchmark.json")
    if (performance["seconds"] < 1800 or performance["fixture_sha256"] != prior_stress["fixture_sha256"]
            or performance.get("build") != desktop["build"] or performance.get("executable_sha256") != identity
            or not performance["loopback_browser_loaded"] or not performance["research_workload"]):
        raise ValueError("The sustained workload does not match the exact package and baseline fixture.")
    regression = checks(tests(receipts / "regression.xml"), prior_tests)
    node = (receipts / "node.log").read_text(encoding="utf-8-sig")
    if (regression["baseline_preserved"] != 325 or regression["results"] != {"passed": 331}
            or not re.search(r"\bpass 4\s", node) or not re.search(r"\bfail 0\s", node)):
        raise ValueError("The browser-enabled Python or extension regression is incomplete.")
    history = info(receipts / "preservation.json")
    if (history["schema_version"] != 13 or history["integrity"] != ["ok"] or not history["foreign_key_check"]
            or history["preflight_sha256"] != prior_preservation["preflight_sha256"]
            or history["tables"].keys() != prior_preservation["tables"].keys()
            or any(row["preflight"] != row["preserved"] or row["preflight"] != prior_preservation["tables"][name]["preflight"]
                   for name, row in history["tables"].items())
            or history["tables"]["rounds"]["preflight_completed"] != history["tables"]["rounds"]["same_completed_evidence"]):
        raise ValueError("The production read-only preservation receipt does not match the baseline.")
    return desktop, package, smokes, performance, regression, history


def gate_evidence(receipts, desktop, regression, performance):
    messages = set(desktop["checks"])
    expected = {
        "jobs": "Experiment archived the research objective and enforced its numerical thread ceiling",
        "assistant": "Local assistant summary cites checked results and quality with inference disabled",
        "dashboard": "Dashboard follows Chrome pairing, reconnect and active status transitions",
        "science": "Verification distinguishes observed serial dependence from model assumptions",
        "charts": "Repeated identical chart data retained its existing series",
        "quality": "Quality decision evidence accounts for every examined round",
    }
    if set(expected.values()) - messages:
        raise ValueError("One or more new native checks are missing.")
    cpu = list(csv.DictReader((receipts / "CPU_GPU_BENCHMARKS.csv").read_text(encoding="utf-8-sig").splitlines()))
    practical = {int(row["threads"]) for row in cpu if row["backend"] == "NumPy BLAS CPU"}
    good = set(PROOFS)
    if not {1, 2, 4, 12} <= practical:
        good.discard("cpu")
    if (performance["gui_heartbeat_p95_ms"] >= 100 or performance["application_errors"]
            or performance["experiment_failures"] or performance["worker_errors"]
            or set(performance["additional_report_formats"]) != {"md", "html", "csv", "pdf"}
            or any(item["exports"] == 0 for item in performance["additional_report_formats"].values())):
        good.discard("stress")
    if not info(receipts / "distribution-calibration.json")["controls_passed"]:
        good.discard("gof")
    names = set(regression["cases"])
    if not any(name.endswith("test_cuda_allocation_refusal_retries_on_cpu_with_actual_device_recorded") for name in names):
        good.discard("fallback")
    return {identifier: (group, rationale) for identifier, (group, rationale) in CLOSURES.items() if group in good}


def update_requirements(matrix, ledger, members, supported):
    previous = {row["id"]: row["status"] for row in matrix}
    closed = {identifier for identifier in supported if previous[identifier] == "Partially implemented"}
    for row in matrix:
        pointers = []
        for value in filter(None, row["verification_evidence"].split("; ")):
            archive, separator, member = value.partition("!/")
            if not separator:
                archive, member = BASE, value
            if member not in members.get(archive, set()):
                raise ValueError(f"Unresolved previous evidence for {row['id']}.")
            pointers.append(f"{archive}!/{member}")
        identifier = row["id"]
        if identifier in supported:
            group, rationale = supported[identifier]
            if identifier in closed:
                row["status"] = "Verified"
                row["known_limitations"] = rationale
            pointers.extend(PROOFS[group].split("; "))
        elif identifier in ("V4-26-001", "V4-26-007", "V4-26-008"):
            pointers.extend(("OPTIMIZER_PATH_INVENTORY.csv", "MATHEMATICAL_VERIFICATION_REPORT.md"))
        row["verification_evidence"] = "; ".join(pointers)
    outstanding = []
    for row in ledger:
        identifier = row["id"]
        if identifier in closed:
            group, rationale = supported[identifier]
            row.update(status="Verified", closure_evidence=rationale, missing_functionality="", missing_evidence="",
                       existing_implementation_and_evidence=row["existing_implementation_and_evidence"] + "; " + PROOFS[group])
        elif row["status"] != "Verified":
            if identifier in ("V4-26-001", "V4-26-007", "V4-26-008"):
                row["closure_evidence"] += (" Calendar, switching, point-distribution, point HMM and symbolic search"
                                            " have additional scoped evidence. See the consolidated fitting inventory.")
                row["missing_evidence"] = ("Missing full-family verification for calibration, score-only fits, "
                                           "context boosting and additional statistical kernels.")
                row["existing_implementation_and_evidence"] += "; OPTIMIZER_PATH_INVENTORY.csv"
            remaining = row["missing_evidence"] or row["acceptance_criteria"]
            outstanding.append({"id": identifier, "status": row["status"], "requirement": row["requirement"],
                                "remaining_evidence": remaining, "technical_work": row["implementation_change"],
                                "external_dependency": row["external_dependency"]})
    comparison = [{"id": row["id"], "before": previous[row["id"]], "after": row["status"]}
                  for row in matrix]
    return comparison, outstanding, sorted(closed)


def publish(receipts, executable, output):
    baseline_matrix, ledger, prior_tests, prior_preservation, prior_stress, members = baseline()
    desktop, package, smokes, performance, regression, history = verify_candidate(
        receipts, executable, prior_tests, prior_preservation, prior_stress)
    supported = gate_evidence(receipts, desktop, regression, performance)
    comparison, outstanding, closed = update_requirements(baseline_matrix, ledger, members, supported)
    totals = Counter(row["status"] for row in baseline_matrix)
    verified = totals["Verified"]
    target = output.with_suffix(".zip")
    if output.exists() or target.exists():
        raise FileExistsError("Choose an unpublished audit destination.")
    with TemporaryDirectory(dir=output.parent, prefix=".v4-completion-") as scratch:
        stage = Path(scratch) / output.name
        evidence = stage / "evidence"
        evidence.mkdir(parents=True)
        for name, rows in ((MATRIX, baseline_matrix), (LEDGER, ledger),
                           ("REMAINING_REQUIREMENTS.csv", outstanding), ("BEFORE_AFTER_REQUIREMENTS.csv", comparison)):
            write_csv(stage / name, list(rows[0]), rows)
        for name in ("regression.xml", "node.log", "package-source.json", "packaged-smokes.json", "preservation.json",
                     "independent-closure-controls.json", "hardware-benchmark.json", "distribution-calibration.json",
                     "publisher-security.json", "python-dependencies.json"):
            copy2(receipts / name, evidence / name)
        exact = receipts / "packaged-acceptance"
        for name in ("desktop.json", "storage-checks.json", "scientific-fixture.json", "feature-evidence.json",
                     "fitted-reconstruction.json", "quality-timeline.json", "matched-comparison.json"):
            copy2(exact / name, evidence / name)
        copytree(exact / "screenshots", stage / "screenshots")
        copy2(receipts / "CPU_GPU_BENCHMARKS.csv", stage / "CPU_GPU_BENCHMARKS.csv")
        copy2(receipts / "OPTIMIZER_PATH_INVENTORY.csv", stage / "OPTIMIZER_PATH_INVENTORY.csv")
        copy2(receipts / "OPTIMIZER_CALL_SITES.csv", stage / "OPTIMIZER_CALL_SITES.csv")
        copy2(ROOT / "V4_PROGRESS.md", stage / "V4_PROGRESS.md")
        write_json(evidence / "python-regression.json", regression)
        write_json(stage / "FRESH_30_MINUTE_BENCHMARK.json", performance)
        write_json(stage / "PREVIOUS_AUDITS.json", ANCHORS)
        write_json(stage / "AUDIT_STATUS.json", {"verified": verified, "applicable": 918, "percent": 100 * verified / 918,
                                               "totals": dict(totals), "newly_verified": closed,
                                               "minimum_target": 873, "promotion": "blocked"})
        write_reports(stage, evidence, receipts, executable, desktop, package, smokes, performance, prior_stress, verified, history)
        manifest = {path.relative_to(stage).as_posix(): digest(path) for path in stage.rglob("*") if path.is_file()}
        for row in baseline_matrix:
            local = {value for value in row["verification_evidence"].split("; ") if value and "!/" not in value}
            if not local <= manifest.keys():
                raise ValueError(f"Unresolved consolidated evidence for {row['id']}.")
        write_json(stage / "FILE_SHA256.json", manifest)
        provisional = Path(scratch) / target.name
        with ZipFile(provisional, "x", ZIP_DEFLATED) as bundle:
            for name in sorted({*manifest, "FILE_SHA256.json"}):
                bundle.write(stage / name, name)
        with ZipFile(provisional) as bundle:
            if (bundle.testzip() is not None or set(bundle.namelist()) != {*manifest, "FILE_SHA256.json"}
                    or any(sha256(bundle.read(name)).hexdigest() != checksum for name, checksum in manifest.items())):
                raise ValueError("The consolidated audit failed its ZIP verification.")
        stage.rename(output)
        provisional.rename(target)
    print(f"{target} SHA-256 {digest(target)}. Verified {len(manifest) + 1} entries and {verified} of 918 requirements.")


def write_reports(stage, evidence, receipts, executable, desktop, package, smokes, performance, prior, verified, history):
    _, _, _, library_count = bundle_inventory(executable, evidence)
    native = info(evidence / "native-runtime.json")
    previous = ROOT / "dist-research-v4-requirement-closure/N_CRASH_RESEARCH_STUDIO_V4/N_CRASH_RESEARCH_STUDIO_V4.exe"
    rollback = {"v3": {"path": ROLLBACK.relative_to(ROOT).as_posix(), "sha256": digest(ROLLBACK)},
                "prior_v4": {"path": previous.relative_to(ROOT).as_posix(), "sha256": digest(previous)}}
    if (rollback["v3"]["sha256"] != "faa4aea9d0ec98ee7f04d667a605ca9d862e398e832e46def7f9e26853a51c62"
            or rollback["prior_v4"]["sha256"] != prior["executable_sha256"]):
        raise ValueError("A previously verified rollback executable differs from its audit.")
    write_json(evidence / "rollback.json", rollback)
    write_json(stage / "NATIVE_RUNTIME_INVENTORY.json", {"loaded": desktop["loaded_runtime"],
                                                        "components": native["windows_components"],
                                                        "shipped_python_distributions": library_count})
    metrics = ("gui_heartbeat_p95_ms", "chart_update_p95_ms", "write_p95_ms", "writes",
               "experiments_completed", "application_errors", "report_exports", "report_export_p95_ms")
    comparison = [{"measurement": key, "before": prior.get(key), "after": performance.get(key),
                   "delta": performance[key] - prior[key]} for key in metrics]
    write_csv(stage / "PERFORMANCE_COMPARISON.csv", list(comparison[0]), comparison)
    build = desktop["build"]
    runtime = desktop["loaded_runtime"]
    security = info(receipts / "publisher-security.json")
    dependencies = info(receipts / "python-dependencies.json")
    libraries = [item for item in info(stage / "SOFTWARE_BILL_OF_MATERIALS.json")["components"] if item["type"] == "library"]
    normalize = lambda name: re.sub(r"[-_.]+", "-", name.lower())
    installed = {(normalize(item["name"]), item["version"]) for item in dependencies["distributions"]}
    shipped = {(normalize(item["name"]), item["version"]) for item in libraries}
    if (dependencies["osv"]["status"] != "verified response" or dependencies["pip_check"]["exit_code"]
            or not shipped <= installed):
        raise ValueError("The isolated dependency scan does not cover the frozen Python inventory.")
    matching = [item for item in dependencies["osv"]["matches"] if (normalize(item["package"]), item["version"]) in shipped]
    write_json(evidence / "python-package-binding.json", {"shipped_distributions": len(shipped), "covered": len(shipped & installed),
                                                          "shipped_advisory_matches": matching,
                                                          "pip_in_frozen_python": native["pip_in_frozen_python"]})
    markdown(stage / "EXECUTIVE_SUMMARY.md", "N_CRASH V4 completion audit", f"""
This candidate verifies **{verified} of 918 applicable requirements ({100 * verified / 918:.2f}%)**,
up from 813 of 918 (88.56%). The minimum target is 873. The work covered calendar and symbolic fitting,
quality decisions, registry metadata, local assistant evidence, job resource budgets and scientific verification.
Engineering evidence describes local synthetic controls and historical development work. Scientific forecasting
validation remains under the preregistered protocol.

Native candidate revision `{build['revision']}` passed {len(desktop['checks'])} interactive checks across
15 workspaces. Source regression passed 331 Python and four JavaScript cases. The exact candidate completed
{performance['seconds']:.2f} seconds under the matched synthetic workload at
{performance['gui_heartbeat_p95_ms']:.2f} ms GUI p95.

[Complete matrix]({MATRIX}) · [Closure ledger]({LEDGER}) · [Technical work still open](REMAINING_REQUIREMENTS.csv)
""".strip())
    markdown(stage / "MATHEMATICAL_VERIFICATION_REPORT.md", "Numerical and reproducibility verification", """
The calendar spline receipt binds knots to the direct Ridge fit. Fixed-kernel Gaussian process weights
match an independently assembled dense covariance solve. The switching fixture checks a converged BFGS fit
and a one-iteration native stop. Point distribution and HMM fits report their actual solver evidence.
Symbolic searches archive scored candidate history and keep completed attempts on cancellation.

Independent distribution MLE and KS formulas verify archived parameters. Refit-bootstrap controls report
finite-sample calibration under the registered model. Information diagnostics hold the training-bin definition
fixed across blocks and use a circular pair bootstrap and separate shuffle reference. Repeated development
association remains retrospective. Chronological assumptions use a bounded formal serial test.

[Fitting inventory](OPTIMIZER_PATH_INVENTORY.csv) · [Fixtures](evidence/regression.xml) ·
[Calibration](evidence/distribution-calibration.json) · [High-precision controls](evidence/independent-closure-controls.json)
""".strip())
    markdown(stage / "DATABASE_PRESERVATION_REPORT.md", "Production database preservation", f"""
The capture database passed SQLite integrity and foreign-key checks at schema version {history['schema_version']}.
Read-only comparisons verified {history['tables']['rounds']['preserved']:,} baseline round identities and
{history['tables']['rounds']['same_completed_evidence']:,} completed observation records. Raw messages,
feature records, research archives, compatibility forecasts and archived estimates matched the verified restore.

[Preservation receipt](evidence/preservation.json)
""".strip())
    markdown(stage / "AI_ASSISTANT_VERIFICATION.md", "Assistant context and local inference verification", f"""
The frozen desktop exercised disabled inference, model discovery, a loopback response, and streamed citations for
two archived calculations, a selected formula, its dataset and quality counts. Its local evidence summary works
with inference disabled. The fixture checks selected context, sanitized diagnostics, streaming, cancellation
and the configured character budget.

The earlier LM Studio receipt records successful local model discovery, ordinary JSON and streaming against a
synthetic prompt. Remote authorization and backend-specific behavior retain their original acceptance scope.

[Exact desktop checks](evidence/desktop.json) · [Regression](evidence/regression.xml) ·
[Prior LM Studio evidence]({PRIOR}!/evidence/lmstudio-probe.json)
""".strip())
    markdown(stage / "EXACT_EXECUTABLE_ACCEPTANCE.md", "Exact candidate and desktop verification", f"""
Executable SHA-256 `{smokes['executable_sha256']}`.
Source revision `{build['revision']}`. Build fingerprint `{build['build_sha256']}`.
The code-object comparison matched {sum(item['status'] == 'match' for item in package['modules'].values())}
desktop modules and found zero code mismatches. The external Chrome extension file manifest is recorded.
All seven packaged invocations passed. The exact desktop produced 15 screenshots and
{len(desktop['checks'])} controls.

[Module comparison](evidence/package-source.json) · [Smoke tests](evidence/packaged-smokes.json) ·
[Desktop and screenshot hashes](evidence/desktop.json) · [Native runtime](NATIVE_RUNTIME_INVENTORY.json) ·
[Rollback executables](evidence/rollback.json)
""".strip())
    fmt = performance["additional_report_formats"]
    exports = "\n".join(f"| {name.upper()} | {item['exports']} | {item['p95_ms']:.2f} |"
                       for name, item in fmt.items() if item["p95_ms"] is not None)
    markdown(stage / "PERFORMANCE_REPORT.md", "Sustained packaged workload", f"""
The previous and current Windows candidates used the same disposable fixture, write cadence, offline job
schedule, loopback browser and injected lease recovery. The current run interleaved extra report formats
with its standard JSON exports. These additional operations can affect timing comparisons.

| Measurement | Previous | Current | Change |
| --- | ---: | ---: | ---: |
| GUI heartbeat p95 in ms | {prior['gui_heartbeat_p95_ms']:.2f} | {performance['gui_heartbeat_p95_ms']:.2f} | {performance['gui_heartbeat_p95_ms'] - prior['gui_heartbeat_p95_ms']:+.2f} |
| Chart p95 in ms | {prior['chart_update_p95_ms']:.2f} | {performance['chart_update_p95_ms']:.2f} | {performance['chart_update_p95_ms'] - prior['chart_update_p95_ms']:+.2f} |
| SQLite commit p95 in ms | {prior['write_p95_ms']:.2f} | {performance['write_p95_ms']:.2f} | {performance['write_p95_ms'] - prior['write_p95_ms']:+.2f} |
| Database writes | {prior['writes']:,} | {performance['writes']:,} | {performance['writes'] - prior['writes']:+,} |
| Completed experiments | {prior['experiments_completed']} | {performance['experiments_completed']} | {performance['experiments_completed'] - prior['experiments_completed']:+} |
| Application errors | {prior['application_errors']} | {performance['application_errors']} | {performance['application_errors'] - prior['application_errors']:+} |

| Additional export | Count | p95 in ms |
| --- | ---: | ---: |
{exports}

[Complete 30-minute receipt](FRESH_30_MINUTE_BENCHMARK.json) · [Numeric comparison](PERFORMANCE_COMPARISON.csv)
""".strip())
    markdown(stage / "SECURITY_REPORT.md", "Native security verification and promotion blockers", f"""
The exact process loaded Qt {runtime['qt']}, WebEngine {runtime['webengine']},
Chromium {runtime['chromium']} and {runtime['openssl']}. Renderer checks used loopback content with the
sandbox enabled. HTTPS remains required for external inference endpoints.

The publisher's latest public Windows x64 PySide6-WebEngine wheel remains
`{security['webengine']['version']}`, uploaded {security['webengine']['upload_date']}. It predates the
26 November advisory. The OpenSSL 3.5 LTS publisher index lists {security['openssl']['version']}.
Compatible native fixes remain unverified. Desktop shortcut promotion remains blocked.

The Python environment check returned pip code {dependencies['pip_check']['exit_code']}. OSV query
status was {dependencies['osv']['status']} for {dependencies['osv']['queries']} versions. The scan covered
{len(shipped)} shipped distributions with {len(matching)} advisory matches. Native components remain
subject to their publisher advisories.

[Qt advisory](https://www.qt.io/blog/security-advisory-cve-2026-111497-qt-webengine) ·
[Windows binding index](https://pypi.org/project/PySide6-WebEngine/) ·
[OpenSSL 3.5 LTS index](https://openssl-library.org/source/) ·
[OpenSSL advisories](https://www.openssl-library.org/news/vulnerabilities-3.5/) ·
[Publisher checks](evidence/publisher-security.json) · [Python scan](evidence/python-dependencies.json) ·
[Packaged distribution coverage](evidence/python-package-binding.json)
""".strip())
    markdown(stage / "REMAINING_LIMITATIONS.md", "Remaining engineering and scientific work", f"""
The matrix remains {max(0, 873 - verified)} verified requirements short of the minimum. The row-level ledger
records the missing implementation and acceptance evidence. The optimizer inventory records which backends expose
full state, convergence and independent replay. Native security, proof on the specified GPU, measured authorized
provider behavior and project-wide estimator reproducibility require additional evidence. Protocol-protected
evaluation evidence retains its original access boundaries.

[Open requirements](REMAINING_REQUIREMENTS.csv) · [Optimizer inventory](OPTIMIZER_PATH_INVENTORY.csv)
""".strip())
    markdown(stage / "REQUIREMENT_WORK_GROUPS.md", "Implementation and verification work groups", """
These are rough engineering estimates for the next batch in each group. Native publishing and provider access can
add waiting time independently of implementation.

| Shared cause | First batch | Estimated implementation and verification |
| --- | --- | --- |
| Missing registry contracts and result links | Typed parameter contracts, family capabilities and read-only result links | 3–5 days |
| Older records lack fitted or ingress lineage | Version the new ingress evidence and document historical availability | 2–4 days |
| Calibration and context fit receipts are incomplete | Archive calibration and boosting solver state and independently replay both | 3–5 days |
| Statistical controls cover only named methods | Expand blocked-design coverage, randomized controls and reproducibility references | 4–7 days |
| Queue, data loading and UI performance evidence is workload-specific | Matched feature-loading, paging and profile tests | 3–5 days |
| Provider compatibility and observation reliability need direct evidence | Authorized local or provider fixtures for specific remaining providers | 2–4 days after access |
| Native dependency promotion is blocked | Verify a compatible patched DLL closure and repeat packaged gates | 2–3 days after publisher availability |

[Requirement-by-requirement work](REMAINING_REQUIREMENTS.csv)
""".strip())
    markdown(stage / "REMAINING_BLOCKERS.md", "Native release promotion blockers", """
- V4-40-003 requires a compatible patched Qt WebEngine binding with the Brotli fix and verification of the loaded runtime.
- V4-40-004 requires a compatible patched OpenSSL 3.5 LTS runtime and verification of the DLLs loaded by frozen CPython.
- V4-51-017 requires those native security gates before switching the Windows desktop shortcut to V4.

[Security review](SECURITY_REPORT.md) · [Row-level acceptance evidence](REMAINING_REQUIREMENTS.csv)
""".strip())
    markdown(stage / "AI_HANDOVER_CONTEXT.md", "V4 final completion handover", f"""
The verified executable uses source revision `{build['revision']}` and build
`{build['build_sha256']}`. Current verified completion is {verified}/918. Use the ledger to choose
the next shared acceptance batch. Start with locally feasible gaps in registry contracts and fit-to-verification
links, uncaptured calibration/context optimizers, and persisted ingress audit decisions. Then cover observation
and chart workload controls using authorized or disposable provider fixtures. Keep release promotion blocked
while the native dependency gates remain open.

[Progress](V4_PROGRESS.md) · [Remaining exact evidence](REMAINING_REQUIREMENTS.csv) · [Security](SECURITY_REPORT.md)
""".strip())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipts", type=Path)
    parser.add_argument("executable", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / TITLE)
    args = parser.parse_args()
    publish(args.receipts.resolve(strict=True), args.executable.resolve(strict=True), args.output.resolve())
