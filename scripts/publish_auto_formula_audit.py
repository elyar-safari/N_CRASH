"""Publish the independently verified discovery audit with its prior temporal baseline."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from scripts.publish_betting_activity_audit import manifest


PRIOR_HASH = "b962bb01ff6be46ed348c3792b6e49b52007c3aa49bd66f935838c85d01b4426"
ROOTS = ("V4_PROGRESS.md", "AI_HANDOVER_CONTEXT.md", "CURRENT_PROJECT_STATUS.md",
         "EXTENSION_REQUIREMENTS_MATRIX.csv", "DEFECT_RESOLUTION_LEDGER.csv")
REQUIRED = {
    "AUTO_FORMULA_ROOT_CAUSE.md", "AUTO_FORMULA_EXECUTION_TRACE.md", "DISCOVERY_BACKEND_INVENTORY.csv",
    "SYNTHETIC_FORMULA_RECOVERY_RESULTS.csv", "NEGATIVE_CONTROL_RESULTS.csv", "DISCOVERY_CANDIDATE_VERIFICATION.md",
    "DISCOVERY_GUI_ACCEPTANCE.md", "AUTO_FORMULA_USER_GUIDE.md", "BETTING_DATA_BLOCKERS.md", "TEST_RESULTS.md",
    "DATABASE_PRESERVATION_REPORT.md", "EXECUTABLE_VERIFICATION.md", "SECURITY_REPORT.md",
    "FRESH_PERFORMANCE_BENCHMARK.json",
}


def publish(root, evidence, output):
    baseline = root / "N_CRASH_V4_COMPLETE_MATHEMATICAL_TEMPORAL_UPDATE_AUDIT.zip"
    if sha256(baseline.read_bytes()).hexdigest() != PRIOR_HASH:
        raise ValueError("The verified temporal audit has changed.")
    if output.exists():
        raise FileExistsError(output)
    additions = {name: (root / name).read_bytes() for name in ROOTS}
    for file in sorted(evidence.rglob("*")):
        if not file.is_file():
            continue
        if file.is_symlink() or file.suffix.lower() not in {".md", ".csv", ".json", ".png", ".txt"}:
            raise ValueError(f"Unexpected evidence file {file.name}.")
        additions[file.relative_to(evidence).as_posix()] = file.read_bytes()
    if not REQUIRED <= additions.keys():
        raise ValueError(f"Missing evidence files {sorted(REQUIRED - additions.keys())}.")
    desktop = json.loads(additions["discovery-desktop.json"])
    executable = json.loads(additions["package-source.json"])
    benchmark = json.loads(additions["FRESH_PERFORMANCE_BENCHMARK.json"])
    if (desktop["build"]["origin"] != "embedded-build-identity" or desktop["build"] != benchmark["build"]
            or benchmark["p95_ms"] >= 100 or not desktop["checks"] or not desktop["screenshots"]
            or any(sha256(additions[f"screenshots/{name}"]).hexdigest() != digest
                   for name, digest in desktop["screenshots"].items())):
        raise ValueError("The supplied desktop evidence does not match the exact discovery workflow.")
    signature = json.loads(additions["signing-and-rollback.json"])
    if executable["executable_sha256"] != signature["executable_sha256"]:
        raise ValueError("Executable identity differs across evidence.")
    previous_prefix, prefix = baseline.stem + "/", output.stem + "/"
    pending = output.with_suffix(".zip.pending")
    with ZipFile(baseline) as previous:
        original = manifest(previous, previous_prefix)
        for name in ("REQUIREMENT_TRACEABILITY_MATRIX.csv", "REMAINING_REQUIREMENTS.csv",
                     "REQUIREMENT_CLOSURE_LEDGER.csv"):
            additions[name] = previous.read(previous_prefix + name)
        hashes = {name: sha256(raw).hexdigest() for name, raw in additions.items()}
        hashes.update({f"baseline-temporal/{name}": digest for name, digest in original.items()})
        with ZipFile(pending, "x", compression=ZIP_DEFLATED, compresslevel=6) as target:
            for name, raw in sorted(additions.items()):
                target.writestr(prefix + name, raw)
            for name in sorted(original):
                target.writestr(f"{prefix}baseline-temporal/{name}", previous.read(previous_prefix + name))
            target.writestr(prefix + "FILE_SHA256.json", json.dumps(hashes, indent=2, sort_keys=True) + "\n")
    with ZipFile(pending) as actual:
        if manifest(actual, prefix) != hashes:
            raise ValueError("The audit ZIP did not pass the manifest check.")
    digest = sha256(pending.read_bytes()).hexdigest()
    pending.rename(output)
    if sha256(output.read_bytes()).hexdigest() != digest:
        raise ValueError("The published audit differs from its verified archive.")
    return {"archive": output.as_posix(), "sha256": digest, "verified_files": len(hashes),
            "baseline_sha256": PRIOR_HASH, "executable_sha256": executable["executable_sha256"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(json.dumps(publish(Path(__file__).resolve().parents[1], args.evidence, args.output)))


if __name__ == "__main__":
    main()
