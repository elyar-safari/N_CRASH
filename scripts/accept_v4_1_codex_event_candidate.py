"""Prepare an exact outbound preview and consume one new approval after local verification."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
from threading import Event
from unittest.mock import patch

from scripts.accept_v4_1_mcp_candidate import execute, independent_fixture
from scripts.audit_v4_1_point_hmm_exact import FrozenProject
from scripts.build_v4_1_release_acceptance_audit import digest, json_file, test_ids
from scripts.verify_v4_workload_continuity import verify


PREVIEW = "EXACT_CODEX_APPROVAL_PREVIEW.json"


def profile_inputs(known):
    profile = Path(known["profile"])
    return {name: digest(file) if (file := profile / name).is_file() else None
            for name in ("config.toml", "AGENTS.md", "AGENTS.override.md")}


def verified_package(run, *, loopback_dir="official-loopback"):
    package = json_file(run / "package-verification.json")
    executable = Path(package["executable"])
    assert digest(executable) == package["executable_sha256"]
    bytecode = json_file(run / "package-bytecode.json")
    assert bytecode["executable_sha256"] == package["executable_sha256"]
    assert sum(item["status"] == "match" for item in bytecode["modules"].values()) == 202
    assert not any(item["status"] == "different" for item in bytecode["modules"].values())
    check = json_file(run / "MIXED_STREAM_REGRESSION.json")
    loopback = json_file(run / loopback_dir / "local-official-cli.json")
    restart = json_file(run / "ARCHIVE_RESTART_VERIFICATION.json")
    preservation = json_file(run / "preservation.json")
    assert check["executable_sha256"] == loopback["executable_sha256"] == package["executable_sha256"]
    assert check["prior_failed_archive_unchanged"] and check["external_provider_requests"] == 0
    assert restart["executable_sha256"] == package["executable_sha256"] and restart["databases_unchanged"]
    assert set(restart["archives"]) == set(check["controls"])
    assert preservation["candidate_sha256"] == package["executable_sha256"]
    assert preservation["runtime_files_matching"] == 6322 and len(preservation["verified_tools"]) == 9
    assert loopback["reopened_state"] == "completed" and loopback["external_provider_requests"] == 0
    assert loopback["reopened_verification"]["status"] == "independently_reconstructed"
    (entry,) = loopback["reports"]
    assert entry["cli_evidence"]["turn_completed"] and len(entry["cli_evidence"]["corroborated_calls"]) == 1
    for label in ("desktop", "workspace", "discovery-managed"):
        assert (run / f"verified-{label}-exit.txt").read_text().strip() == "0"
    discovery = json_file(run / "desktop-discovery-managed/discovery-desktop.json")
    assert len(discovery["checks"]) >= 63
    assert "SymPy independently reconstructed all accepted PySR holdout evidence" in discovery["checks"]
    previous_tests = Path("build/v4-1-codex-mcp-memory-20261207/full-supported.xml")
    expected = test_ids(previous_tests.read_bytes())
    assert len(expected) == 761 and expected <= test_ids((run / "full.xml").read_bytes())
    assert (run / "javascript-exit.txt").read_text().strip() == "0"
    workload = run / "workload-verified"
    bench = json_file(workload / "continuous-workload/benchmark.json")
    terminal = json_file(workload / "continuous-exit.json")
    continuity = verify(workload)
    samples = [json.loads(line) for line in (workload / "continuous-monitor.jsonl").read_bytes().splitlines()]
    assert bench["executable_sha256"] == package["executable_sha256"] == terminal["executable_sha256"]
    assert bench["build"]["revision"] == package["revision"] and bench["build"]["build_sha256"] == package["build_sha256"]
    assert terminal["exit"] == 0 and terminal["fixture_unchanged"]
    assert bench["seconds"] >= 1800 and not bench["window_closed_early"] and bench["gui_heartbeat_p95_ms"] < 100
    first_visible = next(index for index, sample in enumerate(samples) if sample["visible_windows"])
    assert all(not sample["experiment_states"] for sample in samples[:first_visible])
    assert all(sample["visible_windows"] for sample in samples[first_visible:]) and bench["gui_heartbeat_samples"] > 25000
    continuity["launcher_samples_before_window"] = first_visible
    continuity["first_visible_observation_seconds_after_launch"] = samples[first_visible]["elapsed"]
    assert not bench["worker_errors"] and bench["application_errors"] == bench["experiment_failures"] == 0
    assert bench["experiment_acceptance"]["eligible"] > 0 and bench["experiment_acceptance"]["unfinished_eligible"] == 0
    assert bench["experiment_acceptance"]["unexported_eligible"] == 0
    assert bench["loopback_browser_loaded"] and bench["writes"] and bench["report_exports"] and bench["chart_interactions"]
    assert bench["capture_integrity_schema"] == 13 and bench["research_integrity_schema"] == 4
    assert bench["recovery"] == {"worker_exit_injected": True, "lease_expired_events": 1, "job_completed": True}
    research = bench["ai_research_workload"]
    assert research["network_requests"] == research["archive_integrity"] == 0 and research["sessions_verified"] >= 7
    assert bench["temporal_workload"]["cancellation_state"] == "cancelled"
    assert bench["integration_workload"]["registry_mathematically_verified"]
    return package, bench, continuity


def preview_session(folder, package, known):
    from n_crash import ai_research, research_providers
    from n_crash.provider_resources import DEFAULT_MEMORY_MIB

    profile = Path(known["profile"]).parent
    adapter = research_providers.CliProvider("codex", profile, executable=known["executable"])
    status = adapter.probe(Event())
    assert status.authentication == "authenticated"
    folder.mkdir()
    store = folder / "provider-acceptance.sqlite3"
    task = ai_research.Task("Codex decoder authenticated synthetic acceptance", "codex", "linear", max_calls=1,
                            iterations=1, timeout_seconds=120, interactive_tools=True, require_tool_call=True,
                            tool_requests=({"tool": "mathematical_specification", "arguments": {"fixture": "linear"}},))
    identifier = ai_research.create(store, task)
    archive = ai_research.read(store, identifier)
    task = ai_research.Task(**archive["task"])
    assert archive["state"] == "awaiting_approval" and archive["revision"] == package["revision"]
    assert task.compact_codex_prompt and not task.historical_experiment and not task.source_review_sha256
    prompt = ai_research.research_prompt(task, identifier, "codex", 1, archive["evidence"], None)
    schema = json.dumps(research_providers.REPLY_SCHEMA)
    (folder / "exact-outbound-prompt.json").write_bytes(prompt.encode("utf-8"))
    (folder / "exact-provider-response-schema.json").write_bytes(schema.encode("utf-8"))
    approval = ai_research.approval_fingerprint(task, archive["evidence"])
    app_preview = {"id": identifier, "approval": "awaiting a new explicit user approval", "candidate": package,
                   "provider_execution_limit_mib": DEFAULT_MEMORY_MIB, "approval_sha256": approval,
                   "provider_order": ["codex"], "task": archive["task"], "outbound_evidence": archive["evidence"],
                   "independent_verification": independent_fixture(archive["evidence"])}
    (folder / "corrected-codex-preview.json").write_text(json.dumps(app_preview, indent=2) + "\n", encoding="utf-8")
    exact_preview = {
        "package_sha256": package["executable_sha256"], "runtime_revision": package["revision"],
        "session_id": identifier, "application_approval_fingerprint": approval, "provider": "codex",
        "cli_version": status.version, "cli_binary_sha256": digest(Path(known["executable"])),
        "profile_input_hashes": profile_inputs(known),
        "authentication": status.authentication, "provider_attempts": 1, "iterations": 1, "timeout_seconds": 120,
        "provider_memory_limit_mib": DEFAULT_MEMORY_MIB, "interactive_tools": True, "require_actual_tool_call": True,
        "history_context": False, "source_context": False, "approved_fixture": "linear",
        "app_supplied_prompt_sha256": sha256(prompt.encode("utf-8")).hexdigest(), "app_supplied_prompt": prompt,
        "app_supplied_schema_sha256": sha256(schema.encode("utf-8")).hexdigest(), "app_supplied_schema": schema,
    }
    if hasattr(research_providers, "FINAL_OUTPUT"):
        exact_preview["final_response_channel"] = ["--output-last-message", "--output-schema", "terminal_jsonl_event"]
    path = folder / PREVIEW
    path.write_bytes((json.dumps(exact_preview, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    print(json.dumps({"status": "awaiting_user_approval", "preview": str(path), "preview_sha256": digest(path)}))


def execute_session(folder, package, previous, known, approval):
    from n_crash import ai_research

    path = folder / PREVIEW
    if digest(path) != approval:
        raise ValueError("Provide the exact newly approved preview SHA-256.")
    preview = json_file(path)
    assert package["executable_sha256"] == preview["package_sha256"] and package["revision"] == preview["runtime_revision"]
    assert digest(Path(known["executable"])) == preview["cli_binary_sha256"]
    assert profile_inputs(known) == preview["profile_input_hashes"]
    app_preview = json_file(folder / "corrected-codex-preview.json")
    assert app_preview["approval_sha256"] == preview["application_approval_fingerprint"]
    assert app_preview["id"] == preview["session_id"] and app_preview["candidate"] == package
    assert digest(folder / "exact-outbound-prompt.json") == preview["app_supplied_prompt_sha256"]
    assert digest(folder / "exact-provider-response-schema.json") == preview["app_supplied_schema_sha256"]
    assert (folder / "exact-outbound-prompt.json").read_bytes() == preview["app_supplied_prompt"].encode("utf-8")
    assert (folder / "exact-provider-response-schema.json").read_bytes() == preview["app_supplied_schema"].encode("utf-8")
    session = ai_research.read(folder / "provider-acceptance.sqlite3", preview["session_id"])
    if session["state"] != "awaiting_approval":
        raise ValueError("The approved session is no longer awaiting execution.")
    task = ai_research.Task(**session["task"])
    assert preview["app_supplied_prompt"] == ai_research.research_prompt(
        task, preview["session_id"], "codex", 1, session["evidence"], None)
    execute(folder, package, previous, preview["application_approval_fingerprint"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("previous", type=Path)
    parser.add_argument("--approval")
    args = parser.parse_args()
    run, previous = args.run.resolve(), args.previous.resolve()
    package, _, _ = verified_package(run)
    known = json_file(previous / "external-acceptance.json")["providers"]["codex"]
    frozen = FrozenProject(Path(package["executable"]))
    sys.meta_path.insert(0, frozen)
    try:
        with patch.multiple(sys, create=True, frozen=True, executable=package["executable"], _MEIPASS=str(frozen.directory)):
            folder = run / "candidate-codex-acceptance"
            if args.approval:
                execute_session(folder, package, previous, known, args.approval)
            else:
                preview_session(folder, package, known)
    finally:
        sys.meta_path.remove(frozen)


if __name__ == "__main__":
    main()
