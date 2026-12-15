"""Regression controls for the advanced development-only temporal study."""

from copy import deepcopy
from dataclasses import asdict, replace
from datetime import date
from threading import Event
from zoneinfo import ZoneInfo

import pytest

from n_crash import ai_research, experiments, research_plans
from n_crash.datasets import DEVELOPMENT_END, load_dataset
from n_crash.research_control import ResearchCancelled
from n_crash.research_data import Round, microseconds
from n_crash.temporal_research import METHOD, Study, evaluate, split_rows
from n_crash.temporal_research_references import references
from n_crash.temporal_stability import pattern_history, rerun
from n_crash.time_research import Filters, local_time, statistics
from n_crash.v4_verification import verify
from tests.test_registry_calendar import calendar_fixture


SETTINGS = Study("2025-06-01", "2025-06-06", "2025-06-10", "2025-06-15", widths=(15,),
                 thresholds=(2., 3.), minimum=8, weekly=False)


def test_clock_selection_rates_and_minute_keys():
    day = date(2026, 11, 20)
    filters = Filters(day, day, interval=1, hours=(6, 13), minute_marks=(0, 15), thresholds=(1.2, 2.75))
    zone = ZoneInfo(filters.zone)
    stamps = [microseconds(stamp) for stamp in ("2026-11-20T03:15:00Z", "2026-11-20T10:00:59Z",
                                               "2026-11-20T03:14:59.999999Z", "2026-11-20T09:00:00Z")]
    assert [filters.includes(local_time(stamp, zone)) for stamp in stamps] == [True, True, False, False]
    keys = dict(filters.keys(local_time(stamps[0], zone), stamps[0]))
    assert keys["minute"] == "15" and keys["date_clock"] == "2026-11-20 06:15"
    observed = statistics([1., 1.2, 2.75, 3.], 1, thresholds=filters.thresholds)
    assert {key: value["count"] for key, value in observed["rates"].items()} == {">1.2×": 2, ">2.75×": 1, "<1.2×": 1}


def test_exclusive_cutoff_late_receipt_and_cancellation():
    marks = SETTINGS.boundaries()
    a = Round("feed-1", marks[1] - 5, marks[1] - 3, marks[1], 2., 1)
    b = Round("feed-2", marks[1] + 10, marks[1] + 11, marks[1] + 12, 3., 1)
    c = Round("feed-3", marks[3], marks[3] + 1, marks[3] + 2, 4., 1)
    parts, purged = split_rows((a, b, c), marks, None)
    assert parts == [(), (b,), ()] and purged == [1, 0, 0]
    with pytest.raises(ValueError, match="development cutoff"):
        replace(SETTINGS, end="2026-11-29").validate()
    cancel = Event()
    cancel.set()
    with pytest.raises(ResearchCancelled):
        evaluate({"research_cutoff": DEVELOPMENT_END}, (), asdict(SETTINGS), cancel=cancel)


def test_exact_replay_selection_is_frozen_before_holdout_and_tamper_is_rejected(tmp_path):
    capture, research, dataset = calendar_fixture(tmp_path)
    before = capture.read_bytes()
    spec = experiments.Configuration(temporal_study=asdict(SETTINGS), numerical_threads=1)
    job = experiments.create(research, "Temporal arithmetic fixture", METHOD, dataset=dataset["id"], config=spec)
    experiments.request(research, job, "queued")
    assert experiments.run_one(research) == job
    archive = experiments.read(research, job)
    result = archive["result"]["calculation"]
    proof = verify(research, job)
    assert proof["passed"], proof.get("failure")
    evidence = result["findings"]
    assert len(evidence["patterns"]) > 0
    assert evidence["locked_family_size"] == 2 * len(evidence["patterns"])
    assert evidence["sequences"]["pairs"] > 0
    assert evidence["regimes"]["exploratory_detectors"]["status"] == "unavailable"
    manifest, observations = load_dataset(research, dataset["id"])
    changed = tuple(replace(row, multiplier=41.) if row.start >= SETTINGS.boundaries()[2] else row for row in observations)
    contrast = evaluate(manifest, changed, asdict(SETTINGS))["findings"]
    assert contrast["locked_candidates_sha256"] == evidence["locked_candidates_sha256"]
    assert [row["discovery"] for row in contrast["patterns"]] == [row["discovery"] for row in evidence["patterns"]]
    altered = deepcopy(result)
    altered["findings"]["regimes"]["reference"]["rates"][">2×"]["count"] += 1
    altered["findings"]["calendar"]["days"][0]["hours"][0]["hits"] += 1
    failures = [item for item in references(altered, observations, asdict(SETTINGS), None) if not item["passed"]]
    assert any("regime reference thresholds" in item["check"] for item in failures)
    assert any("calendar hourly counts" in item["check"] for item in failures)
    replay = rerun(research, job)
    assert replay != job and experiments.run_one(research) == replay
    assert experiments.read(research, replay)["result"]["calculation"] == result
    assert experiments.read(research, job)["result_sha256"] == archive["result_sha256"]
    identity = evidence["patterns"][0]["id"]
    timeline = pattern_history(research, identity)
    assert len(timeline) == 2 and timeline[0]["independently_replayed"]
    assert not timeline[1]["separate_from_prior_support"]
    assert capture.read_bytes() == before


def test_existing_plan_makes_bounded_preview_without_exposing_rows(tmp_path):
    _, research, dataset = calendar_fixture(tmp_path)
    temporal = experiments.create(research, "Chronological temporal control", METHOD, dataset=dataset["id"],
                                  config=experiments.Configuration(temporal_study=asdict(SETTINGS)))
    threshold = experiments.create(research, "Threshold control", "bayesian", dataset=dataset["id"])
    plan = research_plans.create(research, dataset["id"], "Review historical validation", "Retrospective control",
                                 (temporal, threshold))
    research_plans.request(research, plan, "start")
    for _ in range(8):
        if not research_plans.advance(research, Event()):
            experiments.run_one(research)
    aggregate = research_plans.plan_aggregate(research, plan)
    entry = next(item for item in aggregate["studies"] if item["method"] == METHOD)
    assert entry["calculation_verified"] and entry["finding"]["verified_adjacent_pair_count"] > 0
    task = ai_research.Task("Temporal evaluation", "codex", "linear", max_calls=1, research_plan=plan,
                            tool_requests=({"tool": "statistical_assumptions", "arguments": {}},),
                            interactive_tools=True, require_tool_call=True, propose_hypotheses=True)
    materials = ai_research.outbound_evidence(task, research_path=research)
    assert materials["historical_summary"] == aggregate
    assert "fixture" not in materials and "round_id" not in str(materials) and "multiplier_values" not in str(materials)



def test_tracking_keeps_disappeared_pattern_and_rejects_reused_dates(tmp_path):
    _, research, dataset = calendar_fixture(tmp_path)
    config = experiments.Configuration(temporal_study=asdict(SETTINGS), numerical_threads=1)
    first = experiments.create(research, "Earlier fixture", METHOD, dataset=dataset["id"], config=config)
    experiments.request(research, first, "queued")
    assert experiments.run_one(research) == first
    archive = experiments.read(research, first)
    pattern = archive["result"]["calculation"]["findings"]["patterns"][0]
    tracked = replace(SETTINGS, tracked_pattern=pattern["definition"], tracking_experiment=first,
                      tracking_result_sha256=archive["result_sha256"])
    with pytest.raises(ValueError, match="after the earlier archived holdout"):
        experiments.create(research, "Reused earlier observations", METHOD, dataset=dataset["id"],
                           config=replace(config, temporal_study=asdict(tracked)))
    later = replace(tracked, first="2025-06-15", validation="2025-06-16", holdout="2025-06-17", end="2025-06-18")
    follow_up = experiments.create(research, "Independently dated empty control", METHOD, dataset=dataset["id"],
                                   config=replace(config, temporal_study=asdict(later)))
    experiments.request(research, follow_up, "queued")
    assert experiments.run_one(research) == follow_up
    current = experiments.read(research, follow_up)["result"]["calculation"]["findings"]
    assert current["tracking_source"]["result_sha256"] == archive["result_sha256"]
    retained, = current["patterns"]
    assert retained["id"] == pattern["id"]
    assert retained["status"] == "Insufficient data" and retained["holdout"]["n"] == 0
    assert len(pattern_history(research, retained["id"])) == 2
