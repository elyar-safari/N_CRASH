"""Seal authenticated, mathematical and packaged V4.2 acceptance evidence."""

import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import sys
from threading import Event

from scripts.build_v4_1_companion_audit import write_archive
from scripts.build_v4_1_release_acceptance_audit import digest, read_sealed_zip, test_ids


PREVIOUS = Path("build/v4-1-final-response-verified-20261208")
ROLLBACK = "217c40f831ec07073dcce8ce83fe025293df343382f64d7d50000c4b8e557cd9"
APPROVAL = "798c618183d6a367dde52628ae256398f8328a246374ccfe47f62c7b2c3cca73"
PREVIOUS_AUDIT = "d385661bcd24070345dd74d4550368df8698c40adc9478738c9a7cc5dd54bed7"
BACKUP = Path("backups/v4-1-20261207/2026-12-06-802e3a2c83d147839ea86c0fc6a03031")
BACKUP_SHA = {
    "capture.sqlite3": "b6e2e782d647e5c2335f7d73c5f2092d554286cd2137210af4722051b6a108d5",
    "research.sqlite3": "bd2a839ba2829f7c60f5859e86c09340501b379b8c037131314b7096282c5711",
}


def read(path):
    return json.loads(path.read_bytes())


def encode(value):
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode()


def accepted_codex():
    context = PREVIOUS / "candidate-codex-acceptance"
    assert digest(context / "EXACT_CODEX_APPROVAL_PREVIEW.json") == APPROVAL
    result = read(context / "authenticated-codex-result.json")
    cli, archive = result["cli_observation"], result["archive"]
    report, = archive["reports"]
    tool, = result["provider_mcp_journal"]
    preview, exact = result["approved_typed_tool_result"], result["independent_mathematical_reference"]
    assert result["attempts"] == [[1, "codex"]] and result["acceptance"] == "passed"
    assert result["isolated_authentication"] == "authenticated" and result["candidate"]["executable_sha256"] == ROLLBACK
    assert cli["cli_exit_code"] == 0 and cli["turn_completed"] and cli["structured_cli_response"]
    assert tool == report["tool_calls"][0] == cli["local_broker_journal"][0]
    assert preview["payload"]["request"] == {"tool": "mathematical_specification", "arguments": {"fixture": "linear"}}
    assert tool["input_sha256"] == tool["result_sha256"] == preview["sha256"]
    assert archive["state"] == "completed" and result["reopened_verification"]["status"] == "independently_reconstructed"
    assert exact["status"] == "verified" and exact["exact_residuals"] == ["0"] * 4
    assert exact["ordinary_real_domain"] == "Reals" and exact["exact_expression_agreement"]
    assert result["job_memory"]["peak_bytes"] <= 1536 * 1024**2
    return {"approval_file_sha256": APPROVAL, "application_approval_fingerprint": result["approval_sha256"],
            "attempts": result["attempts"], "authentication": result["isolated_authentication"],
            "codex_version": result["official_codex_version"], "v4_1_candidate": result["candidate"],
            "cli": cli, "approved_tool": preview, "originated_mcp_call": tool, "structured_report": report["report"],
            "mathematical_reference": exact, "usage": report["usage"], "memory": result["job_memory"],
            "memory_samples": result["job_memory_samples"], "archive": archive["id"],
            "reopened_verification": result["reopened_verification"]}


def verified_package(run):
    current = read(run / "closure-package/package-bytecode.json")
    prior = read(PREVIOUS / "package-bytecode.json")
    executable, accepted = Path(current["executable"]), Path(prior["executable"])
    assert digest(executable) == current["executable_sha256"] and digest(accepted) == ROLLBACK
    assert not current["bundle_only_modules"] and not any(row["status"] == "different" for row in current["modules"].values())
    matches = {key for key, row in current["modules"].items() if row["status"] == "match"}
    assert all(key in matches for key, row in prior["modules"].items() if row["status"] == "match")
    assert {"n_crash.historical_regimes", "n_crash.regime_references", "n_crash.studio.v4_regime_acceptance"} <= matches
    assert current["external_extension"] == prior["external_extension"]
    left, right = accepted.parent / "_internal", executable.parent / "_internal"
    files = {item.relative_to(left) for item in left.rglob("*") if item.is_file()}
    assert files == {item.relative_to(right) for item in right.rglob("*") if item.is_file()}
    identity = Path("build-identity.json")
    for relative in files - {identity}:
        assert digest(left / relative) == digest(right / relative), relative
    for filename, expected in BACKUP_SHA.items():
        assert digest(BACKUP / filename) == expected
    record = read(right / identity)
    return {"executable": str(executable), "sha256": current["executable_sha256"],
            "build_sha256": record["build_sha256"], "revision": record["revision"], "matching_modules": len(matches),
            "unchanged_runtime_files": len(files - {identity}), "extension_files": current["external_extension"],
            "v4_1_rollback": str(accepted), "v4_1_rollback_sha256": ROLLBACK, "backup_sha256": BACKUP_SHA}


@contextmanager
def frozen_modules(executable):
    from scripts.audit_v4_1_point_hmm_exact import FrozenProject

    loader = FrozenProject(executable)
    sys.meta_path.insert(0, loader)
    try:
        yield loader
    finally:
        sys.meta_path.remove(loader)


def reopen_candidate(run, executable, native_root):
    """Reopen a disposable result in a fresh interpreter using packaged project bytecode."""
    with frozen_modules(executable) as loader:
        from n_crash import experiments, research_tools, v4_verification
        from n_crash.datasets import load_dataset
        from n_crash.model_provenance import state_digest

        saved = read(native_root / "regime-report.json")
        research = run / "packaged-closure-data/databases/capture.research-v4.sqlite3"
        archive = experiments.read(research, saved["id"])
        receipt = v4_verification.receipt(research, saved["id"])
        manifest, rows = load_dataset(research, archive["experiment"]["dataset"])
        reconstructed = research_tools.historical_summary(research, saved["id"])
        assert archive["experiment"]["state"] == "verified" and receipt["passed"]
        assert len(rows) == 512 and manifest == archive["result"]["dataset"]
        assert archive["result"] == saved["result"] and receipt == saved["verification"]
        assert reconstructed["result_sha256"] == saved["result_sha256"]
        return {"result_sha256": archive["result_sha256"], "verification_sha256": receipt["verification_sha256"],
                "dataset_sha256": manifest["fingerprint"], "aggregate_sha256": state_digest(reconstructed),
                "package_sha256": digest(executable), "loaded_packaged_modules": sorted(loader.loaded)}


def broker_receipt(executable, snapshot, preview):
    from n_crash.model_provenance import state_digest

    tool = preview["payload"]["request"]
    journal = snapshot.with_suffix(".calls")
    snapshot.write_bytes(encode([preview]))
    journal.unlink(missing_ok=True)
    arguments = {"input_sha256": preview["sha256"], "arguments": tool["arguments"]}
    calls = (("initialize", {"protocolVersion": "2025-06-18"}), ("tools/list", {}),
             ("tools/call", {"name": tool["tool"], "arguments": arguments}))
    wire = "\n".join(json.dumps({"jsonrpc": "2.0", "id": index, "method": method, "params": params})
                     for index, (method, params) in enumerate(calls, 1)) + "\n"
    process = subprocess.run([str(executable), "--research-mcp", str(snapshot.resolve()), state_digest([preview])],
                             input=wire, capture_output=True, text=True, timeout=30, check=True)
    replied = [json.loads(line) for line in process.stdout.splitlines()]
    journal_entries = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    assert [item["id"] for item in replied] == [1, 2, 3]
    assert replied[-1]["result"]["structuredContent"] == preview
    return {"package_sha256": digest(executable), "exit_code": process.returncode, "provider_attempts": 0,
            "approved_arguments": tool["arguments"], "tool_journal": journal_entries}


def local_regime_review(run, executable, experiment):
    from n_crash import ai_research
    from n_crash.research_providers import REPLY_FIELDS, Response

    archive = run / "audit-local-regime-ai.sqlite3"
    research = run / "packaged-closure-data/databases/capture.research-v4.sqlite3"
    calls = []

    class LocalProvider:
        def __init__(self, provider, profile, *, model):
            assert provider == "codex"

        def submit(self, prompt, timeout, cancel):
            material = json.loads(prompt)["evidence"]
            assert "fixture" not in material and material["historical_summary"]["method"] == "historical-regime-comparison"
            approved, = material["tool_results"]
            receipt = broker_receipt(executable, run / "approved-regime-reference-tool.json", approved)
            calls.extend(receipt["tool_journal"])
            report = dict.fromkeys(REPLY_FIELDS, "Local fixture. Capture changes and distribution shifts remain competing explanations.")
            report["expression"] = ""
            return Response(report, {}, 0., execution="local packaged MCP loopback", tool_calls=tuple(calls))

    task = ai_research.Task("Disposable aggregate and tool acceptance", "codex", "linear", max_calls=1,
                            historical_experiment=experiment, interactive_tools=True, require_tool_call=True,
                            tool_requests=({"tool": "statistical_assumptions", "arguments": {}},))
    identity = ai_research.create(archive, task, research_path=research)
    draft = ai_research.read(archive, identity)
    approval = ai_research.approval_fingerprint(task, draft["evidence"])
    ai_research.start(archive, identity, approval, Event(), run, research_path=research, provider_factory=LocalProvider)
    saved = ai_research.read(archive, identity)
    checked = ai_research.verify_archive(archive, identity, research_path=research)
    assert saved["state"] == "no_supported_relationship" and len(calls) == 1
    assert checked["status"] == "independently_reconstructed" and checked["findings"][0]["tool_receipts_match"]
    return {"local_loopback_only": True, "external_provider_attempts": 0, "approval_fingerprint": approval,
            "session": identity, "state": saved["state"], "tool_receipts": calls, "archived_review": checked}


def audit(run):
    read_sealed_zip(Path("N_CRASH_V4_1_FINAL_RESPONSE_SCHEMA_FIX_AUDIT.zip"), PREVIOUS_AUDIT, 23)
    codex = accepted_codex()
    package = verified_package(run)
    baseline = test_ids((PREVIOUS / "full.xml").read_bytes())
    current = test_ids((run / "full-closure.xml").read_bytes())
    assert baseline <= current and len(current - baseline) == 7
    native_root = run / "packaged-closure"
    native = read(native_root / "native-regime-acceptance.json")
    report = read(native_root / "regime-report.json")
    reopened = reopen_candidate(run, Path(package["executable"]), native_root)
    executable = Path(package["executable"])
    broker = broker_receipt(executable, run / "release-local-mcp.json", codex["approved_tool"])
    assert broker["tool_journal"] == [codex["originated_mcp_call"]]
    with frozen_modules(executable):
        local_review = local_regime_review(run, executable, report["id"])
    assert native["heartbeat_ms_p95"] < 100. and len(native["checks"]) == 14 and native["provider_attempts"] == 0
    assert report["verification"]["checks"]["historical_regime_references"]
    assert report["result_sha256"] == native["report_sha256"] == reopened["result_sha256"]
    assert reopened["verification_sha256"] == native["verification_sha256"] and reopened["package_sha256"] == package["sha256"]
    assert "pass 4" in (run / "javascript.log").read_text(encoding="utf-8")
    workload = read(run / "closure-workload/benchmark.json")
    assert read(run / "closure-workload-status.json") == {"exit": 0, "fixture_unchanged": True}
    assert workload["executable_sha256"] == package["sha256"] and workload["build"]["revision"] == package["revision"]
    assert workload["seconds"] >= 180 and workload["gui_heartbeat_p95_ms"] < 100 and not workload["window_closed_early"]
    assert workload["chart_interactions"] and workload["writes"] and workload["report_exports"]
    assert not any(workload[key] for key in ("application_errors", "experiment_failures", "worker_errors"))
    cancellation = read(run / "packaged-cancellation-closure.json")
    assert cancellation["executable_sha256"] == package["sha256"] and cancellation["desktop_exit_code"] == 0
    assert cancellation["frozen_dataset_unchanged"] and cancellation["archived_result"] is None
    assert cancellation["event_states"][-3:] == ["running", "cancelling", "cancelled"]
    findings = report["result"]["calculation"]["findings"]
    controls = findings["inference"]["synthetic_controls"]
    tokens = codex["usage"]
    reports = {
        "MATHEMATICAL_SPECIFICATION.md": (
            "# Retrospective regime comparison\n\n"
            "Each version freezes two ordered, disjoint windows on one immutable completed-round dataset. "
            "Window start is inclusive. Both crash and receipt must precede window end. "
            "The exclusive development cutoff is 2026-11-27 21:00 UTC. Istanbul labels preserve offsets.\n\n"
            "The descriptive comparison includes empirical distributions, means, medians, unbiased variance, linear quantiles, "
            "fixed-bin entropy, strict tail exceedances, log-scale autocorrelation, and session diagnostics. "
            "Jensen–Shannon divergence is the square of the base-two distance. "
            "[SciPy Jensen–Shannon API](https://docs.scipy.org/doc/scipy/reference/generated/scipy.spatial.distance.jensenshannon.html)\n\n"
            "The conditional reference compares matched complete blocks of 8, 16 or 32 rounds within capture sessions. "
            "It uses two-sample KS distance, change in median log multiplier and change in exceedance rate. "
            "Within-pair swaps generate plus-one p-values and Holm adjusts these three endpoints. The paired percentile intervals "
            "are marginal. Exchangeability remains an assumption. "
            "[Winkler et al., exchangeability blocks](https://pmc.ncbi.nlm.nih.gov/articles/PMC4010955/)\n\n"
            "Distribution inference requires at least 64 retained rounds in both windows, eight matched block pairs with coverage of "
            "at least half of each window, no detected capture discontinuities, and passing synthetic controls. "
            "Repeated studies and exploratory detectors are outside the three-endpoint testing family.\n"
        ),
        "CHANGE_POINT_VERIFICATION.md": (
            "# Change-point evidence\n\n"
            "CUSUM and the bounded Bayesian detector train on the reference run and evaluate the comparison run within one capture "
            "session. Optional PELT segments the comparison run using a penalty derived from reference variance. The independent "
            "reference uses accumulated CUSUM, scalar Bayesian weights, and an unpruned grid search for PELT objective values. "
            "Each detector is exploratory. The existing fitted Hidden Markov Model has independent sequence replay and does not "
            "supply a calibrated change-point reference for this study.\n\n"
            f"IID controls observed {controls['family_false_positives']}/{controls['trials']} Holm family rejections. "
            "The Wilson interval captures the uncertainty of this small control. Detector false alarms and planted-change delays "
            "are archived separately. The Bayesian detector showed frequent false alarms on the skewed null control.\n"
        ),
        "REGISTRY_AND_AUTHENTICATED_ACCEPTANCE.md": (
            "# Archived research and provider verification\n\n"
            "Experiment Manager archives each versioned study with dataset identity, collection diagnostics, evidence and uncertainty. "
            "Scientific Verification reconstructs the calculation. The packaged application displayed both comparative ECDFs, "
            "the Istanbul timeline and its markers, and exported the verified report.\n\n"
            f"The V4.1 synthetic approval produced one authenticated MCP call. Archive {codex['archive']} reopened with independent "
            "verification of the provider expression, its real domain and all four observations.\n\n"
            "The packaged V4.2 Research Center prepared the verified historical aggregate preview with Start disabled. "
            "A local provider fixture verified report persistence and reopening. Historical interpretations remain hypotheses. "
            "No historical aggregate was submitted to an external provider.\n"
        ),
        "REGRESSION_AND_RESOURCES.md": (
            "# Regression and resources\n\n"
            f"Python passed {len(current)} tests including all {len(baseline)} prior identities. JavaScript passed four tests. "
            f"Native Windows passed {len(native['checks'])} checks. GUI heartbeat was {native['heartbeat_ms_p95']:.2f} ms p95 "
            f"across {native['heartbeat_samples']} samples. The packaged regime worker completed in "
            f"{report['result']['elapsed_seconds']:.2f} seconds. The broader native workload ran for "
            f"{workload['seconds']:.2f} seconds at {workload['gui_heartbeat_p95_ms']:.2f} ms heartbeat p95. "
            "A separate packaged job cancelled during resampling without publishing a partial result.\n\n"
            f"Codex reported {tokens['input_tokens']:,} input tokens, {tokens['cached_input_tokens']:,} cached input tokens, and "
            f"{tokens['output_tokens']:,} output tokens. Peak committed process-tree memory was "
            f"{codex['memory']['peak_bytes'] / 1024**2:.2f} MiB with a 1,536 MiB ceiling. "
            "The preceding authenticated attempt reported 53,185 input tokens, 39,040 cached input tokens, and 374 output tokens.\n"
        ),
        "LIMITATIONS.md": (
            "# Limitations\n\n"
            "- Timestamp and identifier discontinuities reveal capture uncertainty. The number or values of unobserved rounds remain unknown.\n"
            "- PELT requires the optional packaged dependency and sufficient uninterrupted comparison records. Its independent objective "
            "check covers complete archived marker traces.\n"
            "- The timed Windows workloads cover the targeted test scenarios. Authenticated historical interpretation requires "
            "a separate exact preview approval.\n"
            "- Reported changes concern retained historical observations. They cannot determine the server algorithm or establish future performance.\n"
        ),
    }
    contents = {name: body.encode() for name, body in reports.items()}
    contents.update({"CODEX_AUTHENTICATED_ACCEPTANCE.json": encode(codex), "EXECUTABLE_VERIFICATION.json": encode(package),
                     "SYNTHETIC_CONTROLS.json": encode(controls), "REGIME_ARCHIVE_REOPENED.json": encode(reopened),
                     "PACKAGED_MCP_LOOPBACK.json": encode(broker),
                     "HISTORICAL_AGGREGATE_LOCAL_REVIEW.json": encode(local_review),
                     "WINDOWS_WORKLOAD.json": encode(workload),
                     "PACKAGED_CANCELLATION.json": encode(cancellation),
                     "REGRESSION_IDENTITIES.json": encode({"baseline": len(baseline), "current": len(current),
                                                          "added": sorted(current - baseline), "missing": []}),
                     "V4_2_PROGRESS.md": Path("V4_2_PROGRESS.md").read_bytes(),
                     "V4_1_PROGRESS.md": Path("V4_1_PROGRESS.md").read_bytes(),
                     "evidence/python-junit.xml": (run / "full-closure.xml").read_bytes(),
                     "evidence/javascript.log": (run / "javascript.log").read_bytes()})
    for name in ("native-regime-acceptance.json", "regime-report.json", "regime-approval-preview.json",
                 "regime-distribution.png", "regime-timeline.png", "regime-verification.png", "regime-preview.png"):
        contents[f"native/{name}"] = (native_root / name).read_bytes()
    return write_archive(Path("N_CRASH_V4_2_ADAPTIVE_RESEARCH_AUDIT.zip"), contents)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    sha256, files = audit(args.run)
    print(json.dumps({"sha256": sha256, "payload_files": files}))


if __name__ == "__main__":
    main()
