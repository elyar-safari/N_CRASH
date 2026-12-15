"""Reproduce the frozen collection evidence and test the packaged review offline."""

import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from threading import Event

from scripts.audit_v4_1_point_hmm_exact import FrozenProject
from scripts.build_v4_1_release_acceptance_audit import digest, json_file


BASE = Path("build/v4-2-adaptive-validation-20261208/historical-codex-verified-harness")
CAPTURE = Path("build/v4-auto-formula-20261204/restored-capture.sqlite3")
RESEARCH = BASE / "permitted-development-research.sqlite3"
ARCHIVE = BASE / "historical-codex-acceptance.sqlite3"


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def replay(run):
    from n_crash.dataset_qualification import qualify
    from n_crash.datasets import DEVELOPMENT_END, before_cutoff
    from n_crash.research_data import microseconds, receipt_instant, utc_text
    from n_crash.storage import connect
    from scripts.audit_v4_2_historical_collection import reconstruct

    original = {path: digest(path) for path in (CAPTURE, RESEARCH, ARCHIVE)}
    historical = reconstruct(CAPTURE, BASE)
    provenance = json_file(BASE / "historical-archive-provenance.json")
    report = qualify(RESEARCH, provenance["dataset_id"], comparison=provenance["experiment"])
    assert report["qualification"]["matched_complete_pairs"] == {"8": 0, "16": 0, "32": 0}
    assert report["qualification"]["independent_comparison_receipt"]
    assert report["qualification"]["status"] == "descriptive_only"
    assert historical["window_quality"]["dataset_sha256"] == report["snapshot"]["fingerprint"]
    limit = microseconds(DEVELOPMENT_END)
    with closing(connect(CAPTURE, read_only=True)) as db:
        db.execute("BEGIN")
        db.create_function("before_cutoff", 2, before_cutoff, deterministic=True)
        db.create_function("receipt_instant", 1, receipt_instant, deterministic=True)
        clock = dict(db.execute("""SELECT count(*) AS scoped_rows,
            sum(r.started IS NULL) AS provider_start_absent,
            sum(r.crashed IS NULL) AS provider_completion_absent,
            sum(r.started IS NULL AND r.crashed IS NULL) AS both_provider_clocks_absent,
            sum(r.started IS NOT NULL AND receipt_instant(r.started) IS NULL) AS start_unusable,
            sum(r.crashed IS NOT NULL AND receipt_instant(r.crashed) IS NULL) AS completion_unusable,
            sum(r.started IS NOT NULL AND before_cutoff(r.started, :limit)) AS starts_before_cutoff,
            sum(r.crashed IS NOT NULL AND before_cutoff(r.crashed, :limit)) AS completions_before_cutoff,
            count(DISTINCT r.session_id) AS sessions_with_scoped_round_rows
            FROM rounds r JOIN capture_sessions s ON s.id=r.session_id
            WHERE r.first_seen < :upper AND before_cutoff(r.first_seen, :limit)""",
            {"upper": utc_text(limit + 86_400_000_000), "limit": limit}).fetchone())
        by_source = [dict(row) for row in db.execute("""SELECT s.source, count(*) AS scoped_rounds
            FROM rounds r JOIN capture_sessions s ON s.id=r.session_id
            WHERE r.first_seen < :upper AND before_cutoff(r.first_seen, :limit)
            GROUP BY s.source ORDER BY s.source""",
            {"upper": utc_text(limit + 86_400_000_000), "limit": limit})]
    from n_crash.datasets import load_dataset

    _, rows = load_dataset(RESEARCH, provenance["dataset_id"])
    steps = Counter()
    last = {}
    for row in rows:
        value = int(row.identifier.removeprefix("feed-"))
        if row.session in last:
            step = value - last[row.session]
            steps["adjacent_plus_one" if step == 1 else "forward_skip" if step > 1 else "equal" if step == 0 else "decrease"] += 1
        last[row.session] = value
    assert sum(steps.values()) == len(rows) - len(last)
    assert len(rows) - len(last) - steps["adjacent_plus_one"] == report["coverage"]["identifier_discontinuities"]
    assert clock["scoped_rows"] == historical["source_rows_examined"] == report["observations"]["scoped_source_records"]
    assert all(digest(path) == sha for path, sha in original.items())
    save(run / "historical-source-replay.json", {"scope": "Read-only exclusive development first-seen evidence",
         "original_hashes": {path.name: sha for path, sha in original.items()}, "originals_unchanged": True,
         "source_provider_clocks": clock, "source_classes": by_source,
         "same_session_identifier_steps": dict(steps), "historical": historical})
    save(run / "dataset-qualification.json", report)


def controls(run):
    from n_crash import experiments, v4_verification
    from n_crash.dataset_qualification import qualify
    from n_crash.historical_regimes import METHOD
    from n_crash.studio.v4_regime_acceptance import ORIGIN, WINDOWS
    from n_crash.research_data import utc_text
    from tests.test_v4_3_dataset_qualification import make_dataset

    results = {}
    expected = {"complete": True, "missing_timestamp": False, "missing_completion": False,
                "nonsequential": False, "duplicate": True, "conflicting_identity": True,
                "out_of_order": True, "disconnected": False, "invalid_chronology": False}
    for case, allows_conditional in expected.items():
        sandbox = run / "collection-controls" / case
        sandbox.mkdir(parents=True)
        capture, research, manifest = make_dataset(sandbox, case)
        original = (digest(capture), digest(research))
        report = qualify(research, manifest["id"])
        assert report == qualify(research, manifest["id"])
        assert (digest(capture), digest(research)) == original
        boundaries = WINDOWS if case != "nonsequential" else (WINDOWS[0], (WINDOWS[1][0], utc_text(ORIGIN + 2_052_000_000)))
        config = experiments.Configuration(seed=42, size=8, draws=99, threshold=3., regime_windows=boundaries)
        comparison = experiments.create(research, f"{case} qualification control", METHOD, dataset=manifest["id"], config=config)
        experiments.request(research, comparison, "queued")
        assert experiments.run_one(research) == comparison
        assert v4_verification.verify(research, comparison)["passed"]
        audited = qualify(research, manifest["id"], comparison=comparison)
        status = audited["qualification"]
        assert status["independent_comparison_receipt"]
        assert status["status"] == ("eligible_under_declared_assumptions" if allows_conditional else "descriptive_only")
        assert qualify(research, manifest["id"]) == report and digest(capture) == original[0]
        results[case] = {**report, "source_capture_sha256": original[0], "snapshot_unchanged": True,
                         "verified_comparison": status, "verified_comparison_qualification_sha256": audited["qualification_sha256"]}
    save(run / "synthetic-collection-controls.json", results)


def broker(executable, run, snapshot):
    from n_crash.model_provenance import state_digest

    tool = "statistical_assumptions"
    argument = {"input_sha256": snapshot[0]["sha256"], "arguments": {}}
    requests = [{"method": "initialize", "params": {"protocolVersion": "2025-06-18"}}, {"method": "tools/list"},
                {"method": "tools/call", "params": {"name": tool, "arguments": argument}},
                {"method": "tools/call", "params": {"name": tool, "arguments": dict(argument, arguments={"path": "unapproved"})}}]
    payload = "\n".join(json.dumps({"jsonrpc": "2.0", "id": index, **message})
                       for index, message in enumerate(requests, 1)) + "\n"
    attachment = run / "offline-approved-tools.json"
    save(attachment, snapshot)
    process = subprocess.run([str(executable), "--research-mcp", str(attachment.resolve()), state_digest(snapshot)],
                             input=payload.encode(), capture_output=True, check=True, timeout=20,
                             creationflags=subprocess.CREATE_NO_WINDOW)
    initialized, listed, result, refused = [json.loads(line)["result"] for line in process.stdout.splitlines()]
    assert initialized["serverInfo"]["name"] == "ncrash_research"
    assert [item["name"] for item in listed["tools"]] == [tool]
    assert result["structuredContent"] == snapshot[0] and refused["isError"]
    record, = [json.loads(line) for line in attachment.with_suffix(".calls").read_text(encoding="utf-8").splitlines()]
    assert record == {"name": tool, "input_sha256": argument["input_sha256"], "result_sha256": snapshot[0]["sha256"]}
    return record


def packaged(run, executable):
    from n_crash import ai_research
    from n_crash.dataset_qualification import qualify
    from n_crash.research_providers import REPLY_FIELDS, Response

    provenance = json_file(BASE / "historical-archive-provenance.json")
    prior = json_file(BASE / "authenticated-historical-result.json")
    dataset = provenance["dataset_id"]
    historical = qualify(RESEARCH, dataset, comparison=provenance["experiment"])
    assert historical == json_file(run / "dataset-qualification.json")
    store = run / "historical-reopening.sqlite3"
    original = (digest(ARCHIVE), digest(RESEARCH))
    with closing(sqlite3.connect(ARCHIVE.resolve().as_uri() + "?mode=ro", uri=True)) as source, closing(sqlite3.connect(store)) as copy:
        source.backup(copy)
    previous = ai_research.verify_archive(store, prior["session"], research_path=RESEARCH)
    assert previous == prior["verification"] and previous["status"] == "independently_reconstructed"
    assert ai_research.read(store, prior["session"])["scientific_status"] == "unverified"
    quality_store = run / "local-quality-review.sqlite3"
    task = ai_research.Task("Offline V4.3 quality acceptance fixture", "codex", "linear", max_calls=1, quality_dataset=dataset,
                            tool_requests=({"tool": "statistical_assumptions", "arguments": {}},), interactive_tools=True,
                            require_tool_call=True)
    session = ai_research.create(quality_store, task, research_path=RESEARCH)
    prepared = ai_research.read(quality_store, session)
    evidence = prepared["evidence"]
    approval = ai_research.approval_fingerprint(task, evidence)
    local_attempts = []

    class Offline:
        def submit(self, prompt, remaining, cancel):
            local_attempts.append(json.loads(prompt))
            assert local_attempts[0]["evidence"] == evidence
            record = broker(executable, run, evidence["tool_results"])
            report = dict.fromkeys(REPLY_FIELDS, "Offline fixture. Capture completeness and scientific hypotheses remain unresolved.")
            return Response(dict(report, expression=""), {}, 0., execution="offline fixture with packaged MCP broker", tool_calls=(record,))

    result = ai_research.start(quality_store, session, approval, Event(), run, research_path=RESEARCH,
                               provider_factory=lambda *args, **kwargs: Offline())
    verified = ai_research.verify_archive(quality_store, session, research_path=RESEARCH)
    assert len(local_attempts) == 1 and result["state"] == "no_supported_relationship"
    assert verified["status"] == "independently_reconstructed" and result["scientific_status"] == "unverified"
    assert ai_research.latest_quality_review(quality_store, dataset) == session
    assert (digest(ARCHIVE), digest(RESEARCH)) == original
    assert "fixture" not in evidence and "feed-" not in json.dumps(evidence)
    save(run / "offline-quality-review-evidence.json", {"package_sha256": digest(executable),
         "packaged_report_matches_source": True, "historical_approved_archive_replay": previous,
         "historical_approved_session": prior["session"], "offline_session": session, "new_external_attempts": 0,
         "local_fixture_attempts": len(local_attempts), "approved_data_quality_summary": evidence["historical_summary"],
         "structured_report": result["reports"][0], "archive_reconstruction": verified,
         "scientific_classification": result["scientific_status"], "offline_tool_rejected_unapproved_arguments": True})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--packaged", action="store_true")
    args = parser.parse_args()
    if args.packaged:
        candidate = json_file(args.run / "package-verification.json")
        file = Path(candidate["executable"])
        assert digest(file) == candidate["executable_sha256"]
        loader = FrozenProject(file)
        sys.meta_path.insert(0, loader)
        try:
            packaged(args.run, file)
            assert "n_crash.dataset_qualification" in loader.loaded
        finally:
            sys.meta_path.remove(loader)
    else:
        replay(args.run)
        controls(args.run)
