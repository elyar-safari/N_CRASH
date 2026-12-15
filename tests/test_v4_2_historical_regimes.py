from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from threading import Event

import pytest

from n_crash import ai_assistant, ai_research, experiments, historical_regimes as regime, research_tools, v4_verification
from n_crash.datasets import DEVELOPMENT_END, create_dataset, load_dataset
from n_crash.regime_references import structural_reference, verify, window_checks
from n_crash.research_control import ResearchCancelled
from n_crash.research_data import Round, microseconds, utc_text
from n_crash.research_providers import REPLY_FIELDS, Response
from n_crash.studio.v4_regime_acceptance import WINDOWS, seed
from n_crash.v4_reports import export


CONFIG = experiments.Configuration(seed=42, size=8, draws=99, threshold=3., regime_windows=WINDOWS)


def fixture(directory, control="shift"):
    capture, research = directory / "capture.sqlite3", directory / "research.sqlite3"
    seed(capture, control)
    return capture, research, create_dataset(capture, research)


def run(path, manifest):
    identifier = experiments.create(path, "Retrospective fixture", regime.METHOD, dataset=manifest["id"], config=CONFIG)
    experiments.request(path, identifier, "queued")
    assert experiments.run_one(path) == identifier
    archive = experiments.read(path, identifier)
    assert archive["experiment"]["state"] == "completed", archive["experiment"]["detail"]
    assert archive["experiment"]["progress"] == 1.
    return identifier, archive


@pytest.fixture(scope="module")
def archived(tmp_path_factory):
    return fixture(tmp_path_factory.mktemp("historical-regime"))


def test_archived_frozen_regime_is_reproduced_exported_and_guards_tampering(archived, tmp_path):
    capture, path, manifest = archived
    digest = sha256(capture.read_bytes()).hexdigest()
    frozen = load_dataset(path, manifest["id"])
    identifier, archive = run(path, manifest)
    calculation = archive["result"]["calculation"]
    findings = calculation["findings"]
    assert findings["windows"][0]["istanbul_start"].startswith("2026-11-25T14:30:00")
    assert [item["count"] for item in findings["windows"]] == [256, 256]
    assert findings["inference"]["status"] == "supported_under_assumptions"
    assert findings["inference"]["tests"]["ks"]["holm_p"] < .05
    assert findings["inference"]["synthetic_controls"]["planted_shift_detected"]
    assert findings["change_points"]["detectors"]["cusum"]["count"] > 0
    reviewed = v4_verification.verify(path, identifier)
    assert reviewed["passed"] and reviewed["checks"]["historical_regime_references"], reviewed
    assert reviewed["checks"]["exclusive_observation_cutoff"]
    assert structural_reference([0.] * 128 + [1.] * 128, .02, [128], None)
    assert not structural_reference([0.] * 128 + [1.] * 128, .02, [120], None)
    config = experiments.Configuration(**archive["result"]["configuration"])
    for group, field, fake in (("windows", "mean", -1.), ("comparison", "ks", .123),
                               ("change_points", "maximum_short_run_mass", .004)):
        changed = deepcopy(calculation)
        value = changed["findings"][group]
        (value[0] if group == "windows" else value)[field] = fake
        assert not all(item["passed"] for item in verify(changed, frozen[1], config, manifest["research_cutoff"]))
    changed = deepcopy(calculation)
    changed["findings"]["inference"]["tests"]["ks"]["bootstrap_percentile_95"] = [0., 0.]
    assert not all(item["passed"] for item in verify(changed, frozen[1], config, manifest["research_cutoff"]))
    output = tmp_path / "archive.json"
    export(path, identifier, output)
    assert json.loads(output.read_text(encoding="utf-8"))["result"]["calculation"] == calculation
    assert experiments.read(path, identifier)["result_sha256"] == archive["result_sha256"]
    assert load_dataset(path, manifest["id"]) == frozen and sha256(capture.read_bytes()).hexdigest() == digest


@pytest.mark.parametrize(("control", "status"), (("iid", "insufficient_evidence"), ("missing", "descriptive_only"),
                                                ("sessions", "descriptive_only"), ("late", "descriptive_only")))
def test_independent_noise_and_collection_defects_do_not_support_a_shift(tmp_path, control, status):
    _, path, manifest = fixture(tmp_path, control)
    _, archive = run(path, manifest)
    report = archive["result"]["calculation"]["findings"]
    assert report["inference"]["status"] == status
    if control == "missing":
        assert report["windows"][1]["collection"]["provider_identifier_discontinuities"] == 1
    if control == "late":
        assert report["windows"][0]["collection"]["unfinished_at_window_end"] == 1
    if control == "sessions":
        assert report["shared_capture_sessions"] == 0


def test_invalid_windows_cancel_and_unavailable_version(archived):
    _, path, manifest = archived
    for bounds in (None, (WINDOWS[1], WINDOWS[0]),
                   (WINDOWS[0], (WINDOWS[1][0], utc_text(microseconds(DEVELOPMENT_END) + 1))),
                   ((WINDOWS[0][0][:-6], WINDOWS[0][1]), WINDOWS[1])):
        with pytest.raises(ValueError, match="window|UTC offset"):
            experiments.validate_draft(path, "Invalid", regime.METHOD, dataset=manifest["id"],
                                       config=replace(CONFIG, regime_windows=bounds))
    with pytest.raises(ValueError, match="definition version"):
        experiments.validate_draft(path, "Invalid version", regime.METHOD, dataset=manifest["id"],
                                   config=replace(CONFIG, regime_version="unavailable-version"))
    _, rows = load_dataset(path, manifest["id"])
    same = [Round(f"feed-{index + 1}", 4 * index, 4 * index + 1, 4 * index + 2, 2.1, 1)
            for index in range(3)]
    summary, _, streams = regime.summarize(same, (0, 12), 0, 3.)
    assert summary["log_acf"] == [] and window_checks(summary, same, streams, 0, 0, 0, 3.)
    cancel = Event()
    with pytest.raises(ResearchCancelled):
        regime.evaluate(manifest, rows, CONFIG, cancel=cancel, callback=lambda fraction: cancel.set() if fraction >= .45 else None)
    identifier = experiments.create(path, "Cancelled work", regime.METHOD, dataset=manifest["id"], config=CONFIG)
    experiments.request(path, identifier, "queued")
    experiments.request(path, identifier, "cancelling")
    assert experiments.read(path, identifier)["result"] is None


def test_collection_evidence_keeps_disjoint_sessions_separate_and_preserves_the_archive(tmp_path):
    from n_crash.regime_quality import collection_evidence

    capture, path, manifest = fixture(tmp_path, "sessions")
    capture_before = capture.read_bytes()
    identifier, archive = run(path, manifest)
    evidence = collection_evidence(path, archive)
    assert evidence["shared_sessions"] == 0
    assert evidence["matched_complete_pairs"] == {"8": 0, "16": 0, "32": 0}
    assert all(window["longest_run"] == 256 for window in evidence["windows"])
    assert [window["sessions"][0]["session"] for window in evidence["windows"]] == [1, 2]
    assert evidence["inference"]["status"] == "descriptive_only"
    assert all(window["invalid_retained_chronology"] == 0 for window in evidence["windows"])
    assert experiments.read(path, identifier)["result_sha256"] == archive["result_sha256"]
    assert capture.read_bytes() == capture_before


def test_preview_limits_historical_outbound_and_keeps_provider_claims_unverified(archived, tmp_path):
    _, path, manifest = archived
    identifier, _ = run(path, manifest)
    task = ai_research.Task("Local review", "codex", "linear", max_calls=1, historical_experiment=identifier)
    with pytest.raises(ValueError, match="Independently verify"):
        ai_research.outbound_evidence(task, path)
    assert v4_verification.verify(path, identifier)["passed"]
    assert identifier in dict((key, label) for label, key in research_tools.historical_candidates(path))
    generic_context = ai_assistant.research_context(path, (identifier,))
    endpoint = ai_assistant.Endpoint(enabled=True, provider="local", url="http://127.0.0.1:1234/v1",
                                     model="fixture")
    with pytest.raises(ValueError, match="approve the exact"):
        ai_assistant.ask(endpoint, "Review the regime", context=generic_context,
                         transport=lambda *a, **k: pytest.fail("Regime aggregate was sent through the generic endpoint."))
    with pytest.raises(ValueError, match="Codex only"):
        ai_research.outbound_evidence(replace(task, max_calls=2), path)
    evidence = ai_research.outbound_evidence(task, path)
    dumped = json.dumps(evidence)
    assert "fixture" not in evidence and "feed-" not in dumped
    assert all(f'"{key}"' not in dumped for key in ("ecdf", "first_indices", "session_counts"))
    assert evidence["historical_summary"]["windows"][0]["count"] == 256
    assert ai_research.claim_reference(task, evidence, {"expression": "2*x+3"})["status"] == "rejected"
    task = replace(task, interactive_tools=True, require_tool_call=True,
                   tool_requests=({"tool": "statistical_assumptions", "arguments": {}},))
    archive_path = tmp_path / "ai.sqlite3"
    session = ai_research.create(archive_path, task, research_path=path)
    evidence = ai_research.read(archive_path, session)["evidence"]
    approved, = evidence["tool_results"]
    calls = []

    class OfflineProvider:
        def __init__(self, *args, **kwargs):
            pass

        def submit(self, prompt, timeout, cancel):
            calls.append(json.loads(prompt))
            receipt = {"name": "statistical_assumptions", "input_sha256": approved["sha256"],
                       "result_sha256": approved["sha256"]}
            return Response({**dict.fromkeys(REPLY_FIELDS, "Capture and distribution hypotheses need separate tests."),
                             "expression": ""}, {}, .01, tool_calls=(receipt,))

    preview = ai_research.approval_fingerprint(task, evidence)
    ai_research.start(archive_path, session, preview, Event(), tmp_path, provider_factory=OfflineProvider, research_path=path)
    archive = ai_research.read(archive_path, session)
    assert archive["state"] == "no_supported_relationship", archive["events"]
    assert len(calls) == 1 and calls[0]["evidence"] == evidence
    assert archive["reports"][0]["verification"]["status"] == "unverified"
    assert archive["reports"][0]["tool_calls"][0]["name"] == "statistical_assumptions"
    assert ai_research.verify_archive(archive_path, session, research_path=path)["status"] == "independently_reconstructed"
