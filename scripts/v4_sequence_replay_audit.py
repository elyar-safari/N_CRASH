"""Publish the V4 archived benchmark sequence source audit addendum."""

import argparse
from collections import Counter
from csv import DictReader
from pathlib import Path
import re
from shutil import copy2
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from n_crash.model_provenance import software_identity
from n_crash.sequence_models import HMM, NEURAL_MODELS
from scripts.v4_audit import ROOT, checks, digest, git, info, markdown, tests, write_csv, write_json
from scripts.v4_benchmark_replay_audit import verify_fixture


PRIOR = "N_CRASH_V4_BENCHMARK_REPLAY_AUDIT"
PRIOR_SHA256 = "62265c789cddd87877cf70939a6ddfa4ff0d2ab80509575e7ee8a2ed630b01ee"
FILES = ("n_crash/benchmark_replay.py", "n_crash/sequence_models.py", "n_crash/sequence_replay.py", "tests/test_v4_sequence_replay.py")
MATRIX_ROWS = {"V4-26-001", "V4-26-002", "V4-26-004", "V4-26-013", "V4-26-015", "V4-26-016", "V4-26-018"}


def verify_sequence_fixtures(folder):
    names = ("hmm-replay.json", "neural-cpu-replay.json", "neural-cuda-replay.json", "capture-sequence-replay.json")
    paths = []
    for name in names:
        path, = folder.glob(f"*/{name}")
        paths.append(path)
    hmm, cpu, cuda, capture = (verify_fixture(path, database_name="sequence.sqlite3") for path in paths)
    if (hmm["model"] != HMM or len(hmm["probabilities"]) != 76 or hmm["max_absolute_difference"] != 0.
            or hmm["legacy_trace_available"] or hmm["reset_round_ids"] != ["known-356", "known-370"]
            or hmm["delayed_outcome_verified_at"] != "known-387"):
        raise ValueError("The exact HMM and causal boundary receipts are incomplete.")
    for expected, run in (("cpu", cpu), ("cuda", cuda)):
        models = run["models"]
        if (run["device"] != expected or len(models) != 10 or not {HMM, *NEURAL_MODELS} <= models.keys()
                or any(len(models[name]["probabilities"]) != 76 or models[name]["max_absolute_difference"] != 0.
                       for name in (HMM, *NEURAL_MODELS))):
            raise ValueError(f"The exact sequence fixture differs for {expected}.")
    if capture["model"] != "Temporal Transformer" or capture["device"] != "cpu" or capture["max_absolute_difference"] != 0.:
        raise ValueError("The captured-session CLI fixture differs from its archived Transformer trace.")
    maximum = max(item["max_absolute_difference"] for run in (cpu, cuda) for item in run["models"].values())
    return paths, maximum


def publish(receipts, output, revision):
    revision = git("rev-parse", revision)
    if (git("diff", "--name-only", revision, "--", "n_crash", "tests", "main.py")
            or git("ls-files", "--others", "--exclude-standard", "--", "n_crash", "tests")):
        raise ValueError("Application and tests must match the audited source checkpoint.")
    prior = ROOT / PRIOR
    previous_archive = prior.with_suffix(".zip")
    matrix = prior / "REQUIREMENT_TRACEABILITY_MATRIX.csv"
    previous = prior / "evidence/python-regression.json"
    if digest(previous_archive) != PRIOR_SHA256:
        raise ValueError("The prior benchmark replay audit checksum has changed.")
    with ZipFile(previous_archive) as bundle:
        for path in (matrix, previous):
            if bundle.read(path.relative_to(prior).as_posix()) != path.read_bytes():
                raise ValueError("The previous audit directory differs from its frozen ZIP.")
    regression = checks(tests(receipts / "regression.xml"), info(previous)["cases"])
    focused = tests(receipts / "focused.xml")
    node = (receipts / "node.log").read_text(encoding="utf-8-sig")
    if (regression["results"] != {"passed": 303} or regression["baseline_preserved"] != 299
            or len(focused) != 32 or any(item["status"] != "passed" for item in focused.values())
            or not re.search(r"\bpass 4\s", node) or not re.search(r"\bfail 0\s", node)):
        raise ValueError("Expected focused and full regression evidence is incomplete.")
    fixtures, maximum = verify_sequence_fixtures(receipts / "fixtures")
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
        raise ValueError("The source desktop acceptance differs from the audited code.")

    archive = output.with_suffix(".zip")
    if output.exists() or archive.exists():
        raise FileExistsError("Choose a new audit output path.")
    with TemporaryDirectory(dir=output.parent, prefix=".sequence-replay-audit-") as scratch:
        stage = Path(scratch) / output.name
        evidence = stage / "evidence"
        evidence.mkdir(parents=True)
        with matrix.open(encoding="utf-8-sig", newline="") as handle:
            reader = DictReader(handle)
            fields, rows = reader.fieldnames, list(reader)
        for row in rows:
            if row["id"] in MATRIX_ROWS:
                row["source_files"] += "; n_crash/sequence_replay.py"
                row["test_references"] += "; tests/test_v4_sequence_replay.py"
                row["verification_evidence"] += "; evidence/hmm-replay.json; evidence/neural-cpu-replay.json; evidence/neural-cuda-replay.json"
                if row["id"] in ("V4-26-001", "V4-26-016"):
                    row["known_limitations"] = ("Point, symbolic and benchmark logistic, tree, HMM and neural state restore. "
                                                "Archives may lack historical fitted state or per-round traces. Optimization "
                                                "and convergence receipt coverage remains partial.")
        statuses = Counter(row["status"] for row in rows)
        if (statuses["Verified"], statuses["Partially implemented"], statuses["Blocked"]) != (776, 139, 3):
            raise ValueError("The audit matrix denominators or statuses have changed.")
        write_csv(stage / "REQUIREMENT_TRACEABILITY_MATRIX.csv", fields, rows)
        for path in (*fixtures, receipts / "focused.xml", receipts / "node.log", receipts / "preservation.json",
                     receipts / "source-desktop/desktop.json"):
            copy2(path, evidence / path.name)
        write_json(evidence / "python-regression.json", regression)
        write_json(evidence / "source-checkpoint.json", {"revision": revision, "files": {name: digest(ROOT / name) for name in FILES}})
        markdown(stage / "AUDIT_SUMMARY.md", "N_CRASH V4 archived sequence replay audit", f"""
Source checkpoint `{revision}` restores benchmark HMM and neural sequence probabilities from archived fitted state.
The HMM reproduced all 76 holdout probabilities bit for bit. An independent forward filter checked a 60-second gap rule,
a session change and an outcome received at the exact scoring cutoff. The legacy-format fixture replayed the same
probabilities and reported the missing saved trace.

LSTM, GRU, Temporal Convolutional Network and Temporal Transformer reproduced the 76 saved probabilities on CPU and CUDA.
Replay reused archived feature preparation, padding, causal masking and scoring batches. The largest absolute difference
among derived ensemble and calibration traces was `{maximum:.17g}`. A fresh CLI process matched the archived CPU
Transformer trace after reconstructing the recorded capture. PyTorch is required for neural replay, and CUDA archives
require CUDA. The archived HMM filter uses NumPy for inference.

The three sequence fixtures and the recorded capture retained their database hashes. SQLite integrity and foreign-key
checks passed on the read-only production capture and all verified preflight records were present. The focused suite
passed 32 tests. The browser-enabled regression passed 303 Python tests, including the 299 from the previous audit.
Four JavaScript tests and 65 source desktop checks passed.

The matrix records 776 of 918 applicable requirements verified (84.53%), 139 partial and three blocked. The addendum
verifies the sequence changes from source. Its baseline is `{PRIOR}.zip` with SHA-256 `{PRIOR_SHA256}`. The preceding
Formula Comparison audit identifies the verified Windows executable.
""".strip())
        manifest = {file.relative_to(stage).as_posix(): digest(file) for file in sorted(stage.rglob("*")) if file.is_file()}
        write_json(stage / "FILE_SHA256.json", manifest)
        staged_archive = Path(scratch) / archive.name
        members = manifest.keys() | {"FILE_SHA256.json"}
        with ZipFile(staged_archive, "x", compression=ZIP_DEFLATED) as bundle:
            for name in sorted(members):
                bundle.write(stage / name, name)
        with ZipFile(staged_archive) as bundle:
            if bundle.testzip() or set(bundle.namelist()) != members or any(
                    bundle.read(name) != (stage / name).read_bytes() for name in members):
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
