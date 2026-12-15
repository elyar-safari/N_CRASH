"""Validate and assemble the exact V4.1 PySR verification evidence."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from scripts.build_v4_1_companion_audit import write_archive
from scripts.build_v4_1_release_acceptance_audit import (
    BUILD, COMPANION, EXE, RELEASE, csv_rows, digest, read_sealed_zip, test_ids,
)


PREVIOUS_SHA = "898ddac2d3d7bdda6aaeddd55ef0bd8dacf167c26f06b597a89349f69ce4b20d"
OUTPUT = "N_CRASH_V4_1_PYSR_FINAL_VERIFICATION_AUDIT.zip"
DOCUMENTS = (
    "CURRENT_PROJECT_STATUS.md", "PYSR_OPTIMIZER_VERIFICATION.md",
    "JULIA_BACKEND_DIAGNOSTICS.md", "PYSR_LEGACY_ROUTE_STATUS.md",
    "REMAINING_OPTIMIZER_CONFIGURATIONS.csv", "NUMERICAL_BOUNDARY_REVIEW.csv",
    "ADVANCED_MATHEMATICS_REQUIREMENTS.csv", "DUAL_AI_INTEGRATION_REQUIREMENTS.csv",
    "DEPENDENCY_ISOLATION_REPORT.md", "TEST_RESULTS.md", "EXECUTABLE_VERIFICATION.md",
    "REMAINING_LIMITATIONS.md", "REMAINING_EXTERNAL_BLOCKERS.md",
)
RUN_FILES = (
    "focused.xml", "focused.log", "javascript.log", "locked-dependencies.json",
    "external-acceptance.json", "package-bytecode.json", "fresh-runtime-files.json",
    "package-verification.json", "preservation.json", "julia-diagnostics.json",
    "julia-recorder-provision.log", "julia-recorder-standalone-provision.log",
    "release-manifest-before.txt", "julia-audit-project/Project.toml",
    "julia-audit-project/Manifest.toml", "native-julia-verified/native-julia.toml",
    "native-julia-verified/linear-record.json", "objective-release/pysr-verification.json",
    "objective-release/admission-case.json", "objective-release/legacy/legacy.json",
    "objective-release/linear/0/backend.json", "objective-release/linear/1/backend.json",
    "objective-release/random/0/backend.json", "objective-release/trigonometric/0/backend.json",
)


def checked_json(root, name):
    return json.loads((root / name).read_bytes())


def verify_identity(run, previous):
    identity = checked_json(run, "package-verification.json")
    assert identity["revision"] == RELEASE and identity["build_sha256"] == BUILD
    assert digest(Path(identity["executable"])) == identity["executable_sha256"] == EXE
    modules = checked_json(run, "package-bytecode.json")
    assert modules["executable_sha256"] == EXE
    assert Counter(row["status"] for row in modules["modules"].values()) == {"match": 199, "absent": 6}
    runtime = checked_json(run, "fresh-runtime-files.json")
    assert runtime["executable_sha256"] == EXE and runtime["matching_release_runtime_files"] == 6322
    preservation = checked_json(run, "preservation.json")
    assert preservation["companion_sha256"] == COMPANION and preservation["companion_members"] == 373
    databases = preservation["read_only_database_backups"]
    assert databases["capture"]["rounds"] == 54918 and all(row["integrity"] == "ok" for row in databases.values())
    benchmark = json.loads(previous["FRESH_30_MINUTE_BENCHMARK.json"])
    assert benchmark["executable_sha256"] == EXE and benchmark["seconds"] >= 1800
    assert benchmark["gui_heartbeat_p95_ms"] < 100 and not benchmark["worker_errors"]
    assert len(json.loads(previous["evidence/native-remaining-math/integration-desktop.json"])["checks"]) == 43

    dependencies = checked_json(run, "locked-dependencies.json")
    assert dependencies["python"] == "3.11.18"
    assert dependencies["isolated"] and dependencies["site_startup_disabled"] and not dependencies["user_site_present"]
    assert {name: package["version"] for name, package in dependencies["packages"].items()} == {
        "numpy": "2.2.6", "scipy": "1.15.3", "scikit-learn": "1.8.0"}
    outside = checked_json(run, "external-acceptance.json")
    assert outside["outbound_provider_requests"] == outside["physical_iphone_cases"] == 0


def verify_pytests(run, previous):
    original = test_ids(previous["inherited/evidence/inherited/desktop-regression.xml"])
    earlier = test_ids(previous["evidence/final-tests.xml"])
    fresh = test_ids((run / "focused.xml").read_bytes())
    assert len(original) == 731 and len(earlier) == 89 and len(fresh) == 53
    assert len(fresh - (original | earlier)) == 12
    assert all("test_v4_1_pysr_final_evidence" in suite for suite, _ in fresh - (original | earlier))
    assert len(test_ids(previous["inherited/evidence/inherited/preserved-companion-regression.xml"])) == 19
    for label in ("focused", "javascript", "native-discovery", "independent-objective",
                  "julia-diagnostics", "native-julia-verified", "preservation"):
        assert (run / f"{label}-exit.txt").read_text(encoding="utf-8-sig").strip() == "0"
    log = (run / "javascript.log").read_text(encoding="utf-8-sig")
    assert any(line.endswith("pass 4") for line in log.splitlines())
    assert any(line.endswith("fail 0") for line in log.splitlines())


def verify_pysr(run):
    report = checked_json(run, "objective-release/pysr-verification.json")
    assert report["executable_sha256"] == EXE and report["unchanged_release_manifest"]
    assert report["manifest_sha256"] == (run / "release-manifest-before.txt").read_text(
        encoding="utf-8-sig").strip().lower()
    evidence = report["receipts"]
    assert evidence["linear"]["paired_repeat_matches"] is True
    assert evidence["trigonometric"]["paired_repeat_matches"] is None
    assert evidence["random"]["paired_repeat_matches"] is None
    assert [len(evidence[name]["frontier"]) for name in ("linear", "trigonometric", "random")] == [3, 4, 7]
    assert evidence["negative_optimizer_loss_rejected"]
    assert evidence["worker_controls"] == {"timed_out_wrapper_status": "time_limit",
                                          "cancelled_has_no_result": True, "unavailable_profile_case_present": True}
    assert evidence["legacy"]["source_only"] and evidence["legacy"]["frozen_route_refusal"] == "unsupported_runtime"
    assert evidence["legacy"]["actual_isolated_source_worker"] == "worker_completed"

    diagnostics = checked_json(run, "julia-diagnostics.json")
    assert not diagnostics["explicit_native_stop_code_available"]
    assert not diagnostics["population_tournament_order_available"]
    recorder = diagnostics["source_cases"]["linear"]["recorder"]
    assert recorder["snapshot_count"] == 15 and recorder["member_rows"] == 300
    assert recorder["current_tree_costs_verified"] == 190 and len(recorder["retained_parent_costs_verified"]) == 103
    assert not recorder["unresolved_current_tree_costs"]
    assert recorder["raw_sha256"] == digest(run / "native-julia-verified/linear-record.json")
    failure = diagnostics["native_recorder_failure_negative_control"]
    assert failure["exception"] == "KeyError" and not failure["recorder_result_written"]
    comparison = diagnostics["packaged_archive_reported_values"]
    assert comparison["linear"]["archived_frontier_rows_checked"] == 3
    assert comparison["random"]["archived_frontier_rows_checked"] == 7
    assert any(row["archived_loss"] == 0 < row["full_precision_loss"] for row in comparison["linear"]["rows"])


def add_native(contents, run):
    folder = run / "native-discovery"
    report = checked_json(folder, "discovery-desktop.json")
    assert report["build"]["revision"] == RELEASE and report["build"]["build_sha256"] == BUILD
    assert len(report["checks"]) == 63 and report["cancelled"]["result"] is None
    cases = report["cases"]
    assert cases["pysr_linear"]["verification"]["passed"]
    assert cases["pysr_random"]["result"]["calculation"]["findings"]["status"] == "no_supported_relationship"
    assert cases["pysr_timeout"]["result"]["calculation"]["findings"]["backend"]["status"] == "time_limit"
    for path in sorted(folder.glob("*.json")):
        contents[f"evidence/{folder.name}/{path.name}"] = path.read_bytes()
    pictures = sorted((folder / "screenshots").glob("*.png"))
    assert len(pictures) == 14
    for path in pictures:
        image = path.read_bytes()
        assert image.startswith(b"\x89PNG\r\n\x1a\n")
        recorded = report.get("screenshots", {}).get(path.name)
        if isinstance(recorded, str):
            assert sha256(image).hexdigest() == recorded
        contents[f"screenshots/{folder.name}/{path.name}"] = image


def verify_ledgers(contents):
    optimizer = csv_rows(contents["REMAINING_OPTIMIZER_CONFIGURATIONS.csv"])
    assert len(optimizer) == 120
    assert Counter(row["coverage"] for row in optimizer) == {
        "Bounded independent evidence": 75, "Runtime contract or bound": 45}
    for row in optimizer:
        receipt = row["remaining_verification_receipt"]
        assert not receipt or receipt in contents
    assert len(csv_rows(contents["NUMERICAL_BOUNDARY_REVIEW.csv"])) == 63
    for name in ("ADVANCED_MATHEMATICS_REQUIREMENTS.csv", "DUAL_AI_INTEGRATION_REQUIREMENTS.csv"):
        old = csv_rows(contents[f"previous/{name}"])
        new = csv_rows(contents[name])
        assert [(row["id"], row["status"]) for row in old] == [(row["id"], row["status"]) for row in new]


def assemble(root, run):
    prior = read_sealed_zip(root / "N_CRASH_V4_1_REMAINING_VERIFICATION_AUDIT.zip", PREVIOUS_SHA, 103)
    verify_identity(run, prior)
    verify_pytests(run, prior)
    verify_pysr(run)
    docs = root / "docs/verification/v4-1-20261207"
    contents = {name: (docs / name).read_bytes() for name in DOCUMENTS}
    contents["V4_1_PROGRESS.md"] = (root / "V4_1_PROGRESS.md").read_bytes()
    # Keep the earlier evidence available without conflating it with the fresh receipts.
    for name, data in prior.items():
        if name not in contents and not name.startswith("screenshots/"):
            contents[name] = data
    for name in ("ADVANCED_MATHEMATICS_REQUIREMENTS.csv", "DUAL_AI_INTEGRATION_REQUIREMENTS.csv",
                 "evidence/native-discovery/discovery-desktop.json"):
        contents[f"previous/{name}"] = prior[name]
    for name in RUN_FILES:
        contents[f"evidence/{name}"] = (run / name).read_bytes()
    for name in ("check-preservation.py", "check-frozen-runtime-files.py", "recheck-external-status.py"):
        contents[f"evidence/reproduction/{name}"] = (run / name).read_bytes()
    scripts = ("audit_v4_1_pysr_final.py", "audit_v4_1_julia_recorder.jl",
               "verify_v4_1_julia_pysr_evidence.py", "build_v4_1_pysr_final_audit.py",
               "audit_v4_1_point_hmm_exact.py", "audit_windows_package.py")
    for name in scripts:
        contents[f"evidence/reproduction/{name}"] = (root / "scripts" / name).read_bytes()
    name = "test_v4_1_pysr_final_evidence.py"
    contents[f"evidence/reproduction/{name}"] = (root / "tests" / name).read_bytes()
    add_native(contents, run)
    verify_ledgers(contents)
    return write_archive(root / OUTPUT, contents)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    checksum, count = assemble(args.root.resolve(), args.run.resolve())
    print(json.dumps({"archive": OUTPUT, "sha256": checksum, "verified_payload_members": count}))


if __name__ == "__main__":
    main()
