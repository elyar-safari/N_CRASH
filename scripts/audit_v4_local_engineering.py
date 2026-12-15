"""Validate the local V4 release receipts and publish the consolidated audit."""

from collections import Counter
import csv
from hashlib import file_digest, sha256
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from pypdf import PdfReader


ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "build/v4-local-engineering-20261205"
EXACT = RUN / "exact"
BASELINE = ROOT / "docs/verification/v4-final-closeout-20261205"
DOCS = ROOT / "docs/verification/v4-local-engineering-20261205"
APP = ROOT / ("dist-research-v4-local-engineering-20261205-final/N_CRASH_RESEARCH_STUDIO_V4/"
              "N_CRASH_RESEARCH_STUDIO_V4.exe")
ARCHIVE = ROOT / "N_CRASH_V4_LOCAL_ENGINEERING_FINAL_AUDIT.zip"
WORKLOAD = RUN / "stress-verified-retry"
CLOSURES = {
    "V4-41-013": ("All 15 workspaces at compact and standard sizes with exact PDF pagination evidence.",
                 "GUI_USABILITY_REPORT.md", "n_crash/studio/v4_data.py"),
    "V4-08-017": ("Typed Playwright and inference transports. Alternate fixtures verify recovery, redaction and authorization.",
                 "ERROR_BOUNDARY_VERIFICATION.md", "n_crash/browser.py; n_crash/ai_assistant.py"),
}
MATH_SCOPE = {"V4-12-032", "V4-13-001", "V4-21-005", "V4-21-011", "V4-24-001", "V4-26-001",
              "V4-26-007", "V4-26-008", "V4-54-009"}


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")


def markdown(name, value):
    (DOCS / name).write_text(value.strip() + "\n", encoding="utf-8")


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def table(name, values):
    with (DOCS / name).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, values[0].keys())
        writer.writeheader()
        writer.writerows(values)


def cases(path):
    value = ET.parse(path).findall(".//testcase")
    assert all(case.find(tag) is None for case in value for tag in ("failure", "error", "skipped")), path
    names = {f"{case.attrib['classname']}::{case.attrib['name']}" for case in value}
    assert len(names) == len(value)
    return names


def png(path, expected):
    assert digest(path) == expected, path
    with path.open("rb") as stream:
        assert stream.read(8) == b"\x89PNG\r\n\x1a\n"


def desktop_evidence(app_id, exact=EXACT):
    acceptance = exact / "packaged-acceptance"
    discovery_dir = exact / "discovery"
    integration_dir = exact / "integration"
    desktop = read(acceptance / "desktop.json")
    discovery = read(discovery_dir / "discovery-desktop.json")
    integration = read(integration_dir / "integration-desktop.json")
    assert all(receipt["build"]["build_sha256"] == app_id["build_sha256"]
               for receipt in (desktop, discovery, integration))
    assert len(desktop["checks"]) >= 223 and len(discovery["checks"]) >= 60 and len(integration["checks"]) >= 38
    assert len(desktop["screenshots"]) == len(desktop["compact_screenshots"]) == 15
    for key, folder, dimensions in (("screenshots", "screenshots", (1320, 830)),
                                    ("compact_screenshots", "compact", (1024, 660))):
        assert len({row["workspace"] for row in desktop[key]}) == 15
        for row in desktop[key]:
            assert (row["width"], row["height"]) == dimensions
            png(acceptance / folder / row["file"], row["sha256"])
    for name, checksum in discovery["screenshots"].items():
        png(discovery_dir / "screenshots" / name, checksum)
    findings = discovery["cases"]["pysr_linear"]["result"]["calculation"]["findings"]
    backend = findings["backend"]
    assert backend["name"] == backend["selected"] == "PySR"
    assert backend["worker"]["environment"]["offline"] and backend["job_limit_applied"]
    assert 0 < backend["peak_job_commit_bytes"] <= 2048 * 2**20
    assert backend["research_job_commit_mib"] == 2560 and backend["input_rows"] == 132
    assert findings["candidates"][0]["mae"] <= 1e-8
    proof = discovery["cases"]["pysr_linear"]["verification"]
    assert proof["passed"] and all(row["sympy"]["passed"] and row["training_fit"]["passed"] for row in proof["references"])
    control = discovery["cases"]["pysr_random"]["result"]["calculation"]["findings"]
    assert control["status"] == "no_supported_relationship" and not any(row["supported"] for row in control["candidates"])
    assert discovery["cases"]["pysr_timeout"]["result"]["calculation"]["findings"]["backend"]["status"] == "time_limit"
    assert discovery["cases"]["pysr_cancelled"]["experiment"]["state"] == "cancelled"
    assert discovery["cases"]["unavailable"]["result"]["calculation"]["findings"]["backend"]["status"] == "unavailable"
    return desktop, discovery, integration, backend


def package_evidence():
    identity = read(APP.parent / "_internal/build-identity.json")
    source = read(EXACT / "package-source.json")
    signing = read(EXACT / "signing-and-rollback.json")
    smokes = read(EXACT / "packaged-smokes.json")
    tls = read(EXACT / "package-tls.json")
    native = read(EXACT / "packaged-native-signatures.json")
    benchmark = read(WORKLOAD / "benchmark.json")
    exit_receipt = read(RUN / "stress-retry-exit.json")
    loaded = read(RUN / "loaded-native-modules.json")
    checksum = digest(APP)
    assert all(data["executable_sha256"] == checksum for data in (source, signing, smokes, benchmark, exit_receipt, loaded))
    modules = Counter(row["status"] for row in source["modules"].values())
    assert modules["different"] == 0 and modules["match"] >= 161 and not source["bundle_only_modules"]
    assert signing["status"] == "NotSigned" and digest(Path(signing["rollback_target"])) == signing["rollback_sha256"]
    assert all(row["exit_code"] == 0 and not row.get("sandbox_disabling_flags") for row in smokes["tests"])
    assert all(row["renderers_observed"] > 0 for row in smokes["tests"] if "renderers_observed" in row)
    assert {row["protocol"] for row in tls["trusted"] if row["verified"]} == {"TLSv1.2", "TLSv1.3"}
    assert not tls["hostname_mismatch"]["verified"] and not tls["untrusted_ca"]["verified"]
    assert all(digest(Path(row["path"])) == row["sha256"] for row in tls["loaded_libraries"].values())
    assert all(digest(APP.parent / row["path"]) == row["sha256"] for row in native)
    assert all(row["status"] == "Valid" for row in native
               if Path(row["path"]).name in ("Qt6Core.dll", "Qt6WebEngineCore.dll", "QtWebEngineProcess.exe"))
    assert digest(APP.parent / "_internal/pysr-source/pysr_worker.py") == digest(ROOT / "n_crash/pysr_worker.py")
    assert signing["guide_sha256"] == digest(DOCS / "USER_GUIDE.md")
    assert exit_receipt["exit"] == 0 and exit_receipt["fixture_unchanged"] and benchmark["seconds"] >= 1800
    assert benchmark["gui_heartbeat_p95_ms"] < 100 and not benchmark["window_closed_early"]
    assert benchmark["application_errors"] == 0 and not benchmark["worker_errors"]
    assert all(row["worker_limit_status_mib"] == 512 for row in benchmark["samples"])
    assert benchmark["recovery"]["lease_expired_events"] == 1 and benchmark["recovery"]["job_completed"]
    assert benchmark["integration_workload"]["registry_mathematically_verified"]
    assert benchmark["integration_workload"]["discovery_no_supported_relationship"] >= 1
    assert benchmark["integration_workload"]["discovery_cancellation_state"] == "cancelled"
    assert benchmark["build"]["revision"] == identity["revision"]
    assert benchmark["build"]["build_sha256"] == identity["build_sha256"]
    assert any("qt6webenginecore.dll" in item.casefold() for item in loaded["modules"])
    return identity, signing, benchmark, checksum, modules["match"], len(loaded["modules"])


def classify(matrix):
    workstream = {row["id"]: row["workstream"] for row in rows(BASELINE / "REMAINING_REQUIREMENTS_REVIEW.csv")}
    categories = {
        "Diagnostics and error boundaries": "Locally implementable",
        "Mathematical and optimizer evidence": "Locally implementable",
        "Workspace and schedules": "Locally implementable",
        "Provider inference and evidence": "External provider constrained",
        "Provider observation": "External provider constrained",
        "GPU requirements": "Hardware constrained",
        "Release trust": "Credential constrained",
        "Platform scope": "Independently verified evidence required",
    }
    selections = {"V4-35-004": "Optional dependency constrained", "V4-26-008": "Optional dependency constrained",
                  "V4-31-015": "Independently verified evidence required", "V4-35-007": "Independently verified evidence required",
                  "V4-50-011": "Independently verified evidence required", "V4-40-002": "Independently verified evidence required"}
    review = []
    for row in matrix:
        key, previous = row["id"], row["status"]
        if previous not in ("Partially implemented", "Blocked"):
            continue
        evidence = ""
        if key in CLOSURES:
            evidence, report, paths = CLOSURES[key]
            row.update(status="Verified", known_limitations="", verification_evidence=report,
                       source_files=row["source_files"] + "; " + paths)
        elif key in MATH_SCOPE:
            evidence = "New discovery fit and PySR independent evidence. Other methods retain their acceptance criteria."
            row["verification_evidence"] = "MATHEMATICAL_PRECISION_REPORT.md; OPTIMIZER_EVIDENCE_REPORT.md"
        elif key == "V4-40-007":
            evidence = "Collector and inference fixtures verify redaction. Application-wide logging coverage remains open."
            row["verification_evidence"] = "ERROR_BOUNDARY_VERIFICATION.md"
        elif workstream[key] == "GPU requirements":
            evidence = "Matched sequence evidence from the installed RTX 3050 Laptop GPU. See the remaining gate."
            row["verification_evidence"] = "RESOURCE_MANAGEMENT_REPORT.md"
        elif key in ("V4-41-001", "V4-42-016", "V4-42-019", "V4-29-018", "V4-22-001"):
            evidence = "Exact sizing, navigation, historical workload or bounded PySR job evidence advances the local scope."
            row["verification_evidence"] = "GUI_USABILITY_REPORT.md; RESOURCE_MANAGEMENT_REPORT.md"
        review.append({"id": key, "requirement": row["description"], "category": selections.get(key, categories[workstream[key]]),
                       "baseline_status": previous, "current_status": row["status"], "new_evidence": evidence,
                       "remaining_acceptance": row["known_limitations"]})
    assert len(review) == 40 and sum(row["baseline_status"] == "Partially implemented" for row in review) == 39
    return review


def reports(identity, signing, benchmark, sha, modules, loaded, desktop, discovery, integration, backend,
            total, baseline_tests, hardware, pagination, betting, matrix_counts):
    completed = matrix_counts["Verified"]
    pages = [row["pages"] for row in pagination]
    cases_run = len(desktop["checks"]) + len(discovery["checks"]) + len(integration["checks"])
    measure = hardware["measurements"]
    markdown("CURRENT_PROJECT_STATUS.md", f"""
# Current V4 project status

The source revision is {identity['revision']}. The Windows engineering candidate preserves the baseline 180 registered formula versions and 86 typed Registry contracts. Managed PySR is available on configured Windows synthetic fixtures. Native, gplearn and retrospective Registry workflows retain the immutable chronological boundaries.

The original requirement ledger records **{completed}/918 verified ({completed / 918:.2%})**, {matrix_counts['Partially implemented']} partial and one blocked. Its denominator retains the prior scope. Extension coverage remains **18/23** with two partial and three blocked. GPU hardware, provider and signing constraints are documented separately.

The exact candidate passed {total} Python tests, four JavaScript tests, {cases_run} native checks and a fresh {benchmark['seconds']:.2f}-second workload. GUI heartbeat p95 measured {benchmark['gui_heartbeat_p95_ms']:.2f} ms. Audited betting receipts and historical databases were preserved. [Exact executable](EXECUTABLE_VERIFICATION.md) · [Tests](TEST_RESULTS.md) · [Remaining requirements](REMAINING_REQUIREMENTS_CLASSIFICATION.csv).
""")
    markdown("TEST_RESULTS.md", f"""
# Regression and verification

- {total} Python test identities passed. The browser-enabled comparison retains every one of the {baseline_tests} previous identities. Chrome, Edge, extension, capture and embedded Chromium fixtures were enabled.
- Four JavaScript tests passed.
- The exact Windows application passed {len(desktop['checks'])} desktop, {len(discovery['checks'])} Discovery, and {len(integration['checks'])} historical and Registry checks. Seven package smoke cases and the separate packaged TLS checks passed.
- Native PySR acceptance exercised unavailable configuration, setting the runtime profile, startup, a bounded timeout, active cancellation, retry, a known formula, independent verification and the independent random control.

[Regression identity evidence](evidence/regression-identity.json) · [Python results](evidence/python-regression.txt) · [JavaScript results](evidence/javascript-regression.txt) · [Native reports](EXACT_EXECUTABLE_ACCEPTANCE.md).
""")
    markdown("GUI_USABILITY_REPORT.md", f"""
# Windows GUI usability

All 15 workspaces were opened through actual Qt sidebar clicks at 1,024 × 660 and 1,320 × 830 logical pixels. Window captures retain their observed device scale. The workspaces keep the existing typographic and visual hierarchy. Data Intelligence had a blank scroll position on return during the first source walkthrough. Its exports now use two rows, and navigation returns the audit controls to the visible viewport. Both exact window sizes verify the audit action is visible without horizontal scrolling.

Existing workspace acceptance verifies historical navigation, chart interaction, Registry controls, datasets, draft review, read-only error history, and staged unsupported controls. All pages of the eight-page native experiment report were rendered and visually checked. {len(pagination)} PDF exports were parsed and extracted across the native and sustained workload cases, with {min(pages)}–{max(pages)} pages per document. The exact graphical workload measured chart update p95 of {benchmark['chart_update_p95_ms']:.2f} ms and GUI heartbeat p95 of {benchmark['gui_heartbeat_p95_ms']:.2f} ms.

[Compact screenshots](screenshots/compact/) · [Standard screenshots](screenshots/standard/) · [PDF pagination](evidence/report-pagination.json).
""")
    markdown("RESOURCE_MANAGEMENT_REPORT.md", f"""
# Local resource management

The host reports an {read(RUN / 'host-cpu.json')['Name'].strip()} CPU with {hardware['logical_processors']} logical processors and {hardware['host_memory_bytes'] / 2**30:.1f} GiB of physical RAM. CUDA tests used the installed NVIDIA GeForce RTX 3050 Laptop GPU, with 4,096 MiB reported capacity, driver {hardware['nvidia_smi']['driver']} and PyTorch {hardware['torch']}. The device differs from the original RTX 3050 Ti requirement.

The four matched sequence fits and holdouts used an identical 352-row training and 76-row holdout fixture, fixed seeds, and end-to-end CUDA measurement including transfers and synchronization. The CPU-to-CUDA warm median timing ratio was {measure['cpu_to_cuda_median_ratio']:.2f}× on this workload. All four holdout outputs passed the 2 × 10⁻⁵ absolute and relative tolerances after the temporal convolution used full cuDNN precision. Its TF32 baseline exceeded tolerance. A fixture disabled CUDA availability and returned the exact CPU GRU outputs through the fallback route.

CUDA allocator high-water usage was {measure['peak_allocator_bytes'] / 2**20:.1f} MiB, with {measure['peak_allocator_reserved_bytes'] / 2**20:.1f} MiB reserved. This is observed allocator telemetry. Application-wide GPU commit enforcement and a general automatic selection policy remain open.

The ordinary exact workload maintained the 512 MiB Windows commit cap. The PySR process tree held its own 2,048 MiB kernel cap under a 2,560 MiB Research worker budget. Its linear run peaked at {backend['peak_job_commit_bytes'] / 2**20:.1f} MiB. The disposable process-tree test verifies removal of descendants on cancellation and timeout. The exact stress fixture independently expired a worker lease and completed the recovered job.

[Hardware receipt](evidence/sequence-hardware.json) · [Package workload](FRESH_30_MINUTE_BENCHMARK.json).
""")
    markdown("EXACT_EXECUTABLE_ACCEPTANCE.md", f"""
# Exact application acceptance

The verified executable passed {cases_run} native application checks. The main desktop covered all 15 workspaces and actual screenshot capture at both requested sizes. Automatic Discovery configured and executed the local PySR and Julia adapter, verified positive and random fixtures, and checked cancellation, timeout and retry. Historical and Registry acceptance retained calendar, date and clock comparisons, completed-round sequences, frozen tolerance and exports.

The isolated 1,800-second workload ran for {benchmark['seconds']:.2f} seconds with {benchmark['gui_heartbeat_samples']:,} heartbeat samples, {benchmark['chart_interactions']:,} chart interactions and {benchmark['report_exports']} report cycles. It verified nine matched Registry fits and an interrupted lease recovery. GUI heartbeat p95 was {benchmark['gui_heartbeat_p95_ms']:.2f} ms against a 100 ms criterion.

[Desktop receipt](evidence/desktop.json) · [Discovery receipt](evidence/discovery-desktop.json) · [Historical integration](evidence/final-integration.json) · [Sustained workload](FRESH_30_MINUTE_BENCHMARK.json).
""")
    markdown("EXECUTABLE_VERIFICATION.md", f"""
# Exact Windows executable

| Evidence | Value |
| --- | --- |
| Executable | {APP.as_posix()} |
| Git source revision | {identity['revision']} |
| Source fingerprint | {identity['source_sha256']} |
| Build fingerprint | {identity['build_sha256']} |
| Executable SHA-256 | {sha} |
| Matching application modules | {modules} |
| Loaded native module hashes | {loaded} |
| Authenticode | {signing['status']} |

The packaged guide and external-worker entry point match the verified source bytes. Qt WebEngine TLS 1.2 and 1.3 accepted a trusted local fixture. The packaged runtime rejected both an untrusted authority and a mismatched hostname. The Chromium launch evidence records sandboxed renderers. Source and native package reports retain individual hashes. The verified V3 desktop shortcut keeps its original rollback path and SHA-256.

[Source comparison](evidence/package-source.json) · [TLS](evidence/package-tls.json) · [Native signatures](evidence/packaged-native-signatures.json) · [Signing and rollback](evidence/signing-and-rollback.json).
""")
    markdown("DATABASE_PRESERVATION_REPORT.md", f"""
# Historical database preservation

The pre-change snapshot, disposable restored databases and read-only post-workload comparisons verified capture schema 13 and research schema 4. SQLite integrity, foreign keys, prior-row availability and restored data pages were checked. All {betting:,} preflight raw betting events matched the parsed event, originating raw message and applicable receipt metadata. This includes the previously audited 358,973 receipts. Experiments and the workload used disposable files. Qualified feature criteria continue to apply.

[Backup restoration](evidence/backup-restoration.json) · [Snapshot and live comparisons](evidence/database-page-verification.json) · [Read-only preservation](evidence/live-preservation.json) · [Field qualification](BETTING_DATA_BLOCKERS.md).
""")


def record_progress(identity, benchmark, sha, counts, test_count, native_count, betting):
    marker = "### Phase 49 verification and handover"
    progress = ROOT / "V4_PROGRESS.md"
    prior = progress.read_text(encoding="utf-8")
    if marker in prior:
        assert sha in prior
        return
    outcome = f"""

{marker}

- Candidate source revision {identity['revision']}, build fingerprint {identity['build_sha256']} and executable SHA-256 {sha}. The package is the unsigned engineering candidate under dist-research-v4-local-engineering-20261205-final. The production rollback shortcut retains the verified V3 target.
- The full browser-enabled regression passed {test_count} Python tests and four JavaScript tests. The exact candidate passed {native_count} native checks, including PySR configuration, timeout, cancellation, independent reproduction and random-control rejection. Captured all 15 workspaces at compact and standard sizes. The exact application exported paginated PDF reports and passed local TLS and sandbox checks.
- The exact workload ran for {benchmark['seconds']:.2f} seconds and measured GUI heartbeat p95 of {benchmark['gui_heartbeat_p95_ms']:.2f} ms with the 512 MiB worker cap. The isolated PySR run independently enforced its 2,048 MiB process-tree cap. The ordinary worker recovered a disposable expired lease.
- The post-workload read-only comparisons matched {betting:,} raw and parsed betting receipts against the new preflight snapshot, including all 358,973 previously audited receipts. Capture, V4 research and the legacy probe passed the documented restore checks.
- V4-08-017 and V4-41-013 have verification evidence. Original requirements stand at {counts['Verified']}/918 verified, {counts['Partially implemented']} partial and one blocked. Extension verification stands at 18/23. The local engineering audit and exact launch instructions are under docs/verification/v4-local-engineering-20261205.
- Exact next task. Extend isolated export and database-error coverage under V4-40-007 using the existing diagnostics route and disposable write-failure fixtures. Keep per-family optimizer and precision requirements open where the evidence is still partial. Provider semantics, credentials, RTX 3050 Ti verification and Meteor and mobile development remain deferred or externally constrained.
"""
    progress.write_text(prior.rstrip() + outcome, encoding="utf-8")


def update_project_status(benchmark, counts):
    path = ROOT / "CURRENT_PROJECT_STATUS.md"
    existing = path.read_text(encoding="utf-8")
    marker = "## Latest verified Windows engineering candidate"
    if marker in existing:
        return
    newer = (
        f"\n\n{marker}\n\n"
        f"On 5 December 2026 in Europe/Istanbul the original ledger reached {counts['Verified']}/918 verified "
        f"with {counts['Partially implemented']} partial and one blocked. The extension retained 18/23 verified. "
        f"The exact unsigned candidate completed the fresh 30-minute run with GUI heartbeat p95 "
        f"of {benchmark['gui_heartbeat_p95_ms']:.2f} ms. "
        "[Current evidence](docs/verification/v4-local-engineering-20261205/CURRENT_PROJECT_STATUS.md) · "
        "[Audit archive](N_CRASH_V4_LOCAL_ENGINEERING_FINAL_AUDIT.zip) · [Continuation progress](V4_PROGRESS.md).\n")
    heading, remainder = existing.split("\n", 1)
    path.write_text(heading + newer + remainder, encoding="utf-8")


def main():
    baseline_cases = cases(ROOT / "build/v4-final-closeout-20261205/regression-final.xml")
    current_cases = cases(RUN / "regression-browser.xml")
    assert len(baseline_cases) == 488 and len(current_cases) >= 499 and baseline_cases <= current_cases
    assert {"tests.test_browser::test_monitor_reopens_context_after_browser_error",
            "tests.test_v4_ai::test_injected_inference_transport_keeps_authorization_and_sanitizes_unavailable_provider"
            } <= current_cases
    assert "pass 4" in (RUN / "javascript.log").read_text(encoding="utf-8-sig")
    identity, signing, benchmark, checksum, modules, loaded = package_evidence()
    subprocess.run(["git", "diff", "--exit-code", "d307dee93843a0af44e7ce201f321199fbc25f33", identity["revision"],
                    "--", "chrome_extension"], check=True, cwd=ROOT)
    desktop, discovery, integration, backend = desktop_evidence(identity)
    hardware = read(RUN / "sequence-hardware-final.json")
    measured = hardware["measurements"]
    assert measured["tcn_cudnn_tf32"] is False and all(row["within_tolerance"] for row in measured["matches"].values())
    assert hardware["cpu_fallback_fixture"]["reason"] == "cuda_unavailable"
    backup = read(RUN / "database-page-verification.json")
    live = read(RUN / "live-preservation.json")
    assert live["integrity"] == ["ok"] and live["foreign_key_check"] and live["schema_version"] == 13
    assert all(info["preflight"] == info["preserved"] for info in live["tables"].values())
    preserved = backup["live_betting_receipt_preservation"]
    prior_betting = backup["prior_audited_betting_preservation"]
    assert prior_betting["preflight_raw_betting_events"] == prior_betting["same_raw_and_parsed_event_plus_receipt"] == 358_973
    betting = preserved["preflight_raw_betting_events"]
    assert betting >= 358_973 and betting == preserved["same_raw_and_parsed_event_plus_receipt"]
    pagination = []
    for path in [EXACT / "packaged-acceptance/experiment-fixture.pdf", *sorted(WORKLOAD.glob("report-*.pdf"))]:
        reader = PdfReader(path)
        text = [page.extract_text().strip() for page in reader.pages]
        assert text and all(f"N_CRASH Research Studio | {index}" in page for index, page in enumerate(text, 1)), path
        pagination.append({"file": path.name, "pages": len(text), "sha256": digest(path)})
    assert pagination and max(row["pages"] for row in pagination) >= 2

    matrix = rows(BASELINE / "REQUIREMENT_TRACEABILITY_MATRIX.csv")
    assert Counter(row["status"] for row in matrix)["Verified"] == 878
    classification = classify(matrix)
    counts = Counter(row["status"] for row in matrix)
    assert counts["Verified"] + counts["Partially implemented"] + counts["Blocked"] == 918
    table("REQUIREMENT_TRACEABILITY_MATRIX.csv", matrix)
    table("REMAINING_REQUIREMENTS_CLASSIFICATION.csv", classification)
    extension = rows(BASELINE / "EXTENSION_REQUIREMENTS_MATRIX.csv")
    assert Counter(row["status"] for row in extension) == {"Verified": 18, "Partial": 2, "Blocked": 3}
    for row in extension:
        if row["id"] in ("TV4-18", "TV4-22", "TV4-23"):
            row["evidence_or_gate"] = {
                "TV4-18": "Exact Windows PySR, independent SymPy and matched Registry replay. See PYSR_INTEGRATION_REPORT.md.",
                "TV4-22": "Exact candidate completed the fresh 30-minute workload. See FRESH_30_MINUTE_BENCHMARK.json.",
                "TV4-23": "Packaged guide hash and physical desktop screenshots. See EXECUTABLE_VERIFICATION.md.",
            }[row["id"]]
    table("EXTENSION_REQUIREMENTS_MATRIX.csv", extension)
    shutil.copyfile(BASELINE / "BETTING_DATA_BLOCKERS.md", DOCS / "BETTING_DATA_BLOCKERS.md")
    reports(identity, signing, benchmark, checksum, modules, loaded, desktop, discovery, integration, backend,
            len(current_cases), len(baseline_cases), hardware, pagination, betting, counts)
    shutil.copyfile(WORKLOAD / "benchmark.json", DOCS / "FRESH_30_MINUTE_BENCHMARK.json")
    record_progress(identity, benchmark, checksum, counts, len(current_cases),
                    len(desktop["checks"]) + len(discovery["checks"]) + len(integration["checks"]), betting)

    with TemporaryDirectory(dir=RUN, prefix="audit-stage-") as temp:
        staging = Path(temp)
        for path in DOCS.iterdir():
            if path.suffix in (".md", ".csv", ".json"):
                shutil.copyfile(path, staging / path.name)
        shutil.copyfile(ROOT / "V4_PROGRESS.md", staging / "V4_PROGRESS.md")
        proof = staging / "evidence"
        proof.mkdir()
        for name in ("package-source.json", "package-tls.json", "packaged-smokes.json", "packaged-native-signatures.json",
                     "signing-and-rollback.json"):
            shutil.copyfile(EXACT / name, proof / name)
        for name in ("backup-restoration.json", "database-page-verification.json", "live-preservation.json",
                     "host-cpu.json", "loaded-native-modules.json", "stress-retry-exit.json", "stress-retry-monitor.jsonl"):
            shutil.copyfile(RUN / name, proof / name)
        for local, source in (("desktop.json", EXACT / "packaged-acceptance/desktop.json"),
                              ("discovery-desktop.json", EXACT / "discovery/discovery-desktop.json"),
                              ("final-integration.json", EXACT / "integration/integration-desktop.json"),
                              ("sequence-hardware.json", RUN / "sequence-hardware-final.json"),
                              ("sequence-hardware-tf32-baseline.json", RUN / "sequence-hardware.json"),
                              ("python-regression.txt", RUN / "regression-browser.log"),
                              ("javascript-regression.txt", RUN / "javascript.log")):
            shutil.copyfile(source, proof / local)
        write(proof / "report-pagination.json", pagination)
        write(proof / "regression-identity.json", {"preserved": len(baseline_cases), "passed": len(current_cases),
                                                 "new_cases": sorted(current_cases - baseline_cases),
                                                 "junit_sha256": digest(RUN / "regression-browser.xml")})
        figures = staging / "screenshots"
        for source, name in (("packaged-acceptance/screenshots", "standard"), ("packaged-acceptance/compact", "compact"),
                             ("discovery/screenshots", "discovery"), ("integration/screenshots", "historical-registry")):
            directory = EXACT / source
            if directory.is_dir():
                shutil.copytree(directory, figures / name)
        figures.mkdir(exist_ok=True)
        shutil.copyfile(RUN / "exact-experiment-report-contact.png", figures / "experiment-report-pagination.png")
        for index in (1, 2):
            name = f"exact-benchmark-report-{index}.png"
            shutil.copyfile(RUN / name, figures / name)
        for path in (EXACT / "packaged-acceptance").glob("*.png"):
            shutil.copyfile(path, figures / path.name)
        files = {path.relative_to(staging).as_posix(): digest(path) for path in staging.rglob("*") if path.is_file()}
        write(staging / "FILE_SHA256.json", files)
        candidate = staging / ARCHIVE.name
        with ZipFile(candidate, "x", compression=ZIP_DEFLATED, compresslevel=6) as archive:
            for name in sorted((*files, "FILE_SHA256.json")):
                archive.write(staging / name, name)
        with ZipFile(candidate) as archive:
            assert archive.testzip() is None and set(archive.namelist()) == {*files, "FILE_SHA256.json"}
            assert all(sha256(archive.read(name)).hexdigest() == expected for name, expected in files.items())
        candidate.replace(ARCHIVE)
    update_project_status(benchmark, counts)
    print(f"{ARCHIVE.name} {digest(ARCHIVE)}")


if __name__ == "__main__":
    main()
