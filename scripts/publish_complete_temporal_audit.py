"""Publish the consolidated temporal engineering audit and verify its manifest."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from scripts.publish_betting_activity_audit import manifest


GUIDE_LINKS = {"../../FORMULA_REGISTRY_USER_GUIDE.md": "FORMULA_REGISTRY_USER_GUIDE.md",
               "../../STABILIZATION_RESEARCH_PROTOCOL.md": "baseline-closeout/docs/STABILIZATION_RESEARCH_PROTOCOL.md",
               "../../../EXTENSION_REQUIREMENTS_MATRIX.csv": "EXTENSION_REQUIREMENTS_MATRIX.csv",
               "../../../V4_REQUIREMENT_CLOSURE_LEDGER.csv": "REQUIREMENT_CLOSURE_LEDGER.csv",
               "../v4-betting-activity-20261204/": "baseline-closeout/betting-activity/",
               "../v4-closure-candidate-20261203/": "baseline-closeout/docs/verification/v4-closure-candidate-20261203/"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    evidence, output = args.evidence, args.output
    root = Path(__file__).resolve().parents[1]
    previous = root / "N_CRASH_V4_ENGINEERING_CLOSEOUT_AUDIT.zip"
    previous_hash = "8e776eebf64a91bd0614157c6d4e0460a6e84353be0f4047c0d5bd20648f428b"
    if sha256(previous.read_bytes()).hexdigest() != previous_hash:
        raise ValueError("The original closeout audit fingerprint differs from the verified baseline.")
    if output.exists():
        raise FileExistsError("Choose a new consolidated archive destination.")
    previous_prefix = previous.stem + "/"
    prefix = output.stem + "/"
    pending = output.with_suffix(".zip.pending")
    acceptable = {".md", ".csv", ".json", ".png", ".txt"}
    roots = ("CURRENT_PROJECT_STATUS.md", "V4_PROGRESS.md", "AI_HANDOVER_CONTEXT.md", "EXTENSION_REQUIREMENTS_MATRIX.csv")
    additions = {name: (root / name).read_bytes() for name in roots}
    additions["REQUIREMENT_CLOSURE_LEDGER.csv"] = (root / "V4_REQUIREMENT_CLOSURE_LEDGER.csv").read_bytes()
    additions["FORMULA_REGISTRY_USER_GUIDE.md"] = (root / "docs/FORMULA_REGISTRY_USER_GUIDE.md").read_bytes()
    if not (evidence / "EXACT_EXECUTABLE_ACCEPTANCE.md").is_file() or not (evidence / "FRESH_30_MINUTE_BENCHMARK.json").is_file():
        raise ValueError("Supply the verified exact package and sustained workload receipts.")
    for item in evidence.rglob("*"):
        if item.is_file():
            if item.suffix.lower() not in acceptable or item.is_symlink():
                raise ValueError(f"Unsupported audit evidence type for {item.name}.")
            name = item.relative_to(evidence).as_posix()
            data = item.read_bytes()
            if item.suffix.lower() == ".md" and item.parent == evidence:
                for local, published in GUIDE_LINKS.items():
                    data = data.replace(local.encode(), published.encode())
            additions[name] = data
    with ZipFile(previous) as source:
        original = manifest(source, previous_prefix)
        for name in ("REQUIREMENT_TRACEABILITY_MATRIX.csv", "REMAINING_REQUIREMENTS.csv"):
            additions[name] = source.read(previous_prefix + name)
        for name in ("BETTING_ACTIVITY_PROTOCOL_REPORT.md", "BETTING_ACTIVITY_FEATURE_INVENTORY.csv",
                     "BETTING_ACTIVITY_DATA_QUALITY.md", "BETTING_ACTIVITY_STATISTICAL_ANALYSIS.md"):
            additions[name] = source.read(previous_prefix + "betting-activity/" + name)
        old_payload = {"baseline-closeout/" + path: path for path in original}
        if additions.keys() & old_payload.keys():
            raise ValueError("Audit evidence overlaps the preserved baseline.")
        hashes = {name: sha256(body).hexdigest() for name, body in additions.items()}
        hashes.update({name: original[path] for name, path in old_payload.items()})
        with ZipFile(pending, "x", compression=ZIP_DEFLATED, compresslevel=6) as result:
            for name in sorted(additions):
                result.writestr(prefix + name, additions[name])
            for name, original_name in sorted(old_payload.items()):
                result.writestr(prefix + name, source.read(previous_prefix + original_name))
            result.writestr(prefix + "FILE_SHA256.json", json.dumps(hashes, indent=2, sort_keys=True) + "\n")
    with ZipFile(pending) as result:
        if manifest(result, prefix) != hashes:
            raise ValueError("The consolidated archive did not pass CRC and SHA-256 verification.")
    digest = sha256(pending.read_bytes()).hexdigest()
    pending.rename(output)
    if sha256(output.read_bytes()).hexdigest() != digest:
        raise ValueError("The published audit differs from the verified pending archive.")
    print(json.dumps({"archive": output.as_posix(), "sha256": digest, "baseline_sha256": previous_hash,
                      "verified_crc_and_sha256": True, "manifested_files": len(hashes)}))


if __name__ == "__main__":
    main()
