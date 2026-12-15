from contextlib import closing
import json

import pytest

from n_crash import experiments
from n_crash.storage import connect
from n_crash.v4_math import compute
from n_crash.v4_reports import compare, export
from n_crash.v4_simulation import EXACT_SIMULATIONS
from n_crash.v4_verification import verify


def test_prior_validation_rejects_malformed_json_values_with_field_guidance():
    for invalid in (2, None, "24", {"first": 2, "second": 4}, [2], [2, "4"], [10**1000, 4], [float("nan"), 4]):
        with pytest.raises(ValueError, match="Set prior to two numbers"):
            experiments.Configuration(prior=invalid).validate()
    experiments.Configuration(prior=[2, 4]).validate()
    experiments.Configuration(prior=(.01, 10_000)).validate()
    experiments.Configuration(prior=[True, 4]).validate()


def test_monte_carlo_resumes_completed_trials_and_never_overwrites(tmp_path, monkeypatch):
    path = tmp_path / "research.sqlite3"
    run = experiments.create(path, "Resume fixture", "simulation", config=experiments.Configuration(draws=24))
    with pytest.raises(ValueError, match="cannot move"):
        experiments.request(path, run, "archived")
    experiments.request(path, run, "queued")
    checkpoint = experiments._checkpoint

    def pause(path, identifier, worker, progress, snapshot):
        checkpoint(path, identifier, worker, progress, snapshot)
        if snapshot and snapshot[0] == 8:
            experiments.request(path, identifier, "paused")

    monkeypatch.setattr(experiments, "_checkpoint", pause)
    assert experiments.run_one(path) == run
    saved = experiments.read(path, run)["experiment"]
    assert saved["state"] == "paused"
    assert json.loads(saved["checkpoint"])["state"][0] == 8
    assert saved["owner"] is None
    monkeypatch.setattr(experiments, "_checkpoint", checkpoint)
    experiments.request(path, run, "queued")
    assert experiments.run_one(path) == run
    archived = experiments.read(path, run)
    assert archived["experiment"]["state"] == "completed"
    assert archived["result"]["calculation"] == compute("simulation", draws=24)
    assert [entry["new_state"] for entry in archived["events"]] == [
        "draft", "queued", "preparing", "running", "paused", "queued", "preparing", "running", "completed"]

    for suffix in (".json", ".csv", ".md", ".html"):
        target = tmp_path / f"report{suffix}"
        export(path, run, target)
        assert archived["result_sha256"] in target.read_text(encoding="utf-8-sig")
    assert compare(path, run, run)["same_configuration"]
    experiments.request(path, run, "archived")
    assert experiments.read(path, run)["result_sha256"] == archived["result_sha256"]


@pytest.mark.parametrize("method", EXACT_SIMULATIONS)
def test_exact_scientific_simulation_resumes_and_verifies(tmp_path, monkeypatch, method):
    path = tmp_path / "research.sqlite3"
    configuration = experiments.Configuration(draws=24, size=20, seed=37)
    with pytest.raises(ValueError, match="uses synthetic trials"):
        experiments.create(path, "Historical attachment refused", method, dataset="invalid", config=configuration)
    run = experiments.create(path, "Checkpointed verification control", method, config=configuration)
    experiments.request(path, run, "queued")
    checkpoint = experiments._checkpoint

    def pause(path, identifier, worker, progress, snapshot):
        checkpoint(path, identifier, worker, progress, snapshot)
        if snapshot and snapshot["counts"][0] == 8:
            experiments.request(path, identifier, "paused")

    with monkeypatch.context() as context:
        context.setattr(experiments, "_checkpoint", pause)
        assert experiments.run_one(path) == run
    paused = experiments.read(path, run)["experiment"]
    assert paused["state"] == "paused" and paused["owner"] is None
    state = json.loads(paused["checkpoint"])["state"]
    assert state["counts"][0] == 8
    with pytest.raises(ValueError, match="different design or configuration"):
        compute(method, seed=37, size=21, draws=24, resume=state)
    experiments.request(path, run, "queued")
    assert experiments.run_one(path) == run
    archived = experiments.read(path, run)
    expected = compute(method, seed=37, size=20, draws=24)
    assert archived["result"]["calculation"] == expected
    assert expected["findings"]["coverage"]["count"] + expected["findings"]["false_positive_rate"]["count"] == 24
    outcome = verify(path, run)
    assert outcome["passed"] and len(outcome["references"]) == 12
    assert {row["metric"] for row in outcome["uncertainty"]} == {"coverage", "false_positive_rate", "power"}
    assert 0 <= compute(method, seed=37, size=4096, draws=20)["findings"]["power"]["exact_reference"] <= 1


def test_due_queue_lease_recovery_and_cancelled_job(tmp_path):
    path = tmp_path / "research.sqlite3"
    later = experiments.create(path, "Scheduled", "information", scheduled="2099-02-11T08:30:00+03:00")
    experiments.request(path, later, "queued")
    assert experiments.run_one(path) is None
    now = experiments.create(path, "Interrupted", "bayesian", config=experiments.Configuration(draws=20))
    experiments.request(path, now, "queued")
    assert experiments.claim(path, "worker-before-restart") == now
    assert experiments.claim(path, "concurrent-worker") is None
    with closing(connect(path)) as db, db:
        db.execute("UPDATE v4_experiments SET lease='2000-01-01T00:00:00+00:00' WHERE id=?", (now,))
    assert experiments.run_one(path) == now
    recovered = experiments.read(path, now)
    assert any("lease expired" in event["detail"] for event in recovered["events"])
    assert recovered["experiment"]["state"] == "completed"
    experiments.request(path, later, "cancelling")
    assert experiments.read(path, later)["experiment"]["state"] == "cancelled"


def test_failure_transition_retains_job_and_allows_safe_retry(tmp_path, monkeypatch):
    path = tmp_path / "research.sqlite3"
    identifier = experiments.create(path, "Recovery fixture", "bayesian", config=experiments.Configuration(draws=20))
    experiments.request(path, identifier, "queued")

    def fail(*_, **__):
        raise ArithmeticError("synthetic failure")

    with monkeypatch.context() as scope:
        scope.setattr(experiments, "calculate", fail)
        experiments.run_one(path)
    event = experiments.read(path, identifier)
    assert event["experiment"]["state"] == "failed" and event["result"] is None
    assert "numerical-failure" in event["events"][-1]["detail"]
    experiments.request(path, identifier, "queued")
    experiments.run_one(path)
    archived = experiments.read(path, identifier)
    assert archived["experiment"]["state"] == "completed"
    assert len([item for item in archived["events"] if item["new_state"] == "failed"]) == 1

def test_archived_visuals_and_pdf_export(tmp_path):
    import numpy as np

    from n_crash.v4_visuals import lag_correlation, posterior_diagnostics, render_diagnostic

    path = tmp_path / "research.sqlite3"
    key = experiments.create(path, "Offline report <fixture>", "bayesian",
                             config=experiments.Configuration(draws=48))
    experiments.request(path, key, "queued")
    assert experiments.run_one(path) == key
    archive = experiments.read(path, key)
    for kind in ("box", "violin", "correlation", "posterior"):
        image, caption = render_diagnostic(path, archive, kind)
        assert image.startswith(b"\x89PNG\r\n\x1a\n") and caption
    assert np.allclose(lag_correlation(np.exp(np.arange(10) / 10)), 1)
    assert np.isnan(lag_correlation(np.full(10, 1.23))).all()
    steps, _, mean, error = posterior_diagnostics({"posterior": [2, 6]}, 17, 48)
    assert mean == .25 and error[-1] == pytest.approx(error[0] / np.sqrt(steps[-1]))

    report = tmp_path / "archived.pdf"
    export(path, key, report)
    before = report.read_bytes()
    assert before.startswith(b"%PDF-") and before.rstrip().endswith(b"%%EOF")
    with pytest.raises(FileExistsError):
        export(path, key, report)
    assert report.read_bytes() == before
    assert experiments.read(path, key)["result_sha256"] == archive["result_sha256"]


def test_historical_chart_values_and_bounded_rendering(tmp_path):
    import numpy as np

    from n_crash.research_data import microseconds
    from n_crash.v4_math import synthetic
    from n_crash.v4_visuals import HISTORY_POINTS, calendar_counts, history_series, render_diagnostic

    path = tmp_path / "research.sqlite3"
    config = experiments.Configuration(draws=20, synthetic_count=2400)
    key = experiments.create(path, "Disposable chart inputs", "bayesian", config=config)
    experiments.request(path, key, "queued")
    experiments.run_one(path)
    archive = experiments.read(path, key)
    observations = synthetic(config.synthetic, config.seed, config.synthetic_count)

    histogram, *_ = history_series(path, archive, "histogram")
    assert histogram[0][2][1:-1:2].sum() == len(observations)
    ecdf, *_ = history_series(path, archive, "ecdf")
    _, support, cumulative = ecdf[0]
    logged = np.log(observations)
    assert len(support) <= HISTORY_POINTS and cumulative[-1] == 1
    np.testing.assert_allclose(cumulative, [np.mean(logged <= x) for x in support])
    qq, *_ = history_series(path, archive, "quantile")
    assert len(qq[1][1]) == HISTORY_POINTS
    assert list(qq[1][2][[0, -1]]) == [logged.min(), logged.max()]
    rolling, *_ = history_series(path, archive, "rolling", 30)
    for (_, indices, result), quantile in zip(rolling, (.25, .5, .75), strict=True):
        assert len(indices) == HISTORY_POINTS and list(indices[[0, -1]]) == [30, len(observations)]
        np.testing.assert_allclose(result, [np.quantile(observations[i - 30:i], quantile) for i in indices])

    dates = [microseconds(stamp) for stamp in ("2025-01-04T20:00:00+00:00", "2025-01-04T22:00:00+00:00",
                                             "2025-04-12T22:00:00+00:00")]
    _, recent, pages = calendar_counts(dates, 1)
    _, earlier, _ = calendar_counts(dates, 2)
    assert pages == 2 and recent[6, -1] == earlier[5, 0] == earlier[6, 0] == 1
    assert np.nansum(recent) + np.nansum(earlier) == len(dates)
    assert np.isnan(earlier[4, 0]) and 0 in earlier[:, -1]
    with pytest.raises(ValueError, match="dated historical"):
        render_diagnostic(path, archive, "calendar")
    assert experiments.read(path, key)["result_sha256"] == archive["result_sha256"]
