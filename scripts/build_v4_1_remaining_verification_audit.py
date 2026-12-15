"""Assemble the remaining mathematical verification audit for the unchanged V4.1 package."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re

from scripts.build_v4_1_companion_audit import write_archive
from scripts.build_v4_1_release_acceptance_audit import (
    BUILD, COMPANION, EXE, RELEASE, csv_rows, digest, read_sealed_zip, test_ids,
)


PRIOR = "45d3f41c0c4e88912ff5d6abd35666604e87f2c0e6e16dd14fdb2718322d1ff2"
NATIVE_RUNS = {"native-remaining-math": ("integration-desktop.json", 43),
               "native-discovery": ("discovery-desktop.json", 63)}
REFERENCE_NAMES = ("independent-direct", "independent-search", "independent-estimators",
                   "independent-sequences", "independent-backends")
ROOT_DOCS = (
    "ADVANCED_MATHEMATICS_REQUIREMENTS.csv", "DUAL_AI_INTEGRATION_REQUIREMENTS.csv",
    "REMAINING_OPTIMIZER_CONFIGURATIONS.csv", "NUMERICAL_BOUNDARY_REVIEW.csv",
    "REMAINING_EXTERNAL_BLOCKERS.md", "REMAINING_LIMITATIONS.md",
    "V4_1_DEPENDENCY_COMPATIBILITY.md", "V4_1_REMAINING_MATHEMATICAL_VERIFICATION.md",
    "V4_1_REMAINING_WORKSPACE_ACCEPTANCE.md",
)


def load(path):
    return json.loads(path.read_bytes())


def resume_tests(prior, run):
    original = test_ids(prior["evidence/inherited/desktop-regression.xml"])
    actual = test_ids((run / "final-tests.xml").read_bytes())
    new = actual - original
    assert len(original) == 731 and len(actual) == 89 and len(new) == 8
    assert all("test_v4_1_locked_verification" in suite or "test_v4_1_remaining_references" in suite
               for suite, _ in new)
    assert len(test_ids(prior["evidence/inherited/preserved-companion-regression.xml"])) == 19
    assert all((run / f"{name}-exit.txt").read_text().strip() == "0" for name in
               ("preservation", "final-tests", "javascript", "native-remaining", "native-discovery"))
    javascript = (run / "javascript.log").read_text(encoding="utf-8")
    assert re.search(r"\bpass 4$", javascript, re.M) and re.search(r"\bfail 0$", javascript, re.M)
    return len(original), len(actual), len(new)


def add_native(contents, run):
    for case, (name, expected) in NATIVE_RUNS.items():
        directory = run / case
        evidence = load(directory / name)
        assert evidence["build"]["build_sha256"] == BUILD and evidence["build"]["revision"] == RELEASE
        assert len(evidence["checks"]) == expected
        if case == "native-discovery":
            observed = evidence["cases"]
            assert observed["pysr_linear"]["verification"]["passed"]
            assert observed["pysr_random"]["result"]["calculation"]["findings"]["status"] == "no_supported_relationship"
            assert observed["pysr_timeout"]["result"]["calculation"]["findings"]["backend"]["status"] == "time_limit"
            assert evidence["cancelled"]["result"] is None
        for receipt in sorted(directory.glob("*.json")):
            contents[f"evidence/{case}/{receipt.name}"] = receipt.read_bytes()
        for file in sorted((directory / "screenshots").glob("*.png")):
            image = file.read_bytes()
            assert image.startswith(b"\x89PNG\r\n\x1a\n")
            recorded = evidence.get("screenshots", {}).get(file.name)
            if isinstance(recorded, str):
                assert sha256(image).hexdigest() == recorded
            contents[f"screenshots/{case}/{file.name}"] = image


def verify_dependencies(run):
    locked = load(run / "locked-dependencies.json")
    assert locked["isolated"] and locked["site_startup_disabled"] and not locked["user_site_present"]
    assert {key: value["version"] for key, value in locked["packages"].items()} == {
        "scikit-learn": "1.8.0", "numpy": "2.2.6", "scipy": "1.15.3"}
    frozen = load(run / "frozen-isolation-smoke.json")
    assert frozen["executable_sha256"] == EXE and frozen["exact_frozen_math_smoke_exit"] == 0
    assert frozen["ambient_pythonpath_poison_ignored"] and frozen["user_site_pth_not_executed"]
    matrix = load(run / "dependency-replay-matrix.json")
    assert all(case["tolerance"] == 1e-12 for case in matrix.values())
    for name in ("Logistic regression", "Stacked logistic regression"):
        assert matrix["locked"]["replay"]["new"][name]["archive_trace_verified"]
        assert matrix["alternate"]["replay"]["previous"][name]["archive_trace_verified"]
        assert matrix["alternate"]["replay"]["new"][name]["status"] == "rejected_existing_tolerance"
        assert matrix["locked-reopen"]["replay"]["previous"][name]["status"] == "rejected_existing_tolerance"


def assemble(root, run):
    docs = root / "docs/verification/v4-1-20261207"
    prior = read_sealed_zip(root / "N_CRASH_V4_1_FINAL_RELEASE_ACCEPTANCE_AUDIT.zip", PRIOR, 113)
    identity = load(run / "package-verification.json")
    assert identity["revision"] == RELEASE and identity["build_sha256"] == BUILD
    assert digest(Path(identity["executable"])) == identity["executable_sha256"] == EXE
    preserved = load(run / "preservation.json")
    assert preserved["companion_sha256"] == COMPANION and preserved["companion_members"] == 373
    assert preserved["read_only_database_backups"]["capture"]["rounds"] == 54918
    assert all(db["integrity"] == "ok" for db in preserved["read_only_database_backups"].values())
    bytecode = load(run / "package-bytecode.json")
    assert bytecode["executable_sha256"] == EXE
    assert Counter(row["status"] for row in bytecode["modules"].values()) == {"match": 199, "absent": 6}
    assert load(run / "fresh-runtime-files.json")["matching_release_runtime_files"] == 6322
    benchmark = json.loads(prior["FRESH_30_MINUTE_BENCHMARK.json"])
    assert benchmark["executable_sha256"] == EXE and benchmark["seconds"] >= 1800
    assert benchmark["gui_heartbeat_p95_ms"] < 100 and not benchmark["worker_errors"]
    inherited_tests, fresh_tests, new_tests = resume_tests(prior, run)
    verify_dependencies(run)
    for method in REFERENCE_NAMES:
        assert load(run / f"{method}.json")["executable_sha256"] == EXE
    outside = load(run / "external-acceptance.json")
    assert outside["outbound_provider_requests"] == outside["physical_iphone_cases"] == 0

    contents = {name: (docs / name).read_bytes() for name in ROOT_DOCS}
    contents["V4_1_PROGRESS.md"] = (root / "V4_1_PROGRESS.md").read_bytes()
    for name in ("REQUIREMENT_TRACEABILITY_MATRIX.csv", "EXTENSION_REQUIREMENTS_MATRIX.csv", "MOBILE_REQUIREMENTS_MATRIX.csv",
                 "FINAL_RELEASE_CONNECTION_GUIDE.md", "REAL_PROVIDER_ACCEPTANCE_GUIDE.md", "REMOTE_IPHONE_INSTALLATION_GUIDE.md",
                 "PHYSICAL_IPHONE_ACCEPTANCE.md", "FRESH_30_MINUTE_BENCHMARK.json"):
        contents[name] = prior[name]
    for name in ("evidence/inherited/desktop-regression.xml", "evidence/inherited/preserved-companion-regression.xml",
                 "evidence/inherited/packaged-acceptance-native.json", "evidence/inherited/integration-native.json",
                 "evidence/inherited/discovery-pysr-native.json", "evidence/workload-continuity.json",
                 "evidence/dependency-diagnostic.json", "evidence/independent-release-calibration.json",
                 "evidence/independent-release-solvers.json", "evidence/inherited/final-conditioning-verified.json"):
        contents["inherited/" + name] = prior[name]
    for name in ("locked-dependencies.json", "dependency-replay-matrix.json", "frozen-isolation-smoke.json", "final-tests.xml", "final-tests.log",
                 "javascript.log", "external-acceptance.json", "package-bytecode.json", "fresh-runtime-files.json",
                 "package-verification.json", "preservation.json", *(f"{method}.json" for method in REFERENCE_NAMES)):
        contents[f"evidence/{name}"] = (run / name).read_bytes()
    for name in ("check-preservation.py", "check-frozen-runtime-files.py", "check-frozen-isolation.py", "update-optimizer-ledgers.py", "update-requirement-evidence.py"):
        contents[f"evidence/reproduction/{name}"] = (run / name).read_bytes()
    tracked_drivers = ("run_v4_1_locked_verification.py", "audit_v4_1_dependency_replay.py",
                       "build_v4_1_remaining_verification_audit.py", "audit_v4_1_remaining_direct.py", "audit_v4_1_remaining_search.py",
                       "audit_v4_1_remaining_estimators.py", "audit_v4_1_remaining_sequences.py", "audit_v4_1_remaining_backends.py")
    for name in tracked_drivers:
        contents[f"evidence/reproduction/{name}"] = (root / "scripts" / name).read_bytes()
    for name in ("test_v4_1_locked_verification.py", "test_v4_1_remaining_references.py"):
        contents[f"evidence/reproduction/{name}"] = (root / "tests" / name).read_bytes()
    add_native(contents, run)
    exported = load(run / "independent-direct.json")["ridge"]
    names = ("calendar-ablations.json", "registry-ridge.json")
    for name, expect in zip(names, exported["export_sha256"], strict=True):
        path = run / "archived-reference-exports" / name
        assert digest(path) == expect
        contents[f"evidence/archived-replay/{name}"] = path.read_bytes()
    rows = csv_rows(contents["REMAINING_OPTIMIZER_CONFIGURATIONS.csv"])
    assert len(rows) == 120
    assert Counter(row["coverage"] for row in rows) == {
        "Bounded independent evidence": 72, "Runtime contract or bound": 45, "Unresolved configuration coverage": 3}
    reviewed = [row for row in rows if row["remaining_verification_receipt"]]
    assert len(reviewed) == 38 and all(row["remaining_verification_receipt"] in contents for row in reviewed)
    assert len(csv_rows(contents["NUMERICAL_BOUNDARY_REVIEW.csv"])) == 58
    for name, total, checked in (("ADVANCED_MATHEMATICS_REQUIREMENTS.csv", 18, 12),
                                 ("DUAL_AI_INTEGRATION_REQUIREMENTS.csv", 16, 7),
                                 ("EXTENSION_REQUIREMENTS_MATRIX.csv", 23, 18)):
        entries = csv_rows(contents[name])
        assert len(entries) == total and sum(row["status"] == "Verified" for row in entries) == checked
    assert sum(row["status"] == "Verified" for row in csv_rows(contents["REQUIREMENT_TRACEABILITY_MATRIX.csv"])) == 882

    target = root / "N_CRASH_V4_1_REMAINING_VERIFICATION_AUDIT.zip"
    checksum, count = write_archive(target, contents)
    installed = read_sealed_zip(target, checksum, count)
    assert installed["V4_1_PROGRESS.md"] == (root / "V4_1_PROGRESS.md").read_bytes()
    summary = {"archive": target.name, "sha256": checksum, "verified_files": count,
               "optimizer_reviewed": len(reviewed), "new_bounded": 35, "unresolved": 3,
               "inherited_tests": inherited_tests, "fresh_focused_tests": fresh_tests, "new_tests": new_tests,
               "fresh_native_checks": sum(count for _, count in NATIVE_RUNS.values()),
               "fresh_screenshots": sum(name.startswith("screenshots/") for name in installed),
               "executable_sha256": EXE, "preserved_benchmark_seconds": benchmark["seconds"]}
    (run / "audit-verification.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    supplied = parser.parse_args()
    print(json.dumps(assemble(Path.cwd(), supplied.run.resolve()), indent=2))
