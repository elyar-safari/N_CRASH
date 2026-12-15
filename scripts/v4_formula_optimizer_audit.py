"""Publish the scoped Formula Laboratory optimizer evidence addendum."""

import argparse
from collections import Counter
from contextlib import closing
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re
from shutil import copy2
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from n_crash.fitted_replay import restore_candidate
from n_crash.research import decode_run
from n_crash.storage import connect
from scripts.v4_audit import ROOT, checks, digest, git, info, markdown, tests, write_csv, write_json
from scripts.v4_phase2_optimizer_audit import LEDGER, MATRIX, PREVIOUS as ROOT_AUDIT, PREVIOUS_SHA as ROOT_SHA
from scripts.v4_phase2_optimizer_audit import SCOPES as PHASE2_SCOPES


NAME = "N_CRASH_V4_FORMULA_LAB_OPTIMIZER_AUDIT"
PREVIOUS = "N_CRASH_V4_PHASE2_OPTIMIZER_AUDIT.zip"
PREVIOUS_SHA = "aad8323c9cd990f3e2757fd6b134ee15770d4acc946783e4bc796ab93484069a"
TAG = "v4-formula-lab-optimizer-source-20261130"
SOURCE = ("n_crash/formula_library.py", "n_crash/optimizer_evidence.py", "n_crash/fitted_replay.py",
          "n_crash/research_models.py", "tests/test_v4_formula_optimizer.py")
SCOPES = {
    "V4-26-001": (
        "Formula Laboratory Ridge, Bayesian Ridge, Huber and quantile fitted states replay the archived holdout outputs exactly.",
        "Complete fitted-state provenance and independent replay for the remaining symbolic, calendar and other fitting families."),
    "V4-26-007": (
        "The four Formula Laboratory estimators archive verified effective solver settings for full fits and expanding folds.",
        "Capture and verify the remaining symbolic-search, calendar-smoothing, switching and other solver configurations."),
    "V4-26-008": (
        "The fixtures distinguish a direct Ridge solution, Bayesian coefficient tolerance, ordinary Huber and quantile completion, "
        "Bayesian and Huber iteration limits and a native HiGHS limit without fitted state.",
        "Verify stopping evidence for the remaining symbolic, calendar and other fitting and search families."),
}


def read_baseline():
    members = {}
    for name, expected in ((PREVIOUS, PREVIOUS_SHA), (ROOT_AUDIT, ROOT_SHA)):
        archive = ROOT / name
        if digest(archive) != expected:
            raise ValueError(f"Earlier audit checksum changed for {name}.")
        with ZipFile(archive) as bundle:
            members[name] = set(bundle.namelist())
            if name == PREVIOUS:
                ledger_bytes = bundle.read(LEDGER)
                matrix, ledger = (list(csv.DictReader(StringIO(blob.decode("utf-8-sig"))))
                                  for blob in (bundle.read(MATRIX), ledger_bytes))
                previous_tests = json.loads(bundle.read("evidence/python-regression.json"))
                previous_history = json.loads(bundle.read("evidence/preservation.json"))
    if (ROOT / "V4_REQUIREMENT_CLOSURE_LEDGER.csv").read_bytes() != ledger_bytes:
        raise ValueError("The workspace ledger differs from the audited baseline.")
    return matrix, ledger, previous_tests, previous_history, members


def verified_fixture(path, expected):
    evidence = info(path)
    archive = path.with_name("formula.sqlite3")
    before = digest(archive)
    with closing(connect(archive, read_only=True)) as db:
        run = decode_run(db.execute("SELECT * FROM research_runs WHERE id=?", (evidence["run_id"],)).fetchone())
    states = {}
    for row in run["candidates"]:
        if row["id"] not in evidence["candidates"]:
            continue
        optimization = row["convergence"]["optimization"]
        if row.get("parameters") is not None:
            replay = restore_candidate(archive, run["id"], row["id"])
            if replay.kernel.convergence["optimization"] != optimization:
                raise ValueError("Reopened fitted-state receipt differs.")
        elif row["status"] != "Invalid" or optimization["stopping"]["state_sha256"] is not None:
            raise ValueError("A failed solver receipt must correspond to an invalid candidate with no fitted state.")
        if evidence["candidates"][row["id"]] != optimization:
            raise ValueError("The fixture evidence differs from its immutable archive.")
        states[row["id"]] = optimization["stopping"]["status"]
    if (set(states) != set(evidence["candidates"]) or Counter(states.values()) != expected
            or any(value > 1e-12 for value in evidence.get("independent_max_abs_delta", {}).values())
            or not before == digest(archive) == evidence["fixture_sha256_before"] == evidence["fixture_sha256_after"]):
        raise ValueError(f"Fixture evidence is incomplete for {path.parent.name}.")
    return evidence


def reconcile(matrix, ledger, members):
    proof = "OPTIMIZER_COVERAGE_REPORT.md; evidence/focused.xml"
    for row in matrix:
        paths = []
        for value in filter(None, row["verification_evidence"].split("; ")):
            name, separator, path = value.partition("!/")
            if not separator:
                name, path = PREVIOUS, value
            if path not in members.get(name, set()):
                raise ValueError(f"Earlier requirement evidence is missing for {row['id']}.")
            paths.append(f"{name}!/{path}")
        if row["id"] in SCOPES:
            observed, remaining = SCOPES[row["id"]]
            row["source_files"] = "; ".join(dict.fromkeys([*row["source_files"].split("; "), *SOURCE[:-1]]))
            row["test_references"] += "; " + SOURCE[-1]
            paths.append(proof)
            earlier = row["known_limitations"].removesuffix(" " + PHASE2_SCOPES[row["id"]][1])
            row["known_limitations"] = f"{earlier} {observed} {remaining}"
        row["verification_evidence"] = "; ".join(paths)
    for row in ledger:
        if row["id"] in SCOPES:
            observed, remaining = SCOPES[row["id"]]
            for field in ("missing_functionality", "implementation_change", "acceptance_criteria"):
                row[field] = remaining
            row["relevant_source"] = "; ".join(dict.fromkeys([*row["relevant_source"].split("; "), *SOURCE[:-1]]))
            row["required_tests"] += "; " + SOURCE[-1]
            row["existing_implementation_and_evidence"] += f"; {NAME}.zip!/OPTIMIZER_COVERAGE_REPORT.md"
            status = " Project-wide status remains partial."
            row["closure_evidence"] = row["closure_evidence"].removesuffix(status) + " " + observed + status


def publish(receipts, output):
    revision = git("rev-parse", TAG)
    if git("diff", "--name-only", revision, "--", *SOURCE):
        raise ValueError("Application or tests differ from the Formula Laboratory source checkpoint.")
    matrix, ledger, previous_tests, previous_history, members = read_baseline()
    regression = checks(tests(receipts / "regression.xml"), previous_tests["cases"])
    focused = tests(receipts / "focused.xml")
    node = (receipts / "node.log").read_text(encoding="utf-8-sig")
    if (regression["results"] != {"passed": 325} or regression["baseline_preserved"] != 323 or len(focused) != 48
            or any(row["status"] != "passed" for row in focused.values())
            or not re.search(r"\bpass 4\s", node) or not re.search(r"\bfail 0\s", node)):
        raise ValueError("Focused, full or JavaScript regression evidence is incomplete.")
    histories = receipts / "preservation-post-regression.json"
    history = info(histories)
    preserved = {table: {key: value for key, value in counts.items() if key != "current"}
                 for table, counts in history["tables"].items()}
    baseline = {table: {key: value for key, value in counts.items() if key != "current"}
                for table, counts in previous_history["tables"].items()}
    if (history["schema_version"] != 13 or history["integrity"] != ["ok"] or not history["foreign_key_check"]
            or history["preflight_sha256"] != previous_history["preflight_sha256"]
            or preserved != baseline):
        raise ValueError("The read-only preservation check differs from the verified preflight archive.")
    fixtures = {}
    for mode, suffix, expected in (
        ("normal", "set0", {"direct_solution": 1, "coefficient_tolerance": 1, "completed_without_convergence_warning": 2}),
        ("limits", "lim0", {"iteration_limit": 2, "solver_reported_limit": 1}),
    ):
        path = receipts / "fixtures-final" / f"test_formula_lab_optimizer_{suffix}" / "formula-optimizer-evidence.json"
        verified_fixture(path, expected)
        fixtures[mode] = path
    reconcile(matrix, ledger, members)
    target = output.with_suffix(".zip")
    if output.exists() or target.exists():
        raise FileExistsError("Choose an unpublished audit destination.")
    with TemporaryDirectory(dir=output.parent, prefix=".formula-optimizer-audit-") as scratch:
        stage = Path(scratch) / output.name
        evidence = stage / "evidence"
        evidence.mkdir(parents=True)
        write_csv(stage / MATRIX, list(matrix[0]), matrix)
        write_csv(stage / LEDGER, list(ledger[0]), ledger)
        write_json(stage / "PREVIOUS_AUDIT.json", {"archive": PREVIOUS, "sha256": PREVIOUS_SHA})
        write_json(stage / "SOURCE_CHECKPOINT.json", {"revision": revision, "files": {name: digest(ROOT / name) for name in SOURCE}})
        write_json(evidence / "python-regression.json", regression)
        for mode, path in fixtures.items():
            copy2(path, evidence / f"{mode}.json")
        for name in ("focused.xml", "node.log"):
            copy2(receipts / name, evidence / name)
        copy2(histories, evidence / "preservation.json")
        markdown(stage / "OPTIMIZER_COVERAGE_REPORT.md", "Formula Laboratory optimizer and stopping evidence", """
The receipts record the complete estimator configuration, normalization, input precision, training size and available
iteration evidence for the original fit and expanding replays. Each successful receipt binds to the fitted parameter
digest. Registered Ridge variants that use the same fit path inherit the receipt.

Dense Ridge reported a direct Cholesky solve. Bayesian Ridge stopped at its coefficient tolerance and recorded
the native log marginal likelihood history and fitted precisions. Its parameters exactly matched an independent fit
with score recording disabled. Huber and quantile completed without a convergence warning. Their estimator
interfaces provide no objective history or exact native stopping reason for these successful fits. The quantile
receipt records the configured HiGHS driver and options. Its internal algorithm selection is unavailable.

The forced controls reached one iteration for Bayesian Ridge and Huber. Huber preserved its native exhaustion warning.
A zero-iteration HiGHS limit produced a native warning and no fitted coefficients. The archived receipt preserves the
configured budget and the warning. The fitted iteration count is unavailable for that failure.

All four normal cases reproduced archived raw holdout outputs and floored point estimates exactly. Independent
refits also agreed exactly on this fixture. The read-only fixture checks preserved file bytes, reopened
legacy state and rejected a checksummed receipt whose iteration count contradicted its fit.

[Normal fixtures](evidence/normal.json) · [Forced stopping fixtures](evidence/limits.json) ·
[Ridge](https://scikit-learn.org/1.8/modules/generated/sklearn.linear_model.Ridge.html) ·
[Bayesian Ridge](https://scikit-learn.org/1.8/modules/generated/sklearn.linear_model.BayesianRidge.html) ·
[Huber](https://scikit-learn.org/1.8/modules/generated/sklearn.linear_model.HuberRegressor.html) ·
[Quantile](https://scikit-learn.org/1.8/modules/generated/sklearn.linear_model.QuantileRegressor.html)
""".strip())
        markdown(stage / "AUDIT_SUMMARY.md", "N_CRASH V4 Formula Laboratory optimizer audit", f"""
Source checkpoint `{revision}` passed all 325 Python cases, including all 323 prior cases. The 48-case focused
selection and four JavaScript cases passed. The production read-only comparison preserved the audited preflight
records and passed SQLite integrity and foreign keys.

V4-26-001, V4-26-007 and V4-26-008 retain partial status for project-wide coverage. The verified count remains 813 of
918 applicable requirements. The prior requirement-closure audit identifies the verified Windows executable.

[Closure ledger]({LEDGER}) · [Optimizer coverage](OPTIMIZER_COVERAGE_REPORT.md) ·
[Preservation](evidence/preservation.json) · [Prior audit fingerprint](PREVIOUS_AUDIT.json)
""".strip())
        copy2(ROOT / "V4_PROGRESS.md", stage / "V4_PROGRESS.md")
        manifest = {path.relative_to(stage).as_posix(): digest(path) for path in stage.rglob("*") if path.is_file()}
        for row in matrix:
            local = [value for value in row["verification_evidence"].split("; ") if value and "!/" not in value]
            if not set(local) <= manifest.keys():
                raise ValueError(f"Local requirement evidence is missing for {row['id']}.")
        write_json(stage / "FILE_SHA256.json", manifest)
        provisional = Path(scratch) / target.name
        with ZipFile(provisional, "x", ZIP_DEFLATED) as bundle:
            for name in sorted({*manifest, "FILE_SHA256.json"}):
                bundle.write(stage / name, name)
        with ZipFile(provisional) as bundle:
            if (bundle.testzip() is not None or set(bundle.namelist()) != {*manifest, "FILE_SHA256.json"}
                    or any(sha256(bundle.read(name)).hexdigest() != checksum for name, checksum in manifest.items())):
                raise ValueError("The Formula Laboratory audit ZIP failed integrity validation.")
        stage.rename(output)
        provisional.rename(target)
    print(f"{target.name} SHA-256 {digest(target)}. Verified {len(manifest) + 1} entries.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipts", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / NAME)
    args = parser.parse_args()
    publish(args.receipts.resolve(strict=True), args.output.resolve())
