"""Publish the source audit addendum for benchmark optimizer and stopping evidence."""

import argparse
from collections import Counter
from csv import DictReader
from pathlib import Path
import re
from shutil import copy2
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from n_crash.benchmark_replay import read_benchmark_optimization
from n_crash.model_provenance import software_identity
from n_crash.sequence_models import HMM, NEURAL_MODELS
from scripts.v4_audit import ROOT, checks, digest, git, info, markdown, tests, write_csv, write_json


PRIOR = "N_CRASH_V4_SEQUENCE_REPLAY_AUDIT"
PRIOR_SHA256 = "6726a57b65fb85da59f8d44a710fa968f101003fe783cf15b6eb51ad73a8c345"
FILES = ("n_crash/optimizer_evidence.py", "n_crash/research_models.py", "n_crash/sequence_models.py",
         "n_crash/benchmark_replay.py", "n_crash/research.py", "tests/test_v4_optimizer_evidence.py")
MATRIX_ROWS = {"V4-26-001", "V4-26-007", "V4-26-008"}


def verify_fixture(path):
    report = info(path)
    fixture = path.with_name("optimizer.sqlite3")
    recorded = {key: report[key] for key in ("run_id", "record_sha256", "fitted_state_sha256", "models")}
    recomputed = read_benchmark_optimization(fixture, report["run_id"])
    if (not report["fixture_sha256_before"] == report["fixture_sha256_after"] == digest(fixture)
            or recomputed != recorded):
        raise ValueError(f"Optimizer evidence does not reconcile with its immutable archive: {path.name}")
    if "legacy" in report and read_benchmark_optimization(fixture, report["legacy"]["run_id"]) != report["legacy"]:
        raise ValueError("Archived legacy optimizer evidence did not reproduce.")
    return report


def publish(receipts, output, revision):
    revision = git("rev-parse", revision)
    if (git("diff", "--name-only", revision, "--", "n_crash", "tests", "main.py")
            or git("ls-files", "--others", "--exclude-standard", "--", "n_crash", "tests")):
        raise ValueError("Application and test files must match the audited source checkpoint.")
    prior = ROOT / PRIOR
    previous_archive = prior.with_suffix(".zip")
    matrix = prior / "REQUIREMENT_TRACEABILITY_MATRIX.csv"
    previous = prior / "evidence/python-regression.json"
    if digest(previous_archive) != PRIOR_SHA256:
        raise ValueError("The prior sequence audit checksum has changed.")
    with ZipFile(previous_archive) as bundle:
        for path in (matrix, previous):
            if bundle.read(path.relative_to(prior).as_posix()) != path.read_bytes():
                raise ValueError("The previous audit directory differs from its frozen ZIP.")
    regression = checks(tests(receipts / "regression.xml"), info(previous)["cases"])
    focused = tests(receipts / "focused.xml")
    node = (receipts / "node.log").read_text(encoding="utf-8-sig")
    if (regression["results"] != {"passed": 305} or regression["baseline_preserved"] != 303
            or len(focused) != 30 or any(row["status"] != "passed" for row in focused.values())
            or not re.search(r"\bpass 4\s", node) or not re.search(r"\bfail 0\s", node)):
        raise ValueError("The focused or browser-enabled regression is incomplete.")
    optimizer_path, = (receipts / "fixtures").glob("*/optimizer-replay.json")
    limits_path, = (receipts / "fixtures").glob("*/iteration-limits.json")
    optimizer = verify_fixture(optimizer_path)
    limits = verify_fixture(limits_path)["models"]
    models = optimizer["models"]
    if (len(models) != 8 or any(item["status"] != "verified" for item in models.values())
            or any(item["status"] != "legacy_partial" for item in optimizer["legacy"]["models"].values())
            or models[HMM]["stopping"]["status"] != "tolerance_met"
            or models["Logistic regression"]["stopping"]["status"] != "completed_without_convergence_warning"
            or any(models[name]["stopping"]["status"] != "fixed_epoch_budget"
                   or models[name]["stopping"]["convergence_tested"] for name in NEURAL_MODELS)
            or limits[HMM]["stopping"]["status"] != "iteration_limit"
            or limits["Logistic regression"]["stopping"]["status"] != "iteration_limit"
            or not limits["Logistic regression"]["stopping"]["convergence_warnings"]):
        raise ValueError("The benchmark convergence or fixed-budget controls are incomplete.")
    preservation = info(receipts / "preservation.json")
    rounds = preservation["tables"]["rounds"]
    if (preservation["schema_version"] != 13 or preservation["integrity"] != ["ok"] or not preservation["foreign_key_check"]
            or rounds["same_completed_evidence"] != rounds["preflight_completed"]
            or any(table["preserved"] != table["preflight"] for table in preservation["tables"].values())):
        raise ValueError("Production preservation differs from the preflight records.")
    desktop = info(receipts / "source-desktop/desktop.json")
    if (len(set(desktop["checks"])) != 65 or len(desktop["screenshots"]) != 15
            or desktop["build"]["origin"] != "source-tree" or desktop["build"]["revision"] != revision
            or desktop["build"]["source_sha256"] != software_identity()["source_sha256"]):
        raise ValueError("Source desktop acceptance differs from the audited code.")

    archive = output.with_suffix(".zip")
    if output.exists() or archive.exists():
        raise FileExistsError("Choose a new audit output path.")
    with TemporaryDirectory(dir=output.parent, prefix=".optimizer-evidence-audit-") as scratch:
        stage = Path(scratch) / output.name
        evidence = stage / "evidence"
        evidence.mkdir(parents=True)
        with matrix.open(encoding="utf-8-sig", newline="") as handle:
            reader = DictReader(handle)
            fields, rows = reader.fieldnames, list(reader)
        for row in rows:
            if row["id"] in MATRIX_ROWS:
                row["source_files"] += "; n_crash/optimizer_evidence.py; n_crash/research_models.py; n_crash/sequence_models.py"
                row["test_references"] += "; tests/test_v4_optimizer_evidence.py"
                row["verification_evidence"] += "; evidence/optimizer-replay.json; evidence/iteration-limits.json"
                row["known_limitations"] = ("Optimizer and stopping evidence verified for benchmark logistic regression, HMM and the "
                                            "four neural models. Broader model and search optimizer coverage remains partial. Older "
                                            "archives expose recorded fields only.")
        statuses = Counter(row["status"] for row in rows)
        if (statuses["Verified"], statuses["Partially implemented"], statuses["Blocked"]) != (776, 139, 3):
            raise ValueError("The audit matrix denominator or status counts have changed.")
        write_csv(stage / "REQUIREMENT_TRACEABILITY_MATRIX.csv", fields, rows)
        for path in (optimizer_path, limits_path, receipts / "focused.xml", receipts / "node.log", receipts / "preservation.json",
                     receipts / "source-desktop/desktop.json"):
            copy2(path, evidence / path.name)
        write_json(evidence / "python-regression.json", regression)
        write_json(evidence / "source-checkpoint.json", {"revision": revision, "files": {name: digest(ROOT / name) for name in FILES}})
        markdown(stage / "AUDIT_SUMMARY.md", "N_CRASH V4 benchmark optimizer and stopping evidence", f"""
Source checkpoint `{revision}` adds versioned, checksummed optimizer receipts to new benchmark fits.
The immutable reader verifies model settings and stopping observations against the saved fitted state and training scope.
The `--benchmark-optimization RUN_ID` CLI exposes the receipts and reports partial legacy evidence.

## V4-26-007 Numerical optimization settings

The fixtures reconciled logistic solver settings, the configured HMM initialization and priors, and the AdamW parameter
group, objective, device, seed, batch size and schedule for LSTM, GRU, Temporal Convolutional Network and Temporal
Transformer. Benchmark stacking, Platt calibration, walk-forward and negative-control logistic fits also record settings.

## V4-26-008 Convergence diagnostics

The logistic control observed a native warning and exactly one iteration under a one-iteration budget. The ordinary
fit recorded no convergence warnings. The HMM independently reproduced its likelihood history and demonstrated both
a real tolerance stop and a forced iteration-limit stop. Its legacy monitor flag can be true at the iteration limit.
The four neural estimators recorded four epochs, eight updates and each epoch loss on the fixture. Their fixed-budget
training carries an explicit convergence-test status of false.

Two disposable archives retained their original database hashes. The tests rejected contradictory receipts even when
the altered archive had valid checksums. Legacy probabilities reproduced unchanged. The read-only production capture
passed SQLite integrity and foreign-key checks and retained all verified preflight records.

The focused suite passed 30 tests. The browser-enabled source regression passed 305 Python tests, including all 303
from the prior audit. Four JavaScript tests and 65 source desktop checks passed. The two requirements retain a partial
status for project-wide coverage. The matrix records 776 of 918 applicable requirements verified (84.53%).
The preceding audit is `{PRIOR}.zip` with SHA-256 `{PRIOR_SHA256}`. This addendum verifies the changes from source.
""".strip())
        manifest = {file.relative_to(stage).as_posix(): digest(file) for file in sorted(stage.rglob("*")) if file.is_file()}
        write_json(stage / "FILE_SHA256.json", manifest)
        members = manifest.keys() | {"FILE_SHA256.json"}
        staged_archive = Path(scratch) / archive.name
        with ZipFile(staged_archive, "x", compression=ZIP_DEFLATED) as bundle:
            for name in sorted(members):
                bundle.write(stage / name, name)
        with ZipFile(staged_archive) as bundle:
            if bundle.testzip() or set(bundle.namelist()) != members or any(
                    bundle.read(name) != (stage / name).read_bytes() for name in members):
                raise ValueError("The audit ZIP differs from its staged files.")
        stage.rename(output)
        staged_archive.rename(archive)
    print(f"{archive.name} SHA-256 {digest(archive)}. Verified {len(members)} entries.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipts", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("revision")
    args = parser.parse_args()
    publish(args.receipts.resolve(strict=True), args.output.resolve(), args.revision)
