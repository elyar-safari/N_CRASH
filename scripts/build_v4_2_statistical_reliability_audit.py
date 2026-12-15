"""Seal the statistical reliability, historical quality and Windows evidence."""

import argparse
from io import BytesIO
import json
from pathlib import Path
import subprocess

from scripts.build_v4_1_companion_audit import write_archive
from scripts.build_v4_1_release_acceptance_audit import digest, json_file, read_sealed_zip, test_ids
from scripts.build_v4_2_adaptive_research_audit import BACKUP, BACKUP_SHA
from scripts.validate_v4_2_statistical_reliability import FAMILIES, PREREGISTRATION, PROTOCOL
from scripts.verify_v4_workload_continuity import verify as workload_continuity


PRIOR = Path("build/v4-2-adaptive-validation-20261208")
PRIOR_AUDIT = "a35cc67cf0761c72700966959123a47db4f1946e0557537d3f8dcf6697e96810"
USABILITY_REVISION = "6038702010d777acf90ad30bc3c97913938bd2f6"
ROLLBACK = "217c40f831ec07073dcce8ce83fe025293df343382f64d7d50000c4b8e557cd9"
LABELS = ("Gaussian", "Skewed exponential", "Heavy-tailed", "Stationary AR(1)", "Contaminated normal")


def encode(value):
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode()


def package_identity(run, prior):
    base = json.loads(prior["EXECUTABLE_IDENTITY.json"])
    package = json_file(run / "package-verification.json")
    accepted, previous, current = map(Path, (base["accepted_v4_2"]["file"], base["usability"]["file"], package["executable"]))
    assert digest(accepted) == base["accepted_v4_2"]["sha256"]
    assert digest(previous) == base["usability"]["sha256"]
    assert current not in (accepted, previous) and digest(current) == package["executable_sha256"]
    rollback = json_file(Path("build/v4-1-final-response-verified-20261208/package-verification.json"))
    assert digest(Path(rollback["executable"])) == ROLLBACK
    a, b = previous.parent / "_internal", current.parent / "_internal"
    first = {item.relative_to(a) for item in a.rglob("*") if item.is_file()}
    second = {item.relative_to(b) for item in b.rglob("*") if item.is_file()}
    assert first == second
    common = first - {Path("build-identity.json")}
    assert all(digest(a / item) == digest(b / item) for item in common)
    prior_package = json_file(PRIOR / "usability-package/package-bytecode.json")
    assert package["external_extension"] == prior_package["external_extension"]
    matched = [name for name, spec in package["modules"].items() if spec["status"] == "match"]
    assert len(matched) == 206 and "n_crash.regime_quality" in matched
    assert not package["bundle_only_modules"] and not any(item["status"] == "different" for item in package["modules"].values())
    for name, expected in BACKUP_SHA.items():
        assert digest(BACKUP / name) == expected
    build = json_file(b / "build-identity.json")
    protected = ("requirements-studio-lock.txt", "n_crash/historical_regimes.py", "n_crash/regime_references.py",
                 "n_crash/temporal_diagnostics.py", "n_crash/datasets.py", "n_crash/ai_research.py",
                 "n_crash/research_tools.py", "n_crash/research_providers.py",
                 "docs/STABILIZATION_RESEARCH_PROTOCOL.md", "chrome_extension", "mobile")
    assert not subprocess.check_output(["git", "diff", "--name-only", USABILITY_REVISION, "--", *protected]).strip()
    lock = digest(Path(protected[0]))
    assert lock == base["dependency_lock_sha256"]
    return {"reliability_candidate": {"file": str(current), "sha256": package["executable_sha256"],
                                      "revision": build["revision"], "build_sha256": build["build_sha256"]},
            "previous_v4_2": base["accepted_v4_2"], "previous_v4_2_usability": base["usability"],
            "v4_1_rollback": {"file": rollback["executable"], "sha256": ROLLBACK}, "matching_modules": len(matched),
            "unchanged_runtime_files": len(common), "unchanged_backup_sha256": BACKUP_SHA,
            "unmodified_dependency_lock_sha256": lock}


def control_plot(summary):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    import numpy as np

    fig, (null, planted) = plt.subplots(1, 2, figsize=(11.8, 4.7), layout="constrained", sharey=True)
    markers = np.arange(len(FAMILIES))
    colors = ("#276582", "#a9482a")
    for i, size in enumerate(("8", "16")):
        for axis, scope in ((null, "null_summary"), (planted, "planted_summary")):
            values = [summary[family][scope]["blocks"][size]["production_family_rejection"] for family in FAMILIES]
            estimated = np.array([item["estimate"] for item in values])
            endpoints = np.array([item["wilson_95"] for item in values])
            errors = np.stack((estimated-endpoints[:, 0], endpoints[:, 1]-estimated))
            assert errors.min() > -1e-12
            axis.errorbar(estimated, markers + (i-.5) * .18, xerr=np.maximum(errors, 0.),
                          fmt="o", color=colors[i], capsize=3, label=f"{size}-round blocks")
    for axis, title in ((null, "Null windows rejected"), (planted, "Planted windows detected")):
        axis.set_xlim(-.04, 1.04)
        axis.set_xticks((0, .25, .50, .75, 1), ("0%", "25%", "50%", "75%", "100%"))
        axis.set_yticks(markers, LABELS)
        axis.grid(axis="x", color="#dddddd")
        axis.set_title(title)
    null.invert_yaxis()
    null.axvline(.05, color="#777777", linewidth=1, linestyle=":")
    handles, names = null.get_legend_handles_labels()
    fig.legend(handles, names, loc="outside lower center", ncol=2, frameon=False)
    fig.suptitle("Matched-block comparison · 96 independently evaluated windows per family and condition")
    null.set_xlabel("Rejection rate with 95% Wilson interval")
    planted.set_xlabel("Power with 95% Wilson interval")
    out = BytesIO()
    fig.savefig(out, format="png", dpi=180)
    plt.close(fig)
    return out.getvalue()


def proportion(item):
    low, high = item["wilson_95"]
    return f"{item['hits']}/{item['count']} · {item['estimate']:.1%} [{low:.1%}, {high:.1%}]"


def scientific_report(summary):
    rows = ["| Family | 8-round false positives | 16-round false positives | 8-round power | 16-round power |",
            "|---|---:|---:|---:|---:|"]
    sensitivity = ["| Family | 8-round false positives | 16-round false positives | 8-round power | 16-round power |",
                   "|---|---:|---:|---:|---:|"]
    alarms = ["| Family | Bayesian | CUSUM | PELT |", "|---|---:|---:|---:|"]
    for key, label in zip(FAMILIES, LABELS, strict=True):
        pair = [summary[key][kind]["blocks"][size] for kind in ("null_summary", "planted_summary") for size in ("8", "16")]
        rows.append("| " + " | ".join([label, *(proportion(item["production_family_rejection"]) for item in pair)]) + " |")
        sensitivity.append("| " + " | ".join([label, *(proportion(item["sensitivity_rejection"]) for item in pair)]) + " |")
        detectors = [summary[key]["null_summary"]["detectors"][method] for method in ("bayesian", "cusum", "pelt")]
        alarms.append("| " + " | ".join([label, *(proportion(item["any_alarm"]) if "any_alarm" in item else "Unavailable"
                                                   for item in detectors)]) + " |")
    nominal, calibrated, detectors = "\n".join(rows), "\n".join(sensitivity), "\n".join(alarms)
    return f"""# Matched-block reliability and independent references

The protocol at Git revision {PREREGISTRATION} locked the design before
evaluation. Five laws supplied 635 independent calibration windows and 960
held-out windows. Twenty scalar reference reconstructions covered block
membership, ECDF distances, effect calculations, sampled swap p-values,
Holm results and bootstrap quantiles. Those comparisons also passed against
the exact reliability executable's embedded code. A separate check compared
105 Wilson intervals with SciPy, with maximum absolute error below 0.000002.

## Existing three-endpoint test

{nominal}

Brackets give 95% Wilson score intervals. At 8-round blocks, the stationary
AR(1) false-positive estimate was 9.38% with a Wilson interval of 5.01% to
16.87%. Increasing the block size reduced the observed false positives and
reduced detection from 82/96 to 52/96 on this planted alternative. The paired
bootstrap covered zero in 78/96 median-log repeats and 73/96 tail-rate
repeats at the 8-round size under this null. Neither experiment establishes
nominal historical coverage. The KS percentile interval is descriptive.

The swap test requires joint invariance under the allowed within-pair swaps.
Stationary autocorrelation can persist across block boundaries. Holm
adjustment operates on the three endpoints for a fixed comparison, while
repeated selection of windows or sizes remains outside its guarantee.
The plus-one rule accounts for sampled swaps under the null assumptions.
[Winkler et al. on exchangeability](https://pmc.ncbi.nlm.nih.gov/articles/PMC4010955/)
[Phipson and Smyth on sampled p-values](https://pubmed.ncbi.nlm.nih.gov/21044043/)

## Separate research-only rank calibration

{calibrated}

The least-favorable synthetic rank rule gave zero power at the 8-round
size in the stationary AR(1) case and detected 43/96 planted windows at
16 rounds. It remains a reported sensitivity reference. Production
settings, archives, and inferential classifications are unchanged.

## Existing detector alarms on null windows

{detectors}

These are exploratory alarm rates. The outlier case gave 90/96 Bayesian null
alarms. Held-out power and within-32-round localization are reported in the
structured results. Earlier Bayesian evidence remains visible, including
24/192 Gaussian, 123/192 skewed, 144/192 heavy-tailed, and 184/192 stationary
dependent alarms and zero of 768 planted detections by the rejected
conservative calibration. No rejected setting entered production.
[Fearnhead and Rigaill on outlier sensitivity](https://doi.org/10.1080/01621459.2017.1385466)
"""


def collection_report(historical):
    a, b = historical["window_quality"]["windows"]
    qa = historical["window_quality"]
    exclusions = qa["cohort_exclusions"]
    return f"""# Historical collection quality

Requalification read {historical['source_rows_examined']:,} scoped source
records through the exclusive development cutoff. It reproduced all
{qa['dataset_count']:,} eligible observations and their original immutable
fingerprint in the approved archived snapshot. The capture, research,
provider archive and permitted-development sidecar retained their digests.

| Measurement | Reference | Comparison |
|---|---:|---:|
| Retained completed observations | {a['count']} | {b['count']} |
| Observed capture sessions | {len(a['sessions'])} | {len(b['sessions'])} |
| Identifier discontinuities | {a['identifier_discontinuities']} | {b['identifier_discontinuities']} |
| Long or overlapping same-session intervals | {a['long_or_overlapping_intervals']} | {b['long_or_overlapping_intervals']} |
| Longest uninterrupted run | {a['longest_run']} | {b['longest_run']} |
| Invalid retained chronology | {a['invalid_retained_chronology']} | {b['invalid_retained_chronology']} |
| Repeated retained identities | {a['repeated_retained_identities']} | {b['repeated_retained_identities']} |
| Median receipt lag | {a['median_receipt_lag_seconds']:.3f} s | {b['median_receipt_lag_seconds']:.3f} s |

The registered 8-, 16- and 32-round designs all yield zero complete matched
pairs. One shared session supplies no uninterrupted block of the minimum
length. This is the direct reason the comparison remains descriptive.
Provider identifiers and retained timestamps establish continuity under
the registered rule. Historical missing-round counts and capture
completeness remain unknown.

Among the original cohort exclusions, {exclusions['missing_provider_timestamps']:,}
had missing provider timestamps and {exclusions['started_without_completion']}
started without a recorded completion. The JSON contains per-window
first-seen exclusion counts separately from eligible round-start windows,
as well as actual capture session boundaries and observed receipt lags.

Independent synthetic captures demonstrate that duplicate observations
can be excluded before inference, impossible chronology is quarantined,
and missing observations, timing interruptions or incompatible sessions
withhold conditional inference. This reconstruction uses the exclusive
development cutoff and the prospective cohort remains sealed.
"""


def assemble(run):
    sealed = read_sealed_zip(Path("N_CRASH_V4_2_ADAPTIVE_VALIDATION_AUDIT.zip"), PRIOR_AUDIT, 33)
    packages = package_identity(run, sealed)
    executable = packages["reliability_candidate"]
    exact_sha = executable["sha256"]
    continuity = workload_continuity(run)
    workload = json_file(run / "continuous-workload/benchmark.json")
    ending = json_file(run / "continuous-exit.json")
    loaded = json_file(run / "loaded-native-modules.json")
    assert workload["executable_sha256"] == exact_sha == loaded["executable_sha256"] == continuity["executable_sha256"]
    assert {"_internal/Qt6Core.dll", "_internal/Qt6WebEngineCore.dll"} <= loaded["modules"].keys()
    assert workload["build"]["revision"] == executable["revision"] and not workload["window_closed_early"]
    assert ending["fixture_unchanged"] and ending["released_temporary_awake_request"]
    assert ending["eligible_jobs"]["unfinished_eligible"] == ending["eligible_jobs"]["unexported_eligible"] == 0
    assert workload["gui_heartbeat_samples"] > 25000 and workload["gui_heartbeat_p95_ms"] < 100
    assert workload["loopback_browser_loaded"] and workload["chart_interactions"] and workload["report_exports"]
    research_workload = workload["ai_research_workload"]
    assert research_workload["archive_integrity"] == research_workload["network_requests"] == 0
    assert research_workload["sessions_verified"] >= 6
    assert workload["recovery"] == {"worker_exit_injected": True, "lease_expired_events": 1, "job_completed": True}
    assert all(not workload[key] for key in ("worker_errors", "experiment_failures", "application_errors"))
    active = json_file(run / "sustained-regime-receipt.json")
    assert active["executable_sha256"] == exact_sha and active["frozen_fixture_unchanged"]
    monitor_path = run / "continuous-monitor.jsonl"
    assert {json.loads(line)["pid"] for line in monitor_path.read_text(encoding="utf-8").splitlines()} == {active["desktop_pid"]}
    assert active["desktop_pid"] == active["monitor_start"]["pid"] == active["monitor_end"]["pid"]
    assert active["cancelled_result"] is None and active["cancellation_events"][-2:] == ["cancelling", "cancelled"]
    export = run / f"sustained-regime-export-{active['verified_experiment'][:8]}.json"
    report = json_file(export)
    assert report["result_sha256"] == active["result_sha256"]
    assert report["verification"]["passed"] and report["verification"]["verification_sha256"] == active["verification_sha256"]
    baseline = test_ids((PRIOR / "full.xml").read_bytes())
    current = test_ids((run / "full.xml").read_bytes())
    assert len(baseline) == 822 and baseline <= current and len(current) == 823
    assert "pass 4" in (run / "javascript.log").read_text(encoding="utf-8")
    native_dir = run / "packaged-native"
    native = json_file(native_dir / "native-regime-acceptance.json")
    assert len(native["checks"]) == 20 and native["heartbeat_ms_p95"] < 100 and native["provider_attempts"] == 0
    historical = json_file(run / "historical-collection.json")
    assert historical["source_matches_frozen_snapshot"] and historical["source_unchanged"]
    assert historical["ai_scientific_status"] == "unverified" and historical["new_provider_requests"] == 0
    assert historical["window_quality"]["matched_complete_pairs"] == {"8": 0, "16": 0, "32": 0}
    packaged_history = json_file(run / "packaged-historical-reconstruction.json")
    assert packaged_history["package_sha256"] == exact_sha and packaged_history["identical_historical_evidence"]
    desktop = json_file(run / "real-desktop-review.json")
    assert desktop["package_sha256"] == exact_sha and desktop["reopened_session"] == historical["ai_session"]
    assert desktop["matched_complete_pairs"] == historical["window_quality"]["matched_complete_pairs"]
    assert desktop["source_archive_sha256"] == historical["historical_archive_sha256"]
    assert desktop["source_and_reopened_sqlite_rows_identical"] and desktop["new_provider_attempts"] == 0
    boundary = json_file(run / "ai-verification-boundaries.json")
    assert boundary["package_sha256"] == exact_sha and boundary["external_provider_attempts"] == 0
    assert [item["claim_classification"]["status"] for item in boundary["controls"].values()] == ["unverified", "rejected", "verified"]
    references = json_file(run / "packaged-mathematical-reference.json")
    assert references["package_sha256"] == exact_sha and references["exact_packaged_reconstructions"] == 20
    assert references["disjoint"] and references["independent_calibration_ids"] == 635 and references["independent_evaluation_ids"] == 960
    assert references["independent_wilson_checks"] == 105 and references["maximum_wilson_error_vs_scipy"] < 2e-6
    controls = run / "controls"
    science = json_file(controls / "synthetic-reliability.json")
    assert science["protocol"]["preregistration"] == PREREGISTRATION
    contents = {
        "EXECUTABLE_VERIFICATION.json": encode(packages), "FULL_SUSTAINED_BENCHMARK.json": encode(workload),
        "WORKLOAD_CONTINUITY.json": encode(continuity), "WORKLOAD_EXIT.json": encode(ending),
        "WORKLOAD_LOADED_MODULES.json": encode(loaded), "WORKLOAD_MONITOR.jsonl": monitor_path.read_bytes(),
        "SUSTAINED_LOCAL_PROVIDER_RECEIPT.json": (run / "continuous-workload/mock-research-receipt.json").read_bytes(),
        "SUSTAINED_REGIME_RECEIPT.json": encode(active), "SUSTAINED_REGIME_EXPORT.json": export.read_bytes(),
        "REGRESSION_IDENTITIES.json": encode({"previous": len(baseline), "current": len(current), "added": sorted(current-baseline)}),
        "PYTHON_JUNIT.xml": (run / "full.xml").read_bytes(), "JAVASCRIPT_TESTS.log": (run / "javascript.log").read_bytes(),
        "V4_2_PROGRESS.md": Path("V4_2_PROGRESS.md").read_bytes(), "PREREGISTERED_PROTOCOL.md": PROTOCOL.read_bytes(),
        "SYNTHETIC_CONTROL_RESULTS.json": encode(science), "SYNTHETIC_TRIAL_RECEIPTS.json": (controls / "all-trials.json").read_bytes(),
        "COLLECTION_ARTIFACT_CONTROLS.json": (controls / "collection-artifacts.json").read_bytes(),
        "INDEPENDENT_MATHEMATICAL_REFERENCES.json": encode(references),
        "STATISTICAL_RELIABILITY.md": scientific_report(science).encode(), "STATISTICAL_RELIABILITY.png": control_plot(science),
        "HISTORICAL_COLLECTION_QUALITY.json": encode(historical),
        "HISTORICAL_COLLECTION_QUALITY.md": collection_report(historical).encode(),
        "PACKAGED_HISTORICAL_RECONSTRUCTION.json": encode(packaged_history),
        "PACKAGED_REAL_DESKTOP_REOPEN.json": encode(desktop),
        "AI_VERIFICATION_BOUNDARIES.json": encode(boundary),
        "prior/PREVIOUS_DETECTOR_RESULTS.json": sealed["FALSE_POSITIVE_AND_POWER.json"],
        "prior/PREVIOUS_BAYESIAN_NEGATIVE_CONTROL.json": sealed["LEGACY_15_OF_24_REPRODUCTION.json"],
        "prior/HISTORICAL_CODEX_ARCHIVE_REOPENED.json": sealed["HISTORICAL_ARCHIVE_REOPENED.json"],
        "prior/HISTORICAL_CODEX_APPROVED_MCP_RECEIPT.json": sealed["AUTHENTICATED_MCP_RECEIPT.json"],
    }
    contents["AI_RESEARCH_VERIFICATION.md"] = f"""# Archived Codex research and verification boundaries

The packaged desktop reopened historical session `{desktop['reopened_session']}`
from a disposable copy. Its outcome is `{desktop['reopened_state']}` and its
scientific classification remains `unverified`. The previously approved MCP
receipt is included as preserved execution evidence. No new provider calls
were made. The copy and original contained identical archived rows.

| Evidence | Verification scope |
|---|---|
| Historical descriptive comparison | Independent replay verifies the immutable windows and arithmetic. The comparison has zero matched blocks. |
| Synthetic mathematical result | The registered fixture defines the independent reference and its domain. |
| Provider execution and archive receipts | The receipts establish execution, tool invocation, preserved results and successful reopening. |
| AI explanations and proposed statistical relationships | Separate independent testing is required. Their classification remains unverified. |
| Historical formula asserted from aggregate evidence | The packaged control rejects the claim while preserving its receipt. |

The previous exact-preview approval remains consumed. Future submissions use
the existing bounded aggregate and explicit approval workflow with the
exclusive development cutoff and prospective cohort seal.
""".encode()
    for name in ("native-regime-acceptance.json", "regime-distribution.png", "regime-timeline.png",
                 "regime-verification.png", "regime-preview.png", "regime-collection-quality.png",
                 "regime-verification-boundaries.png"):
        contents[f"native/{name}"] = (native_dir / name).read_bytes()
    contents["REMAINING_LIMITATIONS.md"] = f"""# Reliability acceptance and remaining limitations

The exact reliability executable ran continuously for {workload['seconds']:.3f}
seconds at {workload['gui_heartbeat_p95_ms']:.2f} ms heartbeat p95. Its native
workspace checks cover collection limitations, prior null alarms, the
independent receipt, and archived AI status. The accepted versions and
verified rollback backups were preserved.

- Historical completeness and historical exchangeability remain unknown.
  The approved windows support descriptive measurements. Block-size
  sensitivity cannot restore missing uninterrupted evidence.
- Power and false-positive estimates apply to the registered synthetic laws,
  tested shift and sample sizes. Named detector alarms remain exploratory.
- The historical Codex archive reopens intact. AI explanations and untested
  hypotheses remain unverified. The packaged local controls reject a
  historical expression even when its archive checks pass, while a separate
  exact synthetic reference can verify the same expression on its registered
  fixture. No paid repeat or new outbound submission occurred in this phase.
- Development-only retrospective scope and the sealed prospective cohort
  remain in force.
""".encode()
    return write_archive(Path("N_CRASH_V4_2_STATISTICAL_RELIABILITY_AUDIT.zip"), contents)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    checksum, count = assemble(parser.parse_args().run)
    print(json.dumps({"sha256": checksum, "payload_files": count}))
