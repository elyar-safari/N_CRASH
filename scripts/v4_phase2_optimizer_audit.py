"""Publish and verify the scoped Phase 2 optimizer audit addendum."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re
from shutil import copy2
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from n_crash.phase2_optimizer import read_phase2_optimization
from scripts.v4_audit import ROOT, checks, digest, git, info, markdown, tests, write_csv, write_json


NAME = "N_CRASH_V4_PHASE2_OPTIMIZER_AUDIT"
PREVIOUS = "N_CRASH_V4_REQUIREMENT_CLOSURE_AUDIT.zip"
PREVIOUS_SHA = "2e224d883c1434517809ffa650c833026ca814b1569b19d4a6a579ea7b2038bc"
TAG = "v4-phase2-optimizer-source-20261130"
LEDGER = "REQUIREMENT_CLOSURE_LEDGER.csv"
MATRIX = "REQUIREMENT_TRACEABILITY_MATRIX.csv"
SCOPES = {
    "V4-26-001": (
        "Phase 2 final logistic and adversarial Extra Trees fits and nested folds now have scoped archive verification.",
        "Complete fitted-state provenance and independent replay for the remaining Formula Laboratory, calendar and other fitting families."),
    "V4-26-007": (
        "Phase 2 verifies direct and fold logistic settings, Extra Trees settings and training scope, and both search backends.",
        "Capture the remaining Formula Laboratory and other project-wide solver configurations and verify each immutable fitted state."),
    "V4-26-008": (
        "Phase 2 distinguishes normal candidate-budget completion, the time limit, a logistic iteration limit and nested-search cancellation.",
        "Verify stopping evidence for the remaining symbolic, calendar and other fitting and search families."),
}
SOURCE = ("n_crash/phase2.py", "n_crash/phase2_models.py", "n_crash/phase2_optimizer.py",
          "n_crash/model_provenance.py", "tests/test_v4_phase2_optimization.py")


def baseline():
    archive = ROOT / PREVIOUS
    if digest(archive) != PREVIOUS_SHA:
        raise ValueError("The prior requirement-closure audit checksum changed.")
    with ZipFile(archive) as bundle:
        matrix, ledger = (list(csv.DictReader(StringIO(bundle.read(name).decode("utf-8-sig"))))
                          for name in (MATRIX, LEDGER))
        previous_tests = json.loads(bundle.read("evidence/python-regression.json"))
        previous_history = json.loads(bundle.read("evidence/preservation.json"))
        members = set(bundle.namelist())
    totals = Counter(row["status"] for row in matrix)
    if totals != {"Verified": 813, "Partially implemented": 102, "Blocked": 3, "Deferred": 7, "Not applicable": 48}:
        raise ValueError("The previous matrix differs from the audited baseline.")
    return matrix, ledger, previous_tests, previous_history, members


def verify_fixtures(receipts):
    fixtures = {}
    for path in (receipts / "fixtures-final").glob("*/phase2-optimizer-evidence.json"):
        data = info(path)
        mode = data["mode"]
        archive = path.with_name("phase2.sqlite3")
        recorded = data["optimizers"]
        if (mode in fixtures or digest(archive) != data["fixture_sha256_before"]
                or read_phase2_optimization(archive, recorded["run_id"]) != recorded):
            raise ValueError(f"Phase 2 fixture {mode} did not match its receipt.")
        legacy = data["legacy"]
        if legacy and read_phase2_optimization(archive, legacy["run_id"]) != legacy:
            raise ValueError("Legacy Phase 2 evidence failed read-only verification.")
        if digest(archive) != data["fixture_sha256_after"]:
            raise ValueError("Reading the Phase 2 fixture changed its file digest.")
        fixtures[mode] = (path, data)
    if set(fixtures) != {"bounded", "optuna", "budget_exhausted", "cancelled"}:
        raise ValueError("The four Phase 2 terminal cases are required.")
    for mode in ("bounded", "optuna"):
        data = fixtures[mode][1]
        check = data["optimizers"]
        if (check["search"]["settings"]["optimizer"] != mode or check["search"]["stopping"]["status"] != "completed"
                or check["classifier"]["stopping"]["status"] != "completed_without_convergence_warning"
                or check["adversarial_forest"]["stopping"]["rounds_completed"] != 48
                or check["adversarial_forest"]["stopping"]["status"] != "fixed_round_budget"
                or check["adversarial_forest"]["stopping"]["objective_history_available"]
                or data["legacy"]["search"]["status"] != "legacy_partial"
                or any(value > 1e-12 for value in data["independent_replay"].values())):
            raise ValueError(f"The {mode} search or fit replay evidence is incomplete.")
    budget = fixtures["budget_exhausted"][1]["optimizers"]
    budget_stopping = budget["search"]["stopping"]
    cancelled = fixtures["cancelled"][1]["optimizers"]
    cancellation = cancelled["search"]["stopping"]
    interrupted = cancellation["scopes"]["inner_1"]
    if (budget_stopping["status"] != "time_limit" or budget_stopping["scopes"]["inner_1"]["trials_completed"] != 1
            or budget_stopping["scopes"]["final_training_search"]["trials_completed"]
            or budget["classifier"]["stopping"]["iterations"] != [1]
            or not budget["classifier"]["stopping"]["convergence_warnings"]
            or cancelled["run_status"] != "cancelled" or "classifier" in cancelled
            or cancellation["cancelled_at"] != "inner_1" or interrupted["trials_completed"] != 1
            or interrupted["interrupted_trial"]["folds_completed"] != 1):
        raise ValueError("The time-limit, iteration-limit or cancellation controls are incomplete.")
    return fixtures


def updated_matrix(matrix, ledger, previous_members):
    source = "; ".join(SOURCE[:-1])
    proof = "OPTIMIZER_COVERAGE_REPORT.md; evidence/focused.xml"
    for row in matrix:
        paths = [value for value in row["verification_evidence"].split("; ") if value]
        if not set(paths) <= previous_members:
            raise ValueError(f"Earlier requirement evidence is missing for {row['id']}.")
        row["verification_evidence"] = "; ".join(f"{PREVIOUS}!/{value}" for value in paths)
        if row["id"] in SCOPES:
            observed, remaining = SCOPES[row["id"]]
            row["source_files"] += "; " + source
            row["test_references"] += "; " + SOURCE[-1]
            row["verification_evidence"] += "; " + proof
            row["known_limitations"] = f"{observed} {remaining}"
    for row in ledger:
        if row["id"] not in SCOPES:
            continue
        observed, remaining = SCOPES[row["id"]]
        row["missing_functionality"] = remaining
        row["missing_evidence"] = "Independent evidence remains open for fitting and search paths outside the verified scope."
        row["relevant_source"] += "; " + source
        row["existing_implementation_and_evidence"] += f"; {NAME}.zip!/OPTIMIZER_COVERAGE_REPORT.md"
        row["implementation_change"] = remaining
        row["required_tests"] += f"; {SOURCE[-1]}"
        row["acceptance_criteria"] = remaining
        row["closure_evidence"] = observed + " Project-wide status remains partial."


def publish(receipts, output):
    revision = git("rev-parse", TAG)
    if git("diff", "--name-only", revision, "--", *SOURCE):
        raise ValueError("Application or tests differ from the scoped source checkpoint.")
    matrix, ledger, previous_tests, previous_history, previous_members = baseline()
    regression = checks(tests(receipts / "regression.xml"), previous_tests["cases"])
    focused = tests(receipts / "focused.xml")
    node = (receipts / "node.log").read_text(encoding="utf-8-sig")
    if (regression["results"] != {"passed": 323} or regression["baseline_preserved"] != 319 or len(focused) != 4
            or any(row["status"] != "passed" for row in focused.values())
            or not re.search(r"\bpass 4\s", node) or not re.search(r"\bfail 0\s", node)):
        raise ValueError("Focused, full or JavaScript regression evidence is incomplete.")
    fixtures = verify_fixtures(receipts)
    history_path = receipts / "preservation-after-regression.json"
    history = info(history_path)
    if (history["schema_version"] != 13 or history["integrity"] != ["ok"] or not history["foreign_key_check"]
            or history["preflight_sha256"] != previous_history["preflight_sha256"]
            or any(row["preflight"] != row["preserved"] for row in history["tables"].values())
            or history["tables"]["rounds"]["preflight_completed"] != history["tables"]["rounds"]["same_completed_evidence"]):
        raise ValueError("The read-only preservation check differs from the verified preflight archive.")
    updated_matrix(matrix, ledger, previous_members)
    target = output.with_suffix(".zip")
    if output.exists() or target.exists():
        raise FileExistsError("Choose an unpublished audit destination.")
    with TemporaryDirectory(dir=output.parent, prefix=".phase2-audit-") as scratch:
        stage = Path(scratch) / output.name
        evidence = stage / "evidence"
        evidence.mkdir(parents=True)
        write_csv(stage / MATRIX, list(matrix[0]), matrix)
        write_csv(stage / LEDGER, list(ledger[0]), ledger)
        write_json(stage / "PREVIOUS_AUDIT.json", {"archive": PREVIOUS, "sha256": PREVIOUS_SHA})
        write_json(stage / "SOURCE_CHECKPOINT.json", {"revision": revision, "files": {name: digest(ROOT / name) for name in SOURCE}})
        write_json(evidence / "python-regression.json", regression)
        for mode, (path, _) in fixtures.items():
            copy2(path, evidence / f"{mode}.json")
        for name in ("focused.xml", "node.log"):
            copy2(receipts / name, evidence / name)
        copy2(history_path, evidence / "preservation.json")
        markdown(stage / "OPTIMIZER_COVERAGE_REPORT.md", "Phase 2 optimizer and stopping evidence", """
The logistic receipt records effective scikit-learn settings, observed iteration counts and warning text for the
final classifier, feature-study fits and nested/outer folds. The original prediction artifact retains its identity
and scoring path. The adversarial Extra Trees receipt binds the configured seed and full tree budget to the fitted
tree count and training cohort. The estimator exposes no iteration-style objective history for that fixed tree budget.

The search receipt records the selected backend and its settings, candidate cap, time limit, patience, completed Brier
objectives and stage stopping reasons. Deadline exhaustion was injected after one completed candidate. The final
classifier ran with a forced one-iteration limit on the same disposable run and archived the native warning.
Cancellation during a fold preserved one completed trial and one interrupted fold count. The append-only cancellation
record carries the search evidence and has no final prediction artifact.

The archive reader verifies checksums, receipt consistency, chronological fold boundaries and fitted settings.
The controls also tested checksummed contradictions, legacy missing evidence, unchanged fixture digests, and independent
replay of the final classifier probabilities and the 48-tree diagnostic AUC.

[Bounded search](evidence/bounded.json) · [Optuna search](evidence/optuna.json) ·
[Budget exhaustion](evidence/budget_exhausted.json) · [Cancellation](evidence/cancelled.json)
""".strip())
        markdown(stage / "AUDIT_SUMMARY.md", "N_CRASH V4 Phase 2 optimizer audit", f"""
Source checkpoint `{revision}` verifies Phase 2 from source. The previously audited Windows executable remains
identified by the pinned prior release audit.

All 323 Python cases passed, including the previous 319 cases. Four JavaScript cases and four focused immutable fixtures
passed. The read-only production check preserved all baseline records and passed SQLite integrity and foreign keys.
V4-26-001, V4-26-007 and V4-26-008 retain partial status for project-wide coverage. The verified count remains 813/918.

[Closure ledger]({LEDGER}) · [Optimizer coverage](OPTIMIZER_COVERAGE_REPORT.md) ·
[Preservation](evidence/preservation.json) · [Prior audit fingerprint](PREVIOUS_AUDIT.json)
""".strip())
        copy2(ROOT / "V4_PROGRESS.md", stage / "V4_PROGRESS.md")
        manifest = {path.relative_to(stage).as_posix(): digest(path) for path in stage.rglob("*") if path.is_file()}
        write_json(stage / "FILE_SHA256.json", manifest)
        provisional = Path(scratch) / target.name
        with ZipFile(provisional, "x", ZIP_DEFLATED) as bundle:
            for name in sorted({*manifest, "FILE_SHA256.json"}):
                bundle.write(stage / name, name)
        with ZipFile(provisional) as bundle:
            if (bundle.testzip() is not None or set(bundle.namelist()) != {*manifest, "FILE_SHA256.json"}
                    or any(sha256(bundle.read(name)).hexdigest() != checksum for name, checksum in manifest.items())):
                raise ValueError("The Phase 2 audit ZIP failed integrity validation.")
        stage.rename(output)
        provisional.rename(target)
    print(f"{target.name} SHA-256 {digest(target)}. Verified {len(manifest) + 1} entries.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipts", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / NAME)
    args = parser.parse_args()
    publish(args.receipts.resolve(strict=True), args.output.resolve())
