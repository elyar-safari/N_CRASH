"""Validate and seal the packaged Codex MCP memory acceptance evidence."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re

from scripts.build_v4_1_companion_audit import write_archive
from scripts.build_v4_1_release_acceptance_audit import digest, read_sealed_zip, test_ids


PRIOR = "N_CRASH_V4_1_CODEX_ACCEPTANCE_ATTEMPT.zip"
PRIOR_SHA = "19b0bdb79434ab39e54d9ac8abfa5c7e62cf46ebb2e27848108e62e8cb0e1dfd"
BASELINE = "N_CRASH_V4_1_OPERATIONAL_ACCEPTANCE_AUDIT.zip"
BASELINE_SHA = "d29cf83c3b12a4320d159291c0c86f99fc128d39b0c95ab51b68b93396648b48"
OUTPUT = "N_CRASH_V4_1_CODEX_MCP_MEMORY_FIX_AUDIT.zip"
DOCS = ("ROOT_CAUSE_ANALYSIS.md", "PROVIDER_MEMORY_CONFIGURATION.md", "MCP_STARTUP_MEMORY_REPORT.md",
        "MEMORY_LIMIT_REGRESSION.md", "INDEPENDENT_MATHEMATICAL_VERIFICATION.md", "CLAUDE_COMPATIBILITY_REPORT.md",
        "SECURITY_REPORT.md", "EXECUTABLE_VERIFICATION.md", "REMAINING_BLOCKERS.md")
NATIVE = (("verified-desktop", "desktop.json", 332), ("verified-workspace", "integration-desktop.json", 43),
          ("verified-discovery", "discovery-desktop.json", 63))
EVIDENCE = {
    "package-verification.json": "package-verification.json",
    "package-bytecode.json": "package-bytecode.json",
    "build-identity.json": "final-hotfix-build-identity.json",
    "final-runtime-comparison.json": "final-runtime-comparison.json",
    "preservation.json": "preservation.json",
    "locked-dependencies.json": "locked-dependencies.json",
    "javascript.log": "javascript.log",
    "full-supported.xml": "full-supported.xml",
    "full-supported.log": "full-supported.log",
    "initial-source-regression.log": "full-regression.log",
    "provider-regressions.xml": "provider-regressions.xml",
    "mobile-regressions.xml": "mobile-regressions.xml",
    "mobile-package-interoperability.json": "mobile-package-interoperability.json",
    "concurrency-diagnostic.json": "concurrency-diagnostic.json",
    "preserved-authentication.json": "preserved-authentication.json",
    "shortcut-promotion.json": "shortcut-promotion.json",
    "local-mcp-results.json": "mcp-memory-passed/local-mcp-results.json",
    "all-tools-verified.json": "all-tools-verified/all-tools-verified.json",
    "corrected-codex-preview.json": "candidate-codex-acceptance/corrected-codex-preview.json",
    "workload-monitor.jsonl": "workload-verified/continuous-monitor.jsonl",
    "workload-exit.json": "workload-verified/continuous-exit.json",
    "loaded-runtime-modules.json": "workload-verified/loaded-native-modules.json",
    "first-rejected-bytecode.json": "rejected-package-bytecode.json",
    "corrected-package.spec": "mcp_memory_corrected.spec",
    "frozen-math-smoke-exit.txt": "frozen-math-smoke-exit.txt",
}


def load(root, name):
    return json.loads((root / name).read_bytes())


def verify_release(run):
    package = load(run, "package-verification.json")
    assert digest(Path(package["executable"])) == package["executable_sha256"]
    bytecode = load(run, "package-bytecode.json")
    assert bytecode["executable_sha256"] == package["executable_sha256"]
    assert Counter(row["status"] for row in bytecode["modules"].values()) == {"match": 202, "absent": 6}
    runtime = load(run, "final-runtime-comparison.json")
    assert runtime["matching_runtime_files"] == 6322 and runtime["matching_modules"] == 202
    benchmark = load(run, "workload-verified/continuous-workload/benchmark.json")
    assert benchmark["seconds"] >= 1800 and benchmark["gui_heartbeat_p95_ms"] < 100
    assert benchmark["executable_sha256"] == package["executable_sha256"]
    assert benchmark["build"]["revision"] == package["revision"]
    assert benchmark["build"]["build_sha256"] == package["build_sha256"]
    assert not benchmark["window_closed_early"] and not benchmark["worker_errors"] and not benchmark["application_errors"]
    assert not benchmark["experiment_acceptance"]["unfinished_eligible"]
    assert not benchmark["experiment_acceptance"]["unexported_eligible"]
    assert benchmark["recovery"]["job_completed"] and benchmark["recovery"]["lease_expired_events"] == 1
    continuity = [json.loads(line) for line in (run / EVIDENCE["workload-monitor.jsonl"]).read_text().splitlines()]
    assert len(continuity) >= 100 and len({item["pid"] for item in continuity}) == 1
    assert max(b["elapsed"] - a["elapsed"] for a, b in zip(continuity, continuity[1:])) < 45
    links = load(run, "shortcut-promotion.json")
    assert links["candidate_sha256"] == package["executable_sha256"]
    assert digest(Path(links["engineering_shortcut"])) == links["engineering_shortcut_sha256"]
    assert digest(Path(links["previous_candidate"])) == links["previous_candidate_sha256"]
    assert digest(Path(links["rollback_shortcut"])) == links["rollback_shortcut_sha256"]
    return package, benchmark, len(continuity)


def verify_local(run, inherited, package):
    for gate in ("verified-desktop", "verified-workspace", "verified-discovery", "mcp-memory-passed",
                 "full-supported", "provider-regressions", "mobile-regressions", "javascript",
                 "mobile-package-interoperability", "preservation", "frozen-math-smoke", "workload-verified/exit"):
        suffix = ".txt" if gate.endswith("/exit") else "-exit.txt"
        assert (run / (gate + suffix)).read_text(encoding="utf-8-sig").strip() == "0", gate

    full = test_ids((run / "full-supported.xml").read_bytes())
    previous = test_ids(inherited["inherited/evidence/inherited/desktop-regression.xml"])
    assert len(previous) == 731 and previous <= full
    focused = test_ids((run / "provider-regressions.xml").read_bytes())
    assert len(focused) == 64 and focused <= full
    mobile = test_ids((run / "mobile-regressions.xml").read_bytes())
    assert len(mobile) == 16
    node_log = (run / "javascript.log").read_text(encoding="utf-8-sig")
    assert re.search(r"\bpass 4$", node_log, re.M) and re.search(r"\bfail 0$", node_log, re.M)
    local = load(run, EVIDENCE["local-mcp-results.json"])
    assert local["prior_768"]["memory_error"] and not local["prior_768"]["journal"]
    assert all(row["peak_mib"] < 768 and len(row["journal"]) == 1 for row in local["corrected"].values())
    assert {"1024", "1536"} <= local["corrected"].keys() and local["external_provider_attempts"] == 0
    assert [row["limit_mib"] for row in local["codex_local"]] == [1024, 1536]
    assert local["windows_resource_controls"]["over_budget_allocation_refused"]
    assert all(row["descendant_gone"] for row in local["windows_resource_controls"]["outcomes"].values())
    all_tools = load(run, EVIDENCE["all-tools-verified.json"])
    assert all_tools["executable_sha256"] == package["executable_sha256"]
    assert len(all_tools["journal"]) == 9 and all_tools["external_provider_calls"] == 0
    return len(full), len(focused), len(mobile)


def add_native(contents, run, package):
    for folder, name, checks in NATIVE:
        native = run / folder
        summary = load(native, name)
        assert len(summary["checks"]) == checks and summary["build"]["build_sha256"] == package["build_sha256"]
        contents[f"evidence/{folder}/{name}"] = (native / name).read_bytes()
        if folder == "verified-desktop":
            assert any("AI provider memory preset saved" in line for line in summary["checks"])
        if folder == "verified-discovery":
            assert summary["cases"]["pysr_linear"]["verification"]["passed"]
            assert summary["cases"]["pysr_random"]["result"]["calculation"]["findings"]["status"] == "no_supported_relationship"
        for image in sorted(native.rglob("*.png")):
            data = image.read_bytes()
            assert data.startswith(b"\x89PNG\r\n\x1a\n")
            contents[f"screenshots/{folder}/{image.relative_to(native).as_posix()}"] = data


def authentication_reports(contents, run, package):
    preview = load(run, EVIDENCE["corrected-codex-preview.json"])
    assert preview["candidate"] == package and preview["task"]["require_tool_call"]
    assert preview["task"]["timeout_seconds"] == 120
    assert preview["task"]["max_calls"] == preview["task"]["iterations"] == 1
    assert not preview["task"]["historical_experiment"] and not preview["task"]["source_review_sha256"]
    new_receipt = run / "candidate-codex-acceptance/authenticated-codex-result.json"
    if not new_receipt.is_file():
        acceptance = "The corrected candidate preserved the authenticated Codex profile. The separately prepared request still awaits explicit approval. No authenticated request has been made on this corrected candidate."
        invocation = "The corrected packaged broker passed the typed local invocation and rejected altered arguments. Provider-originated calls for this candidate remain at zero."
    else:
        observed = json.loads(new_receipt.read_bytes())
        assert observed["candidate"] == package and observed["approval_sha256"] == preview["approval_sha256"]
        assert observed["attempts"] == [[1, "codex"]]
        archive = observed["archive"]
        journal = observed["provider_mcp_journal"]
        evidence = "evidence/authenticated-codex-result.json"
        contents[evidence] = new_receipt.read_bytes()
        archive_path = "evidence/reopened-codex-archive.json"
        contents[archive_path] = (json.dumps(archive, ensure_ascii=False, indent=2) + "\n").encode()
        acceptance = (f"The new explicitly approved task made one official authenticated Codex attempt. "
                      f"The archived application state is **{archive['state']}** and the acceptance outcome is "
                      f"**{observed['acceptance']}**. It recorded {len(archive['reports'])} structured report(s) "
                      f"and {len(journal)} successful provider-originated journal entries. [Receipt]({evidence})")
        invocation = (f"The independent archive replay reports **{observed['reopened_verification']['status']}**. "
                      f"The saved journal contains {len(journal)} provider-originated calls. [Archive]({archive_path})")
        if observed["acceptance"] == "passed":
            assert archive["state"] == "completed" and len(archive["reports"]) == 1 and journal
            tool = observed["approved_typed_tool_result"]
            assert all(row["input_sha256"] == row["result_sha256"] == tool["sha256"] for row in journal)
            (report,) = archive["reports"]
            assert report["execution"] == "provider CLI" and report["verification"]["status"] == "verified"
            usage = ", ".join(f"{name.replace('_', ' ')} {value}" for name, value in report["usage"].items())
            available_usage = f"Provider-reported usage was {usage}." if usage else "The provider supplied no usage figures."
            invocation += f"\n\nThe reported expression matched the exact synthetic reference. {available_usage} [Receipt]({evidence})"
    contents["AUTHENTICATED_CODEX_ACCEPTANCE.md"] = (
        f"# Authenticated Codex acceptance\n\n{acceptance}\n\n"
        f"New approval digest \`{preview['approval_sha256']}\`. [Exact preview](evidence/corrected-codex-preview.json)\n"
    ).encode()
    contents["PROVIDER_TOOL_INVOCATION_REPORT.md"] = (
        f"# Provider tool invocation\n\n{invocation}\n\n"
        "The allowed tool is mathematical_specification with the exact string argument fixture=linear. "
        "The local controls provide separate tool discovery, protocol and digest evidence. "
        "[Local evidence](evidence/local-mcp-results.json)\n"
    ).encode()


def assemble(root, run):
    earlier = read_sealed_zip(root / PRIOR, PRIOR_SHA, 10)
    baseline = read_sealed_zip(root / BASELINE, BASELINE_SHA, 171)
    package, benchmark, samples = verify_release(run)
    full, focused, mobile = verify_local(run, baseline, package)
    docs = root / "docs/verification/v4-1-mcp-memory-20261207"
    contents = {name: (docs / name).read_bytes() for name in DOCS}
    contents["DUAL_AI_INTEGRATION_REQUIREMENTS.csv"] = (
        root / "docs/verification/v4-1-20261207/DUAL_AI_INTEGRATION_REQUIREMENTS.csv").read_bytes()
    contents["V4_1_PROGRESS.md"] = (root / "V4_1_PROGRESS.md").read_bytes()
    contents["FRESH_30_MINUTE_BENCHMARK.json"] = (
        run / "workload-verified/continuous-workload/benchmark.json").read_bytes()
    for name in ("authenticated-codex-result.json", "job-memory-differential.json", "direct-broker-pipes.json",
                 "numerical-thread-controls.json"):
        contents[f"inherited/{name}"] = earlier[f"evidence/{name}"]
    for name, source in EVIDENCE.items():
        contents[f"evidence/{name}"] = (run / source).read_bytes()
    add_native(contents, run, package)
    authentication_reports(contents, run, package)
    contents["TEST_RESULTS.md"] = (
        "# Regression and benchmark results\n\n"
        f"- {full} Python tests passed, including all 731 accepted identities and the browser-enabled suite.\n"
        f"- {focused} focused provider and research tests, {mobile} companion tests and four JavaScript checks passed.\n"
        "- The exact Windows executable passed 332 desktop, 43 extended research and 63 discovery checks.\n"
        f"- The continuous exact workload ran {benchmark['seconds']:.3f} seconds with "
        f"{benchmark['gui_heartbeat_p95_ms']:.2f} ms GUI heartbeat p95 and {samples} continuity observations.\n"
        "- The first Python run exposed a missing locked ReportLab wheel and a worker-fixture memory setup problem. "
        "The browser-enabled locked rerun used the pinned ReportLab wheel and explicit numerical pool limits.\n\n"
        "[Python JUnit](evidence/full-supported.xml) · [Native desktop](evidence/verified-desktop/desktop.json) · "
        "[Benchmark](FRESH_30_MINUTE_BENCHMARK.json)\n"
    ).encode()
    for name in ("audit_v4_1_mcp_memory.py", "accept_v4_1_mcp_candidate.py",
                 "promote_v4_1_mcp_candidate.ps1", "build_v4_1_mcp_memory_audit.py"):
        contents[f"evidence/reproduction/{name}"] = (root / "scripts" / name).read_bytes()
    return write_archive(root / OUTPUT, contents)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    checksum, count = assemble(args.root.resolve(), args.run.resolve())
    print(json.dumps({"archive": OUTPUT, "sha256": checksum, "verified_payload_members": count}))


if __name__ == "__main__":
    main()
