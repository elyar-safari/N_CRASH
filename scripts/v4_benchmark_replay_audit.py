"""Publish the V4 archived benchmark replay source audit addendum."""

import argparse
from collections import Counter
from contextlib import closing
from csv import DictReader
import math
from pathlib import Path
import re
from shutil import copy2
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from n_crash.benchmark_replay import BOOSTERS, FORESTS, PROBABILITY_TOLERANCE
from n_crash.model_provenance import software_identity, state_digest
from n_crash.research import decode_run
from n_crash.storage import connect
from scripts.v4_audit import ROOT, checks, digest, git, info, markdown, tests, write_csv, write_json


PRIOR = "N_CRASH_V4_SYMBOLIC_AUDIT"
PRIOR_SHA256 = "363b39b6986e29b819c7bc6022a0e67a0cb628e8c297388f5cf35b03fb120fc4"
FILES = ("n_crash/benchmark_replay.py", "n_crash/research.py", "n_crash/research_models.py", "tests/test_v4_benchmark_replay.py")
MATRIX_ROWS = {"V4-26-001", "V4-26-002", "V4-26-004", "V4-26-013", "V4-26-015", "V4-26-016", "V4-26-018"}


def verify_fixture(path, *, database_name="benchmark.sqlite3"):
    receipt = info(path)
    database = path.with_name(database_name)
    if not receipt["fixture_sha256_before"] == receipt["fixture_sha256_after"] == digest(database):
        raise ValueError(f"The immutable fixture differs from the recorded digest: {path.name}")
    with closing(connect(database, read_only=True)) as db:
        row = db.execute("SELECT * FROM research_runs WHERE id=?", (receipt["run_id"],)).fetchone()
        archive = decode_run(row)
    if archive is None or row["digest"] != receipt["record_sha256"]:
        raise ValueError(f"The benchmark record differs from the replay receipt: {path.name}")
    archived = archive["holdout_replay"]
    models = receipt["models"] if "models" in receipt else {receipt["model"]: receipt}
    for name, replay in models.items():
        original = archived["probabilities"][name]
        replayed = replay["probabilities"]
        if (replay["round_ids"] != archived["round_ids"] or replay["cohort_sha256"] != archived["cohort_sha256"]
                or replay["state_sha256"] != state_digest(archive["fitted_models"][name])
                or len(replayed) != len(original) or not all(math.isfinite(value) for value in replayed)
                or not replay["archive_trace_verified"]):
            raise ValueError(f"Invalid benchmark holdout identity or output: {name}")
        maximum = max(abs(a - b) for a, b in zip(original, replayed, strict=True))
        if maximum != replay["max_absolute_difference"] or maximum > PROBABILITY_TOLERANCE:
            raise ValueError(f"The saved benchmark probabilities did not reproduce: {name}")
    return receipt


def publish(receipts, output, revision):
    prior = ROOT / PRIOR
    prior_zip = prior.with_suffix(".zip")
    matrix = prior / "REQUIREMENT_TRACEABILITY_MATRIX.csv"
    previous = prior / "evidence/python-regression.json"
    if digest(prior_zip) != PRIOR_SHA256:
        raise ValueError("The preceding symbolic audit checksum has changed.")
    with ZipFile(prior_zip) as bundle:
        for path in (matrix, previous):
            if bundle.read(path.relative_to(prior).as_posix()) != path.read_bytes():
                raise ValueError("The previous audit directory differs from its frozen ZIP.")
    revision = git("rev-parse", revision)
    if (git("diff", "--name-only", revision, "--", "n_crash", "tests", "main.py")
            or git("ls-files", "--others", "--exclude-standard", "--", "n_crash", "tests")):
        raise ValueError("Application and test files must match the audited source checkpoint.")
    regression = checks(tests(receipts / "regression.xml"), info(previous)["cases"])
    focus = tests(receipts / "focused.xml")
    node = (receipts / "node.log").read_text(encoding="utf-8-sig")
    if (regression["results"] != {"passed": 299} or regression["baseline_preserved"] != 294
            or len(focus) != 24 or any(item["status"] != "passed" for item in focus.values())
            or not re.search(r"\bpass 4\s", node) or not re.search(r"\bfail 0\s", node)):
        raise ValueError("Expected focused and full regression evidence is incomplete.")
    fixtures = []
    for name in ("logistic-replay.json", "tree-replay.json", "capture-replay.json"):
        fixture, = (receipts / "fixtures").glob(f"*/{name}")
        fixtures.append(fixture)
    logistic, trees, capture = (verify_fixture(path) for path in fixtures)
    if (logistic["holdout_rounds"] != 76 or logistic["legacy_trace_available"]
            or set(logistic["models"]) != {"Logistic regression", "Platt calibration", "Isotonic calibration"}
            or any(item["max_absolute_difference"] != 0 for item in logistic["models"].values())
            or trees["holdout_rounds"] != 76 or trees["unavailable_optional_models"]
            or not {*FORESTS, *BOOSTERS} <= trees["models"].keys()
            or capture["source_cohort_rounds"] != 381 or capture["recorded_session"] != 2
            or capture["max_absolute_difference"] != 0):
        raise ValueError("The logistic, ensemble or captured-session evidence is incomplete.")
    tree_error = max(item["max_absolute_difference"] for item in trees["models"].values())

    preservation = info(receipts / "preservation.json")
    rounds = preservation["tables"]["rounds"]
    if (preservation["schema_version"] != 13 or preservation["integrity"] != ["ok"] or not preservation["foreign_key_check"]
            or rounds["same_completed_evidence"] != rounds["preflight_completed"]
            or any(table["preserved"] != table["preflight"] for table in preservation["tables"].values())):
        raise ValueError("Production preservation evidence differs from the preflight records.")
    desktop = info(receipts / "source-desktop/desktop.json")
    if (len(set(desktop["checks"])) != 65 or len(desktop["screenshots"]) != 15
            or desktop["build"]["origin"] != "source-tree" or desktop["build"]["revision"] != revision
            or desktop["build"]["source_sha256"] != software_identity()["source_sha256"]):
        raise ValueError("Source desktop acceptance differs from the audited code.")

    archive = output.with_suffix(".zip")
    if output.exists() or archive.exists():
        raise FileExistsError("Choose a new audit output path.")
    with TemporaryDirectory(dir=output.parent, prefix=".benchmark-replay-audit-") as scratch:
        stage = Path(scratch) / output.name
        evidence = stage / "evidence"
        evidence.mkdir(parents=True)
        with matrix.open(encoding="utf-8-sig", newline="") as handle:
            reader = DictReader(handle)
            fields, rows = reader.fieldnames, list(reader)
        for row in rows:
            if row["id"] in MATRIX_ROWS:
                row["source_files"] += "; n_crash/benchmark_replay.py"
                row["test_references"] += "; tests/test_v4_benchmark_replay.py"
                row["verification_evidence"] += "; evidence/logistic-replay.json; evidence/tree-replay.json"
                if row["id"] in ("V4-26-001", "V4-26-016"):
                    row["known_limitations"] = ("Registered point, symbolic and benchmark logistic/tree state restore. "
                                                "Sequence models and unrecorded legacy state remain pending.")
        statuses = Counter(row["status"] for row in rows)
        if (statuses["Verified"], statuses["Partially implemented"], statuses["Blocked"]) != (776, 139, 3):
            raise ValueError("The audit matrix denominators or statuses have changed.")
        write_csv(stage / "REQUIREMENT_TRACEABILITY_MATRIX.csv", fields, rows)
        for path in (*fixtures, receipts / "focused.xml", receipts / "node.log", receipts / "preservation.json",
                     receipts / "source-desktop/desktop.json"):
            copy2(path, evidence / path.name)
        write_json(evidence / "python-regression.json", regression)
        write_json(evidence / "source-checkpoint.json", {"revision": revision, "files": {name: digest(ROOT / name) for name in FILES}})
        markdown(stage / "AUDIT_SUMMARY.md", "N_CRASH V4 archived benchmark replay audit", f"""
Source checkpoint `{revision}` restores archived benchmark logistic regression, imputation, scaling and calibration state.
The 76-round fixture reproduced logistic regression, Platt and isotonic probabilities bit for bit. The same logistic
holdout also matched an independent estimator. The older fixture reproduced probabilities and reported the missing trace.

Random Forest, Extra Trees, CatBoost, LightGBM and XGBoost reproduced their 76-round holdout traces. The largest
absolute difference across trees, combination models and calibrators was `{tree_error:.17g}` against a verification
tolerance of `1e-12`. Optional boosters use their installed native runtimes.
The CLI replay used the archived recorded session, start and receipt cutoff to recover a 381-round source cohort.
All replayed fixture database hashes matched before and after. The production read-only preservation receipt passed
SQLite integrity and foreign-key checks and matched all verified preflight records.

The focused suite passed 24 tests. The browser-enabled source regression passed 299 Python tests, including the
294 from the prior audit. Four JavaScript tests and 65 source desktop checks passed. The matrix records 776 of 918
applicable requirements verified (84.53%), 139 partial and three blocked. Sequence-model restoration remains pending.
This addendum verifies the benchmark change from source. Its audit baseline is `{PRIOR}.zip`
with SHA-256 `{PRIOR_SHA256}`. The earlier Formula Comparison audit identifies the verified Windows executable.
""".strip())
        manifest = {file.relative_to(stage).as_posix(): digest(file) for file in sorted(stage.rglob("*")) if file.is_file()}
        write_json(stage / "FILE_SHA256.json", manifest)
        staged_archive = Path(scratch) / archive.name
        with ZipFile(staged_archive, "x", compression=ZIP_DEFLATED) as bundle:
            for name in sorted(manifest.keys() | {"FILE_SHA256.json"}):
                bundle.write(stage / name, name)
        with ZipFile(staged_archive) as bundle:
            if bundle.testzip() or set(bundle.namelist()) != manifest.keys() | {"FILE_SHA256.json"} or any(
                    bundle.read(name) != (stage / name).read_bytes() for name in bundle.namelist()):
                raise ValueError("The audit ZIP differs from its staged files.")
        stage.rename(output)
        staged_archive.rename(archive)
    print(f"{archive.name} SHA-256 {digest(archive)}. Verified {len(manifest) + 1} entries.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipts", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("revision")
    args = parser.parse_args()
    publish(args.receipts.resolve(strict=True), args.output.resolve(), args.revision)
