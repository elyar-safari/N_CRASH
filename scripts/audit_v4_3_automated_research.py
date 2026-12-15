"""Exercise automated plan controls in exact code and in the sustained desktop."""

import argparse
from contextlib import closing
from pathlib import Path
import json
import sys
from threading import Event
from unittest.mock import patch

import psutil

from scripts.audit_v4_1_point_hmm_exact import FrozenProject
from scripts.audit_v4_3_data_integrity import broker, save
from scripts.audit_v4_3_unified_research import reopen_prior
from scripts.build_v4_1_release_acceptance_audit import digest, json_file


def plan_fixture(capture, research, control):
    from n_crash import experiments, research_plans as plans
    from n_crash.datasets import create_dataset
    from n_crash.studio.v4_regime_acceptance import WINDOWS, seed

    seed(capture, control)
    manifest = create_dataset(capture, research)
    drafts = [experiments.create(research, method, method, dataset=manifest["id"],
                                 config=experiments.Configuration(size=8, draws=99, threshold=3.,
                                     regime_windows=WINDOWS if method == plans.REGIME else None))
              for method in ("bayesian", plans.REGIME)]
    plan = plans.create(research, manifest["id"], "Exact disposable batch acceptance",
                        "Registered retrospective windows and known capture limitations", drafts)
    return manifest, drafts, plan


def exact_controls(run, executable):
    from n_crash import ai_research, experiments, research_coordinator, research_plans as plans
    from n_crash.datasets import load_dataset
    from n_crash.research_providers import REPLY_FIELDS, Response

    cases = {}
    for label, expected in (("shift", "supported_under_assumptions"), ("iid", "insufficient_evidence"),
                            ("missing", "descriptive_only"), ("sessions", "descriptive_only")):
        folder = run / label
        folder.mkdir()
        capture, research = folder / "capture.sqlite3", folder / "research.sqlite3"
        manifest, jobs, plan = plan_fixture(capture, research, label)
        original = digest(capture)
        frozen = load_dataset(research, manifest["id"])
        registry = folder / "hypotheses.sqlite3"
        fields = {"question": "Does the later median decrease?", "assumptions": "Matched-block exchangeability",
                  "relationship": "A lower later median log multiplier", "supporting_evidence": "Frozen synthetic control",
                  "alternatives": "Sampling variation or collection effects", "limitations": "Retrospective test only"}
        hypothesis = research_coordinator.register(registry, research, manifest["id"], fields,
                                                   experiment=jobs[1], direction="lower")
        plans.request(research, plan, "start")
        for _ in range(8):
            if not plans.advance(research, Event()):
                experiments.run_one(research)
        result = plans.summary(research, plan)
        beta, regime = result["studies"]
        hits = sum(row.multiplier > 3. for row in frozen[1])
        assert result["state"] == "finished" and all(row["calculation_verified"] for row in result["studies"])
        assert beta["finding"]["posterior_mean"] == (1 + hits) / (2 + len(frozen[1]))
        assert regime["finding"]["inference"] == expected
        assert original == digest(capture) and frozen == load_dataset(research, manifest["id"])
        assessment = research_coordinator.assess(registry, research, hypothesis["id"], hypothesis["version"])
        assert assessment["status"] == {"shift": "rejected", "iid": "insufficient_evidence"}.get(label, "unavailable")
        cases[label] = {"plan": result, "hypothesis_assessment": assessment, "frozen_fixture_unchanged": True}

    ai_file = run / "mock-plan-review.sqlite3"
    task = ai_research.Task("Offline plan review acceptance", "codex", "linear", max_calls=1, research_plan=plan,
                            interactive_tools=True, require_tool_call=True, propose_hypotheses=True,
                            tool_requests=({"tool": "statistical_assumptions", "arguments": {}},))
    session = ai_research.create(ai_file, task, research_path=research)
    evidence = ai_research.read(ai_file, session)["evidence"]
    assert evidence["historical_summary"]["studies"][1]["finding"]["inference"] == "descriptive_only"
    assert "fixture" not in evidence and "approved_source_review" not in evidence
    calls = []

    class Offline:
        def submit(self, prompt, timeout, cancel):
            message = json.loads(prompt)
            assert message["evidence"] == evidence and "contradictory evidence" in message["instruction"]
            calls.append(broker(executable, run, evidence["tool_results"]))
            fields = dict.fromkeys(REPLY_FIELDS, "Offline research review fixture")
            return Response(dict(fields, expression=""), {}, 0., execution="offline fixture and packaged MCP", tool_calls=(calls[-1],))

    def start(approval):
        ai_research.start(ai_file, session, approval, Event(), run, research_path=research,
                          provider_factory=lambda *a, **k: Offline())

    approval = ai_research.approval_fingerprint(task, evidence)
    for key, expected, should_start in (("unapproved", 0, False), (approval, 1, True), (approval, 1, False)):
        try:
            start(key)
        except ValueError as error:
            assert not should_start and "Approve the exact" in str(error) and len(calls) == expected
        else:
            assert should_start and len(calls) == expected
    assert len(calls) == 1
    archive = ai_research.verify_archive(ai_file, session, research_path=research)
    assert archive["status"] == "independently_reconstructed" and ai_research.read(ai_file, session)["scientific_status"] == "unverified"
    return {"synthetic_controls": cases, "offline_codex": {"archive": archive, "tool_receipt": calls[0],
            "external_attempts": 0, "local_attempts": 1, "approval_mismatch_and_reuse_rejected": True}}


def run_exact(run, package):
    executable = Path(package["executable"]).resolve()
    assert digest(executable) == package["executable_sha256"]
    target = run / "exact-plan-assessments"
    target.mkdir()
    loader = FrozenProject(executable)
    sys.meta_path.insert(0, loader)
    try:
        with patch.multiple(sys, create=True, frozen=True, executable=str(executable), _MEIPASS=str(loader.directory)):
            prior = reopen_prior(target)
            output = exact_controls(target, executable)
            output["atomic_attempt_limit"] = recovery_limit(target)
        assert {"n_crash.research_plans", "n_crash.experiments", "n_crash.v4_verification", "n_crash.ai_research"} <= loader.loaded
    finally:
        sys.meta_path.remove(loader)
    return {"package_sha256": package["executable_sha256"], "prior_archives": prior, **output}


def recovery_limit(run):
    from n_crash import experiments, research_plans as plans
    from n_crash.storage import connect

    root = run / "lease-boundary"
    root.mkdir()
    capture, database = root / "capture.sqlite3", root / "research.sqlite3"
    _, drafts, plan = plan_fixture(capture, database, "iid")
    plans.request(database, plan, "start")
    plans.advance(database, Event())
    first = drafts[0]
    for attempt in range(plans.MAX_ATTEMPTS):
        assert experiments.claim(database, f"interrupted-{attempt}") == first
        until = "2025-01-01T00:00:00.000000+00:00" if attempt + 1 < plans.MAX_ATTEMPTS else "2026-12-09T00:00:00.000000+00:00"
        with closing(connect(database)) as db, db:
            db.execute("UPDATE v4_experiments SET lease=? WHERE id=?", (until, first))
    with patch.object(plans, "utc", return_value="2026-12-08T23:59:59.999999+00:00"):
        assert not plans.advance(database, Event())
    with patch.object(experiments, "utc", return_value="2026-12-09T00:00:00.000001+00:00"):
        assert experiments.claim(database, "forbidden-fourth-attempt") is None
    archived = experiments.read(database, first)
    count = sum(event["new_state"] == "preparing" for event in archived["events"])
    assert count == plans.MAX_ATTEMPTS and archived["experiment"]["state"] == "cancelled" and archived["result"] is None
    return {"claims": count, "outcome": archived["experiment"]["detail"], "events": archived["events"], "result_archived": False}


def run_active(run, package):
    from n_crash import experiments, research_plans as plans
    from n_crash.datasets import load_dataset
    from n_crash.studio.v4_widgets import write_data
    from n_crash.v4_store import research_path
    from scripts.validate_v4_2_sustained_regimes import wait

    database = research_path(run / "continuous-workload/databases/capture.sqlite3")
    monitor = run / "continuous-monitor.jsonl"

    def observed():
        if database.is_file() and monitor.is_file():
            for line in reversed(monitor.read_text(encoding="utf-8").splitlines()):
                try:
                    sample = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if sample["visible_windows"]:
                    return sample
        return None

    sample = wait(observed)
    application = psutil.Process(sample["pid"])
    assert digest(Path(application.exe())) == package["executable_sha256"]
    capture = run / "sustained-plan-fixture.sqlite3"
    manifest, drafts, plan = plan_fixture(capture, database, "shift")
    original = digest(capture)
    frozen = load_dataset(database, manifest["id"])
    plans.request(database, plan, "start")

    def completed():
        assert application.is_running()
        snapshot = plans.summary(database, plan)
        return snapshot if snapshot["state"] == "finished" else None

    result = wait(completed)
    assert all(item["calculation_verified"] and item["resources"]["numerical_thread_ceiling"] == 1 for item in result["studies"])
    assert result["studies"][1]["finding"]["inference"] == "supported_under_assumptions"
    write_data(run / "sustained-plan-export.json", result)
    assert load_dataset(database, manifest["id"]) == frozen and digest(capture) == original
    second = observed()
    assert second["pid"] == application.pid and second["elapsed"] >= sample["elapsed"]
    assert set(drafts) == {row["experiment"] for row in result["studies"]}
    return {"package_sha256": package["executable_sha256"], "pid": application.pid, "first_sample": sample,
            "last_sample": second, "plan_sha256": result["sha256"], "frozen_fixture_unchanged": True,
            "receipt_digests": [row["verification_sha256"] for row in result["studies"]],
            "result_digests": [experiments.read(database, job)["result_sha256"] for job in drafts]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--active", action="store_true")
    args = parser.parse_args()
    identity = json_file(args.run / "package-verification.json")
    result = run_active(args.run, identity) if args.active else run_exact(args.run, identity)
    save(args.run / ("sustained-plan-receipt.json" if args.active else "exact-plan-evidence.json"), result)
    print(json.dumps({"passed": True, "sha256": identity["executable_sha256"], "sustained_plan": args.active}))
