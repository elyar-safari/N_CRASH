"""Seal the local operational checkpoint and its explicit external acceptance gates."""

import argparse
from collections import Counter
import json
from pathlib import Path

from scripts.build_v4_1_companion_audit import write_archive
from scripts.build_v4_1_release_acceptance_audit import (
    BUILD, COMPANION, EXE, RELEASE, csv_rows, digest, read_sealed_zip, test_ids,
)


INPUT = "N_CRASH_V4_1_PYSR_FINAL_VERIFICATION_AUDIT.zip"
INPUT_SHA = "2c7f3afbdd844db454a0f979bfe4f95520a8bec579b9f00033ddbfb17548fbda"
OUTPUT = "N_CRASH_V4_1_OPERATIONAL_ACCEPTANCE_AUDIT.zip"
DOCUMENTS = (
    "CURRENT_PROJECT_STATUS.md", "AUTHENTICATED_CODEX_ACCEPTANCE.md", "AUTHENTICATED_CLAUDE_ACCEPTANCE.md",
    "REAL_MCP_TOOL_ACCEPTANCE.md", "DUAL_AGENT_ACCEPTANCE.md", "MATHEMATICAL_WORKSPACE_ACCEPTANCE.md",
    "REMOTE_CONNECTION_VERIFICATION.md", "REMAINING_MATHEMATICAL_LIMITATIONS.md",
    "REMAINING_EXTERNAL_BLOCKERS.md", "OPERATIONAL_USER_GUIDE.md", "REGRESSION_RESULTS.md",
)
EVIDENCE = (
    "external-acceptance.json", "package-verification.json", "package-bytecode.json", "fresh-runtime-files.json",
    "preservation.json", "locked-dependencies.json", "child-origin.txt", "operational-regressions.xml",
    "operational-regressions.log", "operational-regressions-initial.log", "javascript.log",
    "mobile-regressions.xml", "mobile-regressions.log", "mobile-test-extras.json",
    "research-center-observation.json", "operational-receipts/historical-descriptive-replay.json",
    "operational-receipts/codex-outbound-preview.json", "operational-receipts/claude-outbound-preview.json",
)


def load(root, name):
    return json.loads((root / name).read_bytes())


def verify_release(run, prior):
    package = load(run, "package-verification.json")
    assert digest(Path(package["executable"])) == package["executable_sha256"] == EXE
    assert package["revision"] == RELEASE and package["build_sha256"] == BUILD
    bytecode = load(run, "package-bytecode.json")
    assert bytecode["executable_sha256"] == EXE
    assert Counter(item["status"] for item in bytecode["modules"].values()) == {"match": 199, "absent": 6}
    assert load(run, "fresh-runtime-files.json")["matching_release_runtime_files"] == 6322
    preservation = load(run, "preservation.json")
    assert preservation["companion_sha256"] == COMPANION and preservation["companion_members"] == 373
    backups = preservation["read_only_database_backups"]
    assert backups["capture"]["rounds"] == 54918 and all(item["integrity"] == "ok" for item in backups.values())
    prior_benchmark = json.loads(prior["FRESH_30_MINUTE_BENCHMARK.json"])
    assert prior_benchmark["executable_sha256"] == EXE and prior_benchmark["seconds"] >= 1800
    assert prior_benchmark["gui_heartbeat_p95_ms"] < 100
    dependencies = load(run, "locked-dependencies.json")
    assert dependencies["python"] == "3.11.18" and dependencies["isolated"]
    assert dependencies["site_startup_disabled"] and not dependencies["user_site_present"]
    assert {name: item["version"] for name, item in dependencies["packages"].items()} == {
        "numpy": "2.2.6", "scipy": "1.15.3", "scikit-learn": "1.8.0"}


def verify_regressions(run, prior):
    for name in ("operational-regressions", "mobile-regressions", "javascript", "native-workspace",
                 "native-discovery", "preservation", "local-reference"):
        assert (run / f"{name}-exit.txt").read_text(encoding="utf-8-sig").strip() == "0"
    assert len(test_ids((run / "operational-regressions.xml").read_bytes())) == 45
    assert len(test_ids((run / "mobile-regressions.xml").read_bytes())) == 16
    assert len(test_ids(prior["inherited/evidence/inherited/desktop-regression.xml"])) == 731
    assert len(test_ids(prior["inherited/evidence/inherited/preserved-companion-regression.xml"])) == 19
    assert len(test_ids(prior["evidence/focused.xml"])) == 53
    log = (run / "javascript.log").read_text(encoding="utf-8-sig").splitlines()
    assert any(line.endswith("pass 4") for line in log) and any(line.endswith("fail 0") for line in log)


def verify_acceptance(run):
    external = load(run, "external-acceptance.json")
    assert external["outbound_provider_requests"] == external["physical_iphone_cases"] == 0
    observation = load(run, "research-center-observation.json")
    assert observation["local_diagnostics_rendered"] and observation["start_disabled"]
    assert observation["outbound_attempts"] == 0
    preview_paths = [f"operational-receipts/{name}-outbound-preview.json" for name in ("codex", "claude")]
    first, second = (load(run, path) for path in preview_paths)
    assert first["approval_sha256"] != second["approval_sha256"]
    assert first["outbound_evidence"] == second["outbound_evidence"]
    for provider, preview in (("codex", first), ("claude", second)):
        assert preview["provider_order"] == [provider] and preview["attempts"] == 0
        assert preview["approval"] == "awaiting explicit user approval"
        assert preview["task"]["timeout_seconds"] == 120
        assert preview["task"]["iterations"] == preview["task"]["max_calls"] == 1
        assert not preview["task"]["historical_experiment"] and not preview["task"]["source_review_sha256"]
        assert preview["local_reference"]["altered_intercept_rejected"]
    replay = load(run, "operational-receipts/historical-descriptive-replay.json")
    assert replay["export_sha256"] == digest(run / "native-workspace/historical-descriptive.json")
    assert replay["rows"] == 80 and replay["adjacent_pairs"] == 79 and replay["empirical_cdf_distance"] == "3/20"


def add_native(contents, run):
    cases = (("native-workspace", "integration-desktop.json", 43, 15),
             ("native-discovery", "discovery-desktop.json", 63, 14))
    for name, filename, count, screenshot_count in cases:
        folder = run / name
        profile = load(folder, filename)
        assert profile["build"]["revision"] == RELEASE and profile["build"]["build_sha256"] == BUILD
        assert len(profile["checks"]) == count and len(profile["screenshots"]) == screenshot_count
        if name == "native-discovery":
            assert profile["cases"]["pysr_linear"]["verification"]["passed"]
            outcome = profile["cases"]["pysr_random"]["result"]["calculation"]["findings"]
            assert outcome["status"] == "no_supported_relationship" and profile["cancelled"]["result"] is None
        for path in sorted(folder.glob("*.json")):
            contents[f"evidence/{name}/{path.name}"] = path.read_bytes()
        for image, expected in profile["screenshots"].items():
            assert Path(image).name == image
            path = folder / "screenshots" / image
            assert digest(path) == expected
            contents[f"screenshots/{name}/{image}"] = path.read_bytes()
    for name in ("research-center-controls.jpg", "research-center-diagnostics.jpg"):
        image = (run / name).read_bytes()
        assert image.startswith(b"\xff\xd8\xff")
        contents[f"screenshots/{name}"] = image


def assemble(root, run):
    previous = read_sealed_zip(root / INPUT, INPUT_SHA, 123)
    verify_release(run, previous)
    verify_regressions(run, previous)
    verify_acceptance(run)
    operational = root / "docs/verification/v4-1-operational-20261207"
    canonical = root / "docs/verification/v4-1-20261207"
    contents = {name: (operational / name).read_bytes() for name in DOCUMENTS}
    contents["V4_1_PROGRESS.md"] = (root / "V4_1_PROGRESS.md").read_bytes()
    for name, data in previous.items():
        if name not in contents and not name.startswith("screenshots/"):
            contents[name] = data
    for name in ("ADVANCED_MATHEMATICS_REQUIREMENTS.csv", "DUAL_AI_INTEGRATION_REQUIREMENTS.csv",
                 "PHYSICAL_IPHONE_ACCEPTANCE.md"):
        contents[name] = (canonical / name).read_bytes()
    for name in ("ADVANCED_MATHEMATICS_REQUIREMENTS.csv", "DUAL_AI_INTEGRATION_REQUIREMENTS.csv"):
        current = csv_rows(contents[name])
        original = csv_rows(previous[name])
        assert [(row["id"], row["status"]) for row in current] == [(row["id"], row["status"]) for row in original]
    inventory = csv_rows(contents["REMAINING_OPTIMIZER_CONFIGURATIONS.csv"])
    assert Counter(row["coverage"] for row in inventory) == {
        "Bounded independent evidence": 75, "Runtime contract or bound": 45}
    for name in EVIDENCE:
        contents[f"evidence/{name}"] = (run / name).read_bytes()
    for name in ("audit_v4_1_operational_local.py", "build_v4_1_operational_acceptance_audit.py"):
        contents[f"evidence/reproduction/{name}"] = (root / "scripts" / name).read_bytes()
    add_native(contents, run)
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
