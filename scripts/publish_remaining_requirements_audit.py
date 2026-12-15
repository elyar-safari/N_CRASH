"""Publish the exact remaining-mathematics verification without embedding earlier audits."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from scripts.publish_betting_activity_audit import manifest


BASELINE_NAME = "N_CRASH_V4_FINAL_INTEGRATION_AUDIT.zip"
BASELINE_SHA256 = "004e4f4329b3d915e40889131b917b81fc5b4befab0052af540bf9803af3dac3"
BASELINE_SOURCE = "fd91be7bcf01160f3bb8ef474f4f0820ad4ac331"
BASELINE_EXECUTABLE = "6d5f202524c52f258be122b0c03a2372547b1a5cf2343c45d0cabb8a0a994240"
REQUIRED = {
    "CURRENT_PROJECT_STATUS.md", "REQUIREMENT_TRACEABILITY_MATRIX.csv", "EXTENSION_REQUIREMENTS_MATRIX.csv",
    "ORIGINAL_REQUIREMENTS_REVIEW.csv", "MATHEMATICAL_CONTRACT_COVERAGE.csv", "INDEPENDENT_RECONSTRUCTION_REPORT.md",
    "HISTORICAL_WINDOW_VERIFICATION.md", "DISCOVERY_REGRESSION_REPORT.md", "PYSR_ENVIRONMENT_STATUS.md",
    "WORKSPACE_INTEGRATION_REPORT.md", "BETTING_DATA_BLOCKERS.md", "REMAINING_LIMITATIONS.md", "SIGNING_STATUS.md",
    "EXACT_EXECUTABLE_ACCEPTANCE.md", "EXECUTABLE_VERIFICATION.md", "DATABASE_PRESERVATION_REPORT.md",
    "FRESH_30_MINUTE_BENCHMARK.json", "TEST_RESULTS.md", "USER_GUIDE.md", "V4_PROGRESS.md", "AI_HANDOVER_CONTEXT.md",
}
ROOTS = ("CURRENT_PROJECT_STATUS.md", "EXTENSION_REQUIREMENTS_MATRIX.csv", "V4_PROGRESS.md", "AI_HANDOVER_CONTEXT.md",
         "DEFECT_RESOLUTION_LEDGER.csv")


def publish(root, evidence, output):
    if output.exists():
        raise FileExistsError(output)
    previous = root / BASELINE_NAME
    if sha256(previous.read_bytes()).hexdigest() != BASELINE_SHA256:
        raise ValueError("The independently verified baseline ZIP has changed.")
    data = {name: (root / name).read_bytes() for name in ROOTS}
    with ZipFile(previous) as old:
        verified = manifest(old, previous.stem + "/")
        for name in ("REQUIREMENT_TRACEABILITY_MATRIX.csv", "REMAINING_REQUIREMENTS.csv", "REQUIREMENT_CLOSURE_LEDGER.csv"):
            data[name] = old.read(previous.stem + "/" + name)
    for file in sorted(evidence.rglob("*")):
        if file.is_file():
            if file.is_symlink() or file.suffix.lower() not in {".json", ".csv", ".md", ".png", ".txt"}:
                raise ValueError(f"Invalid evidence member {file.name}.")
            data[file.relative_to(evidence).as_posix()] = file.read_bytes()
    if missing := REQUIRED - data.keys():
        raise ValueError(f"Missing audit evidence {sorted(missing)}.")
    data["BASELINE_EVIDENCE.json"] = json.dumps({
        "audit_file": BASELINE_NAME, "audit_sha256": BASELINE_SHA256, "verified_members": len(verified),
        "source_revision": BASELINE_SOURCE, "executables": {"final_integration": BASELINE_EXECUTABLE},
        "prior_reports": ["EXACT_EXECUTABLE_ACCEPTANCE.md", "FRESH_30_MINUTE_BENCHMARK.json", "DISCOVERY_REPRODUCIBILITY_REPORT.md"],
    }, indent=2).encode()
    result = json.loads(data["package-source.json"])
    sustained = json.loads(data["FRESH_30_MINUTE_BENCHMARK.json"])
    acceptance = {area: json.loads(data[name]) for area, name in (
        ("mathematics", "integration-desktop.json"), ("discovery", "discovery-desktop.json"),
        ("original", "prior-workspace-exact-regression.json"))}
    executed = sustained["integration_workload"]
    if (sustained["seconds"] < 1800 or sustained["gui_heartbeat_p95_ms"] >= 100 or sustained["worker_errors"]
            or result["executable_sha256"] != sustained["executable_sha256"]
            or executed["registry_state"] != "verified" or not executed["registry_mathematically_verified"]
            or executed["discovery_cancellation_state"] != "cancelled" or not executed["descriptive_rows"]):
        raise ValueError("The exact sustained workload is incomplete.")
    for group, record in acceptance.items():
        if record["build"] != sustained["build"]:
            raise ValueError("Desktop and workload builds differ.")
        shots = record["screenshots"]
        if isinstance(shots, list):
            shots = {item["file"]: item["sha256"] for item in shots}
        if not shots or any(sha256(data[f"screenshots/{group}/{name}"]).hexdigest() != hash_
                            for name, hash_ in shots.items()):
            raise ValueError(f"Missing or mismatched screenshots for {group}.")
    hashes = {name: sha256(value).hexdigest() for name, value in data.items()}
    prefix = output.stem + "/"
    pending = output.with_suffix(".zip.pending")
    with ZipFile(pending, "x", compression=ZIP_DEFLATED, compresslevel=6) as candidate:
        for name, value in sorted(data.items()):
            candidate.writestr(prefix + name, value)
        candidate.writestr(prefix + "FILE_SHA256.json", json.dumps(hashes, sort_keys=True, indent=2) + "\n")
    with ZipFile(pending) as candidate:
        if manifest(candidate, prefix) != hashes:
            raise ValueError("The published evidence failed CRC or SHA-256 validation.")
    digest = sha256(pending.read_bytes()).hexdigest()
    pending.rename(output)
    if sha256(output.read_bytes()).hexdigest() != digest:
        raise ValueError("The published audit differs from the verified archive.")
    return {"audit": output.as_posix(), "sha256": digest, "members_verified": len(hashes),
            "executable_sha256": result["executable_sha256"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("output", type=Path)
    options = parser.parse_args()
    print(json.dumps(publish(Path(__file__).resolve().parents[1], options.evidence, options.output)))


if __name__ == "__main__":
    main()
