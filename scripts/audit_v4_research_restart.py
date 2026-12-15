"""Exercise restart, interruption and terminal evidence on a disposable research archive."""

import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from threading import Event

from n_crash import ai_research
from n_crash.model_provenance import state_digest
from n_crash.research_providers import ProviderError, REPLY_FIELDS, Response


def reply(expression):
    report = dict.fromkeys(REPLY_FIELDS, "Synthetic review-session acceptance.")
    report["expression"] = expression
    return Response(report, {"input_tokens": 12}, .01)


def run_child(path, mode, identifier):
    class Provider:
        def __init__(self, name, profile, *, model):
            self.name = name

        def submit(self, prompt, timeout, cancel):
            if mode == "interrupted" and self.name == "claude":
                os._exit(71)
            if mode == "failed":
                raise ProviderError("failed", "Synthetic provider failure with no external request.")
            return reply("2*x+3" if self.name == "codex" else "2*x+4")

    archive = ai_research.read(path, identifier)
    ai_research.start(path, identifier, state_digest(archive["evidence"]), Event(), path.parent / "profiles",
                      provider_factory=Provider)


def plan(path, mode):
    task = ai_research.Task(mode, "independent", "linear", timeout_seconds=20)
    identifier = ai_research.create(path, task)
    result = subprocess.run([sys.executable, "-m", "scripts.audit_v4_research_restart",
                             str(path), "--child", mode, identifier], timeout=30, check=False)
    assert result.returncode == (71 if mode == "interrupted" else 0)
    return identifier


def attempt_counts(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return dict(db.execute("SELECT session,count(*) FROM attempts GROUP BY session"))


def reopen(path, identifiers):
    attempts = attempt_counts(path)
    # Advance only the fixture service clock and run the normal recovery path after startup.
    now = datetime.now(timezone.utc) + timedelta(minutes=2)
    ai_research.utc = lambda: now.isoformat(timespec="microseconds")
    history = {key: state for key, _, state in ai_research.history(path)}
    reports = {label: ai_research.read(path, identifier) for label, identifier in identifiers.items()}
    assert history[identifiers["completed"]] == "completed"
    assert history[identifiers["failed"]] == "failed"
    assert history[identifiers["interrupted"]] == "timed_out"
    assert reports["completed"]["disagreements"][0]["resolved_by_reference"]
    assert reports["failed"]["reports"] == []
    assert len(reports["interrupted"]["reports"]) == 1
    assert reports["interrupted"]["reports"][0]["verification"]["status"] == "verified"
    assert attempt_counts(path) == attempts
    assert "deadline expired" in reports["interrupted"]["events"][-1]["detail"]
    return {"reopened_states": {label: history[key] for label, key in identifiers.items()},
            "attempts_unchanged": True, "recorded_disagreement_preserved": True,
            "verified_first_report_preserved": True,
            "interrupted_report_sha256": state_digest(reports["interrupted"]["reports"][0]),
            "authenticated_requests": 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    parser.add_argument("--child", nargs=2, metavar=("MODE", "ID"))
    args = parser.parse_args()
    if args.child:
        run_child(args.target, *args.child)
        return
    args.target.mkdir(parents=True)
    path = args.target / "ai-research-fixture.sqlite3"
    identifiers = {label: plan(path, label) for label in ("completed", "failed", "interrupted")}
    report = reopen(path, identifiers)
    result = args.target / "research-restart.json"
    result.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
