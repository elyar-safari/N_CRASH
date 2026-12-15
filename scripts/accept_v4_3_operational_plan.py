"""Run the accepted Windows plan on frozen history and bind one Codex approval."""

import argparse
from contextlib import closing, contextmanager
import json
from pathlib import Path
import os
import sqlite3
import subprocess
import sys
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch

from scripts.accept_v4_1_mcp_candidate import cli_failure_category, safe_broker_journal
from scripts.accept_v4_2_historical_aggregate import COHORT, DATASET, KNOWN, inputs, save
from scripts.accept_v4_3_quality_review import SOURCE, profile_identity
from scripts.audit_v4_1_point_hmm_exact import FrozenProject
from scripts.build_v4_1_release_acceptance_audit import digest, json_file
from scripts.build_v4_3_automated_research_audit import EXECUTABLE_SHA256, SOURCE_REVISION


ACCEPTED = Path("build/v4-3-automated-final-20261208")
PREVIEW = "EXACT_CODEX_PLAN_APPROVAL_PREVIEW.json"
PROMPT = "EXACT_OUTBOUND_PROMPT.json"
RESULT = "AUTHENTICATED_CODEX_PLAN_REVIEW.json"
TOOL = "statistical_assumptions"
TIMEOUT = 120
COMPARISON = "bd1472df407b4c889da15064900cba1d"


def research(folder):
    return folder / "desktop/databases/capture.research-v4.sqlite3"


def archive(folder):
    return folder / "desktop/research-v4/ai-research.sqlite3"


def continuation_archive(folder):
    return folder / "prelaunch-recovery/ai-research.sqlite3"


@contextmanager
def exact():
    identity = json_file(ACCEPTED / "package-verification.json")
    executable = Path(identity["executable"]).resolve()
    assert digest(executable) == identity["executable_sha256"] == EXECUTABLE_SHA256
    assert json_file(executable.parent / "_internal/build-identity.json")["revision"] == SOURCE_REVISION
    loader = FrozenProject(executable)
    assert not any(name == "n_crash" or name.startswith("n_crash.") for name in sys.modules)
    sys.meta_path.insert(0, loader)
    try:
        with patch.multiple(sys, create=True, frozen=True, executable=str(executable), _MEIPASS=str(loader.directory)):
            yield executable
    finally:
        sys.meta_path.remove(loader)


def register(folder):
    from dataclasses import replace
    from n_crash import experiments, research_plans
    from n_crash.dataset_qualification import qualify
    from n_crash.datasets import DEVELOPMENT_END, load_dataset
    from n_crash.research_data import microseconds, utc_text
    from n_crash.storage import initialize

    target = research(folder)
    target.parent.mkdir(parents=True)
    original = digest(SOURCE)
    with closing(sqlite3.connect(SOURCE.resolve().as_uri() + "?mode=ro", uri=True)) as base, closing(sqlite3.connect(target)) as copy:
        assert base.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert base.execute("SELECT id FROM datasets").fetchall() == [(DATASET,)]
        base.backup(copy)
    initialize(target.with_name("capture.sqlite3"))
    manifest, rows = load_dataset(target, DATASET)
    assert len(rows) == 19_390 and manifest["fingerprint"] == COHORT and manifest["research_cutoff"] == DEVELOPMENT_END
    assert all(row.start <= row.crash <= row.available < microseconds(DEVELOPMENT_END) for row in rows)
    assert all(row["state"] == "verified" for row in experiments.jobs(target))
    prior = experiments.read(target, COMPARISON)
    windows = tuple(tuple(utc_text(rows[i].start) for i in indices) for indices in ((0, 256), (256, 512)))
    assert [list(window) for window in windows] == prior["result"]["configuration"]["regime_windows"]
    settings = experiments.Configuration(draws=99, threshold=3., size=8)
    drafts = [
        experiments.create(target, "Bayesian threshold rate · retained development observations", "bayesian", dataset=DATASET, config=settings),
        experiments.create(target, "Distribution and inference · retained development observations", "distribution", dataset=DATASET, config=settings),
        experiments.create(target, "Historical regimes · existing chronological windows", research_plans.REGIME, dataset=DATASET,
                           config=replace(settings, draws=399, regime_windows=windows)),
    ]
    plan = research_plans.create(
        target, DATASET, "Operational acceptance on the existing retrospective development dataset",
        "Capture completeness is unknown. Historical exchangeability and the missingness mechanism remain unsupported. "
        "Reuse the previously registered windows. Treat unavailable matched-block inference as descriptive.",
        drafts, phase_seconds=TIMEOUT,
    )
    qualification = qualify(target, DATASET, comparison=COMPARISON)
    summary = research_plans.summary(target, plan)
    assert summary["state"] == "draft" and summary["specification"]["qualification_sha256"] == qualify(target, DATASET)["qualification_sha256"]
    assert qualification["qualification"]["matched_complete_pairs"] == {"8": 0, "16": 0, "32": 0}
    assert digest(SOURCE) == original
    save(folder / "registration.json", {"baseline_database_sha256": original, "plan": summary, "prior_qualification": qualification,
         "window_selection": "Previously registered chronological ranks 0, 256 and 512 from the same frozen snapshot.", "prior_studies": 2})
    print(json.dumps({"plan": plan, "sha256": summary["sha256"], "eligible": len(rows), "studies": drafts}))


def wait_for(predicate, seconds=60):
    end = monotonic() + seconds
    while monotonic() < end:
        if value := predicate():
            return value
        sleep(.2)
    raise RuntimeError("The desktop did not reach the expected operational acceptance state.")


def desktop_window(pid, *, close=False):
    command = f"$p=Get-Process -Id {pid} -ErrorAction SilentlyContinue; if($p){{$p.MainWindowHandle.ToInt64()}}"
    if close:
        command = f"$p=Get-Process -Id {pid} -ErrorAction Stop; if(-not $p.CloseMainWindow()){{exit 2}}"
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                            capture_output=True, text=True, check=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
    return int(result.stdout.strip() or "0") if not close else None


def lifecycle(folder, executable):
    import psutil
    from n_crash import research_plans
    from n_crash.v4_health import Resources, resources, save_resource_profile

    target = research(folder)
    registered = json_file(folder / "registration.json")["plan"]
    plan = registered["id"]
    resources_path = folder / "desktop/research-v4/resources.json"
    # Suspend claims during the first launch through the existing memory-profile eligibility check.
    save_resource_profile(resources_path, Resources(1, psutil.virtual_memory().total // 2**20, 32))
    environment = dict(os.environ, N_CRASH_DATA_DIR=str((folder / "desktop").resolve()))

    def launch():
        process = subprocess.Popen([str(executable)], env=environment, creationflags=subprocess.CREATE_NO_WINDOW)
        handle = wait_for(lambda: desktop_window(process.pid))
        owner = psutil.Process(process.pid)
        worker = wait_for(lambda: next((child.pid for child in owner.children()
                                        if "--multiprocessing-fork" in child.cmdline()), None))
        return process, handle, worker

    first, first_window, first_worker = launch()
    research_plans.request(target, plan, "start")
    research_plans.request(target, plan, "pause")
    before = research_plans.summary(target, plan)
    assert before["state"] == "paused" and before["sha256"] == registered["sha256"]
    assert all(row["state"] in ("draft", "paused") and not row["result_sha256"] for row in before["studies"])
    desktop_window(first.pid, close=True)
    assert first.wait(35) == 0
    second, second_window, second_worker = launch()
    reopened = research_plans.summary(target, plan)
    assert reopened == before and first.pid != second.pid and first_worker != second_worker
    save_resource_profile(resources_path, resources("Balanced"))
    research_plans.request(target, plan, "resume")
    save(folder / "desktop-lifecycle.json", {"package_sha256": EXECUTABLE_SHA256, "plan": plan,
         "first_desktop_pid": first.pid, "first_window": first_window, "first_worker_pid": first_worker, "first_desktop_exit": first.returncode,
         "restarted_desktop_pid": second.pid, "restarted_window": second_window, "restarted_worker_pid": second_worker,
         "paused_state_reopened_exactly": True, "plan_sha256_before_restart": before["sha256"]})
    print(json.dumps({"plan": plan, "resumed": True, "desktop_pid": second.pid, "worker_pid": second_worker}), flush=True)


def collect(folder):
    from statistics import median
    from n_crash import experiments, research_plans, v4_verification
    from n_crash.datasets import load_dataset
    from n_crash.dataset_qualification import qualify

    target = research(folder)
    registration = json_file(folder / "registration.json")
    lifecycle = json_file(folder / "desktop-lifecycle.json")
    identifier = registration["plan"]["id"]

    def finished():
        view = research_plans.summary(target, identifier)
        return view if view["state"] == "finished" else None

    plan = wait_for(finished, 480)
    assert plan["sha256"] == registration["plan"]["sha256"] == lifecycle["plan_sha256_before_restart"]
    assert [event["state"] for event in plan["events"]] == ["draft", "active", "paused", "active", "finished"]
    manifest, cohort = load_dataset(target, DATASET)
    assert manifest["fingerprint"] == COHORT and len(cohort) == 19390
    values = [row.multiplier for row in cohort]
    middle = median(values)
    hits = sum(value > 3 for value in values)
    references = {"strict_above_3_count": hits, "beta_1_1_posterior_mean": (hits + 1) / (len(values) + 2),
                  "median": middle, "median_absolute_deviation": median(abs(value - middle) for value in values)}
    results = []
    for study, draft in zip(plan["studies"], registration["plan"]["specification"]["studies"], strict=True):
        job = experiments.read(target, study["experiment"])
        proof = v4_verification.receipt(target, study["experiment"])
        assert json.loads(job["experiment"]["config"]) == draft["configuration"]
        if study["calculation_verified"]:
            assert job["result"]["dataset"]["fingerprint"] == COHORT and job["result"]["configuration"] == draft["configuration"]
            assert proof["result_sha256"] == study["result_sha256"] and proof["verification_sha256"] == study["verification_sha256"]
            assert all(proof["checks"].values())
        results.append({"method": study["method"], "transitions": job["events"], "verification": proof})
    bayesian, distribution, regime = plan["studies"]
    if bayesian["calculation_verified"]:
        assert bayesian["finding"]["hits"] == hits and abs(bayesian["finding"]["posterior_mean"] - references["beta_1_1_posterior_mean"]) < 1e-12
    if distribution["calculation_verified"]:
        assert distribution["finding"] == {key: references[key] for key in ("median", "median_absolute_deviation")}
    qualified = qualify(target, DATASET, comparison=regime["experiment"]) if regime["calculation_verified"] else None
    if qualified:
        assert qualified["qualification"]["matched_complete_pairs"] == {"8": 0, "16": 0, "32": 0}
        assert regime["finding"]["inference"] == "descriptive_only" and regime["finding"]["window_counts"] == [256, 256]
    assert digest(SOURCE) == registration["baseline_database_sha256"]
    assert registration["prior_studies"] == sum(row["state"] == "verified" for row in experiments.jobs(SOURCE))
    save(folder / "HISTORICAL_PLAN_ACCEPTANCE.json", {"package_sha256": EXECUTABLE_SHA256, "plan": plan, "references": references,
         "studies": results, "qualification": qualified, "desktop_lifecycle": lifecycle,
         "original_archive_unchanged": True, "source_dataset_sha256": registration["baseline_database_sha256"]})
    print(json.dumps({"plan": identifier, "studies": [{"method": row["method"], "state": row["state"],
                      "verified": row["calculation_verified"], "finding": row["finding"]} for row in plan["studies"]]}))


def scope(evidence, plan):
    material = evidence["historical_summary"]
    assert material["method"] == "completed-research-plan" and material["plan_id"] == plan["id"]
    assert material["plan_sha256"] == plan["sha256"] and material["cohort_sha256"] == COHORT
    assert material["eligible_observations"] == 19390 and material["exclusive_cutoff"] == plan["specification"]["dataset"]["exclusive_cutoff"]
    assert set(evidence) == {"material_contract", "tool_results", "interactive_tools", "tool_use_instruction",
                             "historical_summary", "review_instruction", "hypothesis_request"}
    assert all(set(row) == {"method", "state", "calculation_verified", "finding", "result_sha256", "verification_sha256", "assumptions"}
               for row in material["studies"])
    assert len(json.dumps(evidence).encode()) < 8192
    tool, = evidence["tool_results"]
    assert tool["payload"]["request"] == {"tool": TOOL, "arguments": {}}
    return tool


def prepare(folder, known, existing=None):
    from n_crash import ai_research, research_providers
    from n_crash.provider_resources import DEFAULT_MEMORY_MIB

    acceptance = json_file(folder / "HISTORICAL_PLAN_ACCEPTANCE.json")
    plan = acceptance["plan"]
    profile = Path(known["profile"]).parent
    status = research_providers.CliProvider("codex", profile, executable=known["executable"]).probe(Event())
    if status.authentication != "authenticated":
        raise ValueError("The isolated Codex profile requires authentication.")
    task = ai_research.Task("V4.3 historical research plan acceptance", "codex", "linear", max_calls=1, iterations=1,
                            timeout_seconds=TIMEOUT, research_plan=plan["id"], interactive_tools=True,
                            require_tool_call=True, propose_hypotheses=True, tool_requests=({"tool": TOOL, "arguments": {}},))
    session = existing or ai_research.create(archive(folder), task, research_path=research(folder))
    stored = ai_research.read(archive(folder), session)
    assert stored["revision"] == SOURCE_REVISION and stored["state"] == "awaiting_approval"
    task = ai_research.Task(**stored["task"])
    assert task.research_plan == plan["id"] and task.schedule == ("codex",) and task.timeout_seconds == TIMEOUT and task.max_calls == 1
    scope(stored["evidence"], plan)
    payload = inputs(task, session, stored["evidence"])
    preview = {"package_sha256": EXECUTABLE_SHA256, "runtime_revision": SOURCE_REVISION, "session": session, "provider": "codex",
               "attempts": 1, "iterations": 1, "timeout_seconds": TIMEOUT, "memory_mib": DEFAULT_MEMORY_MIB,
               "source_dataset_sha256": acceptance["source_dataset_sha256"], "plan_sha256": plan["sha256"],
               **profile_identity(known, status), **payload}
    assert not (folder / PREVIEW).exists()
    save(folder / PREVIEW, preview)
    (folder / PROMPT).write_bytes(payload["prompt"].encode())
    print(json.dumps({"status": "awaiting_explicit_approval", "preview_sha256": digest(folder / PREVIEW),
                      "outbound_prompt_sha256": digest(folder / PROMPT), "session": session, "authentication": status.authentication}))


def recover_prelaunch(folder, binding, approved):
    """Restore the sealed specification in an isolated archive after a proven pre-launch abort."""
    from n_crash import ai_research

    session = binding["session"]
    receipt = json_file(folder / "PRELAUNCH_FAILURE.json")
    assert receipt["session"] == session and receipt["preview_sha256"] == approved
    assert receipt["failure"] == "observer_missing_memory_mib" and receipt["external_research_process_launched"] is False
    assert json_file(folder / "approved-attempt-consumed.json") == {
        "preview_sha256": approved, "session": session, "attempts_authorized": 1}
    original = archive(folder)
    backup_digest = digest(original)
    with closing(sqlite3.connect(original.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        row = dict(db.execute("SELECT * FROM sessions WHERE id=?", (session,)).fetchone())
        events = [dict(item) for item in db.execute("SELECT * FROM events WHERE session=? ORDER BY sequence", (session,))]
        attempts = [dict(item) for item in db.execute("SELECT * FROM attempts WHERE session=?", (session,))]
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("SELECT count(*) FROM sessions").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM reports").fetchone()[0] == 0
    assert [entry["state"] for entry in events] == ["created", "awaiting_approval", "queued", "initializing", "running"]
    assert len(attempts) == 1 and attempts[0]["sequence"] == 1 and attempts[0]["provider"] == "codex"
    assert row["state"] == "running" and row["revision"] == SOURCE_REVISION
    assert backup_digest == receipt["source_archive_sha256"]
    target = continuation_archive(folder)
    target.parent.mkdir()
    with ai_research._database(target) as db:
        db.execute("""INSERT INTO sessions(id,created,state,task,evidence,digest,revision,deadline)
                      VALUES (:id,:created,'awaiting_approval',:task,:evidence,:digest,:revision,NULL)""", row)
        db.executemany("INSERT INTO events VALUES (:sequence,:session,:at,:state,:detail)", events[:2])
    stored = ai_research.read(target, session)
    assert stored["task"] == json.loads(row["task"]) and stored["evidence"] == json.loads(row["evidence"])
    task = ai_research.Task(**stored["task"])
    assert all(binding[key] == value for key, value in inputs(task, session, stored["evidence"]).items())
    assert digest(original) == backup_digest
    save(folder / "PRELAUNCH_RECOVERY.json", {"source_archive_sha256": backup_digest, "session": session, "preview_sha256": approved,
         "source_events": events, "source_local_attempts": attempts, "source_archive_preserved": True,
         "original_external_research_launches": 0, "exact_request_and_session_preserved": True})
    return target


def execute(folder, known, approved, *, continue_prelaunch=False):
    from n_crash import ai_research, research_providers
    from n_crash.provider_resources import DEFAULT_MEMORY_MIB
    from n_crash.research_plans import summary

    latch_name = "approved-external-continuation-consumed.json" if continue_prelaunch else "approved-attempt-consumed.json"
    if digest(folder / PREVIEW) != approved or (folder / latch_name).exists():
        raise ValueError("The exact preview requires an unused explicit approval.")
    binding = json_file(folder / PREVIEW)
    target = research(folder)
    store = recover_prelaunch(folder, binding, approved) if continue_prelaunch else archive(folder)
    session, cancel = binding["session"], Event()
    plan = json_file(folder / "HISTORICAL_PLAN_ACCEPTANCE.json")["plan"]
    stored = ai_research.read(store, session)
    task = ai_research.Task(**stored["task"])
    assert binding["package_sha256"] == EXECUTABLE_SHA256 and binding["runtime_revision"] == SOURCE_REVISION
    assert binding["source_dataset_sha256"] == digest(SOURCE) and summary(target, plan["id"]) == plan
    assert stored["state"] == "awaiting_approval" and stored["revision"] == SOURCE_REVISION
    assert task.research_plan == plan["id"] and task.schedule == ("codex",) and task.max_calls == 1 and task.timeout_seconds == TIMEOUT
    assert task.require_tool_call and task.propose_hypotheses and not task.historical_experiment and not task.source_review_sha256
    tool = scope(stored["evidence"], plan)
    exact = inputs(task, session, stored["evidence"])
    prompt = (folder / PROMPT).read_bytes()
    assert all(binding[key] == value for key, value in exact.items()) and prompt == exact["prompt"].encode()
    profile = Path(known["profile"]).parent
    status = research_providers.CliProvider("codex", profile, executable=known["executable"]).probe(cancel)
    assert status.authentication == "authenticated" and all(binding[key] == value for key, value in profile_identity(known, status).items())
    real_runner = research_providers.run_cli
    diagnostic = {}

    def observe(argv, workspace, env, message, timeout, token, **limits):
        assert not diagnostic and message.encode() == prompt and json_file(workspace / "schema.json") == exact["schema"]
        assert 0 < timeout <= TIMEOUT and limits["memory_mib"] == binding["memory_mib"] == DEFAULT_MEMORY_MIB
        diagnostic["runner_entered"] = True
        code, output, duration = None, "", None
        try:
            code, output, duration = real_runner(argv, workspace, env, message, timeout, token, **limits)
            return code, output, duration
        finally:
            journal, invalid = safe_broker_journal(workspace / "approved-tools.calls", tool["sha256"], tool_name=TOOL)
            diagnostic.update({"exit_status": code, "duration_seconds": duration, "broker_receipts": journal,
                               "invalid_broker_journal": invalid,
                               "failure_category": cli_failure_category(output + "\n" + getattr(output, "stderr", ""), code)})

    def provider(name, root, *, model):
        assert name == "codex" and root == profile
        return research_providers.CliProvider(name, root, model=model, executable=known["executable"],
                                             runner=observe, memory_mib=DEFAULT_MEMORY_MIB)

    with (folder / latch_name).open("x", encoding="utf-8") as latch:
        json.dump({"preview_sha256": approved, "session": session, "attempts_authorized": 1}, latch)
    with patch.object(research_providers, "run_cli", observe):
        ai_research.start(store, session, exact["application_approval_fingerprint"], cancel, profile,
                          provider_factory=provider, research_path=target)
    archived = ai_research.read(store, session)
    verification = ai_research.verify_archive(store, session, research_path=target)
    with closing(sqlite3.connect(store.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        attempts = [list(row) for row in db.execute("SELECT sequence,provider FROM attempts WHERE session=?", (session,))]
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    reports = archived["reports"]
    called = [call for report in reports for call in report.get("tool_calls", ())]
    cli = reports[0].get("cli_evidence", {}) if reports else {}
    expected = {"name": TOOL, "input_sha256": tool["sha256"], "result_sha256": tool["sha256"]}
    passed = (attempts == [[1, "codex"]] and diagnostic.get("exit_status") == 0 and not diagnostic.get("invalid_broker_journal")
              and called == diagnostic.get("broker_receipts") == [expected] and len(reports) == 1 and reports[0]["execution"] == "provider CLI"
              and cli.get("turn_completed") is True and cli.get("corroborated_calls") == [dict(expected, arguments={})]
              and archived["state"] == "no_supported_relationship" and archived["scientific_status"] == "unverified"
              and reports[0]["verification"]["status"] == "unverified" and verification["status"] == "independently_reconstructed")
    assert binding["source_dataset_sha256"] == digest(SOURCE) and summary(target, plan["id"]) == plan
    if continue_prelaunch:
        assert digest(archive(folder)) == json_file(folder / "PRELAUNCH_RECOVERY.json")["source_archive_sha256"]
    save(folder / RESULT, {"status": "passed" if passed else "incomplete", "preview_sha256": approved,
         "package_sha256": EXECUTABLE_SHA256, "session": session, "authentication": status.authentication, "attempts": attempts,
         "prelaunch_continuation": continue_prelaunch, "typed_tool_receipts": cli.get("corroborated_calls", []),
         "diagnostics": diagnostic, "archive": archived, "verification": verification})
    save(folder / "MCP_TOOL_RECEIPTS.json", {"expected": expected, "broker": diagnostic.get("broker_receipts", []),
         "provider": cli.get("corroborated_calls", []), "verified_match": bool(passed)})
    print(json.dumps({"status": "passed" if passed else "incomplete", "reports": len(reports), "attempts": len(attempts),
                      "archive_state": archived["state"], "diagnostics": diagnostic}))


def reopen(folder):
    from n_crash import ai_research
    from n_crash.research_plans import summary

    current = json_file(folder / RESULT)
    target = research(folder)
    previous = json_file(folder / "HISTORICAL_PLAN_ACCEPTANCE.json")["plan"]
    assert summary(target, previous["id"]) == previous
    store = continuation_archive(folder) if current.get("prelaunch_continuation") else archive(folder)
    stored = ai_research.read(store, current["session"])
    proof = ai_research.verify_archive(store, current["session"], research_path=target)
    assert stored == current["archive"] and proof == current["verification"]
    with closing(sqlite3.connect(store.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    for entry in stored["reports"]:
        assert ai_research.validate_report(entry["report"]) == entry["report"]
    if current.get("prelaunch_continuation"):
        assert digest(archive(folder)) == json_file(folder / "PRELAUNCH_RECOVERY.json")["source_archive_sha256"]
    save(folder / "ARCHIVE_REOPEN_VERIFICATION.json", {"session": current["session"], "plan_id": previous["id"],
         "plan_export_matches": True, "report_matches": True, "report_count": len(stored["reports"]),
         "scientific_status": stored["scientific_status"], "verification": proof, "package_sha256": EXECUTABLE_SHA256,
         "sqlite_integrity": "ok", "foreign_key_violations": 0, "separate_process": True,
         "archive_relative_path": store.relative_to(folder).as_posix(), "archive_sha256": digest(store)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("action", choices=("register", "lifecycle", "collect", "preview", "execute", "reopen"))
    parser.add_argument("--approval")
    parser.add_argument("--continue-prelaunch", action="store_true")
    parser.add_argument("--session", help="Reuse a preview session prepared in the accepted desktop.")
    args = parser.parse_args()
    folder = args.folder.resolve()
    with exact() as exe:
        if args.action == "lifecycle":
            lifecycle(folder, exe)
        elif args.action == "preview":
            prepare(folder, json_file(KNOWN)["providers"]["codex"], args.session)
        elif args.action == "execute":
            execute(folder, json_file(KNOWN)["providers"]["codex"], args.approval, continue_prelaunch=args.continue_prelaunch)
        else:
            {"register": register, "collect": collect, "reopen": reopen}[args.action](folder)
