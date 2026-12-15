"""Assemble the V4 release audit from sanitized, independently checked receipts."""

import argparse
from collections import Counter
import csv
from dataclasses import asdict
from hashlib import file_digest
from importlib import metadata
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZipFile

from PyInstaller.archive.readers import CArchiveReader

from n_crash.formula_registry import definitions
from n_crash.v4_verification import reference_checks
from n_crash.v4_diagnostics import supplementary_references
from scripts.v4_audit_notes import REPORTS
from scripts.v4_completion_audit import apply_completion, progress_summary, validate_receipts
from scripts.v4_requirements import rows


ROOT = Path(__file__).resolve().parents[1]
NAME = "N_CRASH_V4_COMPLETE_AUDIT"
BASELINE_NAME = "v4-preflight-20261129"
ROLLBACK = ROOT / "dist-windows-limitations-resolution/N_CRASH_STUDIO_FINAL/N_CRASH_STUDIO_FINAL.exe"
NATIVE_NAMES = {"python311.dll", "qt6webenginecore.dll", "qtwebengineprocess.exe", "qt6core.dll",
                "vcruntime140.dll", "vcruntime140_1.dll", "libssl-3-x64.dll", "libcrypto-3-x64.dll", "node.exe"}


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def info(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def write_csv(path, fields, items):
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        output = csv.DictWriter(stream, fieldnames=fields)
        output.writeheader()
        output.writerows(items)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, encoding="utf-8").strip()


def markdown(path, title, body):
    path.write_text(f"# {title}\n\n{body}\n", encoding="utf-8")


def tests(path):
    root = ElementTree.parse(path).getroot()
    entries = {}
    for case in root.iter("testcase"):
        status = next((stage for stage in ("failure", "error", "skipped") if case.find(stage) is not None), "passed")
        entries[f"{case.get('classname')}.{case.get('name')}"] = {"status": status, "seconds": float(case.get("time", 0))}
    return entries


def checks(path, before):
    keys = {name for name, result in before.items() if result["status"] == "passed"}
    return {"results": dict(Counter(row["status"] for row in path.values())), "baseline_total": len(keys),
            "baseline_preserved": len({name for name in keys if path.get(name, {}).get("status") == "passed"}),
            "new_cases": len(path.keys() - before.keys()), "cases": path}


def bundle_inventory(executable, folder):
    archive = CArchiveReader(str(executable))
    pyz = archive.open_embedded_archive("PYZ.pyz")
    modules = sorted(pyz.toc)
    files = {}
    for item in sorted(executable.parent.rglob("*")):
        if item.is_file():
            files[item.relative_to(executable.parent).as_posix()] = {"bytes": item.stat().st_size, "sha256": digest(item)}
    roots = {name.split(".")[0] for name in modules}
    write_json(folder / "bundle-inventory.json", {"files": files, "python_modules": modules})
    native_runtime = []
    for path, entry in files.items():
        if Path(path).name.casefold() not in NATIVE_NAMES:
            continue
        previous = ROLLBACK.parent / path
        native_runtime.append({"path": path, "sha256": entry["sha256"], "matches_v3_rollback":
                               (digest(previous) == entry["sha256"]) if previous.is_file() else None})
    write_json(folder / "native-runtime.json", {"windows_components": native_runtime,
               "rollback_executable_sha256": digest(ROLLBACK), "pip_in_frozen_python": "pip" in roots})
    bundled_dist = {path.parent.name.casefold(): path for path in executable.parent.glob("_internal/*.dist-info/METADATA")}
    packages = metadata.packages_distributions()
    installed = {package for root in roots for package in packages.get(root, ())}
    known = []
    for distribution in sorted(metadata.distributions(), key=lambda item: (item.metadata.get("Name") or "").casefold()):
        name = distribution.metadata.get("Name")
        if not name:
            continue
        key = name.casefold().replace("-", "_")
        metadata_path = next((item for folder, item in bundled_dist.items() if folder.startswith(f"{key}-")), None)
        if name not in installed and metadata_path is None:
            continue
        component = {"type": "library", "name": name, "version": distribution.version,
                     "purl": f"pkg:pypi/{key.replace('_', '-')}@{distribution.version}"}
        if metadata_path:
            component["hashes"] = [{"alg": "SHA-256", "content": digest(metadata_path)}]
        known.append(component)
    deduped = {item["purl"]: item for item in known}
    native = [{"type": "file", "name": path, "hashes": [{"alg": "SHA-256", "content": entry["sha256"]}]}
              for path, entry in files.items() if path.lower().endswith((".exe", ".dll", ".pyd"))]
    write_json(folder.parent / "SOFTWARE_BILL_OF_MATERIALS.json",
               {"bomFormat": "CycloneDX", "specVersion": "1.5", "version": 1,
                "metadata": {"component": {"type": "application", "name": "N_CRASH Research Studio", "version": "4"},
                             "properties": [{"name": "ncrash:inventory:scope", "value":
                                             "Python distribution associations and all bundled native file hashes"}]},
                "components": [*deduped.values(), *native]})
    return len(files), len(modules), len(native), len(deduped)



def follow_up_requirements(requirements, evidence, accepted, receipts, *, worker_charts=False):
    checks = set(accepted["checks"])
    expected = {"Quarantined feature shows its recorded and expected digests",
                "Feature evidence JSON exported", "Archived cohort violin plot",
                "Archived cohort lag correlation matrix", "Independent posterior sampling diagnostic",
                "Archived experiment report exported as PDF"}
    assert expected <= checks
    desktop = receipts / "packaged-acceptance"
    feature = info(desktop / "feature-evidence.json")
    assert feature["features"]["quarantined"] == 1
    finding = feature["feature_issues"][0]
    assert finding["input_digest"] != finding["expected_input_digest"]
    assert finding["reasons"] == ["reference_input_digest_mismatch"]
    write_json(evidence / "feature-quarantine-fixture.json", feature)
    pdf = desktop / "experiment-fixture.pdf"
    assert pdf.read_bytes().startswith(b"%PDF-")
    shutil.copyfile(pdf, evidence / pdf.name)
    for name in ("feature-replay.json", "pdf-render-check.json"):
        shutil.copyfile(receipts / name, evidence / name)
    benchmark_scope = ("Earlier 30-minute workload and matched short trial preserved as baselines."
                       if worker_charts else "Previous 30-minute run, fresh matched short trial for follow-up source.")
    write_json(evidence / "follow-up-verification.json", {"checks": sorted(expected), "benchmark_scope": benchmark_scope})
    verified = {
        "V4-15-008": ("n_crash/v4_visuals.py", "tests/test_v4_experiments.py", "evidence/desktop.json",
                      "Independent posterior draws with an analytical reference. Markov chain diagnostics are inapplicable."),
        "V4-24-010": ("n_crash/feature_provenance.py", "tests/test_v4_feature_provenance.py",
                      "evidence/feature-quarantine-fixture.json", "Cohort and metadata checks gate independent replay."),
        "V4-29-006": ("n_crash/v4_visuals.py", "tests/test_v4_experiments.py", "evidence/desktop.json", ""),
        "V4-29-008": ("n_crash/v4_visuals.py", "tests/test_v4_experiments.py", "evidence/desktop.json", ""),
        "V4-33-020": ("n_crash/v4_pdf.py", "tests/test_v4_experiments.py", "evidence/pdf-render-check.json",
                      "PDF presents compact summaries. JSON carries full-length arrays."),
    }
    for requirement in requirements:
        identifier = requirement["id"]
        if identifier in verified:
            source, test, artifact, limitation = verified[identifier]
            requirement.update(status="Verified", source_files=source, test_references=test,
                               verification_evidence=artifact, known_limitations=limitation)
        elif identifier == "V4-11-006":
            requirement.update(status="Not applicable", source_files="n_crash/storage.py",
                               known_limitations="SQLite transactions and connections are scoped to individual operations. "
                                                 "The application has no connection acquisition service to pool.")
        elif identifier in ("V4-36-009", "V4-36-015"):
            requirement.update(source_files="n_crash/storage.py; n_crash/experiments.py",
                               test_references="tests/test_v4_feature_provenance.py",
                               verification_evidence="evidence/python-regression.json",
                               known_limitations="Configured per-connection SQLite page cache target. "
                                                 "An independent hard SQLite cache quota remains open.")


def worker_chart_requirements(requirements, evidence, accepted, receipts):
    historical_checks = {
        "V4-29-001": "Archived multiplier histogram",
        "V4-29-002": "Archived multiplier histogram",
        "V4-29-003": "Archived empirical cumulative distribution",
        "V4-29-004": "Archived normal Q–Q plot",
        "V4-29-005": "Archived cohort box plot",
        "V4-29-009": "Archived historical calendar heatmap",
        "V4-29-010": "Archived rolling quantiles",
    }
    extra_checks = {"Windows worker reported an active commit limit",
                    "Health distinguished private commit from resident memory",
                    "Rolling window change recomputed the archived values",
                    "Historical calendar opened the earlier date page"}
    assert (set(historical_checks.values()) | extra_checks) <= set(accepted["checks"])
    worker = accepted["worker_commit"]
    assert 0 < worker["private_bytes"] <= worker["limit_mib"] * 2**20
    assert worker["rss_bytes"] > 0
    fixture = info(receipts / "worker-memory.json")
    assert fixture["integrity_and_foreign_keys"] == "passed" and fixture["database_schema"] == 4
    assert fixture["completed_matches_uninterrupted"] and fixture["prior_receipt_preserved"]
    assert fixture["abrupt_exit_code"] == 71 and "lease expired" in fixture["lease_recovery"]
    assert fixture["handled_failure"].startswith("memory-exhausted")
    samples = fixture["allocation_samples"]
    assert [sample["limit_bytes"] // 2**20 for sample in samples] == [256, 320] == fixture["live_budget_update_mib"]
    assert all(sample["native_error"] in (8, 14, 1455)
               and 0 < sample["private_commit_bytes"] < sample["limit_bytes"] < sample["denied_bytes"]
               and sample["checkpoint_draws"] == 8 for sample in samples)
    write_json(evidence / "worker-memory.json", fixture)
    assert set(accepted["chart_evidence"]) == {"rolling-quantiles.png", "historical-calendar.png"}
    for name, expected in accepted["chart_evidence"].items():
        source = receipts / "packaged-acceptance" / name
        assert digest(source) == expected
        shutil.copyfile(source, evidence / name)
    replay = info(receipts / "historical-chart-replay.json")
    assert replay["capture_snapshot_sha256"] == info(receipts / "preservation.json")["preflight_sha256"]
    assert replay["capture_bytes_unchanged"] and replay["archive_result_digest_unchanged"]
    assert replay["observations"] == replay["calendar_total"] == 19390
    assert replay["databases_integrity_and_foreign_keys"] == "passed"
    assert set(replay["chart_checks"]) == {"histogram", "ecdf", "quantile", "rolling", "box", "calendar"}
    write_json(evidence / "historical-chart-replay.json", replay)
    chart_notes = {
        "V4-29-001": "Uses the exact archived cohort.",
        "V4-29-002": "Exact bin counts on the log scale.",
        "V4-29-003": "The GUI draws bounded exact CDF values from the complete cohort.",
        "V4-29-004": "Normal Q–Q values for logged multipliers with an interquartile reference.",
        "V4-29-005": "Compares chronological halves. The plot hides individual outliers.",
        "V4-29-009": "Counts all archived observations by Istanbul date with bounded weekly pages.",
        "V4-29-010": "Exact trailing quartiles at selected observation indices.",
    }
    for requirement in requirements:
        identifier = requirement["id"]
        if identifier in historical_checks:
            requirement.update(status="Verified", source_files="n_crash/v4_visuals.py; n_crash/studio/v4_experiments.py",
                               test_references="tests/test_v4_experiments.py; n_crash/studio/v4_acceptance.py",
                               verification_evidence="evidence/desktop.json", known_limitations=chart_notes[identifier])
        elif identifier in ("V4-36-006", "V4-36-012"):
            requirement.update(status="Verified", source_files="n_crash/windows_job.py; n_crash/experiments.py",
                               test_references="tests/test_v4_windows_memory.py",
                               verification_evidence="evidence/worker-memory.json",
                               known_limitations="Windows research worker committed-memory ceiling applied before claiming work.")
        elif identifier == "V4-37-004":
            requirement.update(source_files="n_crash/v4_health.py; n_crash/studio/v4_services.py",
                               test_references="n_crash/studio/v4_acceptance.py",
                               verification_evidence="evidence/desktop.json",
                               known_limitations="Private commit and resident memory are measured independently.")


FOLLOW_UP_NOTES = {
    "DATABASE_INTELLIGENCE_REPORT.md": (
        "The follow-up independently replays eligible feature materializations in the same read-only SQLite "
        "snapshot. The Feature provenance tab displays profile, cutoff, recorded and expected digest, and quarantine "
        "reasons. Legacy rows and unverified profiles receive separate evidence. Exports omit feature values. "
        "[Contaminated fixture](evidence/feature-quarantine-fixture.json) · [Restored snapshot replay](evidence/feature-replay.json)"),
    "EXPERIMENT_MANAGER_REPORT.md": (
        "The follow-up exports archived reports as PDF and supports a violin plot and five-lag correlation matrix "
        "from the exact saved cohort. The Bayesian viewer displays independent posterior estimates beside the "
        "analytical posterior mean. [PDF render verification](evidence/pdf-render-check.json)"),
    "RESOURCE_MANAGEMENT_REPORT.md": (
        "The configured worker cache is now applied as a per-connection SQLite page cache target. "
        "Application-wide hard memory and GPU allocations remain open."),
    "REMAINING_LIMITATIONS.md": (
        "Release promotion remains gated by a verified patched WebEngine runtime and compatible OpenSSL remediation. "
        "Real-provider and prospective evidence remain separate from local fixtures. Some report, visual, and "
        "resource-control acceptance items are partial. Legacy feature records without provenance remain visible as "
        "unverified. The requirement matrix records the remaining scope item by item."),
    "SECURITY_REPORT.md": (
        "The follow-up rechecked the publisher information on November 29, 2026. Qt still lists the pinned WebEngine "
        "6.11.3 as affected, and the published standalone Windows PySide WebEngine wheel predates the advisory. "
        "OpenSSL still lists 3.5.9 as its newest 3.5 LTS download. "
        "[Qt advisory](https://www.qt.io/blog/security-advisory-cve-2026-111497-qt-webengine) · "
        "[PySide Windows wheels](https://pypi.org/project/PySide6-WebEngine/) · "
        "[OpenSSL downloads](https://openssl-library.org/source/)"),
}

WORKER_CHART_NOTES = {
    "EXPERIMENT_MANAGER_REPORT.md": (
        "The archived cohort now offers a histogram, empirical CDF, normal Q–Q plot, box plot, trailing quartiles "
        "and a historical calendar. Numerical series use bounded display points. Calendar pages count archived "
        "observations by Istanbul day. The restored development snapshot test covered 19,390 observations. "
        "[Rolling chart](evidence/rolling-quantiles.png) · [Calendar chart](evidence/historical-calendar.png) · "
        "[Historical replay](evidence/historical-chart-replay.json)"),
    "RESOURCE_MANAGEMENT_REPORT.md": (
        "The Windows Job Object caps committed memory before the offline research worker claims work. "
        "Policy changes take effect between jobs. System Health displays the applied ceiling, private commit and RSS. "
        "The disposable Windows fixture exercised native denial at 256 and 320 MiB, a handled job failure and a separate "
        "forced exit after denial. A replacement recovered the expired lease from the committed checkpoint. "
        "The kernel high-water counter advanced on the rejected requests. The receipt preserves the allocation error "
        "and the post-denial private commit measurement. "
        "[Native fixture receipt](evidence/worker-memory.json) · "
        "[Windows Job Object limits](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_extended_limit_information)"),
    "REMAINING_LIMITATIONS.md": (
        "The Windows ceiling applies to the isolated worker after bootstrap and before queue claims. "
        "Independent SQLite cache quotas, GPU enforcement, a data quality timeline and some historical chart work remain open."),
}

COMPLETION_NOTES = {
    "IMPLEMENTATION_REPORT.md": (
        "The completion candidate adds a date-filtered quality timeline, batch feature replay, archive-specific "
        "research diagnostics, registry search and bounded equivalence, interval and state charts, process memory history, "
        "bounded streamed inference and an exact executable benchmark entry point. "
        "[Completion summary](COMPLETION_SUMMARY.md) · [Source manifest](SOURCE_CHANGE_MANIFEST.json)"),
    "DATABASE_INTELLIGENCE_REPORT.md": (
        "The development timeline groups verified starts, other observed findings, feature quarantine and gap boundaries "
        "by Istanbul date. It uses the same SQLite snapshot as the independent feature replay. Exported evidence is limited "
        "to the selected date range. Counts describe observed records and interruptions between observed sessions. "
        "[Exact timeline export](evidence/quality-timeline.json) · "
        "[Independent manifest and CSV verification](evidence/quality-timeline-verification.json)"),
    "SCIENTIFIC_VERIFICATION_REPORT.md": (
        "New receipts disclose assumptions, check the exclusive observation cutoff and present archived uncertainty. "
        "A validly checksummed synthetic record at the excluded boundary is rejected. "
        "[Supplementary references](evidence/supplementary-references.json)"),
    "MATHEMATICAL_ENGINE_REPORT.md": (
        "A 50-digit independent reference verifies the ordinary exponential, logarithmic, trigonometric and "
        "hyperbolic evaluations on finite inputs. Exact polynomial simplification preserves its declared domain. "
        "Known alternating, constant, shifted and periodic fixtures exercise statistical and spectral calculations. "
        "[Exact reference cases](evidence/python-regression.json)"),
    "RANDOMNESS_ANALYSIS_REPORT.md": (
        "Passing a finite set of sequence tests leaves the provider's cryptographic security an open question. "
        "A single rejection can reflect sampling variation, dependence, nonstationarity or multiple comparisons. "
        "Practical inference requires effect sizes, uncertainty and independently replicated preregistered evidence. "
        "Spectral peaks, statistical significance and historical dependence describe the observed cohort. "
        "[Synthetic controls](evidence/supplementary-references.json)"),
    "FORMULA_BUILDER_REPORT.md": (
        "Registry search exposes mathematical families and archived versions with declared parameter bounds and complexity. "
        "Exact equivalence applies to matching parsed specifications and bounded ordinary polynomials. "
        "[Exact desktop checks](evidence/desktop.json)"),
    "AI_ASSISTANT_REPORT.md": (
        "Local OpenAI-compatible streaming, sanitized preview, cancellation and bounded selected quality evidence "
        "were tested against loopback. Provider compatibility remains unverified outside that protocol fixture. "
        "[Regression case inventory](evidence/python-regression.json)"),
    "EXPERIMENT_MANAGER_REPORT.md": (
        "Retrospective stationarity, global change-point calibration, uncertainty charts and immutable state histories "
        "are available from saved experiments. [Archived diagnostics fixture](evidence/scientific-fixture.json)"),
    "RESOURCE_MANAGEMENT_REPORT.md": (
        "System Health retains a short bounded history of sampled RSS for the application, worker and embedded browser. "
        "Tracked RSS can count shared pages more than once. [Exact workload](FRESH_30_MINUTE_BENCHMARK.json)"),
    "OBSERVATION_RELIABILITY_REPORT.md": (
        "The frozen acceptance uses local Chromium and Chrome fixtures. The 30-minute workload uses synthetic SQLite "
        "writes and seeded offline jobs. The recovery receipt describes an injected research-worker exit. "
        "Authorized real-provider uptime and recovery remain open. [Workload evidence](FRESH_30_MINUTE_BENCHMARK.json)"),
    "REPRODUCIBILITY_REPORT.md": (
        "Seeded simulations replay their trial seeds and the same immutable configuration. The verification receipt "
        "records whether runtime package versions match. Floating-point reductions, BLAS thread scheduling, compiler "
        "choices and CPU or GPU kernels can differ across runtimes. Exact digests are established only for the tested "
        "closure. Legacy runs with missing state cannot establish exact reconstruction. "
        "[Independent regression inventory](evidence/python-regression.json)"),
    "REMAINING_LIMITATIONS.md": (
        "This candidate advances the comprehensive completion phase. Native dependency remediation, real external "
        "provider validation, independent GPU and cache quotas, additional fitted-state coverage and some historical "
        "diagnostics remain open. The Windows memory ceiling applies to the isolated research worker before queue claims. "
        "[Remaining blockers](REMAINING_BLOCKERS.md) · [Partial resolution](PARTIAL_REQUIREMENTS_RESOLUTION.csv)"),
    "USER_GUIDE.md": (
        "In Data Intelligence, run Audit quality, open Quality timeline and set the Istanbul date range. Choose a metric "
        "and select a day to inspect the corresponding findings. Export timeline writes JSON evidence or daily CSV counts. "
        "In Formula Builder, Browse registry searches versions and mathematical families. Compare with saved version checks "
        "identical specifications and exact bounded polynomials. In Experiment Manager, open the result before choosing a "
        "chart or requesting Chronological diagnostics. Numerical charts support drag zoom, middle-button pan and point "
        "inspection. System Health shows application, worker and Chromium RSS in Memory history. AI streaming and inclusion "
        "of current quality counts are optional controls. Cancel inference requests cooperative transport cancellation. "
        "[Desktop evidence](evidence/desktop.json)"),
}


def completed_reports(output, evidence, receipts, accepted, stress):
    fixture = receipts / "packaged-acceptance"
    timeline = info(fixture / "quality-timeline.json")
    assert timeline["timezone"] == "Europe/Istanbul" and len(timeline["days"]) == 1
    assert timeline["totals"]["verified"] == 20 and timeline["totals"]["quarantined_features"] == 1
    assert digest(fixture / "quality-timeline.png") == accepted["timeline_screenshot"]
    reconciliation = info(receipts / "quality-timeline-verification.json")
    assert reconciliation["exclusive_cutoff"] == timeline["exclusive_cutoff"]
    assert reconciliation["manifest_observations"] == sum(reconciliation["independent_counts_by_istanbul_day"].values())
    assert reconciliation["selected_observations"] == timeline["totals"]["verified"]
    assert digest(receipts / "quality-timeline-fixture.csv") == reconciliation["csv_sha256"]
    scientific = info(fixture / "scientific-fixture.json")
    assert {"adf", "kpss"} <= scientific["stationarity"].keys()
    assert 0 < scientific["change_point"]["global_permutation_p"] <= 1
    for name in ("quality-timeline.json", "quality-timeline.png", "scientific-fixture.json"):
        shutil.copyfile(fixture / name, evidence / name)
    before, after = (info(receipts / name) for name in ("before-microbenchmarks.json", "microbenchmarks.json"))
    assert before["dataset"] == after["dataset"] and before["quality"] == after["quality"]
    for name in ("before-microbenchmarks.json", "prior-stress-1800.json", "pip-bootstrap.json", "hardware.json",
                 "native-versions.json",
                 "quality-timeline-verification.json", "quality-timeline-fixture.csv"):
        shutil.copyfile(receipts / name, evidence / name)
    bootstrap = info(receipts / "pip-bootstrap.json")
    environment = info(receipts / "dependencies.json")
    assert bootstrap["version"] == "26.3" and bootstrap["sha256"] == (
        "f3b60b20ffaadd4415ed7957212a38ac63fa4c5fa375bd0f4a797777940fad13")
    assert environment["pip_check"]["exit_code"] == 0 and {"name": "pip", "version": "26.3"} in environment["distributions"]
    assert environment["osv"]["status"] == "verified response"
    native = info(evidence / "native-runtime.json")
    assert native["pip_in_frozen_python"] is False
    manifest = {entry["path"].casefold(): entry["sha256"] for entry in native["windows_components"]}
    measured = info(receipts / "native-versions.json")["components"]
    for entry in measured:
        assert manifest[entry["path"].replace("\\", "/").casefold()] == entry["sha256"]
    versions = {entry["name"].casefold(): entry["product_version"] for entry in measured}
    assert versions["qt6webenginecore.dll"] == versions["qtwebengineprocess.exe"] == "6.11.3.0"
    assert versions["libssl-3-x64.dll"] == versions["libcrypto-3-x64.dll"] == "3.5.9"
    controls = supplementary_references()
    assert len(controls) == 5 and all(item["passed"] for item in controls)
    write_json(evidence / "supplementary-references.json", controls)
    write_json(output / "FRESH_30_MINUTE_BENCHMARK.json", stress)
    markdown(output / "NATIVE_SECURITY_REMEDIATION.md", "Native security remediation",
             "Publisher sources were rechecked on November 29, 2026. The frozen Qt WebEngine 6.11.3 runtime is within "
             "the vendor's affected range for CVE-2026-111497. The published Windows PySide6-WebEngine wheel is dated "
             "October 8, before the November advisory. Qt lists a separate 6.140.0 source release. A patched Windows "
             "PySide6 binding and DLL closure was not established for this candidate. "
             "The bundled OpenSSL 3.5.9 runtime remains below the 3.5.10 fixes referenced in November advisories. The "
             "official 3.5 download still lists 3.5.9. The isolated validation bootstrap was upgraded to pip 26.3 using "
             "the trusted-published wheel and checked hash. The frozen inventory excludes pip. "
             "Windows renderer arguments and AI TLS policy are covered by the local acceptance. "
             "[Qt advisory](https://www.qt.io/blog/security-advisory-cve-2026-111497-qt-webengine) · "
             "[Qt source release](https://download.qt.io/official_releases/qtwebengine/6.140/6.140.0/) · "
             "[Windows binding wheel](https://pypi.org/project/PySide6-WebEngine/) · "
             "[OpenSSL security notices](https://www.openssl-library.org/news/vulnerabilities-3.5/) · "
             "[OpenSSL downloads](https://www.openssl-library.org/source/) · "
             "[Publisher pip wheel](https://pypi.org/project/pip/26.3/) · [Native versions](evidence/native-versions.json)")
    markdown(output / "EXACT_EXECUTABLE_ACCEPTANCE.md", "Exact Windows executable acceptance",
             f"Build `{accepted['build']['build_sha256'][:12]}` passed {len(accepted['checks'])} desktop checks, "
             "including 15 workspace captures, local browser recovery, streaming AI, registry, verification, "
             "quality timeline, reports and resource telemetry. The package also completed seven smoke invocations. "
             f"The synthetic sustained workload ran {stress['seconds']:.2f} seconds and recovered the injected worker exit. "
             "[Desktop checks](evidence/desktop.json) · [Exact smokes](evidence/frozen-smokes.json) · "
             "[Workload](FRESH_30_MINUTE_BENCHMARK.json) · [Executable inventory](EXECUTABLE_VERIFICATION.md)")
    markdown(output / "REMAINING_BLOCKERS.md", "Release and completion blockers",
             "The three blocked rows are Qt WebEngine remediation (V4-40-003), OpenSSL remediation (V4-40-004) and "
             "desktop shortcut promotion (V4-51-017). The verified V3 rollback remains the shortcut target. The "
             "comprehensive completion target also depends on open scientific, model provenance, resource and provider "
             "checks recorded in the partial resolution. Provider testing requires separately authorized endpoints and "
             "credentials. The sealed cohorts remain reserved for preregistered evaluation. "
             "[Native remediation](NATIVE_SECURITY_REMEDIATION.md) · [Partial resolution](PARTIAL_REQUIREMENTS_RESOLUTION.csv)")


def emit(master, master_hash, output, receipts, executable, *, follow_up=False, worker_charts=False, completion=False):
    evidence = output / "evidence"
    evidence.mkdir(parents=True)
    accepted = info(receipts / "packaged-acceptance/desktop.json")
    source = info(receipts / "package-source.json")
    build = info(executable.parent / "_internal/build-identity.json")
    assert digest(executable) == source["executable_sha256"]
    assert accepted["build"]["build_sha256"] == build["build_sha256"]
    assert accepted["build"]["revision"] == build["revision"]
    assert len(accepted["screenshots"]) == 15
    assert all(module["status"] != "different" for module in source["modules"].values())
    smokes = info(receipts / "packaged-smokes.json")
    assert smokes["executable_sha256"] == source["executable_sha256"]
    assert all(row["exit_code"] == 0 for row in smokes["tests"])
    stress_data = receipts / ("exact-stress-1800/benchmark.json" if completion else "stress-1800/benchmark.json")
    sustained = info(stress_data)
    assert sustained["seconds"] >= 1800 and sustained["gui_heartbeat_p95_ms"] < 100 and not sustained["worker_errors"]
    short = info(receipts / "legacy-layout-75/benchmark.json")
    matched = info(receipts / "candidate-layout-75/benchmark.json")
    assert short["fixture_sha256"] == matched["fixture_sha256"] and not matched["research_workload"]
    micro = info(receipts / "microbenchmarks.json")
    preservation = info(receipts / "preservation.json")
    first = ROOT / "backups" / BASELINE_NAME / "verification.json"
    preflight = info(first)
    assert preservation["integrity"] == ["ok"] and preservation["foreign_key_check"]
    assert all(row["preserved"] == row["preflight"] for row in preservation["tables"].values())

    for filename, incoming in {
        "preflight.json": first, "preservation.json": receipts / "preservation.json",
        "microbenchmarks.json": receipts / "microbenchmarks.json", "source-consistency.json": receipts / "package-source.json",
        "stress-1800.json": stress_data, "baseline-stress-75.json": receipts / "legacy-layout-75/benchmark.json",
        "candidate-stress-75.json": receipts / "candidate-layout-75/benchmark.json",
        "dependency-check.json": receipts / "dependencies.json",
        "rollback-shortcut.json": receipts / "rollback-shortcut.json",
        "desktop.json": receipts / "packaged-acceptance/desktop.json",
        "frozen-smokes.json": receipts / "packaged-smokes.json", "build-identity.json": executable.parent / "_internal/build-identity.json",
    }.items():
        shutil.copyfile(incoming, evidence / filename)
    screenshots = output / "screenshots"
    screenshots.mkdir()
    for item in accepted["screenshots"]:
        incoming = receipts / "packaged-acceptance/screenshots" / item["file"]
        assert digest(incoming) == item["sha256"]
        shutil.copyfile(incoming, screenshots / incoming.name)
    if (receipts / "gui-secondary.json").is_file():
        legacy_gui = info(receipts / "gui-secondary.json")
        write_json(evidence / "legacy-control-sweep.json", legacy_gui)
    else:
        legacy_gui = None
    numeric = reference_checks()
    assert all(row["passed"] for row in numeric)
    write_json(evidence / "numerical-references.json", numeric)

    baseline = tests(receipts / "baseline.xml")
    exact_tests = tests(receipts / "exact-source.xml")
    reports = checks(exact_tests, baseline)
    js = (receipts / "final-node.txt").read_text(encoding="utf-8-sig")
    assert "pass 4" in js and "fail 0" in js and "skipped 0" in js
    assert reports["baseline_preserved"] == reports["baseline_total"]
    assert set(reports["results"]) == {"passed"}
    if worker_charts:
        previous = checks(exact_tests, tests(receipts / "previous-v4.xml"))
        expected_baseline = 232 if completion else 230
        assert previous["baseline_total"] == previous["baseline_preserved"] == expected_baseline
        reports["previous_v4_preserved"] = previous["baseline_preserved"]
    write_json(evidence / "python-regression.json", reports)
    (evidence / "javascript.txt").write_text(js, encoding="utf-8")
    inventory = bundle_inventory(executable, evidence)
    modules = Counter(item["status"] for item in source["modules"].values())
    write_json(output / "FORMULA_REGISTRY.json", {name: asdict(item) for name, item in definitions().items()})
    write_json(output / "SOURCE_CHANGE_MANIFEST.json",
               {"revision": build["revision"], "preflight": git("rev-parse", BASELINE_NAME),
                "changes": git("diff", "--name-status", BASELINE_NAME, build["revision"]).splitlines(),
                "checkpoints": git("log", "--oneline", f"{BASELINE_NAME}..HEAD").splitlines(),
                "modules": source["modules"], "external_extension": source["external_extension"]})
    shutil.copyfile(ROOT / "docs/STABILIZATION_RESEARCH_PROTOCOL.md", output / "STABILIZATION_RESEARCH_PROTOCOL.md")
    shutil.copyfile(ROOT / "V4_PROGRESS.md", output / "V4_PROGRESS.md")

    reqs = list(rows(master, native=True, sustained=True))
    if follow_up:
        follow_up_requirements(reqs, evidence, accepted, receipts, worker_charts=worker_charts)
    if worker_charts:
        worker_chart_requirements(reqs, evidence, accepted, receipts)
    if completion:
        sustained = validate_receipts(info, receipts, accepted, source, build, reports)
        completed_reports(output, evidence, receipts, accepted, sustained)
        baseline_path = ROOT / "N_CRASH_V4_WORKER_CHARTS_AUDIT/REQUIREMENT_TRACEABILITY_MATRIX.csv"
        partial, comparison = apply_completion(baseline_path, reqs)
        write_csv(output / "PARTIAL_REQUIREMENTS_RESOLUTION.csv", tuple(partial[0]), partial)
        write_csv(output / "REQUIREMENT_PROGRESS_COMPARISON.csv", tuple(comparison[0]), comparison)
    assert len({row["id"].split("-")[1] for row in reqs}) == 56
    write_csv(output / "REQUIREMENT_TRACEABILITY_MATRIX.csv", tuple(reqs[0]), reqs)
    statuses = dict(Counter(req["status"] for req in reqs))
    denominator = len(reqs) - statuses.get("Deferred", 0) - statuses.get("Not applicable", 0)
    percent = 100 * statuses["Verified"] / denominator
    summary = {"release_status": "locally verified candidate", "source_revision": build["revision"],
               "build_fingerprint": build["build_sha256"][:12], "executable_sha256": source["executable_sha256"],
               "executable_path": str(executable), "master_prompt_sha256": master_hash,
               "python_tests": reports["results"]["passed"], "javascript_tests": 4,
               "v3_regression_preserved": reports["baseline_preserved"], "v3_regression_baseline": reports["baseline_total"],
               "requirement_rows": len(reqs), "applicable_rows": denominator, "verified_percent": percent,
               "status_counts": statuses, "desktop_checks": len(accepted["checks"]), "screenshots": 15,
               "benchmark_seconds": sustained["seconds"], "gui_heartbeat_p95_ms": sustained["gui_heartbeat_p95_ms"]}
    if worker_charts:
        summary["benchmark_scope"] = ("Fresh exact-executable synthetic workload with local browser and controlled recovery."
                                      if completion else "Earlier V4 30-minute workload and matched short trial retained as baselines.")
        summary["previous_v4_python_preserved"] = reports["previous_v4_preserved"]
    elif follow_up:
        summary["benchmark_scope"] = "Prior 30-minute workload and fresh matched short trial."
    write_json(output / "V4_STATUS.json", summary)
    if completion:
        assert denominator == 918 and len(reqs) == 973
        prior_quality = info(receipts / "before-microbenchmarks.json")["timings"]["quality report"]["median_ms"]
        current_quality = micro["timings"]["quality report"]["median_ms"]
        markdown(output / "COMPLETION_SUMMARY.md", "V4 comprehensive completion phase",
                 progress_summary(summary) + "\n\n"
                 "The phase adds the cutoff-scoped quality timeline, batched feature validation, archived stationarity and "
                 "change-point diagnostics, uncertainty and state charts, registry search and safe equality, resource history, "
                 "structured reports and bounded loopback AI streaming. "
                 f"Matched quality report medians were {prior_quality / 1000:.2f} s and {current_quality / 1000:.2f} s. "
                 f"The exact candidate's 30-minute synthetic workload measured {sustained['gui_heartbeat_p95_ms']:.2f} ms "
                 "p95 GUI heartbeat and recovered one deliberately interrupted worker lease. "
                 "[Database report](DATABASE_INTELLIGENCE_REPORT.md) · [Exact acceptance](EXACT_EXECUTABLE_ACCEPTANCE.md) · "
                 "[Release blockers](REMAINING_BLOCKERS.md)")
    next_step = "Next, expose row-level feature provenance and quarantine evidence. "
    if completion:
        next_step = ("Next, extend matched Formula Comparison residual and uncertainty reports and validate fitted-state "
                     "reconstruction across the remaining mathematical families. ")
    elif worker_charts:
        next_step = "Next, add a development-cutoff data quality timeline and verify counts against the immutable evidence. "
    elif follow_up:
        next_step = "Next, add resource enforcement evidence and historical chart coverage. "
    markdown(output / "AI_HANDOVER_CONTEXT.md", "N_CRASH V4 handover",
             f"The Windows candidate source revision is `{build['revision']}` and build fingerprint is "
             f"`{summary['build_fingerprint']}`. Check the exact executable in EXECUTABLE_VERIFICATION.md. "
             f"The source suite passed {summary['python_tests']} Python and four JavaScript cases. "
             "The production collector remains on schema 13, and the offline sidecar is a separate database. "
             "Keep the existing V3 shortcut and rollback executable pending verification of a compatible patched WebEngine."
             "\n\n"
             "Preserve the development cutoff and both sealed cohorts. The immutable dataset and result receipts provide "
             "exact historical development replay. The preflight backup, original tag and source checkpoint are described "
             "in the phase record.\n\n"
             + next_step +
             "When a compatible patched Qt runtime is available, verify its exact native "
             "dependency closure and rerun the frozen acceptance suite. "
             "[Phase record](V4_PROGRESS.md) · [Coverage matrix](REQUIREMENT_TRACEABILITY_MATRIX.csv)")
    markdown(output / "EXECUTIVE_SUMMARY.md", "N_CRASH Research Studio V4 candidate",
             f"Build `{summary['build_fingerprint']}` passed the exact packaged local acceptance fixture. "
             f"{summary['python_tests']} Python and four JavaScript tests passed. "
             f"Verified V4 coverage is {statuses['Verified']}/{denominator} applicable rows ({percent:.2f}%). "
             f"The matrix includes {len(reqs)} rows and describes every partial, missing, blocked and deferred item. "
             "The V3 test preservation rate uses the refreshed baseline. The historical V3 engineering completion score "
             "uses its original denominator. Desktop shortcut promotion is held pending native dependency remediation. "
             "[Requirement matrix](REQUIREMENT_TRACEABILITY_MATRIX.csv) · [Release limitations](REMAINING_LIMITATIONS.md)")
    markdown(output / "BASELINE_VERIFICATION.md", "Preflight baseline",
             f"The fresh V3 checkout passed {reports['baseline_total']} Python and four JavaScript tests. "
             "The readiness audit's 187-test snapshot was superseded by the limitations report's 206-test Windows release. "
             "The historical technically feasible Windows score was 99.18%. The V3 rollback build is `96c0c4540a66`. "
             f"Preflight Git revision `{preflight['git_revision']}` and tag `{preflight['checkpoint']}` remain available. "
             "The initial working tree and verified online database snapshot are in local backups. "
             "[Preflight receipt](evidence/preflight.json)")
    markdown(output / "DATABASE_VERIFICATION.md", "Capture database preservation",
             "The production database remained on schema 13 and passed read-only integrity and foreign-key checks. "
             + " ".join(f"Preservation verified for {row['preserved']:,} {name.replace('_', ' ')} records."
                        for name, row in preservation["tables"].items())
             + " The independently restored copy matched the pinned snapshot's table counts. "
             "[Preservation receipt](evidence/preservation.json)")
    markdown(output / "TEST_RESULTS.md", "Regression tests",
             f"{reports['results']['passed']} Python and 4 JavaScript tests passed without failures or skips. "
             f"All {reports['baseline_preserved']} refreshed baseline Python cases also passed. "
             "Portions of the scientific suite emitted established fixture warnings. "
             "[Python case inventory](evidence/python-regression.json) · [JavaScript receipt](evidence/javascript.txt)")
    markdown(output / "ACCEPTANCE_TEST_RESULTS.md", "Exact packaged acceptance",
             f"The packaged program passed {len(accepted['checks'])} isolated desktop checks across "
             f"{len(smokes['tests'])} verified executable invocations. The desktop fixture exercised browser, formula build, job processing, "
             "optional AI and verified backup against synthetic data. "
             "[Desktop receipt](evidence/desktop.json) · [Frozen smoke evidence](evidence/frozen-smokes.json)")
    legacy = (f"The source V4 layout ran the legacy control sweep. {legacy_gui['checked']} controls checked, "
              f"{legacy_gui['unverified']} unverified. " if legacy_gui else "The regression includes legacy GUI fixtures. ")
    markdown(output / "GUI_VERIFICATION_REPORT.md", "GUI verification",
             legacy + "All 15 workspaces were navigated and captured by the exact executable. "
             "The quality, benchmark and experiment screenshots show actual local synthetic fixture results. "
             "[Screenshot and control receipts](evidence/desktop.json)")
    markdown(output / "EXECUTABLE_VERIFICATION.md", "Windows candidate identity",
             f"Executable `{executable}`\n\n"
             f"Build SHA-256 `{build['build_sha256']}`\n\n"
             f"Executable SHA-256 `{source['executable_sha256']}`\n\n"
             f"Source revision `{build['revision']}`. Bytecode comparison matched {modules['match']} source modules, "
             f"with {modules['absent']} source-only modules. {inventory[0]} bundled files, {inventory[1]} Python modules "
             f"and {inventory[2]} native files are inventoried. The desktop shortcut still selects the audited V3 release. "
             "[Consistency receipt](evidence/source-consistency.json) · [Bundled files](evidence/bundle-inventory.json)")

    coverage = [{"workspace": "Native fixture", "check": action, "status": "Verified", "evidence": "evidence/desktop.json"}
                for action in accepted["checks"]]
    if legacy_gui:
        coverage.extend({"workspace": row["page"], "check": row["control"],
                         "status": row["outcome"], "evidence": "evidence/legacy-control-sweep.json"}
                        for row in legacy_gui.get("controls", []))
    write_csv(output / "GUI_CONTROL_COVERAGE.csv", tuple(coverage[0]), coverage)
    perf = []
    benchmark_prefix = "Earlier candidate baseline. " if worker_charts else ""
    for metric in ("startup_seconds", "gui_heartbeat_p95_ms", "chart_update_p95_ms", "write_p95_ms"):
        perf.append({"metric": metric, "baseline": short[metric], "candidate": matched[metric],
                     "scope": benchmark_prefix + "75-second V3 and V4 layout runs on the same chart and write fixture. Shared host."})
        perf.append({"metric": metric, "baseline": "", "candidate": sustained[metric],
                     "scope": ("Exact candidate. " if completion else benchmark_prefix) +
                              "30-minute V4 replay, SQLite and offline research. Shared host."})
    micro_before = info(receipts / "before-microbenchmarks.json") if completion else None
    if completion:
        prior_stress = info(receipts / "prior-stress-1800.json")
        for metric in ("gui_heartbeat_p95_ms", "chart_update_p95_ms", "write_p95_ms"):
            perf.append({"metric": metric, "baseline": prior_stress[metric], "candidate": "",
                         "scope": "Historical 30-minute source run. Workload and fixture differ from the exact candidate."})
    for name, value in micro["timings"].items():
        baseline_ms = micro_before["timings"].get(name, {}).get("median_ms", "") if micro_before else ""
        perf.append({"metric": name, "baseline": baseline_ms, "candidate": value["median_ms"],
                     "scope": ("Matched restored capture snapshot. " if completion else benchmark_prefix) +
                              "Median milliseconds. See samples and workload."})
    write_csv(output / "BEFORE_AFTER_COMPARISON.csv", tuple(perf[0]), perf)
    cpu_gpu = [{"measure": name, "median_ms": row["median_ms"], "samples": len(row["samples_ms"])}
               for name, row in micro["timings"].items() if "CPU" in name or "GPU" in name]
    write_csv(output / "CPU_GPU_BENCHMARKS.csv", ("measure", "median_ms", "samples"), cpu_gpu)
    gpu = micro.get("fft")
    comparison = (f"Float64 FFT median with transfers was {gpu['gpu_ms']:.3f} ms on CUDA and {gpu['cpu_ms']:.3f} ms "
                  f"on NumPy CPU. The maximum absolute difference was {gpu['max_absolute_error']:.3g}. " if gpu else "")
    markdown(output / "PERFORMANCE_REPORT.md", "Windows performance",
             ("The exact Windows candidate workload ran " if completion else
              "The previous controlled V4 benchmark ran " if follow_up else "The controlled V4 workload ran ") +
             f"{sustained['seconds']:.2f} seconds, with {sustained['writes']:,} "
             f"SQLite writes, {sustained['chart_interactions']:,} chart interactions and "
             f"{sustained['experiments_completed']} completed scheduled synthetic experiments. "
             f"The p95 heartbeat was {sustained['gui_heartbeat_p95_ms']:.2f} ms against the 100 ms target. "
             "Other processes shared the Windows test host. Matched 75-second V3 and V4 layout trials used the same chart "
             "and write fixture with offline jobs omitted. " + comparison +
             "[Sustained workload](evidence/stress-1800.json) · [Microbenchmarks](evidence/microbenchmarks.json)")
    for path, (title, body) in REPORTS.items():
        if follow_up and path in FOLLOW_UP_NOTES:
            body = (FOLLOW_UP_NOTES[path] if path == "REMAINING_LIMITATIONS.md"
                    else body + "\n\n" + FOLLOW_UP_NOTES[path])
        if worker_charts and path in WORKER_CHART_NOTES:
            body += "\n\n" + WORKER_CHART_NOTES[path]
        if completion and path in COMPLETION_NOTES:
            body = (COMPLETION_NOTES[path] if path == "REMAINING_LIMITATIONS.md" else
                    body + "\n\n" + COMPLETION_NOTES[path])
        if path == "SECURITY_REPORT.md":
            environment = info(receipts / "dependencies.json")
            osv = environment["osv"]
            pip_note = ("The isolated build bootstrap uses the hash-verified pip 26.3 wheel. "
                        if completion else "Pip 22.3 advisories affect the source bootstrap. "
                        "Its packaged scope is recorded in the bundle inventory. ")
            body += ("\n\nThe isolated Python dependency check passed. "
                     f"OSV queried {osv['queries']} distribution versions. " + pip_note +
                     "[Dependency check](evidence/dependency-check.json) · [Native identity](evidence/native-runtime.json)")
        markdown(output / path, title, body)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("master_prompt", type=Path)
    parser.add_argument("executable", type=Path)
    parser.add_argument("--receipts", type=Path, default=ROOT / "build/v4")
    editions = parser.add_mutually_exclusive_group()
    editions.add_argument("--follow-up", action="store_true")
    editions.add_argument("--worker-charts", action="store_true")
    editions.add_argument("--completion", action="store_true")
    command = parser.parse_args()
    name = NAME
    if command.completion:
        name = "N_CRASH_V4_COMPLETION_AUDIT"
    elif command.worker_charts:
        name = "N_CRASH_V4_WORKER_CHARTS_AUDIT"
    elif command.follow_up:
        name = "N_CRASH_V4_FOLLOWUP_AUDIT"
    output, zip_path = ROOT / name, ROOT / f"{name}.zip"
    if output.exists() or zip_path.exists():
        parser.error("Choose a clean audit destination.")
    master = command.master_prompt.read_text(encoding="utf-8-sig")
    with TemporaryDirectory(dir=command.receipts) as temp:
        folder = Path(temp) / name
        summary = emit(master, digest(command.master_prompt), folder, command.receipts, command.executable.resolve(),
                       follow_up=command.follow_up or command.worker_charts or command.completion,
                       worker_charts=command.worker_charts or command.completion, completion=command.completion)
        index = {item.relative_to(folder).as_posix(): digest(item) for item in sorted(folder.rglob("*")) if item.is_file()}
        write_json(folder / "CONTENTS_SHA256.json", index)
        staged_zip = Path(temp) / zip_path.name
        with ZipFile(staged_zip, "x", ZIP_DEFLATED, compresslevel=6) as archive:
            for path in sorted(index.keys() | {"CONTENTS_SHA256.json"}):
                archive.write(folder / path, f"{name}/{path}")
        with ZipFile(staged_zip) as archive:
            assert archive.testzip() is None
            assert len(archive.namelist()) == len(index) + 1
            for path, expected in index.items():
                with archive.open(f"{name}/{path}") as stream:
                    assert file_digest(stream, "sha256").hexdigest() == expected
        folder.rename(output)
        staged_zip.rename(zip_path)
    print(json.dumps(dict(summary, audit_sha256=digest(zip_path), audit_entries=len(index) + 1), indent=2))


if __name__ == "__main__":
    main()
