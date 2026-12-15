"""Preview, execute once, or reopen the approved historical Codex acceptance."""

import argparse
from contextlib import closing, contextmanager
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from threading import Event
from unittest.mock import patch

from scripts.accept_v4_1_codex_event_candidate import profile_inputs
from scripts.accept_v4_1_mcp_candidate import cli_events, cli_failure_category, safe_broker_journal
from scripts.audit_v4_1_point_hmm_exact import FrozenProject
from scripts.build_v4_1_release_acceptance_audit import digest, json_file


BASE = Path("build/v4-2-adaptive-20261208/closure-package")
ACCEPTED = "14a6c95ef08125e46ffa393de67a91cea840c429baf1f5bcf0839219782203f6"
REVISION = "79c945bcf7ebcc96b13dc132d5ff68ea7bb4bc0c"
KNOWN = Path("build/v4-1-operational-acceptance-20261207/external-acceptance.json")
ARCHIVED = Path("build/v4-auto-formula-20261204/historical-readonly-study.sqlite3")
DATASET = "61dbcdcffaab7d43877ca87636451a2c6fce7760542b2120147b68f1aa3ae293"
COHORT = "8eb58aebad9e0a30357904611be5ee04a9c0201bc9e4fc8c4d4d9df7533739a3"
PREVIEW = "EXACT_HISTORICAL_CODEX_APPROVAL_PREVIEW.json"
RESEARCH = "permitted-development-research.sqlite3"
ARCHIVE = "historical-codex-acceptance.sqlite3"


def save(target, value):
    target.write_bytes((json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


@contextmanager
def exact_runtime():
    identity = json_file(BASE / "package-bytecode.json")
    executable = Path(identity["executable"])
    assert digest(executable) == identity["executable_sha256"] == ACCEPTED
    loader = FrozenProject(executable)
    sys.meta_path.insert(0, loader)
    try:
        with patch.multiple(sys, create=True, frozen=True, executable=str(executable), _MEIPASS=str(loader.directory)):
            yield loader
    finally:
        sys.meta_path.remove(loader)


def inputs(task, session, evidence):
    from n_crash import ai_research, research_providers

    return {"prompt": ai_research.research_prompt(task, session, "codex", 1, evidence, None),
            "schema": research_providers.REPLY_SCHEMA,
            "application_approval_fingerprint": ai_research.approval_fingerprint(task, evidence)}


def prepare(folder, known):
    from n_crash import ai_research, experiments, research_providers, v4_verification
    from n_crash.datasets import DEVELOPMENT_END, load_dataset
    from n_crash.historical_regimes import METHOD
    from n_crash.provider_resources import DEFAULT_MEMORY_MIB
    from n_crash.research_data import microseconds, utc_text
    from n_crash.v4_reports import export

    adapter = research_providers.CliProvider("codex", Path(known["profile"]).parent, executable=known["executable"])
    status = adapter.probe(Event())
    if status.authentication != "authenticated":
        raise ValueError("The isolated Codex profile requires authentication.")
    folder.mkdir()
    origin = digest(ARCHIVED)
    copy = folder / RESEARCH
    with closing(sqlite3.connect(ARCHIVED.resolve().as_uri() + "?mode=ro", uri=True)) as source, closing(
            sqlite3.connect(copy)) as target:
        source.backup(target)
    manifest, rows = load_dataset(copy, DATASET)
    assert manifest["fingerprint"] == COHORT and manifest["research_cutoff"] == DEVELOPMENT_END
    assert len(rows) == 19390 and all(row.available < microseconds(DEVELOPMENT_END) for row in rows)
    assert not any(row["state"] in ("queued", "running", "preparing") for row in experiments.jobs(copy))
    # Choose the windows by chronological rank before computing any effect.
    windows = tuple(tuple(utc_text(rows[i].start) for i in indices) for indices in ((0, 256), (256, 512)))
    config = experiments.Configuration(seed=42, size=8, draws=399, threshold=3., regime_windows=windows)
    identifier = experiments.create(copy, "Historical Codex acceptance · chronological development windows",
                                    METHOD, dataset=DATASET, config=config)
    experiments.request(copy, identifier, "queued")
    assert experiments.run_one(copy) == identifier
    result = v4_verification.verify(copy, identifier)
    assert result["passed"] and result["checks"]["exclusive_observation_cutoff"]
    assert result["checks"]["historical_regime_references"] and digest(ARCHIVED) == origin
    export(copy, identifier, folder / "historical-verification-export.json")
    task = ai_research.Task("Historical aggregate authenticated acceptance", "codex", "linear", max_calls=1,
                            iterations=1, timeout_seconds=120, interactive_tools=True, require_tool_call=True,
                            tool_requests=({"tool": "statistical_assumptions", "arguments": {}},))
    from dataclasses import replace

    task = replace(task, historical_experiment=identifier)
    store = folder / ARCHIVE
    session = ai_research.create(store, task, research_path=copy)
    archive = ai_research.read(store, session)
    exact = inputs(ai_research.Task(**archive["task"]), session, archive["evidence"])
    assert archive["revision"] == REVISION and archive["state"] == "awaiting_approval"
    prompt = json.loads(exact["prompt"])
    assert "fixture" not in prompt["evidence"] and "approved_source_review" not in prompt["evidence"]
    profile = profile_inputs(known)
    preview = {"package_sha256": ACCEPTED, "runtime_revision": REVISION, "session": session,
               "provider": "codex", "attempts": 1, "iterations": 1, "timeout_seconds": 120,
               "memory_mib": DEFAULT_MEMORY_MIB, "cli_binary_sha256": digest(Path(known["executable"])),
               "cli_version": status.version, "authentication": status.authentication, "profile_file_hashes": profile,
               "requires_actual_tool_call": True, "development_fingerprint": COHORT, **exact}
    save(folder / PREVIEW, preview)
    (folder / "EXACT_OUTBOUND_PROMPT.json").write_bytes(exact["prompt"].encode("utf-8"))
    save(folder / "historical-archive-provenance.json", {
        "original_research_sha256": origin, "dataset_id": DATASET, "dataset_sha256": COHORT,
        "cutoff": DEVELOPMENT_END, "rows_in_development_snapshot": len(rows), "experiment": identifier,
        "selection_rule": "Chronological starts at ranks 0, 256 and 512, selected before calculating effects.",
        "counts": [window["count"] for window in prompt["evidence"]["historical_summary"]["windows"]],
        "source_archive_unchanged": True,
    })
    print(json.dumps({"status": "awaiting_explicit_approval", "preview_sha256": digest(folder / PREVIEW),
                      "verified_historical_result": identifier, "session": session}))


def execute(folder, known, approved):
    from n_crash import ai_research, research_providers
    from n_crash.model_provenance import state_digest
    from n_crash.provider_resources import DEFAULT_MEMORY_MIB

    if digest(folder / PREVIEW) != approved:
        raise ValueError("Supply the explicitly approved SHA-256 of the exact preview file.")
    preview = json_file(folder / PREVIEW)
    assert preview["package_sha256"] == ACCEPTED and preview["runtime_revision"] == REVISION
    assert preview["cli_binary_sha256"] == digest(Path(known["executable"]))
    assert preview["profile_file_hashes"] == profile_inputs(known)
    store, research = folder / ARCHIVE, folder / RESEARCH
    identifier = preview["session"]
    archive = ai_research.read(store, identifier)
    task = ai_research.Task(**archive["task"])
    if archive["state"] != "awaiting_approval":
        raise ValueError("The historical acceptance approval is no longer available.")
    assert archive["revision"] == REVISION
    assert task.schedule == ("codex",) and task.timeout_seconds == 120 and task.iterations == task.max_calls == 1
    assert task.require_tool_call and task.historical_experiment and not task.source_review_sha256
    assert all(preview[key] == value for key, value in inputs(task, identifier, archive["evidence"]).items())
    prompt = (folder / "EXACT_OUTBOUND_PROMPT.json").read_bytes()
    assert prompt == preview["prompt"].encode("utf-8")
    tool, = archive["evidence"]["tool_results"]
    fingerprint = tool["sha256"]
    assert tool["payload"]["request"] == {"tool": "statistical_assumptions", "arguments": {}}
    assert fingerprint == state_digest(tool["payload"])
    profile = Path(known["profile"]).parent
    cancel = Event()
    status = research_providers.CliProvider("codex", profile, executable=known["executable"]).probe(cancel)
    assert status.authentication == "authenticated" and status.version == preview["cli_version"]
    original = research_providers.run_cli
    subprocess_module = research_providers.subprocess
    diagnostics, found_memory = {}, []

    class Observe:
        process = None

        def __getattr__(self, name):
            return getattr(subprocess_module, name)

        def Popen(self, *args, **kwargs):
            assert self.process is None
            self.process = subprocess_module.Popen(*args, **kwargs)
            return self.process

    def runner(argv, workspace, env, payload, timeout, token, **limits):
        assert not diagnostics and payload.encode("utf-8") == prompt
        assert json_file(workspace / "schema.json") == preview["schema"]
        assert 0 < timeout <= 120 and limits["memory_mib"] == preview["memory_mib"] == DEFAULT_MEMORY_MIB
        assert Path(env["CODEX_HOME"]).resolve() == Path(known["profile"]).resolve()
        assert any(json.dumps(str(Path(sys.executable).resolve())) in arg for arg in argv)
        observer = Observe()
        code, output, duration = None, "", None
        try:
            with patch.object(research_providers, "subprocess", observer):
                code, output, duration = original(argv, workspace, env, payload, timeout, token, **limits)
        finally:
            diagnostic_output = output
            if not output and (workspace / "stdout").is_file():
                with (workspace / "stdout").open("rb") as stream:
                    diagnostic_output = stream.read(research_providers.MAX_OUTPUT_BYTES).decode("utf-8", "replace")
            actual_code = observer.process.returncode if observer.process is not None else code
            journal, invalid = safe_broker_journal(workspace / "approved-tools.calls", fingerprint,
                                                   tool_name="statistical_assumptions")
            diagnostics.update({"cli_process_created": observer.process is not None, "cli_exit_code": actual_code,
                                "runner_duration_seconds": duration, "local_broker_journal": journal,
                                "local_broker_journal_invalid": invalid,
                                "failure_category": cli_failure_category(
                                    str(diagnostic_output) + "\n" + getattr(output, "stderr", ""), actual_code),
                                **cli_events(diagnostic_output, {"input_sha256": fingerprint, "arguments": {}},
                                             ai_research.validate_report, research_providers.usage_counts,
                                             tool_name="statistical_assumptions")})
        return code, output, duration

    def provider(name, root, *, model):
        assert name == "codex" and root == profile
        return research_providers.CliProvider(name, root, model=model, executable=known["executable"],
                                               runner=runner, memory_mib=DEFAULT_MEMORY_MIB,
                                               on_memory=lambda sample: found_memory.append(asdict(sample)))

    # This lock is created before the only provider attempt. An interruption requires separate authorization.
    with (folder / "approved-attempt-consumed.json").open("x", encoding="utf-8") as lock:
        json.dump({"preview_sha256": approved, "session": identifier, "attempts_authorized": 1}, lock)
    # The existing adapter supplies Windows memory limits only to its registered production runner.
    with patch.object(research_providers, "run_cli", runner):
        ai_research.start(store, identifier, preview["application_approval_fingerprint"], cancel, profile,
                          provider_factory=provider, research_path=research)
    reopened = ai_research.read(store, identifier)
    verification = ai_research.verify_archive(store, identifier, research_path=research)
    with closing(sqlite3.connect(store.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        attempts = db.execute("SELECT sequence, provider FROM attempts WHERE session=?", (identifier,)).fetchall()
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    receipts = [receipt for report in reopened["reports"] for receipt in report.get("tool_calls", ())]
    diagnostics_reports = reopened["reports"]
    successful = (attempts == [(1, "codex")] and diagnostics.get("cli_exit_code") == 0
                  and diagnostics.get("turn_completed") and not diagnostics.get("local_broker_journal_invalid")
                  and len(diagnostics_reports) == 1 and reopened["state"] == "no_supported_relationship"
                  and diagnostics_reports[0]["verification"]["status"] == "unverified"
                  and diagnostics_reports[0]["execution"] == "provider CLI"
                  and len(receipts) == 1 and receipts == diagnostics.get("local_broker_journal")
                  and diagnostics_reports[0]["cli_evidence"]["corroborated_calls"] == [{**receipts[0], "arguments": {}}]
                  and verification["status"] == "independently_reconstructed" and verification["evidence_matches"])
    save(folder / "authenticated-historical-result.json", {
        "status": "passed" if successful else "incomplete", "preview_sha256": approved, "attempts": attempts,
        "package_sha256": ACCEPTED, "cli_version": status.version, "authentication": status.authentication,
        "session": identifier, "expected_tool": tool, "tool_receipts": receipts, "cli_observation": diagnostics,
        "memory_samples": found_memory, "archive": reopened, "verification": verification,
    })
    print(json.dumps({"status": "passed" if successful else "incomplete", "reports": len(diagnostics_reports),
                      "attempts": len(attempts), "tool_receipts": len(receipts)}))


def reopen(folder):
    from n_crash import ai_research

    result = json_file(folder / "authenticated-historical-result.json")
    archive = ai_research.read(folder / ARCHIVE, result["session"])
    verification = ai_research.verify_archive(folder / ARCHIVE, result["session"], research_path=folder / RESEARCH)
    assert archive == result["archive"] and verification == result["verification"]
    save(folder / "historical-codex-archive-reopened.json", {
        "package_sha256": ACCEPTED, "session": result["session"], "archive_state": archive["state"],
        "report_count": len(archive["reports"]), "verification": verification,
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--approval")
    action.add_argument("--reopen", action="store_true")
    args = parser.parse_args()
    known = json_file(KNOWN)["providers"]["codex"]
    with exact_runtime():
        if args.reopen:
            reopen(args.folder)
        elif args.approval:
            execute(args.folder, known, args.approval)
        else:
            prepare(args.folder, known)


if __name__ == "__main__":
    main()
