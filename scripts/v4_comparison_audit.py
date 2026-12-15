"""Publish the Formula Comparison and fitted-state verification addendum."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
from pathlib import Path
import re
from shutil import copy2
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from n_crash.comparison_diagnostics import build_receipt
from n_crash.model_provenance import state_digest
from scripts.v4_audit import ROOT, checks, digest, git, info, markdown, tests, write_csv, write_json


PRIOR_NAME = "N_CRASH_V4_COMPLETION_AUDIT"
PRIOR_HASH = "03e151317617617d8fc38b6707450247f3a9eecc154887b7db1bcad0de54c3a8"
CANDIDATE_TAG = "v4-comparison-candidate-20261129"
VERIFIED = {
    "V4-27-008": "The exact desktop opens chronological signed residuals and a matched histogram.",
    "V4-27-011": "The shared signed-error distribution counts all selected observations, including both endpoints.",
    "V4-27-012": "Pointwise Wilson coverage and approximate paired MAE intervals use the pinned cohort. Assumptions are in the export.",
    "V4-27-020": "The matched diagnostics JSON export verifies its inputs and recomputes the receipt against the immutable archive.",
    "V4-29-007": "The exact desktop draws shared-bin residual distributions and the exported data reconciles all bin counts.",
}


def validate(receipts, executable):
    native = receipts / "packaged-acceptance"
    desktop = info(native / "desktop.json")
    smoke = info(receipts / "packaged-smokes.json")
    compiled = info(receipts / "package-source.json")
    identity = info(executable.parent / "_internal" / "build-identity.json")
    executable_hash = digest(executable)
    if (executable_hash != smoke["executable_sha256"] or executable_hash != compiled["executable_sha256"]
            or desktop["build"]["revision"] != git("rev-parse", CANDIDATE_TAG)
            or desktop["build"]["revision"] != identity["revision"]
            or desktop["build"]["build_sha256"] != identity["build_sha256"]
            or desktop["build"]["source_sha256"] != identity["source_sha256"]):
        raise ValueError("The packaged receipts do not identify the same executable and source.")
    modules = Counter(item["status"] for item in compiled["modules"].values())
    changed = ("n_crash.comparison_diagnostics", "n_crash.fitted_replay", "n_crash.formula_library",
               "n_crash.adaptive_time", "n_crash.studio.v4_desktop", "n_crash.studio.v4_acceptance")
    if modules["different"] or any(compiled["modules"][name]["status"] != "match" for name in changed):
        raise ValueError("Updated application modules must match the frozen executable.")
    if (len(smoke["tests"]) != 7 or any(row["exit_code"] for row in smoke["tests"])
            or len(desktop["screenshots"]) != 15 or len(set(desktop["checks"])) != 65):
        raise ValueError("The exact Windows acceptance results are incomplete.")
    for screenshot in desktop["screenshots"]:
        if digest(native / "screenshots" / screenshot["file"]) != screenshot["sha256"]:
            raise ValueError(f"Workspace image checksum mismatch: {screenshot['file']}")
    comparison = info(native / "matched-comparison.json")
    checked = {key: value for key, value in comparison.items() if key != "receipt_sha256"}
    histogram = comparison["histogram"]
    start, end = histogram["edges"][0], histogram["edges"][-1]
    fixture = receipts / "packaged-acceptance-data" / "databases" / "capture.sqlite3"
    reproduced = build_receipt(fixture, comparison["source_run"], comparison["selected_indices"], comparison["formula_ids"],
                               comparison["reference"], unit=comparison["unit"], limit=comparison["limit"],
                               version=comparison["version"])
    if (state_digest(checked) != comparison["receipt_sha256"] or comparison != reproduced
            or comparison["source_scope"] != "Synthetic fixture"
            or len(comparison["selected_round_ids"]) != 18 or (start, end) != (-9., 100000.)
            or any(sum(values) != 18 for values in histogram["counts"].values())
            or histogram["counts"]["tailed"][-1] != 1 or not comparison["paired_uncertainty"]["comparisons"]
            or digest(native / "matched-comparison.png") != desktop["comparison_screenshot"]):
        raise ValueError("The comparison receipt did not reconcile with the native fixture.")
    fit = info(native / "fitted-reconstruction.json")["candidates"]
    if (fit["affine"]["evaluated"]["raw"] != [2.5, -1.5] or fit["affine"]["evaluated"]["points"] != [2.5, 1.]
            or fit["arima"]["evaluated"]["raw"] != [2., 4.]):
        raise ValueError("The frozen fitted outputs differ from the analytical fixtures.")
    preservation = info(receipts / "preservation-final.json")
    tables = preservation["tables"]
    rounds = tables["rounds"]
    if (preservation["integrity"] != ["ok"] or not preservation["foreign_key_check"]
            or preservation["schema_version"] != 13 or rounds["same_completed_evidence"] != rounds["preflight_completed"]
            or any(table["preserved"] != table["preflight"] for table in tables.values())):
        raise ValueError("The read-only production check differs from the preflight snapshot.")
    return {"path": executable.as_posix(), "sha256": executable_hash, "identity": identity,
            "source_modules": dict(modules), "desktop_checks": len(desktop["checks"]), "invocations": len(smoke["tests"])}


def update_matrix(prior, stage):
    with (prior / "REQUIREMENT_TRACEABILITY_MATRIX.csv").open(encoding="utf-8-sig", newline="") as handle:
        source = csv.DictReader(handle)
        fields, rows = source.fieldnames, list(source)
    changes = []
    for row in rows:
        if row["id"] in VERIFIED:
            if row["status"] != "Partially implemented":
                raise ValueError(f"Unexpected prior requirement status: {row['id']}")
            row.update(status="Verified", source_files="n_crash/comparison_diagnostics.py; n_crash/studio/v4_desktop.py",
                       test_references="tests/test_v4_comparison_diagnostics.py; n_crash/studio/v4_acceptance.py",
                       verification_evidence="evidence/matched-comparison.json; evidence/matched-comparison.png",
                       known_limitations=VERIFIED[row["id"]])
            changes.append(row)
        elif row["id"] in ("V4-26-001", "V4-26-016"):
            row["source_files"] += "; n_crash/fitted_replay.py"
            row["test_references"] += "; tests/test_v4_fitted_replay.py"
            row["verification_evidence"] = "evidence/fitted-reconstruction.json; evidence/focused-tests.xml"
            row["known_limitations"] = ("All 40 registered point and calendar/regime methods restore. Optional benchmark, "
                                        "symbolic and missing legacy state are outside this reader.")
    if {row["id"] for row in changes} != VERIFIED.keys():
        raise ValueError("The frozen traceability matrix is missing comparison requirements.")
    write_csv(stage / "REQUIREMENT_TRACEABILITY_MATRIX.csv", fields, rows)
    write_csv(stage / "VERIFIED_REQUIREMENTS.csv", fields, changes)
    return dict(Counter(row["status"] for row in rows))


def publish(receipts, executable, output):
    prior = ROOT / PRIOR_NAME
    previous_archive = prior.with_suffix(".zip")
    if digest(previous_archive) != PRIOR_HASH:
        raise ValueError("The prior comprehensive audit checksum has changed.")
    with ZipFile(previous_archive) as bundle:
        for name in ("REQUIREMENT_TRACEABILITY_MATRIX.csv", "evidence/python-regression.json"):
            if bundle.read(f"{PRIOR_NAME}/{name}") != (prior / name).read_bytes():
                raise ValueError(f"The prior audit folder differs from its frozen ZIP: {name}")
    build = validate(receipts, executable)
    previous = info(prior / "evidence/python-regression.json")["cases"]
    regression = checks(tests(receipts / "exact-source.xml"), previous)
    focus = tests(receipts / "focused-fitted.xml")
    node = (receipts / "node.log").read_text(encoding="utf-8-sig")
    passed = regression["results"].get("passed", 0)
    if (regression["baseline_total"] != 241 or regression["baseline_preserved"] != 241
            or regression["results"] != {"passed": 284} or len(focus) != 43
            or any(case["status"] != "passed" for case in focus.values())
            or not re.search(r"\bpass 4\s", node) or not re.search(r"\bfail 0\s", node)):
        raise ValueError("The browser-enabled or focused regression did not pass in full.")
    archive = output.with_suffix(".zip")
    if output.exists() or archive.exists():
        raise FileExistsError("Choose a new audit output path.")
    with TemporaryDirectory(dir=output.parent, prefix=".comparison-audit-") as scratch:
        stage = Path(scratch) / output.name
        evidence = stage / "evidence"
        screenshots = evidence / "screenshots"
        screenshots.mkdir(parents=True)
        statuses = update_matrix(prior, stage)
        for name in ("focused-fitted.xml", "focused-comparison.xml", "node.log", "packaged-smokes.json",
                     "package-source.json", "preservation-final.json"):
            target = "focused-tests.xml" if name == "focused-fitted.xml" else name
            copy2(receipts / name, evidence / target)
        native = receipts / "packaged-acceptance"
        for name in ("desktop.json", "matched-comparison.json", "matched-comparison.png", "fitted-reconstruction.json"):
            copy2(native / name, evidence / name)
        for screenshot in info(native / "desktop.json")["screenshots"]:
            copy2(native / "screenshots" / screenshot["file"], screenshots / screenshot["file"])
        write_json(evidence / "python-regression.json", regression)
        write_json(evidence / "exact-candidate.json", build)
        verified = statuses["Verified"]
        markdown(stage / "AUDIT_SUMMARY.md", "N_CRASH V4 Formula Comparison audit addendum", f"""
The Windows candidate matches Git `{build['identity']['revision']}` and executable SHA-256 `{build['sha256']}`.
The exact executable passed {build['desktop_checks']} native desktop checks and {build['invocations']} smoke invocations.
The browser-enabled regression passed {passed} Python tests, including all 241 in the comprehensive baseline. Four JavaScript tests passed.

## Formula Comparison

The disposable native fixture compared two formulas on 18 exact archived observations.
All 18 signed residuals appear in each histogram and the edges span −9× through 100,000×.
The JSON export identifies the selected formulas, rounds, reference, cutoff and source, cohort and receipt checksums.
It gives pointwise Wilson coverage and approximate paired block-bootstrap intervals for MAE differences.
The paired interval requires at least four matched blocks and reports whether the source recorded session boundaries.

## Fitted-state reconstruction

All 40 registered point and calendar/regime methods matched the original model outputs in focused source tests.
Three registered candidates reproduced real Formula Laboratory holdout traces on synthetic data.
The exact executable independently reproduced the analytical affine and ARIMA probe values.
The archive reader requires a supported formula version, fitted-state digest, named columns and median fill.
Optional benchmark estimators and symbolic programs remain outside this reader. Legacy records can lack fitted state.

## Preservation and audit lineage

The read-only production capture passed integrity and foreign-key checks and retained the verified preflight records.
The disposable fitted-state and comparison fixtures retained their source bytes.
The matrix now verifies {verified} of 918 applicable requirements ({100 * verified / 918:.2f}%).
There are {statuses['Partially implemented']} partial and {statuses['Blocked']} blocked items.

The comprehensive baseline is `{PRIOR_NAME}.zip` with SHA-256 `{PRIOR_HASH}`.
Its 30-minute benchmark belongs to build `f5cb2d24d4d9`. The prior benchmark and publisher dependency gates retain their original scope.
""".strip())
        files = {file.relative_to(stage).as_posix(): digest(file) for file in sorted(stage.rglob("*")) if file.is_file()}
        write_json(stage / "FILE_SHA256.json", files)
        staged_zip = Path(scratch) / archive.name
        manifest = {**files, "FILE_SHA256.json": digest(stage / "FILE_SHA256.json")}
        with ZipFile(staged_zip, "x", compression=ZIP_DEFLATED, compresslevel=6) as bundle:
            for member in sorted(manifest):
                bundle.write(stage / member, member)
        with ZipFile(staged_zip) as bundle:
            if bundle.testzip() or set(bundle.namelist()) != set(manifest) or any(
                    sha256(bundle.read(member)).hexdigest() != checksum for member, checksum in manifest.items()):
                raise ValueError("The audit ZIP does not match the verified output folder.")
        stage.rename(output)
        staged_zip.rename(archive)
    print(f"{archive.name} SHA-256 {digest(archive)}. {verified}/918 verified. {len(manifest)} entries.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipts", type=Path)
    parser.add_argument("executable", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    publish(args.receipts.resolve(strict=True), args.executable.resolve(strict=True), args.output.resolve())
