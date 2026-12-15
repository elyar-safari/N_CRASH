"""Publish the exact Windows V4 integration evidence and preserve prior audit members."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from scripts.publish_betting_activity_audit import manifest


PRIOR_HASH = "86ee6411acf75eb9a15533fc1929d95a279113c9802ac57d4da04f8997ec8a7b"
ROOT_DOCUMENTS = ("CURRENT_PROJECT_STATUS.md", "V4_PROGRESS.md", "AI_HANDOVER_CONTEXT.md",
                  "EXTENSION_REQUIREMENTS_MATRIX.csv", "DEFECT_RESOLUTION_LEDGER.csv")
REQUIRED = {"FORMULA_INTEGRATION_REPORT.md", "DISCOVERY_REPRODUCIBILITY_REPORT.md",
            "HISTORICAL_COMPARISON_VERIFICATION.md", "LEADERBOARD_FILTER_VERIFICATION.md", "BETTING_DATA_BLOCKERS.md",
            "REMAINING_LIMITATIONS.md", "TEST_RESULTS.md", "EXACT_EXECUTABLE_ACCEPTANCE.md", "EXECUTABLE_VERIFICATION.md",
            "SIGNING_STATUS.md", "FRESH_30_MINUTE_BENCHMARK.json", "DATABASE_PRESERVATION_REPORT.md", "USER_GUIDE.md"}


def publish(root, evidence, output):
    previous = root / "N_CRASH_V4_AUTO_FORMULA_REPAIR_AUDIT.zip"
    if sha256(previous.read_bytes()).hexdigest() != PRIOR_HASH:
        raise ValueError("The verified discovery audit changed.")
    if output.exists():
        raise FileExistsError(output)
    data = {name: (root / name).read_bytes() for name in ROOT_DOCUMENTS}
    for path in evidence.rglob("*"):
        if not path.is_file():
            continue
        if path.is_symlink() or path.suffix.lower() not in {".md", ".json", ".csv", ".png", ".txt"}:
            raise ValueError(f"Unexpected evidence entry {path.name}.")
        data[path.relative_to(evidence).as_posix()] = path.read_bytes()
    if missing := REQUIRED - data.keys():
        raise ValueError(f"Missing audit evidence {sorted(missing)}.")
    integration = json.loads(data["integration-desktop.json"])
    discovery = json.loads(data["discovery-desktop.json"])
    original = json.loads(data["prior-workspace-exact-regression.json"])
    benchmark = json.loads(data["FRESH_30_MINUTE_BENCHMARK.json"])
    package = json.loads(data["package-source.json"])
    signing = json.loads(data["signing-and-rollback.json"])
    benchmark_gate = benchmark["integration_workload"]
    if (len(original["checks"]) < 175 or len(integration["checks"]) < 20 or len(discovery["checks"]) < 50
            or integration["build"]["origin"] != "embedded-build-identity"
            or not integration["build"] == discovery["build"] == original["build"] == benchmark["build"]
            or not package["executable_sha256"] == signing["executable_sha256"] == benchmark["executable_sha256"]
            or benchmark["seconds"] < 1800 or benchmark["gui_heartbeat_p95_ms"] >= 100 or benchmark["worker_errors"]
            or benchmark_gate["registry_state"] != "completed" or benchmark_gate["discovery_completed"] < 1
            or benchmark_gate["discovery_cancellation_state"] != "cancelled"
            or not benchmark_gate["discovery_cancel_requested_while_searching"]
            or not benchmark_gate["archived_error_chart_interactions"]):
        raise ValueError("Desktop or workload receipts do not verify the exact candidate.")
    for category, native in (("integration", integration), ("discovery", discovery), ("original", original)):
        screenshots = native["screenshots"]
        hashes = ({row["file"]: row["sha256"] for row in screenshots} if isinstance(screenshots, list) else screenshots)
        if not hashes or any(
                sha256(data[f"screenshots/{category}/{name}"]).hexdigest() != digest
                for name, digest in hashes.items()):
            raise ValueError(f"Screenshot digest differs for {category}.")

    prefix, old_prefix = output.stem + "/", previous.stem + "/"
    pending = output.with_suffix(".zip.pending")
    with ZipFile(previous) as baseline:
        prior = manifest(baseline, old_prefix)
        for name in ("REQUIREMENT_TRACEABILITY_MATRIX.csv", "REMAINING_REQUIREMENTS.csv", "REQUIREMENT_CLOSURE_LEDGER.csv"):
            data[name] = baseline.read(old_prefix + name)
        hashes = {name: sha256(value).hexdigest() for name, value in data.items()}
        hashes.update({f"baseline-discovery/{name}": digest for name, digest in prior.items()})
        with ZipFile(pending, "x", compression=ZIP_DEFLATED, compresslevel=6) as target:
            for name, value in sorted(data.items()):
                target.writestr(prefix + name, value)
            for name in sorted(prior):
                target.writestr(f"{prefix}baseline-discovery/{name}", baseline.read(old_prefix + name))
            target.writestr(prefix + "FILE_SHA256.json", json.dumps(hashes, indent=2, sort_keys=True) + "\n")
    with ZipFile(pending) as archive:
        if manifest(archive, prefix) != hashes:
            raise ValueError("Audit CRC or per-file checksums did not match.")
    digest = sha256(pending.read_bytes()).hexdigest()
    pending.rename(output)
    if sha256(output.read_bytes()).hexdigest() != digest:
        raise ValueError("Published ZIP differs from the verified pending archive.")
    return {"archive": output.as_posix(), "sha256": digest, "verified_files": len(hashes),
            "baseline_sha256": PRIOR_HASH, "executable_sha256": package["executable_sha256"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("output", type=Path)
    arguments = parser.parse_args()
    print(json.dumps(publish(Path(__file__).resolve().parents[1], arguments.evidence, arguments.output)))


if __name__ == "__main__":
    main()
