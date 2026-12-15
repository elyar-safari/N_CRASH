"""Publish the immutable symbolic replay source audit addendum."""

import argparse
from collections import Counter
from csv import DictReader
from hashlib import sha256
from pathlib import Path
import re
from shutil import copy2
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from n_crash.model_provenance import software_identity
from scripts.v4_audit import ROOT, checks, digest, git, info, markdown, tests, write_csv, write_json


PRIOR = "N_CRASH_V4_COMPARISON_AUDIT"
PRIOR_SHA256 = "8483cb3156b4a205c8db2ab3c0ade838624ce140456aaf373e9348d58f20b286"
SOURCE_FILES = ("n_crash/fitted_replay.py", "n_crash/formula_expression.py", "n_crash/formula_lab.py",
                "n_crash/formula_library.py", "tests/test_v4_symbolic_replay.py")
UPDATED_ROWS = {"V4-26-001", "V4-26-002", "V4-26-009", "V4-26-016", "V4-26-018", "V4-26-019"}


def validate_evidence(receipts, baseline, revision):
    regression = checks(tests(receipts / "regression.xml"), baseline)
    focused = tests(receipts / "focused.xml")
    node = (receipts / "node.log").read_text(encoding="utf-8-sig")
    if (regression["baseline_preserved"] != 284 or regression["results"] != {"passed": 294}
            or len(focused) != 57 or any(item["status"] != "passed" for item in focused.values())
            or not re.search(r"\bpass 4\s", node) or not re.search(r"\bfail 0\s", node)):
        raise ValueError("The focused or full regression evidence is incomplete.")
    fixture, = (receipts / "focused-fixtures").glob("*/symbolic-replay.json")
    replay = info(fixture)
    candidates = {row["operator"]: row for row in replay["candidates"]}
    native, adapter = candidates["log"], candidates["gp_log"]
    if (len(replay["holdout_round_ids"]) != 126 or replay["fixture_sha256_before"] != replay["fixture_sha256_after"]
            or replay["fixture_sha256_before"] != digest(fixture.with_name("symbolic.sqlite3"))
            or native["protected_round_ids"] != ["known-584"] or "known-584" not in native["floored_round_ids"]
            or adapter["protected_round_ids"] or (native["legacy_protected_rows"], adapter["legacy_protected_rows"]) != (1, 0)
            or any(item["archived_trace_sha256"] != item["reconstructed_trace_sha256"] for item in candidates.values())):
        raise ValueError("The immutable symbolic fixture failed its evidence checks.")
    preservation = info(receipts / "preservation.json")
    rounds = preservation["tables"]["rounds"]
    if (preservation["schema_version"] != 13 or preservation["integrity"] != ["ok"] or not preservation["foreign_key_check"]
            or rounds["same_completed_evidence"] != rounds["preflight_completed"]
            or any(table["preserved"] != table["preflight"] for table in preservation["tables"].values())):
        raise ValueError("Production history differs from the preflight snapshot.")
    desktop = info(receipts / "source-desktop/desktop.json")
    if (len(set(desktop["checks"])) != 65 or len(desktop["screenshots"]) != 15
            or desktop["build"]["origin"] != "source-tree"
            or desktop["build"]["revision"] != revision
            or desktop["build"]["source_sha256"] != software_identity()["source_sha256"]):
        raise ValueError("Source desktop acceptance does not match the audited code.")
    return regression, fixture


def publish(receipts, output, revision):
    prior_folder = ROOT / PRIOR
    matrix = prior_folder / "REQUIREMENT_TRACEABILITY_MATRIX.csv"
    previous = prior_folder / "evidence/python-regression.json"
    prior_zip = prior_folder.with_suffix(".zip")
    if digest(prior_zip) != PRIOR_SHA256:
        raise ValueError("The previous comparison audit checksum has changed.")
    with ZipFile(prior_zip) as bundle:
        for path in (matrix, previous):
            if bundle.read(path.relative_to(prior_folder).as_posix()) != path.read_bytes():
                raise ValueError("The previous audit folder differs from its frozen ZIP.")
    revision = git("rev-parse", revision)
    if (git("diff", "--name-only", revision, "--", "n_crash", "tests", "main.py")
            or git("ls-files", "--others", "--exclude-standard", "--", "n_crash", "tests")):
        raise ValueError("The audited application and test files must match the source checkpoint.")
    regression, fixture = validate_evidence(receipts, info(previous)["cases"], revision)
    archive = output.with_suffix(".zip")
    if output.exists() or archive.exists():
        raise FileExistsError("Choose a new audit output path.")
    with TemporaryDirectory(dir=output.parent, prefix=".symbolic-audit-") as scratch:
        stage = Path(scratch) / output.name
        evidence = stage / "evidence"
        evidence.mkdir(parents=True)
        with matrix.open(encoding="utf-8-sig", newline="") as handle:
            reader = DictReader(handle)
            fields, rows = reader.fieldnames, list(reader)
        for row in rows:
            if row["id"] in UPDATED_ROWS:
                row["source_files"] += "; n_crash/fitted_replay.py" if "fitted_replay.py" not in row["source_files"] else ""
                row["test_references"] += "; tests/test_v4_symbolic_replay.py"
                row["verification_evidence"] += "; evidence/symbolic-replay.json"
                if row["id"] in ("V4-26-001", "V4-26-016"):
                    row["known_limitations"] = ("Registered and versioned symbolic point states restore. Optional benchmark "
                                                "estimators and unrecorded legacy state remain pending.")
        statuses = Counter(row["status"] for row in rows)
        if (statuses["Verified"], statuses["Partially implemented"], statuses["Blocked"]) != (776, 139, 3):
            raise ValueError("Unexpected audit matrix denominators or status changes.")
        write_csv(stage / "REQUIREMENT_TRACEABILITY_MATRIX.csv", fields, rows)
        for path in (fixture, receipts / "focused.xml", receipts / "node.log", receipts / "preservation.json",
                     receipts / "source-desktop/desktop.json"):
            copy2(path, evidence / path.name)
        write_json(evidence / "python-regression.json", regression)
        write_json(evidence / "source-checkpoint.json", {"revision": revision,
                    "files": {path: digest(ROOT / path) for path in SOURCE_FILES}})
        markdown(stage / "AUDIT_SUMMARY.md", "N_CRASH V4 archived symbolic replay audit", f"""
The source checkpoint `{revision}` reconstructs versioned symbolic programs from their stored tree,
affine coefficients, feature order and median fill. The restored native and gplearn-style formulas matched every archived
raw output, floored estimate and recorded protection flag across a 126-round synthetic holdout. Independent calculations
confirmed the planted native guard and floor. The gplearn-style zero used its archived fallback behavior.

New symbolic holdouts store a flag for each scored round. Older symbolic archives retain aggregate guard counts.
The legacy-format fixture reproduced those counts using its original probe inputs. The fixture bytes stayed identical
through replay. Individual legacy flag positions could be independently compared only when recorded.

The focused suite passed 57 tests. Full browser-enabled regression passed 294 Python tests, including all 284 from the
previous audit, and four JavaScript tests passed. Source desktop acceptance passed 65 checks. The production capture
passed SQLite integrity and foreign-key checks and retained all verified preflight records.

The requirement matrix retains 776 of 918 applicable requirements (84.53%) verified, 139 partial and three blocked.
The addendum augments fitted-state evidence for existing requirements. Optional benchmark state restoration remains pending.
The prior Windows executable verification remains associated with `{PRIOR}.zip` (SHA-256 `{PRIOR_SHA256}`).
This addendum verifies the symbolic change from source.
""".strip())
        indexed = {file.relative_to(stage).as_posix(): digest(file) for file in sorted(stage.rglob("*")) if file.is_file()}
        write_json(stage / "FILE_SHA256.json", indexed)
        indexed["FILE_SHA256.json"] = digest(stage / "FILE_SHA256.json")
        staged_zip = Path(scratch) / archive.name
        with ZipFile(staged_zip, "x", compression=ZIP_DEFLATED) as bundle:
            for name in sorted(indexed):
                bundle.write(stage / name, name)
        with ZipFile(staged_zip) as bundle:
            if bundle.testzip() or set(bundle.namelist()) != set(indexed) or any(
                    sha256(bundle.read(name)).hexdigest() != expected for name, expected in indexed.items()):
                raise ValueError("The new audit ZIP differs from the receipt index.")
        stage.rename(output)
        staged_zip.rename(archive)
    print(f"{archive.name} SHA-256 {digest(archive)}. Verified {len(indexed)} entries.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipts", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("revision")
    args = parser.parse_args()
    publish(args.receipts.resolve(strict=True), args.output.resolve(), args.revision)
