"""Synthetic Studio archive and the real extension-to-SQLite collector path."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path

import pytest

from n_crash import tab_capture
from n_crash.research import CATALOG_VERSION, save_run
from n_crash.storage import TARGET, connect, initialize
from n_crash.tab_capture import TabCapture

WEB = Path(os.environ.get("N_CRASH_MOBILE_TEST_WEB", Path(__file__).resolve().parents[1] / "dist"))


def append_round(path, number, value, then, *, received=None):
    stamp = int(then.timestamp() * 1000)
    with closing(connect(path)) as db:
        capture = TabCapture(db, lambda _: None)
        assert capture.begin(TARGET) == 204
        assert capture.batch([{"kind": "open", "connection": "fixture", "frame": "root",
                               "url": "wss://fixture.example"}]) == 204
        for sequence, (target, offset) in enumerate((("OnStart", 0), ("OnCrash", 700)), 1):
            entry = {"target": target, "l": number, "ts": stamp + offset}
            if target == "OnCrash":
                entry["f"] = value
            with pytest.MonkeyPatch.context() as timing:
                if target == "OnCrash" and received is not None:
                    timing.setattr(tab_capture, "utc", lambda: received)
                assert capture.batch([{"kind": "message", "connection": "fixture", "seq": sequence,
                                       "direction": "incoming", "summary": [entry]}]) == 204
        capture.finish()


@pytest.fixture
def dataset(tmp_path):
    database = tmp_path / "capture.sqlite3"
    initialize(database)
    now = datetime.now(timezone.utc) - timedelta(minutes=5)
    observations = []
    for i in range(56):
        start = now + timedelta(seconds=i * 3)
        value = round(1.15 + (i * 7 % 19) / 4, 2)
        append_round(database, i + 1, value, start)
        observations.append({"round_id": f"feed-{i + 1}", "started": start.isoformat(), "actual": value})
    record = {"status": "completed", "dataset": {"sha256": "mobile-fixture", "cutoff": now.isoformat(), "rounds": 56},
              "baseline": {"holdout": {"point": 2.2}}, "holdout_observations": observations,
              "holdout_round_ids": [row["round_id"] for row in observations],
              "candidates": [
                  {"id": "rolling-fixture", "status": "Experimental", "method": "Rolling median",
                   "expression": "median(lag_1, lag_2)", "holdout": {"point_estimates": [2.3] * 56}},
                  {"id": "weighted-fixture", "status": "Experimental", "method": "Weighted average",
                   "expression": "0.6 * lag_1 + 0.4 * lag_2", "holdout": {"point_estimates": [2.65] * 56}},
              ]}
    saved = save_run(database, record, {}, CATALOG_VERSION)
    return database, saved
def research_export(path, identifier="a" * 32):
    """A disposable structured export with an independently resolved disagreement."""
    from dataclasses import asdict
    import json

    from n_crash.ai_research import Task, approval_fingerprint, independent_check, outbound_evidence
    from n_crash.research_providers import REPLY_FIELDS

    task = Task("Local-only fixture title", "independent", "linear")
    evidence = outbound_evidence(task)
    reports = []
    for provider, expression in zip(task.schedule, ("2*x+3", "x+3"), strict=True):
        fields = dict.fromkeys(REPLY_FIELDS, "Private prose, path and credential sentinel")
        fields["expression"] = expression
        reports.append({"provider": provider, "report": fields, "execution": "local fixture",
                        "verification": independent_check(task.fixture, expression),
                        "evidence_digest": approval_fingerprint(task, evidence),
                        "usage": {"input_tokens": 12, "output_tokens": 8, "private": 1}})
    path.write_text(json.dumps({"id": identifier, "state": "completed", "task": asdict(task),
                                "evidence": evidence, "reports": reports}), encoding="utf-8")
    return path
