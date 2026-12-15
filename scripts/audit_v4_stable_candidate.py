"""Validate and publish stabilization evidence for the exact Windows candidate."""

from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from scripts.audit_v4_local_engineering import ROOT, cases, desktop_evidence, digest, read, rows


RUN = ROOT / "build/v4-stable-candidate-20261205"
PREVIOUS = ROOT / "build/v4-local-engineering-20261205"
EXACT = RUN / "exact"
BASELINE = ROOT / "docs/verification/v4-local-engineering-20261205"
DOCS = ROOT / "docs/verification/v4-stable-candidate-20261205"
APP = ROOT / ("dist-research-v4-stable-candidate-20261205/N_CRASH_RESEARCH_STUDIO_V4/"
              "N_CRASH_RESEARCH_STUDIO_V4.exe")
ARCHIVE = ROOT / "N_CRASH_V4_STABLE_RELEASE_CANDIDATE_AUDIT.zip"


def save(name, value):
    (DOCS / name).write_text(value.strip() + "\n", encoding="utf-8")


def csv_file(name, entries):
    with (DOCS / name).open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, entries[0].keys())
        writer.writeheader()
        writer.writerows(entries)


def proof():
    source = read(EXACT / "package-source.json")
    identity = read(APP.parent / "_internal/build-identity.json")
    signature = read(EXACT / "signing-and-rollback.json")
    acceptance = read(EXACT / "packaged-smokes.json")
    tls = read(EXACT / "package-tls.json")
    workload = read(RUN / "stress-verified-retry/benchmark.json")
    outcome = read(RUN / "stress-retry-exit.json")
    loaded = read(RUN / "loaded-native-modules.json")
    native = read(EXACT / "packaged-native-signatures.json")
    checksum = digest(APP)
    assert all(row["executable_sha256"] == checksum for row in (source, signature, acceptance, workload, outcome, loaded))
    counts = Counter(row["status"] for row in source["modules"].values())
    assert counts["match"] == 162 and counts["different"] == 0 and not source["bundle_only_modules"]
    assert workload["build"]["revision"] == identity["revision"]
    assert workload["build"]["build_sha256"] == identity["build_sha256"] and outcome["exit"] == 0
    assert workload["seconds"] >= 480 and workload["gui_heartbeat_p95_ms"] < 100 and outcome["fixture_unchanged"]
    assert not workload["window_closed_early"] and workload["application_errors"] == 0 and not workload["worker_errors"]
    assert workload["recovery"]["lease_expired_events"] == 1 and workload["recovery"]["job_completed"]
    assert workload["integration_workload"]["registry_mathematically_verified"]
    assert workload["integration_workload"]["discovery_no_supported_relationship"] >= 1
    assert workload["integration_workload"]["discovery_cancellation_state"] == "cancelled"
    assert all(row["worker_limit_status_mib"] == 512 for row in workload["samples"])
    assert len(acceptance["tests"]) == 7
    assert all(row["exit_code"] == 0 and not row.get("sandbox_disabling_flags") for row in acceptance["tests"])
    assert all(row["renderers_observed"] > 0 for row in acceptance["tests"] if "renderers_observed" in row)
    assert {row["protocol"] for row in tls["trusted"] if row["verified"]} == {"TLSv1.2", "TLSv1.3"}
    assert not tls["hostname_mismatch"]["verified"] and not tls["untrusted_ca"]["verified"]
    assert all(digest(Path(row["path"])) == row["sha256"] for row in tls["loaded_libraries"].values())
    assert all(digest(APP.parent / row["path"]) == row["sha256"] for row in native)
    assert all(row["status"] == "Valid" for row in native
               if Path(row["path"]).name in ("Qt6Core.dll", "Qt6WebEngineCore.dll", "QtWebEngineProcess.exe"))
    assert signature["status"] == "NotSigned" and digest(Path(signature["rollback_target"])) == signature["rollback_sha256"]
    assert digest(APP.parent / "_internal/guides/stable-candidate/USER_GUIDE.md") == digest(DOCS / "USER_GUIDE.md")
    assert digest(APP.parent / "_internal/pysr-source/pysr_worker.py") == digest(ROOT / "n_crash/pysr_worker.py")
    subprocess.run(["git", "diff", "--exit-code", "c10490872184347b248c44701852b4207f34b577",
                    identity["revision"], "--", "chrome_extension"], cwd=ROOT, check=True)
    return identity, signature, workload, checksum, counts["match"], len(loaded["modules"])


def requirement_review():
    matrix = rows(BASELINE / "REQUIREMENT_TRACEABILITY_MATRIX.csv")
    earlier = rows(BASELINE / "REMAINING_REQUIREMENTS_CLASSIFICATION.csv")
    review = [row for row in earlier if row["current_status"] in ("Partially implemented", "Blocked")]
    assert len(review) == 38
    assert Counter(row["status"] for row in matrix)["Verified"] == 880
    scoped = {
        "V4-12-032": "Native and PySR symbolic ground-truth fixtures with independent reconstruction.",
        "V4-13-001": "Exact real-domain exclusions for guarded square root, powers, exponentials and division.",
        "V4-21-011": "Independent binary64 tolerances for arithmetic, division and transcendental results.",
        "V4-22-001": "Windows Job Object memory, expired lease recovery and PySR nested runtime checks.",
        "V4-24-001": "Native and PySR synthetic holdouts checked independently through the existing verification workspace.",
        "V4-26-001": "Additional independent reference for recent Native synthetic discovery archives.",
        "V4-26-008": "Watchdog timeout, cancellation and fit outcome recorded separately from backend stopping information.",
        "V4-29-018": "Historical and Registry chart exercise on the changed package during offline work.",
        "V4-35-004": "Measured exact CUDA implementation for the optional sequence backend on installed hardware.",
        "V4-36-013": "Timestamped device and benchmark allocator telemetry. Enforcement remains an open requirement.",
        "V4-40-007": "Simulated export write failure, competing destination writers and real disposable SQLite lock fixtures.",
        "V4-41-001": "Exact build identity, backend controls, CPU and CUDA choices and a separate unsigned shortcut.",
        "V4-42-016": "Discovery configuration and verification states, CUDA controls and existing historical views exercised.",
        "V4-42-019": "Unavailable PySR, random control, reversed date range and unqualified betting states exercised.",
        "V4-50-011": "Matched CPU and CUDA timing including transfers and synchronization, with timed NVIDIA utilization samples.",
        "V4-54-009": "Exact native holdout, training fit, domain protections and precision replay.",
    }
    for row in review:
        key = row["id"]
        row["baseline_status"] = row["current_status"]
        if key in scoped:
            row["new_evidence"] = scoped[key]
        if key == "V4-50-011":
            row.update(current_status="Verified", remaining_acceptance="")
    for row in matrix:
        if row["id"] == "V4-50-011":
            row.update(status="Verified", known_limitations="", verification_evidence="GPU_RESOURCE_REPORT.md",
                       test_references="scripts/audit_sequence_hardware.py; tests/test_v4_sequence_replay.py")
    stats = Counter(row["status"] for row in matrix)
    assert stats["Verified"] + stats["Partially implemented"] + stats["Blocked"] == 918
    csv_file("REQUIREMENT_TRACEABILITY_MATRIX.csv", matrix)
    csv_file("REMAINING_REQUIREMENTS_CLASSIFICATION.csv", review)
    extension = rows(BASELINE / "EXTENSION_REQUIREMENTS_MATRIX.csv")
    assert Counter(row["status"] for row in extension) == {"Verified": 18, "Partial": 2, "Blocked": 3}
    csv_file("EXTENSION_REQUIREMENTS_MATRIX.csv", extension)
    return stats


def main():
    old = cases(PREVIOUS / "regression-browser.xml")
    new = cases(RUN / "regression-browser.xml")
    focus = cases(RUN / "focused.xml")
    assert len(old) == 499 and len(new) == 506 and old <= new and focus <= new
    assert "pass 4" in (RUN / "javascript.log").read_text(encoding="utf-8-sig")
    identity, signature, load, checksum, modules, native_modules = proof()
    desktop, discover, historical, pysr = desktop_evidence(identity, EXACT)
    assert (EXACT / "packaged-acceptance/screenshots/build-details.png").is_file()
    assert (EXACT / "packaged-acceptance/screenshots/sequence-compute.png").is_file()
    native_cuda = read(EXACT / "packaged-acceptance/native-cuda-receipt.json")
    assert native_cuda["requested_device"] == "cuda" and "cuda" in native_cuda["models"].values()
    assert native_cuda["cuda_allocator"]["peak_allocated_bytes"] > 0
    assert native_cuda["cuda_allocator"]["memory_limit_enforced"] is False
    assert discover["cases"]["linear"]["verification"]["references"][0]["sympy"]["passed"]
    cleanup = read(RUN / "pysr-process-cleanup.json")
    assert cleanup["observed_and_exited"]["PySR source interpreter"] >= 4
    assert cleanup["remaining_observed_processes"] == 0
    gpu = read(RUN / "sequence-hardware-final.json")
    hardware = gpu["measurements"]
    assert all(row["within_tolerance"] for row in hardware["matches"].values())
    assert all(hardware["actual_devices"][name] == "cuda" for name in hardware["matches"])
    assert gpu["cpu_fallback_fixture"]["reason"] == "cuda_unavailable"
    phases = gpu["device_samples"]["phases"]
    assert all(any(row["utilization_percent"] is not None for row in phases[device]) for device in ("cpu", "cuda"))
    restore = read(RUN / "backup-restoration.json")
    database = read(RUN / "database-page-verification.json")
    raw = database["live_betting_receipt_preservation"]
    earlier = database["prior_audited_betting_preservation"]
    assert earlier["preflight_raw_betting_events"] == earlier["same_raw_and_parsed_event_plus_receipt"] == 360_729
    assert raw["preflight_raw_betting_events"] == raw["same_raw_and_parsed_event_plus_receipt"] >= 360_729
    live = read(RUN / "live-preservation.json")
    assert live["integrity"] == ["ok"] and live["foreign_key_check"] and live["schema_version"] == 13
    assert all(row["preflight"] == row["preserved"] for row in live["tables"].values())
    shortcut = read(RUN / "engineering-shortcut.json")
    preflight = read(RUN / "rollback-preflight.json")
    launch = read(RUN / "shortcut-launch.json")
    assert launch["opened_v4"] and launch["closed_cleanly"] and launch["disposable_data"]
    assert shortcut["target_sha256"] == checksum == launch["executable_sha256"]
    assert shortcut["status"] == "NotSigned" and not shortcut["arguments"]
    assert digest(Path(shortcut["shortcut"])) == shortcut["shortcut_sha256"]
    assert digest(Path(preflight["shortcut"])) == preflight["shortcut_sha256"] == shortcut["production_shortcut_sha256"]
    assert digest(Path(preflight["target"])) == preflight["target_sha256"] == shortcut["production_target_sha256"]
    stats = requirement_review()
    native = sum(len(item["checks"]) for item in (desktop, discover, historical))
    receipts = raw["preflight_raw_betting_events"]
    p95 = load["gui_heartbeat_p95_ms"]
    seconds = load["seconds"]
    verified = stats["Verified"]
    partial = stats["Partially implemented"]
    save("CURRENT_PROJECT_STATUS.md", f"""
# Stable Windows engineering candidate

The original requirements stand at **{verified}/918 ({verified / 918:.2%}) verified**, with {partial} partial and one blocked. Extension coverage is **18/23**. The baseline 180 registered formula versions and 86 typed Registry contracts remain available.

The exact candidate passed {len(new)} Python tests, four JavaScript tests and {native} native checks. The fresh {seconds:.2f}-second workload measured GUI heartbeat p95 of {p95:.2f} ms. The separate desktop shortcut identifies the unsigned engineering build. The production V3 rollback is preserved.
""")
    save("AUTOMATIC_DISCOVERY_VERIFICATION.md", f"""
# Automatic Discovery verification

The selected backend shows supported datasets, runtime availability and dependencies. The result area distinguishes progress, statistical support and independent reproduction. The packaged walkthrough checked Native, gplearn and the genuine managed PySR environment. PySR uses synthetic datasets only. The isolated Windows process-tree limit is 2,048 MiB under the 2,560 MiB Research worker setting and measured {pysr['peak_job_commit_bytes'] / 2**20:.1f} MiB peak commit for the linear fixture.

The walkthrough verified missing configuration, startup, timeout, active cancellation, retry, exact holdout reconstruction and no supported relationship on independent random data. The process-tree cleanup fixture verified child termination after timeout and cancellation. Process observation confirmed all {cleanup['observed_and_exited']['PySR source interpreter']} real packaged PySR interpreter processes had exited after the walkthrough. PySR equation-table return retains its backend stopping reason as unreported.
""")
    save("GPU_RESOURCE_REPORT.md", f"""
# GPU resource telemetry

The native Benchmark shows selectable Off, CPU and CUDA requests, measured device assignments, CPU fallback and PyTorch allocator evidence. System Health shows timestamped NVIDIA device utilization and memory. The scopes remain explicit. [NVIDIA queries](https://nvidia.custhelp.com/app/answers/detail/a_id/3751/kw/platform) · [PyTorch memory semantics](https://docs.pytorch.org/docs/stable/notes/cuda).

On the NVIDIA RTX 3050 Laptop GPU with 4 GiB and driver {gpu['nvidia_smi']['driver']}, CUDA {hardware['cuda_runtime']} and PyTorch {gpu['torch']} ran all four matched sequence models within the holdout tolerance. CUDA end-to-end timing includes transfers and synchronization. The observed warm CPU-to-CUDA median time ratio was {hardware['cpu_to_cuda_median_ratio']:.2f}×. There were {len(phases['cpu'])} CPU-phase and {len(phases['cuda'])} CUDA-phase whole-device snapshots. The exact native benchmark recorded {native_cuda['cuda_allocator']['peak_allocated_bytes'] / 2**20:.1f} MiB process allocator peak. A CUDA-unavailable fixture reproduced CPU GRU results exactly.

The original RTX 3050 Ti requirement, broad auto-selection and application-wide GPU memory enforcement remain open.
""")
    save("MATHEMATICAL_PRECISION_REPORT.md", """
# Mathematical precision

New Native synthetic archives now use independent SymPy reconstruction in addition to scalar holdout replay and independent pivoted QR for the affine fit. The same SymPy reference covers managed PySR. Tests check operation-group tolerances and domain flags for arithmetic, division, logarithm, power, square root, exponentials, and min/max. Previous archives keep their recorded replay contracts.

The CUDA convolution receipt preserves the cuDNN precision setting used by fitting and exact replay. The known PySR backend stopping reason remains unreported. Full cross-family numerical coverage and the remaining solver receipts stay in the requirement matrix.
""")
    save("GUI_VERIFICATION.md", f"""
# GUI verification

The exact package passed {native} native checks and opened all 15 workspaces at compact and standard sizes. Build Details exposed selectable full hashes and revision. Discovery exposed supported data and memory requirements. The real Benchmark selected CUDA, completed a synthetic study and displayed allocator measurements. Historical controls validated reversed dates and retained Istanbul clock matching, sequences, heatmap and individual-round drill-down, conditional comparisons, and exports. Betting Activity retains the labels Raw n and Raw bid and explains their unverified meanings and units.
""")
    save("DATABASE_PRESERVATION_REPORT.md", f"""
# Database preservation

Backup {restore['backup']['id']} and its disposable restores passed verification for capture schema 13, research schema 4 and the legacy probe. A read-only comparison matched all {receipts:,} preflight betting events and preserved their raw message, parsed event and available receipt metadata. The prior 360,729 audited receipts matched independently. The application retained its qualification criteria and the extension source stayed unchanged.
""")
    save("REGRESSION_RESULTS.md", f"""
# Regression

All {len(old)} prior Python identities remain present in the passing browser-enabled suite of {len(new)} tests. Four JavaScript tests and {len(focus)} focused checks passed. Disposable tests verify export rollback, concurrent destinations, database lock recovery, redacted errors, numerical domains and CUDA archive replay. The exact package also passed seven native smokes and trusted local TLS 1.2 and 1.3. The hostname mismatch and untrusted certificate authority were rejected.
""")
    save("EXACT_EXECUTABLE_VERIFICATION.md", f"""
# Exact executable verification

| Evidence | Value |
| --- | --- |
| Executable | {APP.as_posix()} |
| Engineering desktop shortcut | {Path(shortcut['shortcut']).as_posix()} |
| Source revision | {identity['revision']} |
| Source fingerprint | {identity['source_sha256']} |
| Build fingerprint | {identity['build_sha256']} |
| Executable SHA-256 | {checksum} |
| Application modules matched | {modules} |
| Native modules loaded and hashed | {native_modules} |
| Authenticode | {signature['status']} |

The candidate launched from its shortcut using disposable data and closed cleanly. The V3 shortcut and its target both retained the preflight hashes. Native runtime versions are recorded in the desktop receipt. [Desktop evidence](evidence/desktop.json) · [Shortcut evidence](evidence/engineering-shortcut.json).
""")
    save("PERFORMANCE_RESULTS.md", f"""
# Fresh exact-package workload

The representative integration workload ran for **{seconds:.2f} seconds** with GUI heartbeat p95 of **{p95:.2f} ms**, chart update p95 of {load['chart_update_p95_ms']:.2f} ms and {load['report_exports']} report exports. It exercised matched Registry fits, retrospective queries, independent random discovery, cancellation and recovery of the intentionally expired worker lease. Application and worker error counts were zero.
""")
    shutil.copyfile(BASELINE / "REMAINING_EXTERNAL_BLOCKERS.md", DOCS / "REMAINING_EXTERNAL_BLOCKERS.md")
    shutil.copyfile(BASELINE / "BETTING_DATA_BLOCKERS.md", DOCS / "BETTING_DATA_BLOCKERS.md")
    shutil.copyfile(RUN / "stress-verified-retry/benchmark.json", DOCS / "FRESH_PERFORMANCE_BENCHMARK.json")
    progress = ROOT / "V4_PROGRESS.md"
    previous = progress.read_text(encoding="utf-8")
    marker = "### Phase 50 verified Windows candidate"
    if marker not in previous:
        progress.write_text(previous.rstrip() + f"""

{marker}

- Source revision {identity['revision']}, build fingerprint {identity['build_sha256']} and executable SHA-256 {checksum}. The separate unsigned shortcut launched with disposable data and preserved the production V3 shortcut.
- Verified {len(new)} Python tests, four JavaScript tests, {native} native checks and a {seconds:.2f}-second workload at {p95:.2f} ms GUI heartbeat p95. Historical preservation matched {receipts:,} preflight betting events and verified disposable restores.
- Original requirements stand at {verified}/918, with {partial} partial and one blocked. Extension coverage remains 18/23. The consolidated stabilization audit includes the final matrix and exact launch paths.
- Exact next task. Continue the remaining V4-40-007 logging-boundary checks and broaden independent numerical references beyond discovery. GPU enforcement, provider-specific verification, release signing, Meteor and mobile development remain deferred or constrained.
""", encoding="utf-8")
    publish(progress, old, new, focus)
    status = ROOT / "CURRENT_PROJECT_STATUS.md"
    previous_status = status.read_text(encoding="utf-8")
    heading = "## Stabilized Windows candidate"
    if heading not in previous_status:
        first, rest = previous_status.split("\n", 1)
        status.write_text(first + f"""

{heading}

On 5 December 2026 the original ledger reached {verified}/918 verified, with {partial} partial and one blocked. The new unsigned candidate passed a {seconds:.2f}-second workload at {p95:.2f} ms GUI heartbeat p95. The Engineering Candidate shortcut launches this build and V3 remains the production rollback. [Current evidence](docs/verification/v4-stable-candidate-20261205/CURRENT_PROJECT_STATUS.md) · [Stabilization audit](N_CRASH_V4_STABLE_RELEASE_CANDIDATE_AUDIT.zip).
""" + rest, encoding="utf-8")


def publish(progress, old, new, focus):
    with TemporaryDirectory(dir=RUN, prefix="stable-audit-") as directory:
        stage = Path(directory)
        for path in DOCS.iterdir():
            if path.suffix in (".md", ".csv", ".json"):
                shutil.copyfile(path, stage / path.name)
        shutil.copyfile(progress, stage / "V4_PROGRESS.md")
        evidence = stage / "evidence"
        evidence.mkdir()
        selected = {
            "desktop.json": EXACT / "packaged-acceptance/desktop.json",
            "native-cuda-receipt.json": EXACT / "packaged-acceptance/native-cuda-receipt.json",
            "discovery-desktop.json": EXACT / "discovery/discovery-desktop.json",
            "historical-registry.json": EXACT / "integration/integration-desktop.json",
            "regression-results.txt": RUN / "regression-browser.log",
            "javascript-results.txt": RUN / "javascript.log",
        }
        for name in ("package-source.json", "package-tls.json", "signing-and-rollback.json", "packaged-smokes.json",
                     "packaged-native-signatures.json"):
            selected[name] = EXACT / name
        for name in ("backup-restoration.json", "database-page-verification.json", "live-preservation.json",
                     "loaded-native-modules.json", "sequence-hardware-final.json", "stress-retry-monitor.jsonl",
                     "stress-retry-exit.json", "pysr-process-cleanup.json", "engineering-shortcut.json", "shortcut-launch.json",
                     "rollback-preflight.json"):
            selected[name] = RUN / name
        for name, source in selected.items():
            shutil.copyfile(source, evidence / name)
        (evidence / "regression-identities.json").write_text(json.dumps(
            {"baseline_retained": len(old), "total_passed": len(new), "focused": len(focus),
             "added": sorted(new - old), "junit_sha256": digest(RUN / "regression-browser.xml")}, indent=2),
            encoding="utf-8")
        for folder, name in (("packaged-acceptance/screenshots", "standard"), ("packaged-acceptance/compact", "compact"),
                             ("discovery/screenshots", "discovery"), ("integration/screenshots", "historical-registry")):
            shutil.copytree(EXACT / folder, stage / "screenshots" / name)
        for item in (EXACT / "packaged-acceptance").glob("*.png"):
            shutil.copyfile(item, stage / "screenshots" / item.name)
        manifest = {path.relative_to(stage).as_posix(): digest(path) for path in stage.rglob("*") if path.is_file()}
        (stage / "FILE_SHA256.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        staged = stage / ARCHIVE.name
        with ZipFile(staged, "x", compression=ZIP_DEFLATED, compresslevel=6) as audit:
            for name in sorted((*manifest, "FILE_SHA256.json")):
                audit.write(stage / name, name)
        with ZipFile(staged) as audit:
            assert audit.testzip() is None and set(audit.namelist()) == {*manifest, "FILE_SHA256.json"}
            assert all(sha256(audit.read(name)).hexdigest() == value for name, value in manifest.items())
        staged.replace(ARCHIVE)
    print(f"{ARCHIVE.name} {digest(ARCHIVE)}")


if __name__ == "__main__":
    main()
