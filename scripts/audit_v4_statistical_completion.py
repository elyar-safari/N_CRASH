"""Validate and publish the single consolidated V4 statistical acceptance archive."""

from collections import Counter
from contextlib import closing
import csv
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from n_crash.model_provenance import state_digest
from scripts.audit_v4_logging_reference import cases, digest, read, write_json
from scripts.verify_v4_workload_continuity import verify as workload_continuity


ROOT = Path(__file__).resolve().parents[1]
PHASE = "v4-statistical-completion-20261205"
RUN = ROOT / "build" / PHASE
EXACT = RUN / "exact"
DOCS = ROOT / "docs/verification" / PHASE
BASELINE = ROOT / "docs/verification/v4-logging-reference-20261205"
PRIOR = ROOT / "build/v4-rank-verification-20261205"
PRIOR_HASH = "ec46d9104182de6e124c7f54de0b893272d9418381f7868d225cd62e37861064"
APP = ROOT / ("dist-research-v4-statistical-completion-20261205/N_CRASH_RESEARCH_STUDIO_V4/"
              "N_CRASH_RESEARCH_STUDIO_V4.exe")
ARCHIVE = ROOT / "N_CRASH_V4_STATISTICAL_COMPLETION_AUDIT.zip"


def markdown(name, text):
    (DOCS / name).write_text(text.strip() + "\n", encoding="utf-8")


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def write_csv(name, rows):
    with (DOCS / name).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def requirements():
    matrix = csv_rows(BASELINE / "REQUIREMENT_TRACEABILITY_MATRIX.csv")
    counts = Counter(row["status"] for row in matrix)
    assert (counts["Verified"], counts["Partially implemented"], counts["Blocked"]) == (882, 35, 1)
    advanced = {
        "V4-12-032": "INDEPENDENT_NUMERICAL_VERIFICATION.md", "V4-21-011": "INDEPENDENT_NUMERICAL_VERIFICATION.md",
        "V4-24-001": "STATISTICAL_REFERENCE_INVENTORY.csv", "V4-54-009": "MULTIPLE_COMPARISON_VERIFICATION.md",
        "V4-22-001": "FRESH_30_MINUTE_BENCHMARK.json", "V4-29-018": "FRESH_30_MINUTE_BENCHMARK.json",
        "V4-41-001": "EXACT_EXECUTABLE_ACCEPTANCE.md", "V4-42-016": "EXACT_EXECUTABLE_ACCEPTANCE.md",
        "V4-42-019": "EXACT_EXECUTABLE_ACCEPTANCE.md", "V4-40-002": "EXECUTABLE_VERIFICATION.md",
        "V4-51-017": "EXECUTABLE_VERIFICATION.md", "V4-56-008": "FRESH_30_MINUTE_BENCHMARK.json",
        "V4-56-009": "CURRENT_PROJECT_STATUS.md",
    }
    review = []
    for row in csv_rows(BASELINE / "REMAINING_REQUIREMENTS_CLASSIFICATION.csv"):
        if row["current_status"] not in ("Partially implemented", "Blocked"):
            continue
        identifier, category = row["id"], row["category"]
        chapter = identifier.split("-")[1]
        if category in ("External provider constrained", "Hardware constrained", "Credential constrained"):
            batch = "Externally constrained acceptance"
        elif chapter in ("12", "13", "21", "24", "26", "54"):
            batch = "Mathematical contracts, numeric references and fitter receipts"
        elif chapter in ("22", "29", "41", "42"):
            batch = "Experiment workflow and chart acceptance"
        else:
            batch = "Runtime evidence and cross-project acceptance"
        review.append(dict(row, consolidated_batch=batch, phase_evidence=advanced.get(identifier, "Prior evidence and gate retained")))
    assert len(review) == 36
    for row in matrix:
        if row["id"] in advanced:
            row["verification_evidence"] += "; " + advanced[row["id"]]
    write_csv("REQUIREMENT_TRACEABILITY_MATRIX.csv", matrix)
    write_csv("REMAINING_REQUIREMENTS_CLASSIFICATION.csv", review)
    shutil.copyfile(BASELINE / "EXTENSION_REQUIREMENTS_MATRIX.csv", DOCS / "EXTENSION_REQUIREMENTS_MATRIX.csv")
    assert Counter(row["status"] for row in csv_rows(DOCS / "EXTENSION_REQUIREMENTS_MATRIX.csv")) == {
        "Verified": 18, "Partial": 2, "Blocked": 3}


def fixture_evidence(prefix):
    path, = (RUN / "evidence-fixtures").glob(f"{prefix}*/research.sqlite3")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("""SELECT e.state,r.created,r.payload,r.digest,v.created,v.payload,v.digest
            FROM v4_experiments e JOIN v4_experiment_results r ON r.experiment=e.id
            JOIN v4_verifications v ON v.experiment=e.id WHERE e.method='distribution' ORDER BY e.created,e.id""").fetchall()
    records = []
    for state, created, archived, archive_hash, verified, saved, receipt_hash in rows:
        result, receipt = json.loads(archived), json.loads(saved)
        assert state_digest([created, result]) == archive_hash == receipt["result_sha256"]
        assert state_digest([verified, receipt]) == receipt_hash
        records.append({"state": state, "dataset_sha256": result["dataset"]["fingerprint"], "result_sha256": archive_hash,
                        "verification_sha256": receipt_hash, "checks": receipt["checks"],
                        "proof": receipt["distribution_statistical_checks"],
                        "failed_references": [row["check"] for row in receipt["references"] if not row["passed"]]})
    return records


def exact_proof():
    from scripts.audit_v4_local_engineering import desktop_evidence

    checksum = digest(APP)
    identity = read(APP.parent / "_internal/build-identity.json")
    source = read(EXACT / "package-source.json")
    smokes = read(EXACT / "packaged-smokes.json")
    signing = read(EXACT / "signing-and-rollback.json")
    load = read(RUN / "continuous-workload/benchmark.json")
    exit_receipt = read(RUN / "continuous-exit.json")
    assert workload_continuity(RUN) == read(RUN / "workload-continuity.json")
    shortcut = read(RUN / "engineering-shortcut.json")
    assert all(item["executable_sha256"] == checksum for item in (source, smokes, signing, load, exit_receipt))
    assert shortcut["target_sha256"] == checksum == digest(Path(shortcut["target"]))
    assert digest(Path(shortcut["shortcut"])) == shortcut["shortcut_sha256"]
    assert digest(Path(shortcut["production_shortcut"])) == shortcut["production_shortcut_sha256"]
    assert digest(Path(shortcut["production_target"])) == shortcut["production_target_sha256"]
    assert shortcut["disposable_data"] and shortcut["closed_cleanly"] and not shortcut["has_arguments"]
    assert signing["status"] == shortcut["status"] == "NotSigned"
    counts = Counter(row["status"] for row in source["modules"].values())
    assert counts["match"] >= 163 and counts["different"] == 0 and not source["bundle_only_modules"]
    assert load["build"]["revision"] == identity["revision"] and load["build"]["build_sha256"] == identity["build_sha256"]
    assert load["seconds"] >= 1800 and load["gui_heartbeat_p95_ms"] < 100 and exit_receipt["exit"] == 0
    assert exit_receipt["fixture_unchanged"] and not load["window_closed_early"]
    assert load["application_errors"] == 0 and not load["worker_errors"]
    assert load["recovery"]["worker_exit_injected"] and load["recovery"]["lease_expired_events"] >= 1
    assert load["recovery"]["job_completed"] and load["report_exports"] > 0 and load["chart_interactions"] > 0
    assert load["samples"] and all(item["worker_limit_status_mib"] == 512 for item in load["samples"])
    integration = load["integration_workload"]
    assert integration["statistical_jobs_verified"] and integration["registry_mathematically_verified"]
    assert integration["discovery_cancellation_state"] == "cancelled" and integration["discovery_no_supported_relationship"]
    assert len(smokes["tests"]) == 7 and all(row["exit_code"] == 0 and not row.get("sandbox_disabling_flags") for row in smokes["tests"])
    assert all(row["renderers_observed"] > 0 for row in smokes["tests"] if "renderers_observed" in row)
    tls = read(EXACT / "package-tls.json")
    assert tls["build"]["build_sha256"] == identity["build_sha256"]
    assert {row["protocol"] for row in tls["trusted"] if row["verified"]} == {"TLSv1.2", "TLSv1.3"}
    assert not tls["hostname_mismatch"]["verified"] and not tls["untrusted_ca"]["verified"]
    native = read(EXACT / "packaged-native-signatures.json")
    assert all(digest(APP.parent / row["path"]) == row["sha256"] for row in native)
    assert all(row["status"] == "Valid" for row in native
               if Path(row["path"]).name in {"Qt6Core.dll", "Qt6WebEngineCore.dll", "QtWebEngineProcess.exe"})
    assert all(digest(Path(row["path"])) == row["sha256"] for row in tls["loaded_libraries"].values())
    assert digest(DOCS / "UPDATED_USER_GUIDE.md") == signing["guide_sha256"]
    desktop, discovery, historical, pysr = desktop_evidence(identity, EXACT)
    cleanup = read(RUN / "pysr-process-cleanup.json")
    assert cleanup["remaining_observed_processes"] == 0 and cleanup["observed_and_exited"]["PySR source interpreter"] >= 4
    statistical = read(EXACT / "packaged-acceptance/statistical-verification.json")
    assert statistical["passed"] and statistical["checks"]["distribution_archive_references"] and statistical["verification_sha256"]
    assert len(statistical["distribution_statistical_checks"]["adjustment"]["order"]) == 5
    assert (EXACT / "packaged-acceptance/screenshots/statistical-verification.png").is_file()
    return identity, load, shortcut, (desktop, discovery, historical), counts["match"], native, pysr


def history_proof():
    current = read(RUN / "continuous-preservation.json")
    assert current["integrity"] == ["ok"] and current["foreign_key_check"] and current["schema_version"] == 13
    assert all(row["preflight"] == row["preserved"] for row in current["tables"].values())
    rounds = current["tables"]["rounds"]
    assert rounds["preflight_completed"] == rounds["same_completed_evidence"]
    restored = read(RUN / "backup-restoration.json")
    pages = read(RUN / "continuous-database-page-verification.json")
    assert all(pages[f"restored-{name}.sqlite3"]["bytes_after_header_identical"] for name in ("capture", "research", "probe"))
    for label in ("live_research", "legacy_probe"):
        assert pages[label]["integrity"] == pages[label]["foreign_keys"] == "ok"
        assert all(row["missing_prior_rows"] == 0 for row in pages[label]["tables"].values())
    prior = pages["prior_audited_betting_preservation"]
    bets = pages["live_betting_receipt_preservation"]
    assert prior["preflight_raw_betting_events"] == prior["same_raw_and_parsed_event_plus_receipt"] == 361_835
    assert bets["preflight_raw_betting_events"] == bets["same_raw_and_parsed_event_plus_receipt"] >= 361_835
    return rounds, bets["same_raw_and_parsed_event_plus_receipt"], restored["backup"]["id"]


def publish_reports(tests, exact, history, sweep):
    old, full, focused = tests
    identity, load, shortcut, (desktop, discovery, historical), modules, native, pysr = exact
    checks = sum(len(item["checks"]) for item in (desktop, discovery, historical))
    rounds, bets, backup = history
    markdown("CURRENT_PROJECT_STATUS.md", f"""
# N_CRASH V4 consolidated statistical candidate

The original matrix verifies **882/918 requirements (96.08%)**, with 35 partial and one blocked. The mathematical extension verifies **18/23**. The frozen candidate passed {full} browser-enabled Python tests, four JavaScript tests and {checks} native checks. Its continuous {load['seconds']:.2f}-second workload measured GUI heartbeat p95 of {load['gui_heartbeat_p95_ms']:.2f} ms. The earlier run was interrupted by Windows battery sleep and was excluded from acceptance.

The separate unsigned engineering shortcut opens the accepted executable. The production V3 rollback remains available. The candidate is ready for user acceptance testing under the existing signing policy.
""")
    markdown("MULTIPLE_COMPARISON_VERIFICATION.md", """
# Independent multiple-comparison verification

The verifier checks the named family, p-value domains, deterministic ordering of ties and monotonic adjusted probabilities. Holm uses capped prefix maxima. Benjamini–Hochberg uses capped suffix minima. Frozen inputs provide independent references for Mann–Whitney, Kruskal–Wallis, two-sample KS, Anderson–Darling and the median permutation on the audited cohort. See the statistical inventory for the bounds on exact KS and seeded sampling. [Holm procedure](https://www.jstor.org/stable/4615733) · [Benjamini–Hochberg procedure](https://academic.oup.com/jrsssb/article/57/1/289/7035855).

Fixtures cover hand-calculated ties, bounds, missing and extra hypotheses, invalid values and constant input. Three resealed trials changed Holm, Benjamini–Hochberg or the raw KS p-value. For the raw change, both corrections were recalculated consistently. Ordinary replay agreed with the tampered payload in all three cases. Independent verification rejected each result.
""")
    markdown("INDEPENDENT_NUMERICAL_VERIFICATION.md", f"""
# Consolidated independent numerical verification

The inventory records independent references and the limits of each method. This batch adds histogram and robust-outlier checks, bounded seeded median bootstrap and permutation references, Beta posterior endpoint mass and predictive summaries, Wilson intervals, information shuffle uncertainty and scalar serial diagnostics. Existing ranks with ties, fixed-location fitted distributions, spectral references and Registry holdout replay remain integrated. Numeric tests include a hand reference, constant and tied data, heavy-tailed fixtures, invalid domains, precision boundaries and archived tampering.

The supplemental sweep passed {sum(row['checks_passed'] for row in sweep.values())} comparisons on {len(sweep)} immutable arrays. It covered the 50,000-observation posterior, heavy tails, ties, constant values, range endpoints and an odd cohort beyond the independent exact-KS budget. The GUI shows absolute and relative tolerances, and the packaged Scientific Verification view reopens the new checksummed receipt. The verified quantities describe the archived data. Inferential use remains subject to the reported null, independence or exchangeability assumptions. Sealed prospective inputs retain their separate scope.
""")
    markdown("REMAINING_LIMITATIONS.md", """
# Remaining requirements

All 35 partial original requirements and the blocked requirement were reviewed in the accompanying classification. The numerical batch expands coverage within the currently supported statistical domain. The remaining symbolic contracts, fitter provenance and backend stopping evidence retain their specific per-family gates. Exact GUI and workload evidence advances the workflow and chart items. Per-job policy and the outstanding control and chart cases remain in the matrix.

Externally constrained gates cover authorized provider observation, external inference services, specified hardware and the established production signing policy. The present source includes bounded GPU telemetry and measured CPU/CUDA paths, with dedicated hardware and enforcement work still open as recorded. No raw betting field has acquired qualified meaning, units, currency, completeness or provider-round association. Meteor, iOS, Android, mobile and PWA development remain deferred.
""")
    markdown("TEST_RESULTS.md", f"""
# Test results

All {full} browser-enabled Python tests passed and retained all {old} previous test identities. The {focused} focused statistical tests and four JavaScript tests passed. Seven packaged smoke routes passed, including the standard GUI walkthrough and local browser recovery. Independent Native and gplearn fixtures and the managed PySR walkthrough retained their original backends.
""")
    markdown("DATABASE_PRESERVATION_REPORT.md", f"""
# Database preservation

Managed backup `{backup}` passed disposable restoration. Read-only queries after the workload matched {rounds['preserved']:,} baseline captured rounds, {rounds['same_completed_evidence']:,} completed-round evidence records and {bets:,} raw and parsed betting observations with available receipts. Current production capture contains {rounds['current']:,} round identities. Capture schema 13, research schema 4 and the legacy probe kept their verified history. The restored pages matched their backups beyond the SQLite file headers. The earlier checkpoint retained all 361,835 previously audited betting observations.
""")
    markdown("EXACT_EXECUTABLE_ACCEPTANCE.md", f"""
# Exact Windows executable acceptance

The candidate passed {len(desktop['checks'])} desktop, {len(discovery['checks'])} discovery and {len(historical['checks'])} Registry and historical checks. Screenshots cover all 15 workspaces at standard and compact sizes. The historical evidence covers clock and Istanbul-date selection, sequences, completed rounds, calendar and formula-error heatmaps, fitted results, tolerances, Experiment Manager and Leaderboard. The packaged Scientific Verification control produced and reopened the new adjusted-probability receipt.

Managed PySR executed in its configured synthetic-only runtime. Its measured peak commit was {pysr['peak_job_commit_bytes'] / 2**20:.1f} MiB. The disposable suite verified actual recovery, independent reconstruction, random-control rejection, timeout, cancellation and exit of observed processes. The 30-minute workload independently verified {load['integration_workload']['statistical_jobs_verified']} statistical jobs during chart, database and export work. It also verified Windows commit enforcement and lease recovery.
""")
    runtime_versions = "\n".join(f"- `{Path(row['path']).name}` · {row['file_version'] or 'version unavailable from file metadata'} · {row['status']}"
                                 for row in native)
    markdown("EXECUTABLE_VERIFICATION.md", f"""
# Frozen executable

- Source revision `{identity['revision']}`
- Build fingerprint `{identity['build_sha256']}`
- Executable SHA-256 `{shortcut['target_sha256']}`
- Executable `{shortcut['target']}`
- Engineering shortcut `{shortcut['shortcut']}`
- Production rollback `{shortcut['production_target']}`

The package comparison matched {modules} project modules. The package uses CPython {identity['build_inputs']['python_version']}. Local TLS 1.2 and 1.3 passed, and hostname mismatch and untrusted CA were rejected. Authenticode reports `NotSigned` for the engineering executable under the existing signing policy. The following versions and signatures were observed in the exact package.

{runtime_versions}
""")
    shutil.copyfile(RUN / "continuous-workload/benchmark.json", DOCS / "FRESH_30_MINUTE_BENCHMARK.json")


def main():
    assert digest(ROOT / "N_CRASH_V4_RANK_VERIFICATION_AUDIT.zip") == PRIOR_HASH
    old, new, focused = cases(PRIOR / "regression.xml"), cases(RUN / "regression.xml"), cases(RUN / "focused.xml")
    assert len(old) == 520 and len(new) >= 524 and len(focused) == 38 and old <= new and focused <= new
    assert "pass 4" in (RUN / "javascript.log").read_text(encoding="utf-8-sig")
    historical, = fixture_evidence("test_consolidated_statistics_a")
    rejected = fixture_evidence("test_resealed_adjusted_and_raw")
    assert historical["state"] == "verified" and len(historical["proof"]["raw_references"]) == 5
    assert len(rejected) == 3 and all(row["state"] == "rejected" and row["checks"]["reproduced_calculation"] for row in rejected)
    assert {item for row in rejected for item in row["failed_references"]} >= {"KS holm", "KS benjamini_hochberg", "KS raw p"}
    exact, history = exact_proof(), history_proof()
    sweep = read(RUN / "supplemental-statistical-sweep.json")
    assert len(sweep) == 7 and sum(row["checks_passed"] for row in sweep.values()) == 199
    requirements()
    publish_reports((len(old), len(new), len(focused)), exact, history, sweep)
    with TemporaryDirectory(dir=RUN, prefix="statistical-audit-") as directory:
        stage = Path(directory)
        write_json(stage / "statistical-fixtures.json", {"prior_sha256": PRIOR_HASH, "historical": historical, "rejected": rejected})
        write_json(stage / "test-identities.json", {"baseline_preserved": len(old), "passed": len(new), "focused": len(focused),
                   "additions": sorted(new - old), "regression_sha256": digest(RUN / "regression.xml")})
        files = {path.name: path for path in DOCS.iterdir() if path.is_file()}
        files["V4_PROGRESS.md"] = ROOT / "V4_PROGRESS.md"
        files["evidence/interrupted-battery-sleep-run.json"] = RUN / "stress-retry-exit.json"
        for name in ("statistical-fixtures.json", "test-identities.json"):
            files[f"evidence/{name}"] = stage / name
        for folder, names in ((RUN, ("backup-restoration.json", "continuous-preservation.json", "continuous-database-page-verification.json",
                                     "pysr-process-cleanup.json", "engineering-shortcut.json", "continuous-loaded-native-modules.json",
                                     "supplemental-statistical-sweep.json", "workload-continuity.json", "continuous-monitor.jsonl")),
                              (EXACT, ("package-source.json", "packaged-native-signatures.json", "packaged-smokes.json", "package-tls.json", "signing-and-rollback.json")),
                              (EXACT / "packaged-acceptance", ("desktop.json", "statistical-verification.json")),
                              (EXACT / "integration", ("integration-desktop.json", "historical-error-heatmap.json")),
                              (EXACT / "discovery", ("discovery-desktop.json",))):
            for name in names:
                files[f"evidence/{name}"] = folder / name
        for folder in ("packaged-acceptance", "integration", "discovery"):
            for path in sorted((EXACT / folder).rglob("*.png")):
                files[f"screenshots/{path.relative_to(EXACT).as_posix()}"] = path
        assert sum(name.startswith("screenshots/") for name in files) >= 45
        checksums = {name: digest(path) for name, path in files.items()}
        manifest = stage / "FILE_SHA256.json"
        write_json(manifest, checksums)
        candidate = stage / ARCHIVE.name
        with ZipFile(candidate, "x", compression=ZIP_DEFLATED, compresslevel=6) as audit:
            for name, path in sorted(files.items()):
                audit.write(path, name)
            audit.write(manifest, manifest.name)
        with ZipFile(candidate) as audit:
            assert audit.testzip() is None and set(audit.namelist()) == {*checksums, manifest.name}
            assert all(sha256(audit.read(name)).hexdigest() == checksum for name, checksum in checksums.items())
        candidate.replace(ARCHIVE)
    print(f"{ARCHIVE.name} {digest(ARCHIVE)}")


if __name__ == "__main__":
    main()
