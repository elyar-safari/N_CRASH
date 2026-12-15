"""Seal the detector study, single authenticated attempt, and Windows validation."""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import subprocess

from scripts.accept_v4_2_historical_aggregate import ACCEPTED, ARCHIVE, ARCHIVED, COHORT, PREVIEW, REVISION
from scripts.build_v4_1_companion_audit import write_archive
from scripts.build_v4_1_release_acceptance_audit import digest, json_file, read_sealed_zip, test_ids
from scripts.build_v4_2_adaptive_research_audit import BACKUP, BACKUP_SHA, ROLLBACK
from scripts.validate_v4_2_detectors import PREREGISTRATION, PROTOCOL
from scripts.verify_v4_workload_continuity import verify as workload_continuity


PREVIOUS = Path("build/v4-2-adaptive-20261208")
BASELINE_AUDIT = "a804fc20874e614523c5379c73704b7eab82ba2694dae0070b47c198d45421a4"
FIRST_APPROVAL = "d75d1b4017ce0e5d803586162db34194c68348867ea53d67e8412e7f18ac24b0"
APPROVAL = "7c6975c583de4e34d6d94c7e783a62db98cca490490fac46fef4ff06d18414da"
TOOL = "83499fa7f75ed82a0034fc21c1c7568f38a90c3fd965bcec5e8cff76eab57115"
FAMILIES = ("gaussian", "skewed", "heavy_tailed", "stationary_ar")
LABELS = ("Gaussian", "Skewed exponential", "Heavy-tailed |t₃|", "Stationary AR(1)")


def encode(value):
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode()


def historical_capture_diagnostics(dataset, windows):
    from n_crash.datasets import load_dataset
    from n_crash.historical_regimes import FEED
    from n_crash.research_data import microseconds

    manifest, frozen = load_dataset(ARCHIVED, dataset)
    assert manifest["fingerprint"] == COHORT
    output = []
    for window in windows:
        start, end = map(microseconds, (window["start"], window["end_exclusive"]))
        streams = defaultdict(list)
        for row in frozen:
            if start <= row.start <= row.crash <= row.available < end:
                streams[row.session].append(row)
        steps = Counter()
        for stream in streams.values():
            for left, right in zip(stream, stream[1:]):
                a, b = FEED.fullmatch(left.identifier), FEED.fullmatch(right.identifier)
                if a and b:
                    steps[int(b[1]) - int(a[1])] += 1
        assert sum(map(len, streams.values())) == window["count"]
        assert sum(count for step, count in steps.items() if step != 1) == window["collection"]["provider_identifier_discontinuities"]
        output.append({"elapsed_hours": (end - start) / 3_600_000_000, "sessions": len(streams),
                       "adjacent_unit_increment_pairs": steps[1], "adjacent_nonunit_increment_pairs": sum(steps.values()) - steps[1],
                       "interpretation": "Provider identifier increments describe the retained stream. They do not count missing observations."})
    return output


def installed_packages(run):
    base = json_file(PREVIOUS / "closure-package/package-bytecode.json")
    candidate = json_file(run / "usability-package/package-bytecode.json")
    accepted, new = Path(base["executable"]), Path(candidate["executable"])
    assert digest(accepted) == base["executable_sha256"] == ACCEPTED
    assert digest(new) == candidate["executable_sha256"] and accepted != new
    rollback = json_file(Path("build/v4-1-final-response-verified-20261208/package-verification.json"))
    assert digest(Path(rollback["executable"])) == ROLLBACK
    a, b = accepted.parent / "_internal", new.parent / "_internal"
    a_files = {item.relative_to(a) for item in a.rglob("*") if item.is_file()}
    b_files = {item.relative_to(b) for item in b.rglob("*") if item.is_file()}
    assert a_files == b_files
    common = a_files - {Path("build-identity.json")}
    for item in common:
        assert digest(a / item) == digest(b / item), item
    assert candidate["external_extension"] == base["external_extension"]
    matches = [name for name, spec in candidate["modules"].items() if spec["status"] == "match"]
    assert len(matches) == 205 and not candidate["bundle_only_modules"]
    assert not any(item["status"] == "different" for item in candidate["modules"].values())
    for name, expected in BACKUP_SHA.items():
        assert digest(BACKUP / name) == expected
    candidate_build = json_file(b / "build-identity.json")
    protected = ("requirements-studio-lock.txt", "n_crash/temporal_diagnostics.py", "n_crash/historical_regimes.py",
                 "n_crash/regime_references.py", "n_crash/datasets.py", "docs/STABILIZATION_RESEARCH_PROTOCOL.md",
                 "chrome_extension", "mobile")
    assert not subprocess.check_output(["git", "diff", "--name-only", REVISION, "--", *protected]).strip()
    return {"accepted_v4_2": {"file": str(accepted), "sha256": ACCEPTED, "revision": REVISION},
            "v4_1_rollback_sha256": ROLLBACK, "matched_modules": len(matches), "unchanged_runtime_files": len(common),
            "unchanged_backup_sha256": BACKUP_SHA, "dependency_lock_sha256": digest(Path(protected[0])),
            "usability": {"file": str(new), "sha256": candidate["executable_sha256"],
                          "revision": candidate_build["revision"], "build_sha256": candidate_build["build_sha256"]}}


def historical_evidence(run):
    first, second = (run / name for name in ("historical-codex", "historical-codex-verified-harness"))
    assert digest(first / PREVIEW) == FIRST_APPROVAL and digest(second / PREVIEW) == APPROVAL
    first_preview = json_file(first / PREVIEW)
    with closing(sqlite3.connect((first / ARCHIVE).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        first_session = first_preview["session"]
        attempt, = db.execute("SELECT sequence,provider FROM attempts WHERE session=?", (first_session,))
        reports, = db.execute("SELECT count(*) FROM reports WHERE session=?", (first_session,)).fetchone()
        assert attempt == (1, "codex") and reports == 0
    first_checkpoint = {"preview_sha256": FIRST_APPROVAL, "session": first_session, "local_attempt_rows": 1,
                        "provider_process_launched": False, "provider_reports": 0,
                        "failure": "The observer stopped before process creation when the memory-limit keyword was absent.",
                        "resolution": "The harness used the registered runner identity, and a local fixture proved memory-limit forwarding."}
    result = json_file(second / "authenticated-historical-result.json")
    archive = result["archive"]
    report, = archive["reports"]
    cli = result["cli_observation"]
    assert result["status"] == "passed" and result["attempts"] == [[1, "codex"]]
    assert result["preview_sha256"] == APPROVAL and result["package_sha256"] == ACCEPTED
    assert cli["cli_exit_code"] == 0 and cli["turn_completed"] and cli["cli_process_created"]
    tool = {"name": "statistical_assumptions", "input_sha256": TOOL, "result_sha256": TOOL}
    assert report["tool_calls"] == result["tool_receipts"] == cli["local_broker_journal"] == [tool]
    event, = cli["observed_mcp_events"]
    assert event["approved_tool"] and event["typed_arguments_match"]
    assert event["typed_arguments"] == {"input_sha256": TOOL, "arguments": {}}
    response = report["cli_evidence"]
    assert response["corroborated_calls"] == [{**tool, "arguments": {}}]
    assert response["final_channel"] == "codex_last_message_file_and_event" and response["stage"] == "validated"
    assert response["last_corroborated_tool_event"] < response["selected_response"]["index"]
    assert report["provider_memory"]["peak_bytes"] <= 1536 * 1024**2
    assert report["verification"]["status"] == "unverified" and report["report"]["expression"] == ""
    reopened = json_file(second / "historical-codex-archive-reopened.json")
    assert reopened["verification"] == result["verification"] and reopened["report_count"] == 1
    assert reopened["verification"]["status"] == "independently_reconstructed"
    provenance = json_file(second / "historical-archive-provenance.json")
    assert provenance["original_research_sha256"] == digest(ARCHIVED) and provenance["dataset_sha256"] == COHORT
    local = json_file(second / "historical-verification-export.json")
    aggregate = archive["evidence"]["historical_summary"]
    independent = local["verification"]
    assert all(independent["checks"][key] for key in
               ("exclusive_observation_cutoff", "dataset_identity", "historical_regime_references"))
    assert local["result_sha256"] == aggregate["result_sha256"]
    assert independent["verification_sha256"] == aggregate["verification_sha256"]
    assert aggregate["inference"]["status"] == "descriptive_only" and aggregate["inference"]["matched_block_pairs"] == 0
    assert [row["count"] for row in aggregate["windows"]] == [256, 256]
    review = {"provenance": provenance, "independent_verification": independent,
              "observed_windows": [{key: item[key] for key in ("start", "end_exclusive", "count", "mean", "median", "tail_rate")}
                                   for item in aggregate["windows"]],
              "local_capture_diagnostics": historical_capture_diagnostics(provenance["dataset_id"], aggregate["windows"]),
              "comparison": aggregate["comparison"], "inference": aggregate["inference"],
              "provider_interpretation": "The report's rounded means, medians, tail counts and distances agree with the verified aggregate. "
                                         "The conclusions remain descriptive and the interpretation remains unverified.",
              "external_attempts": 1}
    return result, {"HISTORICAL_AGGREGATE_VERIFICATION.json": encode(review),
                    "AUTHENTICATED_HISTORICAL_CODEX_RESULT.json": encode(result),
                    "AUTHENTICATED_MCP_RECEIPT.json": encode({"tool": tool, "typed_arguments": event["typed_arguments"]}),
                    "HISTORICAL_ARCHIVE_REOPENED.json": encode(reopened),
                    "FIRST_PRELAUNCH_FAILURE.json": encode(first_checkpoint),
                    PREVIEW: (second / PREVIEW).read_bytes()}


def calibration_figure(summaries):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    import numpy as np

    fig, (null, changes) = plt.subplots(1, 2, figsize=(12, 4.8), layout="constrained", sharey=True)
    palette = ("#ae3d32", "#285b8b", "#3d795b", "#554783")
    methods = ("bayesian", "cusum", "pelt", "reference")
    titles = ("Bayesian", "CUSUM", "PELT", "Calibrated Bayesian")
    y = np.arange(len(FAMILIES))
    for number, (method, label, color) in enumerate(zip(methods, titles, palette, strict=True)):
        for shifted, axis in ((False, null), (True, changes)):
            values = [summaries[family + ("_planted" if shifted else "")] for family in FAMILIES]
            metric = "localized_within_32_rounds" if shifted else "any_window_alarm"
            results = [item["calibrated_rejections"] if method == "reference" else item[method].get(metric)
                       for item in values]
            if any(item is None for item in results):
                continue
            rates = np.array([item["estimate"] for item in results])
            interval = np.array([item["wilson_95"] for item in results])
            errors = np.stack((rates - interval[:, 0], interval[:, 1] - rates))
            assert errors.min() >= -1e-12
            axis.errorbar(rates, y + (number - 1.5) * .16,
                          xerr=np.maximum(errors, 0.),
                          color=color, fmt="o", markersize=4, capsize=3, label=label)
    for axis in (null, changes):
        axis.set_xlim(-.04, 1.04)
        axis.set_xticks((0, .25, .5, .75, 1), ("0%", "25%", "50%", "75%", "100%"))
        axis.set_yticks(y, LABELS)
        axis.set_axisbelow(True)
        axis.grid(axis="x", color="#dddddd")
    null.axvline(.05, color="#787878", linestyle=":", linewidth=1)
    null.set_title("Null windows with an alarm or rejection")
    changes.set_title("Planted shifts localized within 32 rounds*")
    null.invert_yaxis()
    handles, names = changes.get_legend_handles_labels()
    fig.legend(handles, names, loc="outside lower center", ncol=len(handles), frameon=False)
    fig.suptitle("Retrospective detector controls · 192 held-out windows per family")
    changes.set_xlabel("*Calibrated Bayesian values indicate any window rejection.")
    null.set_xlabel("95% Wilson intervals")
    result = BytesIO()
    fig.savefig(result, format="png", dpi=170)
    plt.close(fig)
    return result.getvalue()


def detector_evidence(run):
    source = run / "detector-controls"
    exact = run / "exact-detector-controls"
    reports = json_file(source / "detector-summary.json")
    for name in ("detector-trials.json", "detector-summary.json"):
        assert digest(source / name) == digest(exact / name)
    reproduced = json_file(run / "prior-15-of-24-reproduced.json")
    assert reproduced["detectors"]["bayesian"]["null_window_alarms"] == 15
    bytecode = json_file(run / "exact-detector-bytecode.json")
    assert bytecode["same_numerical_receipts"] and "n_crash.temporal_diagnostics" in bytecode["modules"]
    artifacts = json_file(source / "collection-artifacts.json")
    assert artifacts["timestamp"]["manifest"]["excluded"]["incorrect_event_order"] == 1
    assert artifacts["duplicate"]["manifest"]["excluded"]["duplicate_observation"] == 1
    assert all(artifacts[key]["inference"]["status"] == "descriptive_only" for key in
               ("missing", "interruption", "session", "timestamp"))

    def rate(item):
        low, high = item["wilson_95"]
        return f"{item['count']}/{item['n']} · {item['estimate']:.1%} [{low:.1%}, {high:.1%}]"

    table = ["| Null family | Bayesian | CUSUM | PELT | Calibrated rejection |", "|---|---:|---:|---:|---:|"]
    for family, label in zip(FAMILIES, LABELS, strict=True):
        summary = reports[family]
        row = [label, *(rate(summary[name]["any_window_alarm"]) for name in ("bayesian", "cusum", "pelt")),
               rate(summary["calibrated_rejections"])]
        table.append("| " + " | ".join(row) + " |")
    sensitivity = reports["skewed"]["bayesian_sensitivity"]
    lines = "\n".join(table)
    audit = f"""# Detector calibration and uncertainty

The exact accepted detector reproduced 15 alarms in 24 earlier skewed null windows.
The new protocol was committed at {PREREGISTRATION} before evaluation. It ran
1,020 independent calibration windows, 1,536 held-out windows across eight
families, and independent recurrence reconstruction on 64 held-out sequences.

{lines}

Brackets contain 95% Wilson intervals. The default Bayesian scan uses plug-in
Gaussian reference variance and a Gaussian prior around the reference mean.
It scans short run-length mass after a warm-up using a constant hazard, a cap
of 240 and a cooldown. A posterior mass cutoff of 0.55 supplies no window-wide
false-positive guarantee. Dependence clusters surprises, and isolated
heavy-tail observations can receive small predictive likelihood under the
fixed Gaussian model. [Adams and MacKay, Bayesian Online Changepoint Detection](https://arxiv.org/abs/0710.3742)

On the skewed null, the two hazard settings produced
{sensitivity['hazard_120']['count']} and {sensitivity['hazard_480']['count']} alarms.
The two prior weights produced {sensitivity['prior_weight_025']['count']} and
{sensitivity['prior_weight_4']['count']}. The two prior-center offsets produced
{sensitivity['prior_center_lower']['count']} and {sensitivity['prior_center_upper']['count']}.
The saved trials include sensitivity and early-alarm behavior for each
family, including the planted alternatives.

The conservative across-family rank calibration rejected 0 of 768 null
windows and 0 of 768 planted windows. Its rounded zero rejection rates do
not establish usable sensitivity. The original detector remains exploratory
and the candidate was rejected. PELT's performance here concerns the
registered simulated shifts. Other shifts, lengths and histories require
their own reference. [Fearnhead and Rigaill, Changepoint Detection in the Presence of Outliers](https://doi.org/10.1080/01621459.2017.1385466)

The eight-window results report alarms with any selected window separately
from Holm-adjusted empirical p-values under the registered laws. The archive's
original Holm correction covers only the three endpoints in one comparison.
Repeated selection of historical windows has no validated family-wide error
bound. Wilson intervals in the audit are marginal and based on the independent
simulations or independent eight-window groups.

Missing rows, timing discontinuities and disjoint sessions withheld conditional
historical inference. One impossible receipt was quarantined, which left a
collection discontinuity. The duplicate observation was excluded and the
eligible sample remained 512, with insufficient statistical evidence.
Identifier gaps cannot establish the number of missing rounds.
"""
    contents = {"DETECTOR_CALIBRATION.md": audit.encode(), "DETECTOR_CONTROLS.png": calibration_figure(reports),
                "SYNTHETIC_CONTROL_TRIALS.json": (source / "detector-trials.json").read_bytes(),
                "FALSE_POSITIVE_AND_POWER.json": (source / "detector-summary.json").read_bytes(),
                "COLLECTION_ARTIFACTS.json": encode(artifacts), "LEGACY_15_OF_24_REPRODUCTION.json": encode(reproduced),
                "EXACT_DETECTOR_BYTECODE.json": encode(bytecode), "PREREGISTERED_PROTOCOL.md": PROTOCOL.read_bytes()}
    return contents


def assemble(run):
    read_sealed_zip(Path("N_CRASH_V4_2_ADAPTIVE_RESEARCH_AUDIT.zip"), BASELINE_AUDIT, 25)
    packages = installed_packages(run)
    continuity = workload_continuity(run)
    benchmark = json_file(run / "continuous-workload/benchmark.json")
    end = json_file(run / "continuous-exit.json")
    loaded = json_file(run / "loaded-native-modules.json")
    assert end["fixture_unchanged"] and end["released_temporary_awake_request"]
    assert benchmark["executable_sha256"] == ACCEPTED and benchmark["build"]["revision"] == REVISION
    assert loaded["executable_sha256"] == ACCEPTED
    assert benchmark["gui_heartbeat_samples"] > 25000 and benchmark["gui_heartbeat_p95_ms"] < 100
    assert benchmark["chart_interactions"] and benchmark["report_exports"] and not benchmark["window_closed_early"]
    assert benchmark["ai_research_workload"]["sessions_verified"] >= 6 and benchmark["loopback_browser_loaded"]
    assert all(not benchmark[key] for key in ("worker_errors", "experiment_failures", "application_errors"))
    sustained = json_file(run / "sustained-regime-receipt.json")
    assert sustained["executable_sha256"] == ACCEPTED and sustained["cancelled_result"] is None
    assert sustained["frozen_fixture_unchanged"] and sustained["cancellation_events"][-2:] == ["cancelling", "cancelled"]
    assert sustained["desktop_pid"] == sustained["monitor_start"]["pid"] == sustained["monitor_end"]["pid"]
    export = run / f"sustained-regime-export-{sustained['verified_experiment'][:8]}.json"
    report = json_file(export)
    assert report["result_sha256"] == sustained["result_sha256"] and report["verification"]["passed"]
    before = test_ids((PREVIOUS / "full-closure.xml").read_bytes())
    after = test_ids((run / "full.xml").read_bytes())
    assert before <= after and len(after) >= 822
    assert "pass 4" in (run / "javascript.log").read_text(encoding="utf-8")
    native_dir = run / "usability-packaged"
    native = json_file(native_dir / "native-regime-acceptance.json")
    assert len(native["checks"]) == 17 and native["heartbeat_ms_p95"] < 100 and native["provider_attempts"] == 0
    external, historical = historical_evidence(run)
    contents = {**historical, **detector_evidence(run),
                "EXECUTABLE_IDENTITY.json": encode(packages), "FULL_1800_SECOND_BENCHMARK.json": encode(benchmark),
                "WORKLOAD_CONTINUITY.json": encode(continuity), "WORKLOAD_EXIT.json": encode(end),
                "WORKLOAD_LOADED_MODULES.json": encode(loaded),
                "WORKLOAD_MONITOR.jsonl": (run / "continuous-monitor.jsonl").read_bytes(),
                "SUSTAINED_REGIME_RECEIPT.json": encode(sustained), "SUSTAINED_REGIME_EXPORT.json": export.read_bytes(),
                "REGRESSION_IDENTITIES.json": encode({"previous": len(before), "current": len(after),
                                                     "missing": [], "extra": sorted(after - before)}),
                "PYTHON_JUNIT.xml": (run / "full.xml").read_bytes(),
                "JAVASCRIPT_TESTS.log": (run / "javascript.log").read_bytes(),
                "V4_2_PROGRESS.md": Path("V4_2_PROGRESS.md").read_bytes()}
    for name in ("native-regime-acceptance.json", "regime-distribution.png", "regime-timeline.png",
                 "regime-verification.png", "regime-preview.png"):
        contents[f"usability/{name}"] = (native_dir / name).read_bytes()
    usage = external["archive"]["reports"][0]["usage"]
    peak = external["archive"]["reports"][0]["provider_memory"]["peak_bytes"] / 1024**2
    contents["VALIDATION_SUMMARY.md"] = f"""# N_CRASH V4.2 adaptive validation

The accepted V4.2 binary completed {benchmark['seconds']:.3f} seconds at
{benchmark['gui_heartbeat_p95_ms']:.2f} ms GUI heartbeat p95. The same worker
completed and cancelled additional regime studies on an immutable disposable
snapshot. Independent verification and exports accompanied the chart, database
and local provider workload. The measured original binary and the separate
usability build retain their own identities.

The approved historical aggregate comprised two chronological windows of 256
rounds. The audit verified zero matched blocks. The median increased from
1.875× to 2.130× in the retained observations. Capture differences and
sampling uncertainty prevent a distribution conclusion from these windows.
The authenticated historical Codex report agreed with this descriptive scope.
It recorded one provider-originated statistical_assumptions call with empty
typed arguments. The structured report and tool receipt reopened in a fresh
process. Research interpretation remains unverified.

Codex reported {usage['input_tokens']:,} input tokens, {usage['cached_input_tokens']:,}
cached input tokens and {usage['output_tokens']:,} output tokens. Peak committed
process-tree memory was {peak:.2f} MiB against a 1,536 MiB limit. The earlier
approved harness recorded one local attempt before it stopped and launched no
external provider process.
""".encode()
    contents["REMAINING_LIMITATIONS.md"] = b"""# Remaining limitations

- The Bayesian detector is exploratory. The preregistered calibration candidate showed no useful planted-shift detection and was kept separate from production.
- Synthetic calibration applies only to the registered laws and designs. The effect of capture selection and unknown dependence remains unresolved in real historical windows.
- The independently verified historical report contains descriptive measurements. The provider's explanations remain unverified hypotheses.
- The 30-minute continuous benchmark applies to the previously accepted exact V4.2 executable. The separately built Windows usability candidate has its own packaged control acceptance.
- Authenticated providers receive only the expressly approved retrospective aggregate. The historical data capture, dependency lock and sealed prospective cohorts retain their existing boundaries.
"""
    return write_archive(Path("N_CRASH_V4_2_ADAPTIVE_VALIDATION_AUDIT.zip"), contents)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    checksum, count = assemble(args.run)
    print(json.dumps({"sha256": checksum, "payload_files": count}))
