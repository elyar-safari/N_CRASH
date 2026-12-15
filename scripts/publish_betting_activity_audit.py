"""Append Betting Activity evidence to a verified V4 engineering audit archive."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def manifest(archive, prefix):
    files = json.loads(archive.read(prefix + "FILE_SHA256.json"))
    names = [prefix + name for name in files] + [prefix + "FILE_SHA256.json"]
    if sorted(archive.namelist()) != sorted(names) or archive.testzip() is not None:
        raise ValueError("Archive members do not match the manifest or failed CRC verification.")
    for name, digest in files.items():
        if sha256(archive.read(prefix + name)).hexdigest() != digest:
            raise ValueError(f"Failed SHA-256 verification for {name}.")
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit", type=Path)
    parser.add_argument("previous_sha256")
    parser.add_argument("evidence", type=Path)
    parser.add_argument("backup", type=Path)
    parser.add_argument("receipt", type=Path)
    args = parser.parse_args()
    previous = args.audit.read_bytes()
    if sha256(previous).hexdigest() != args.previous_sha256:
        raise ValueError("The existing audit differs from the independently verified archive.")
    if args.receipt.exists() or args.backup.exists():
        raise ValueError("Choose unused backup and receipt locations.")
    prefix = args.audit.stem + "/"
    pending = args.audit.with_suffix(".zip.pending")
    root = Path(__file__).resolve().parents[1]
    extras = {"betting-activity/" + path.relative_to(args.evidence).as_posix(): path
              for path in args.evidence.rglob("*") if path.is_file()}
    if not extras or any(path.suffix.lower() not in {".json", ".md", ".csv", ".png", ".txt"}
                         for path in extras.values()):
        raise ValueError("Supply the Betting Activity audit evidence directory.")
    ledger = "V4_BETTING_ACTIVITY_REQUIREMENT_LEDGER.csv"
    extras[ledger] = root / ledger
    for name in ("V4_PROGRESS.md", "V4_ENGINEERING_INTERIM_AUDIT.md"):
        extras[name] = root / name
    with ZipFile(args.audit) as source:
        old_files = manifest(source, prefix)
        if any(name.startswith("betting-activity/") for name in old_files):
            raise ValueError("The existing archive already contains a Betting Activity appendix.")
        summary = source.read(prefix + "EXECUTIVE_SUMMARY.md") + (
            b"\n\n## Betting Activity engineering phase\n\n"
            b"See [the appendix](betting-activity/RELEASE_VERIFICATION.md) and its "
            b"[separate requirement ledger](V4_BETTING_ACTIVITY_REQUIREMENT_LEDGER.csv). "
            b"The original exact release evidence and its coverage denominator are retained.\n")
        additions = {name: path.read_bytes() for name, path in extras.items()}
        additions["EXECUTIVE_SUMMARY.md"] = summary
        new_files = {**old_files, **{name: sha256(data).hexdigest() for name, data in additions.items()}}
        with ZipFile(pending, "x", compression=ZIP_DEFLATED, compresslevel=6) as target:
            for name in sorted(new_files):
                data = additions[name] if name in additions else source.read(prefix + name)
                target.writestr(prefix + name, data)
            target.writestr(prefix + "FILE_SHA256.json", json.dumps(new_files, indent=2, sort_keys=True) + "\n")
    with ZipFile(pending) as updated:
        if manifest(updated, prefix) != new_files:
            raise ValueError("The expanded audit failed verification.")
    with args.backup.open("xb") as stream:
        stream.write(previous)
    if args.backup.read_bytes() != previous or args.audit.read_bytes() != previous:
        raise ValueError("The previous archive changed or its preserved copy did not verify.")
    verified_sha256 = sha256(pending.read_bytes()).hexdigest()
    os.replace(pending, args.audit)
    if sha256(args.audit.read_bytes()).hexdigest() != verified_sha256:
        raise ValueError("The published audit differs from the verified pending archive.")
    receipt = {"archive": args.audit.name, "sha256": verified_sha256, "previous_sha256": args.previous_sha256,
               "manifested_files": len(new_files), "verified_crc_and_sha256": True}
    with args.receipt.open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2)


if __name__ == "__main__":
    main()
