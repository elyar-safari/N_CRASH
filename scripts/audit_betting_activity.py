"""Publish aggregate betting evidence from an existing read-only SQLite snapshot."""

import argparse
from contextlib import closing
from hashlib import file_digest
import json
from pathlib import Path
from time import perf_counter

from n_crash.betting_activity import activity_report
from n_crash.storage import connect


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def verify(path):
    with closing(connect(path, read_only=True)) as db:
        return {"schema_version": db.execute("PRAGMA user_version").fetchone()[0],
                "integrity": [item[0] for item in db.execute("PRAGMA integrity_check")],
                "foreign_key_violations": len(db.execute("PRAGMA foreign_key_check").fetchall())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cutoff")
    parser.add_argument("--research", type=Path, help="Also verify the accompanying immutable V4 research backup.")
    args = parser.parse_args()
    paths = {"capture": args.capture}
    if args.research is not None:
        paths["research"] = args.research
    before = {name: digest(path) for name, path in paths.items()}
    started = perf_counter()
    report = activity_report(args.capture, args.cutoff)
    elapsed = perf_counter() - started
    report.pop("evidence_sample")
    preservation = {name: {**verify(path), "sha256_before": before[name], "sha256_after": digest(path)}
                    for name, path in paths.items()}
    for result in preservation.values():
        if result["integrity"] != ["ok"] or result["foreign_key_violations"] or result["sha256_before"] != result["sha256_after"]:
            raise RuntimeError("The SQLite snapshot failed the preservation check.")
    result = {"aggregate_report": report, "elapsed_seconds": elapsed, "preservation": preservation}
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, allow_nan=False, indent=2)


if __name__ == "__main__":
    main()
