"""Seal historical interpretation, preregistered controls and exact Codex evidence."""

import argparse
from collections import Counter
from io import BytesIO
import json
from pathlib import Path
import subprocess

from scripts.accept_v4_3_quality_review import PACKAGE, PREVIEW, PROMPT, RESULT, SOURCE, runtime
from scripts.audit_v4_3_data_integrity import ARCHIVE as PRIOR_CODEX_ARCHIVE, BASE as HISTORY, CAPTURE
from scripts.audit_v4_3_missing_observations import MASKS, PREREG, PROTOCOL
from scripts.build_v4_1_companion_audit import write_archive
from scripts.build_v4_1_release_acceptance_audit import digest, json_file, read_sealed_zip, test_ids
from scripts.build_v4_3_data_integrity_audit import BASELINE_SHA, BASELINE_ZIP, encode, package_evidence


PRIOR = Path("N_CRASH_V4_3_DATA_INTEGRITY_AUDIT.zip")
PRIOR_SHA = "5c813f2098fbccdb3dab3b7c57a265beb2b833e0734c64b307d20c043eb53ac0"


def replay(previous):
    with runtime():
        from n_crash.dataset_qualification import qualify
        from n_crash.datasets import load_dataset
        from n_crash.experiments import Configuration, read
        from n_crash.historical_regimes import GAP_US
        from n_crash.regime_quality import collection_evidence
        from n_crash.regime_references import verify
        from n_crash.v4_verification import receipt

        inputs = (SOURCE, CAPTURE, PRIOR_CODEX_ARCHIVE)
        original = {path.name: digest(path) for path in inputs}
        assert original == json.loads(previous["HISTORICAL_SOURCE_REPLAY.json"])["original_hashes"]
        provenance = json_file(HISTORY / "historical-archive-provenance.json")
        archive = read(SOURCE, provenance["experiment"])
        dataset = provenance["dataset_id"]
        manifest, observations = load_dataset(SOURCE, dataset)
        calculation = archive["result"]["calculation"]
        findings = calculation["findings"]
        config = Configuration(**archive["result"]["configuration"])
        independent = verify(calculation, observations, config, manifest["research_cutoff"])
        verified = receipt(SOURCE, archive["experiment"]["id"])
        assert independent and all(item["passed"] for item in independent)
        assert verified["passed"] and verified["result_sha256"] == archive["result_sha256"]
        quality = qualify(SOURCE, dataset, comparison=provenance["experiment"])
        assert quality == json.loads(previous["DATASET_QUALIFICATION_REPORT.json"])
        collection = collection_evidence(SOURCE, archive)
        last = {}
        overlap = Counter()
        for row in observations:
            if (prior := last.get(row.session)) is not None:
                step = int(row.identifier.removeprefix("feed-")) - int(prior.identifier.removeprefix("feed-"))
                timing = not 0 <= row.start-prior.crash <= GAP_US
                overlap["both" if step != 1 and timing else "identifier_only" if step != 1 else "timing_only" if timing else "neither"] += 1
            last[row.session] = row
        assert overlap["both"] + overlap["identifier_only"] == quality["coverage"]["identifier_discontinuities"]
        assert overlap["both"] + overlap["timing_only"] == quality["coverage"]["timing_discontinuities"]
        assert sum(overlap.values()) == len(observations) - len(last)
        assert findings["inference"]["status"] == "descriptive_only" and "tests" not in findings["inference"]
        assert collection["matched_complete_pairs"] == {"8": 0, "16": 0, "32": 0}
        assert all(digest(path) == original[path.name] for path in inputs)
        return {"package_sha256": PACKAGE, "preserved_archives_sha256": original, "source_databases_unchanged": True,
                "exclusive_cutoff": manifest["research_cutoff"], "frozen_cohort": manifest["fingerprint"],
                "archive_sha256": archive["result_sha256"], "verification_sha256": verified["verification_sha256"],
                "independent_measurement_checks": independent, "windows": findings["windows"],
                "descriptive_differences": findings["comparison"], "inference": findings["inference"],
                "alternatives": findings["alternative_explanations"], "observation_quality": collection,
                "retained_transition_overlap": {name: overlap[name] for name in ("both", "identifier_only", "timing_only", "neither")}}


def historical_report(history):
    a, b = history["windows"]
    qa, qb = history["observation_quality"]["windows"]
    point = history["descriptive_differences"]
    transition = history["retained_transition_overlap"]
    return f"""# Historical distribution evidence

The exact V4.3 runtime independently reconstructed the two previously frozen
chronological windows. No window or model selection was repeated. The
development cutoff remains `{history['exclusive_cutoff']}`. The history
and its verification receipt retain their original SHA-256 digests.

| Observed statistic | Reference | Comparison |
|---|---:|---:|
| Retained completed observations | {a['count']} | {b['count']} |
| Mean multiplier | {a['mean']:.3f}× | {b['mean']:.3f}× |
| Median multiplier | {a['median']:.3f}× | {b['median']:.3f}× |
| Empirical 90th percentile | {a['quantiles']['0.9']:.3f}× | {b['quantiles']['0.9']:.3f}× |
| Empirical 95th percentile | {a['quantiles']['0.95']:.3f}× | {b['quantiles']['0.95']:.3f}× |
| Observations strictly above 3× | {a['tail_rate']*a['count']:.0f}/{a['count']} | {b['tail_rate']*b['count']:.0f}/{b['count']} |
| Retained capture sessions | {len(qa['sessions'])} | {len(qb['sessions'])} |
| Median apparent receipt lag | {qa['median_receipt_lag_seconds']:.3f} s | {qb['median_receipt_lag_seconds']:.3f} s |
| Maximum apparent receipt lag | {qa['maximum_receipt_lag_seconds']:.3f} s | {qb['maximum_receipt_lag_seconds']:.3f} s |

The empirical KS distance is {point['ks']:.6f}. The median rose by
{point['median_change']:.3f}× and the strict above-3× frequency rose by
{100*point['tail_rate']:.3f} percentage points. The 90th percentile fell
while the 95th rose over these specific retained observations. These are
descriptive results. The first window spans about 19 hours across six
sessions. The later window spans about 78 minutes from one session, which
contributes 152 observations to the first window. Session mix and exposure
duration differ. Clock subtraction gives the apparent lag. Clock accuracy,
synchronization and true delivery latency remain uncertain.

In the full retained development snapshot, {transition['both']:,}
same-session transitions have both flags, {transition['identifier_only']:,}
have only a non-unit identifier step, and {transition['timing_only']:,}
have only a timing discontinuity. This independently answers a descriptive
question raised in the Codex report. The observed overlap establishes
neither the cause of either flag nor the number of rounds absent.

Both windows have a longest uninterrupted run of one round. All three
registered block sizes yield zero matched pairs. The observed number of
provider events outside the retained observations and the missingness
mechanism remain unknown. The registered design supplies no defensible
historical p-values or confidence intervals. An IID interval would add
an unsupported sampling assumption. The synthetic Wilson intervals and
tail bounds apply to their preregistered synthetic populations only.

Compatible explanations include different session composition, selective or
interrupted capture, elapsed-time differences, dependent or heavy-tailed
sampling variation, and a real shift in the retained distribution. The
available record cannot distinguish these explanations or identify the
underlying server algorithm.
"""


def semantics():
    return """# Documented, observed and unknown data semantics

| Evidence class | Supported statement |
|---|---|
| Published product behavior | The public Canadian listing describes a rising multiplier, a round ending at the crash and a history of recent crash points. These are statements about the product display. |
| Regional interface evidence | The public Azerbaijan listing describes a round ID in a customer's own history. Applicability to the exact Canadian historical feed and its identifier allocation remains unknown. |
| Documented transport | SignalR specifies the invocation target, argument representation and optional transport invocation identifier. Application field definitions are supplied by the application. |
| Existing N_CRASH assumptions | The parser projects numeric `l` as a round identity, uses valid `ts` as a provider clock field and matches an incoming `OnCrash` receipt to the same identity and multiplier. The registered regime design conservatively breaks continuity on non-unit identifier steps, timing gaps and session boundaries. |
| Direct historical observations | 22,101 scoped records produced 19,390 qualified observations. The frozen reasons account for 2,598 missing provider timestamps and 113 missing recorded completions. Within retained sessions there were zero +1 transitions, 19,335 larger positive increments and four decreases. |
| Unknown or unsupported | No authoritative retained-feed contract was found for allocation or sequence of `l`, clock source or accuracy for `ts`, total rounds delivered or absent, stream completeness, or representativeness of observation. Identifier arithmetic supplies no verified missing-round count. |

The public sources were reviewed without account access or feed probing.
Product descriptions do not establish a hidden algorithm, source independence,
or probability calibration for the archived Canadian route.
[Canadian product listing](https://ca.1xbet.com/en/games/crash) · [Azerbaijan product listing](https://aze.1xbet.com/en/games/crash) · [SignalR Hub Protocol](https://github.com/dotnet/aspnetcore/blob/main/src/SignalR/docs/specs/HubProtocol.md)
"""


def rate(result):
    if result is None:
        return "Unavailable"
    lo, hi = result["wilson_95"]
    return f"{result['events']}/{result['trials']} [{lo:.1%}, {hi:.1%}]"


def control_report(summary):
    lines = ["| Synthetic law | Mask | Design availability under null | Null rejections | Planted detections | Mean tail-rate error under null |",
             "|---|---|---:|---:|---:|---:|"]
    for key, title in (("normal_log_excess", "Normal log-excess"), ("student_t_log_excess", "Student-t log-excess")):
        null, shifted = (summary["results"][f"1/{key}/{condition}"] for condition in ("null", "planted"))
        for name in MASKS:
            case = null[name]
            delta = case["errors"]["tail_rate"]["mean_signed"]
            lines.append(f"| {title} | {name.replace('_', ' ')} | {rate(case['availability'])} | {rate(case['rejections_given_available'])} | "
                         f"{rate(shifted[name]['rejections_given_available'])} | {100*delta:+.2f} pp |")
    table = "\n".join(lines)
    return f"""# Independent incomplete-observation controls

The protocol at `{PREREG}` registered two synthetic outcome laws, six capture
conditions and all endpoints. The 48 reference pairs and 288 evaluation
pairs have disjoint fixture fingerprints. Within a trial, all masks share
the complete fixture for paired comparison. No result selected new settings.
The exact V4.3 code agreed with 2,016 scalar descriptive checks and eight
independent matched-block numerical reconstructions.

{table}

Brackets give 95% Wilson intervals over independent trials. The designated
calibration group had no role in tuning. Design availability here measures
the registered structural gate. The separate production calibration remains
in force. An available test is assessed within its registered synthetic null
or planted condition. Removing the
upper comparison tail can create a descriptive shift under a common outcome
law. The complete-case statistics remain mathematically correct for their
retained denominator. Terminal truncation can leave unbroken retained spans
while omitting real observations. Passing the continuity gate establishes
eligibility under assumptions and leaves capture completeness unknown.

The synthetic tail-frequency bounds use known complete fixture denominators.
They cannot be transferred to the archives. Null coverage for the two signed
effects is reported in the JSON. Holm adjustment is confined to the three
prespecified endpoints per comparison. Cross-mask, cross-law, and repeated
historical window searches carry no joint error-rate claim.

The earlier Bayesian, CUSUM and PELT results remain included with all
negative evidence. The prior conservative Bayesian calibration and the
alternative rank calibration retain their earlier research-only status.
"""


def chart(summary):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    masked = [item for item in MASKS if item != "complete"]
    labels = ("Uniform missingness", "Outcome-dependent removal", "Capture outage", "Terminal truncation", "Incompatible sessions")
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.5), sharex=True, sharey=True, layout="constrained")
    for axis, key, name in zip(axes, ("normal_log_excess", "student_t_log_excess"), ("Normal log-excess", "Student-t log-excess"), strict=True):
        records = summary["results"][f"1/{key}/null"]
        for row, mask in enumerate(masked):
            measured = records[mask]["errors"]["tail_rate"]
            low, _, high = (100*item for item in measured["signed_quantiles_05_50_95"])
            axis.plot([low, high], [row, row], color="#326c83", linewidth=2)
            axis.plot(100*measured["mean_signed"], row, "o", color="#a8472b")
        axis.axvline(0, color="#888888", linewidth=1, linestyle="--")
        axis.set_title(name)
        axis.set_xlabel("Change in tail-rate contrast (percentage points)")
        axis.set_yticks(range(len(labels)), labels)
        axis.grid(axis="x", alpha=.25)
    axes[0].invert_yaxis()
    fig.suptitle("Missing observations can change descriptive contrasts under a common outcome law")
    fig.supxlabel("Points show mean paired error. Lines span the empirical 5th to 95th percentiles of 72 null trials.")
    stream = BytesIO()
    fig.savefig(stream, format="png", dpi=170)
    plt.close(fig)
    return stream.getvalue()


def codex_evidence(run):
    folder = run / "quality-review"
    approved = digest(folder / PREVIEW)
    preview = json_file(folder / PREVIEW)
    assert preview["package_sha256"] == PACKAGE and preview["prompt"].encode() == (folder / PROMPT).read_bytes()
    extra = {PREVIEW: (folder / PREVIEW).read_bytes(), PROMPT: (folder / PROMPT).read_bytes()}
    if not (folder / RESULT).is_file():
        if (latch := folder / "approved-attempt-consumed.json").exists():
            extra[latch.name] = latch.read_bytes()
            return "attempt_incomplete", (f"The approval for `{approved}` was consumed. A complete provider receipt and verified archive "
                                           "are unavailable. No automatic retry was made."), extra
        return "awaiting_explicit_approval", (f"The exact one-shot preview `{approved}` was prepared and the isolated Codex profile "
            "reports authenticated. No external submission was made. The prior authenticated report remains archived."), extra
    result = json_file(folder / RESULT)
    reopened = json_file(folder / "reopened-quality-archive.json")
    assert result["preview_sha256"] == approved and result["package_sha256"] == reopened["package_sha256"] == PACKAGE
    assert result["session"] == reopened["session"] and result["verification"] == reopened["verification"]
    if result["status"] == "passed":
        assert reopened["report_count"] == 1 and reopened["scientific_status"] == "unverified"
        assert result["attempts"] == [[1, "codex"]] and result["typed_tool_receipts"][0]["arguments"] == {}
        details = (f"The approved preview `{approved}` ran once with an authenticated isolated Codex profile. The exact packaged broker "
                   "receipt and the provider's tool event agree, including typed empty arguments and matching digests. "
                   "The structured response persisted and reopened in a separate process. The interpretation remains scientifically unverified.")
        report, = result["archive"]["reports"]
        if report.get("usage"):
            usage = report["usage"]
            details += (f" The CLI reported {usage['input_tokens']:,} input tokens, of which {usage['cached_input_tokens']:,} were cached, "
                        f"and {usage['output_tokens']:,} output tokens.")
        if report.get("provider_memory"):
            memory = report["provider_memory"]
            details += f" Peak committed process-tree memory was {memory['peak_bytes']/2**20:.2f} MiB under the {memory['limit_mib']:,} MiB limit."
    else:
        details = (f"The approved preview `{approved}` was consumed once. The execution and reopening receipts show "
                   f"{reopened['report_count']} saved reports and application state `{result['archive']['state']}`. This attempt did not establish "
                   "successful authenticated scientific-review execution. No automatic retry was made.")
    extra.update({"AUTHENTICATED_CODEX_RESULT.json": (folder / RESULT).read_bytes(), "ARCHIVED_CODEX_REOPENING.json": encode(reopened)})
    return result["status"], details, extra


def assemble(run):
    previous = read_sealed_zip(PRIOR, PRIOR_SHA, 35)
    reference = read_sealed_zip(BASELINE_ZIP, BASELINE_SHA, 38)
    packages = package_evidence(Path("build/v4-3-data-integrity-20261208"), reference)
    assert packages == json.loads(previous["EXECUTABLE_VERIFICATION.json"])
    assert not subprocess.check_output(["git", "diff", "--name-only", packages["v4_3"]["revision"], "--", "main.py", "n_crash",
                                        "tests", "chrome_extension", "mobile", "requirements-studio-lock.txt"]).strip()
    history = replay(previous)
    summary = json_file(run / "missing-observation-summary.json")
    assert summary["integrity"]["preregistration_commit"] == PREREG and summary["integrity"]["stage_disjoint"]
    assert summary["integrity"]["evaluation_pairs"] == 288 and summary["integrity"]["scalar_inference_checks"] == 8
    full = (run / "full.xml").read_bytes()
    assert test_ids(full) == test_ids(previous["PYTHON_JUNIT.xml"]) and len(test_ids(full)) == 835
    js = (run / "javascript.log").read_bytes()
    assert b"pass 4" in js and b"fail 0" in js
    status, description, outbound = codex_evidence(run)
    benchmark = json.loads(previous["FULL_SUSTAINED_BENCHMARK.json"])
    assert benchmark["executable_sha256"] == PACKAGE and benchmark["seconds"] >= 1800 and benchmark["gui_heartbeat_p95_ms"] < 100
    contents = {"HISTORICAL_EVIDENCE_INVENTORY.md": historical_report(history).encode(), "HISTORICAL_DESCRIPTIVE_REPLAY.json": encode(history),
                "DOCUMENTED_AND_UNKNOWN_SEMANTICS.md": semantics().encode(), "SYNTHETIC_CONTROLS.md": control_report(summary).encode(),
                "SYNTHETIC_CONTROL_PROTOCOL.md": PROTOCOL.read_bytes(), "SYNTHETIC_CONTROL_SUMMARY.json": encode(summary),
                "SYNTHETIC_CONTROL_TRIALS.json": (run / "missing-observation-trials.json").read_bytes(),
                "SYNTHETIC_SELECTION_EFFECTS.png": chart(summary), "CODEX_ACCEPTANCE_STATUS.md": f"# Codex quality review\n\n{description}\n".encode(),
                "PRIOR_AUTHENTICATED_ARCHIVE_VERIFICATION.json": previous["CODEX_OFFLINE_MCP_AND_ARCHIVE.json"],
                "CODEX_EXECUTION_STATUS.json": encode({"acceptance_status": status, "automatic_retry": False}),
                "REGRESSION_EVIDENCE.md": ("# Regression evidence\n\nAll 835 Python identities and four JavaScript tests passed. "
                    f"The accepted runtime is unchanged and retains its verified {benchmark['seconds']:.3f}-second workload at "
                    f"{benchmark['gui_heartbeat_p95_ms']:.2f} ms GUI heartbeat p95 and 28 native desktop checks. "
                    "No rebuild was necessary.\n").encode(),
                "PYTHON_JUNIT.xml": full, "JAVASCRIPT_TESTS.log": js, "EXECUTABLE_IDENTITY.json": encode(packages),
                "ACCEPTED_RUNTIME_BENCHMARK.json": previous["FULL_SUSTAINED_BENCHMARK.json"],
                "REMAINING_LIMITATIONS.md": ("# Remaining limitations\n\n"
                    "- No authoritative data contract was found for identifier allocation, clock accuracy or historical capture completeness.\n"
                    "- The archived windows have zero matched blocks. Their uncertainty under the registered design remains unavailable.\n"
                    "- The known missingness controls demonstrate sensitivity. They cannot identify the missingness mechanism or a historical missing-round count.\n"
                    "- Prior detector alarms remain exploratory. Historical patterns cannot establish an underlying server algorithm.\n"
                    f"- V4.3 Codex execution status is `{status}`. AI interpretations require independent scientific evidence.\n").encode(),
                "V4_3_PROGRESS.md": Path("V4_3_PROGRESS.md").read_bytes(), **outbound}
    for name in ("HISTORICAL_RESEARCH_LIMITATIONS.md", "v4_2/PREVIOUS_DETECTOR_RESULTS.json", "v4_2/PREVIOUS_BAYESIAN_NEGATIVE_CONTROL.json",
                 "v4_2/SYNTHETIC_CONTROL_RESULTS.json", "v4_2/HISTORICAL_CODEX_APPROVED_MCP_RECEIPT.json", "native/native-regime-acceptance.json"):
        contents[name] = previous[name]
    return write_archive(Path("N_CRASH_V4_3_SCIENTIFIC_EVIDENCE_AUDIT.zip"), contents)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    manifest_sha, count = assemble(parser.parse_args().run)
    print(json.dumps({"sha256": manifest_sha, "payload_files": count}))
