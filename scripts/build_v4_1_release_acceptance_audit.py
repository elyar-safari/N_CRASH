"""Assemble the frozen V4.1 desktop and companion release acceptance evidence."""

import argparse
from collections import Counter
import csv
from datetime import datetime
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
from xml.etree import ElementTree
from zipfile import ZipFile

from scripts.build_v4_1_companion_audit import write_archive
from scripts.verify_v4_workload_continuity import verify


RELEASE = "f58f61f078e90e474708953e7d0eb900520ae98d"
EXE = "3f092ed2a96378fc8b7b13a5d20c6cb14b370443ad84c97f6c3c55352153103e"
BUILD = "55c895bb874dea729f6c3ebe31f06808a7d40edbe2210945781efd68891915db"
PRIOR = "de23bccd1025589dc265d54d09172de3cb210336961bd8da3b7694a3bf8a5002"
COMPANION = "b6186030fc5fdc2c0fb96d9f916f036a62b44a7beb2820cb2597c194ae2f1c2b"


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def json_file(path):
    return json.loads(path.read_bytes())


def read_sealed_zip(path, checksum, size):
    assert digest(path) == checksum
    with ZipFile(path) as archive:
        manifest = json.loads(archive.read("FILE_SHA256.json"))
        assert len(manifest) == size and archive.testzip() is None
        assert set(archive.namelist()) == manifest.keys() | {"FILE_SHA256.json"}
        contents = {name: archive.read(name) for name in manifest}
        assert all(sha256(contents[name]).hexdigest() == fingerprint for name, fingerprint in manifest.items())
    return contents


def csv_rows(data):
    return list(csv.DictReader(data.decode("utf-8-sig").splitlines()))


def test_ids(data):
    report = ElementTree.fromstring(data)
    suites = list(report.iter("testsuite"))
    assert suites and all(not int(suite.get(key, "0")) for suite in suites for key in ("errors", "failures", "skipped"))
    cases = [(row.get("classname"), row.get("name")) for row in report.iter("testcase")]
    assert cases and len(set(cases)) == len(cases)
    return set(cases)


def exact_workload(run):
    benchmark = json_file(run / "continuous-workload/benchmark.json")
    exit_record = json_file(run / "continuous-exit.json")
    continuity = verify(run)
    samples = [json.loads(line) for line in (run / "continuous-monitor.jsonl").read_bytes().splitlines()]
    assert all(sample["visible_windows"] for sample in samples[1:]) and not benchmark["window_closed_early"]
    assert benchmark["build"]["revision"] == RELEASE and benchmark["build"]["build_sha256"] == BUILD
    assert benchmark["executable_sha256"] == EXE and benchmark["build"]["origin"] == "embedded-build-identity"
    assert exit_record["fixture_unchanged"] and exit_record["released_temporary_awake_request"]
    assert benchmark["gui_heartbeat_p95_ms"] < 100 and benchmark["gui_heartbeat_samples"] > 25000
    assert benchmark["chart_interactions"] and benchmark["writes"] and benchmark["report_exports"]
    assert benchmark["capture_integrity_schema"] == 13 and benchmark["research_integrity_schema"] == 4
    assert not benchmark["worker_errors"] and benchmark["application_errors"] == benchmark["experiment_failures"] == 0
    assert benchmark["loopback_browser_loaded"] and "ai_research_workload" not in benchmark
    queue = benchmark["experiment_acceptance"]
    assert queue["eligible"] > 0 and queue["unfinished_eligible"] == queue["unexported_eligible"] == 0
    assert benchmark["recovery"] == {"worker_exit_injected": True, "lease_expired_events": 1, "job_completed": True}
    temporal = benchmark["temporal_workload"]
    assert temporal["ablation_state"] == "completed" and temporal["cancellation_state"] == "cancelled"
    assert temporal["cancellation_requested_while_running"] and temporal["latencies"]["timestamp_query"]["count"]
    assert temporal["latencies"]["date_clock_match"]["count"] and temporal["latencies"]["sequence_alignment"]["count"]
    integration = benchmark["integration_workload"]
    assert integration["registry_state"] == "verified" and integration["registry_mathematically_verified"]
    assert list(integration["registry_methods"].values()).count("Evaluated") == 9
    assert integration["statistical_jobs_verified"] and len(integration["new_mathematics_verified"]) == 6
    assert integration["archived_error_chart_interactions"] and integration["discovery_completed"] > 0
    assert integration["discovery_no_supported_relationship"] and integration["discovery_cancellation_state"] == "cancelled"
    assert integration["discovery_cancel_requested_while_searching"]
    assert {name for name, row in benchmark["additional_report_formats"].items() if row["exports"]} >= {"md", "html", "csv", "pdf"}
    publication = json_file(run / "during-benchmark-publication-receipt.json")
    ends = (datetime.fromisoformat(samples[0]["utc"]), datetime.fromisoformat(samples[-1]["utc"]))
    times = [datetime.fromisoformat(publication[key]) for key in ("started_utc", "retrieved_utc", "withdrawn_utc")]
    assert ends[0] <= times[0] <= times[1] <= times[2] <= ends[1]
    assert publication["executable_sha256"] == EXE and publication["companion_sha256"] == COMPANION
    checks = ("initial_preview_requires_approval", "changed_archive_rejected_by_windows_dialog",
              "gui_published_exact_projected_report", "gui_listed_report", "cache_control_no_store",
              "withdrawn_via_existing_local_cli", "paired_list_empty_after_withdrawal",
              "research_archive_logically_identical", "prior_fixture_database_files_unchanged")
    assert all(publication[key] for key in checks)
    assert not publication["physical_device"] and publication["outbound_provider_requests"] == 0
    assert publication["paired_loopback_http_fixture"] == {"untrusted": 403, "unpaired": 401, "paired_read": 200,
                                                          "write_prohibited": 405}
    return benchmark, continuity


def review_counts(contents):
    original = Counter(row["status"] for row in csv_rows(contents["REQUIREMENT_TRACEABILITY_MATRIX.csv"]))
    assert (original["Verified"], original["Partially implemented"], original["Blocked"]) == (882, 35, 1)
    for name, expected_verified, total in (("EXTENSION_REQUIREMENTS_MATRIX.csv", 18, 23),
                                           ("ADVANCED_MATHEMATICS_REQUIREMENTS.csv", 12, 18),
                                           ("DUAL_AI_INTEGRATION_REQUIREMENTS.csv", 7, 16)):
        entries = csv_rows(contents[name])
        assert len(entries) == total and sum(row["status"] == "Verified" for row in entries) == expected_verified
    optimizer = csv_rows(contents["REMAINING_OPTIMIZER_CONFIGURATIONS.csv"])
    assert len(optimizer) == 120 and sum(bool(row["fresh_receipt"]) for row in optimizer) == 7
    assert len(csv_rows(contents["NUMERICAL_BOUNDARY_REVIEW.csv"])) == 47


def assemble(root, run):
    docs = root / "docs/verification/v4-1-20261207"
    prior = read_sealed_zip(root / "N_CRASH_V4_1_FINAL_MATHEMATICAL_CLOSURE_AUDIT.zip", PRIOR, 71)
    read_sealed_zip(root / "N_CRASH_V4_1_LOCAL_COMPLETION_COMPANION.zip", COMPANION, 373)
    benchmark, continuity = exact_workload(run)
    exact = json_file(run / "package-verification.json")
    assert exact["executable_sha256"] == EXE == digest(Path(exact["executable"]))
    assert exact["build_sha256"] == BUILD and exact["revision"] == RELEASE
    assert exact["project_modules"] == 199 and exact["unchanged_runtime_files"] == 6322
    assert exact == json.loads(prior["evidence/package-verification.json"])
    bytecode = json_file(run / "fresh-package-bytecode.json")
    assert bytecode["executable_sha256"] == EXE and not bytecode["bundle_only_modules"]
    assert Counter(row["status"] for row in bytecode["modules"].values()) == {"match": 199, "absent": 6}
    refreshed_runtime = json_file(run / "fresh-runtime-files.json")
    assert refreshed_runtime["executable_sha256"] == EXE and refreshed_runtime["matching_release_runtime_files"] == 6322
    preserved = json_file(run / "preservation.json")
    assert preserved["original_audit_sha256"] == PRIOR and preserved["original_audit_members"] == 71
    assert preserved["companion_sha256"] == COMPANION and preserved["companion_members"] == 373
    assert preserved["database_backups"]["capture"]["rounds"] == 54918
    assert all(record["integrity"] == "ok" for record in preserved["database_backups"].values())
    shortcut = preserved["shortcuts"]
    assert digest(Path(shortcut["shortcut"])) == shortcut["sha256"] and shortcut["authenticode"] == "NotSigned"
    assert digest(Path(shortcut["rollback"]["target"])) == shortcut["rollback"]["executable_sha256"]
    assert digest(Path(shortcut["rollback"]["link_backup"])) == shortcut["rollback"]["link_sha256"]
    assert all(digest(root.parent / name) == expected for name, expected in shortcut["preserved_links"].items())
    inherited_tests = test_ids(prior["evidence/desktop-regression.xml"])
    assert len(inherited_tests) == 731 and len(test_ids(prior["evidence/preserved-companion-regression.xml"])) == 19
    native = []
    for suite in ("packaged-acceptance", "integration", "discovery-pysr"):
        evidence = json.loads(prior[f"evidence/{suite}-native.json"])
        native.append(len(evidence["checks"]))
        assert evidence["build"]["build_sha256"] == BUILD
    assert native == [335, 43, 63]
    fresh_tests = test_ids((run / "fresh-targeted-regression.xml").read_bytes())
    assert len(fresh_tests) == 52 and fresh_tests <= inherited_tests
    for name in ("release-baseline", "stress", "fresh-targeted-regression", "fresh-javascript"):
        assert (run / f"{name}-exit.txt").read_text().strip() == "0"
    node = (run / "fresh-javascript.log").read_text(encoding="utf-8")
    assert re.search(r"\bpass 4$", node, re.M) and re.search(r"\bfail 0$", node, re.M)
    for evidence in ("independent-release-solvers", "independent-release-calibration"):
        reference = json_file(run / f"{evidence}.json")
        assert reference["executable_sha256"] == EXE and reference["reference_decimal_digits"] == 80
    huber = json_file(run / "workload-huber-optimizer.json")
    stopping = huber["optimizer"]["stopping"]
    assert huber["archive_state"] == "verified" and stopping["status"] == "iteration_limit"
    assert stopping["iterations"] == 300 and stopping["convergence_warnings"]
    selected = json_file(run / "desktop-discovery-export.json")
    assert selected["result"]["calculation"]["findings"]["status"] == "completed" and selected["verification"]["passed"]
    assert selected["result_sha256"] == selected["verification"]["result_sha256"]
    external = json_file(run / "external-acceptance.json")
    assert external["outbound_provider_requests"] == external["physical_iphone_cases"] == 0

    contents = {}
    for name, payload in prior.items():
        if name.startswith(("evidence/", "screenshots/")):
            prefix, leaf = name.split("/", 1)
            contents[f"{prefix}/inherited/{leaf}"] = payload
        elif name not in {"ADVANCED_MATHEMATICS_REQUIREMENTS.csv", "DUAL_AI_INTEGRATION_REQUIREMENTS.csv",
                          "REMAINING_OPTIMIZER_CONFIGURATIONS.csv", "NUMERICAL_BOUNDARY_REVIEW.csv",
                          "REMAINING_LIMITATIONS.md", "REMAINING_EXTERNAL_BLOCKERS.md", "TEST_RESULTS.md",
                          "V4_1_PROGRESS.md", "WORKSPACE_ACCEPTANCE.md"}:
            contents[name] = payload

    for name in ("ADVANCED_MATHEMATICS_REQUIREMENTS.csv", "DUAL_AI_INTEGRATION_REQUIREMENTS.csv",
                 "REMAINING_OPTIMIZER_CONFIGURATIONS.csv", "NUMERICAL_BOUNDARY_REVIEW.csv",
                 "FINAL_RELEASE_ACCEPTANCE.md", "FINAL_RELEASE_MATHEMATICAL_VERIFICATION.md",
                 "FINAL_RELEASE_CONNECTION_GUIDE.md", "REMAINING_EXTERNAL_BLOCKERS.md", "REMAINING_LIMITATIONS.md"):
        contents[name] = (docs / name).read_bytes()
    contents["V4_1_PROGRESS.md"] = (root / "V4_1_PROGRESS.md").read_bytes()
    review_counts(contents)
    for name in ("package-verification.json", "preservation.json", "rollback-targets.json", "external-acceptance.json",
                 "continuous-exit.json", "continuous-monitor.jsonl", "loaded-native-modules.json", "fresh-package-bytecode.json",
                 "workload-continuity.json", "fresh-runtime-files.json", "fresh-javascript.log", "fresh-targeted-regression.xml",
                 "fresh-targeted-regression-environment.txt", "fresh-targeted-regression.log",
                 "diagnostic-unpinned-regression.xml", "dependency-diagnostic.json", "independent-release-solvers.json",
                 "independent-release-calibration.json", "desktop-discovery-export.json",
                 "during-benchmark-publication-receipt.json", "publication-fixture.json", "workload-huber-optimizer.json", "continuous.err.log"):
        contents[f"evidence/{name}"] = (run / name).read_bytes()
    for name in ("monitor-layout-workload.py", "check-publication-during-benchmark.py", "change-disposable-archive.py",
                 "check-source-dependency-difference.py", "check-frozen-runtime-files.py", "recheck-external-status.py"):
        contents[f"evidence/reproduction/{name}"] = (run / name).read_bytes()
    for name in ("audit_v4_1_release_solvers.py", "audit_v4_1_release_calibration.py",
                 "build_v4_1_release_acceptance_audit.py", "verify_v4_workload_continuity.py"):
        contents[f"evidence/reproduction/{name}"] = (root / "scripts" / name).read_bytes()
    for name in ("research-center-provider-controls.jpg", "during-benchmark-publication-preview.jpg",
                 "during-benchmark-changed-archive-rejected.jpg", "during-benchmark-publication-approved.jpg",
                 "during-benchmark-withdrawal-confirmed.jpg", "during-benchmark-formula-builder-spline.jpg",
                 "during-benchmark-native-discovery-verified.jpg"):
        screenshot = (run / name).read_bytes()
        assert screenshot.startswith(b"\xff\xd8") and screenshot.endswith(b"\xff\xd9")
        contents[f"screenshots/windows/{name}"] = screenshot
    contents["FRESH_30_MINUTE_BENCHMARK.json"] = (run / "continuous-workload/benchmark.json").read_bytes()

    target = root / "N_CRASH_V4_1_FINAL_RELEASE_ACCEPTANCE_AUDIT.zip"
    checksum, count = write_archive(target, contents)
    installed = read_sealed_zip(target, checksum, count)
    assert installed["V4_1_PROGRESS.md"] == (root / "V4_1_PROGRESS.md").read_bytes()
    result = {"audit": target.name, "sha256": checksum, "verified_members": count, "executable_sha256": EXE,
              "existing_native_checks": sum(native), "existing_python_tests": len(inherited_tests),
              "fresh_python_subset": len(fresh_tests), "existing_companion_tests": 19, "fresh_javascript_tests": 4,
              "fresh_windows_screenshots": 7, "screenshots": sum(name.startswith("screenshots/") for name in contents),
              "benchmark": {**continuity, "p95_ms": benchmark["gui_heartbeat_p95_ms"]}}
    (run / "audit-verification.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    print(json.dumps(assemble(Path.cwd(), args.run.resolve()), indent=2))
