from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import json
from math import exp, expm1, log, log1p
from threading import Event

import numpy as np
import pytest

from n_crash import experiments, v4_verification
from n_crash.datasets import load_dataset
from n_crash.extreme_references import extreme_references, fit_references, return_diagnostic_references
from n_crash.extreme_values import METHOD, fit_extreme, return_levels
from n_crash.leakage import canonical
from n_crash.model_provenance import state_digest
from n_crash.research_control import ResearchCancelled
from n_crash.storage import connect
from n_crash.v4_math import compute
from n_crash.v4_reports import export
from n_crash.v4_visuals import saved_series
from tests.test_registry_calendar import calendar_fixture


def no_cancel():
    pass


def completed(path, dataset=None, **kwargs):
    config = experiments.Configuration(draws=20, synthetic_count=6400, size=32, **kwargs)
    identifier = experiments.create(path, "Frozen tail study", METHOD, dataset=dataset, config=config)
    experiments.request(path, identifier, "queued")
    assert experiments.run_one(path) == identifier
    result = experiments.read(path, identifier)
    assert result["experiment"]["state"] == "completed", result["experiment"]["detail"]
    return identifier, result


@pytest.mark.parametrize(("shape", "scale"), [(-.3, 2.), (0., 3.), (.25, 2.)])
def test_generalized_pareto_against_analytic_midpoint_quantiles(shape, scale):
    sample = np.array([scale * (expm1(-shape * log1p(-p)) / shape if shape else -log1p(-p))
                       for p in (np.arange(8192) + .5) / 8192])
    sample.setflags(write=False)
    result = fit_extreme(sample, "generalized_pareto", None)
    assert result["status"] == "fitted"
    assert result["parameters"]["shape"] == pytest.approx(shape, abs=.004)
    assert result["parameters"]["scale"] == pytest.approx(scale, rel=.005)
    assert result["parameters"]["location"] == 0 and result["support"][0] == 0
    assert (result["support"][1] is not None) == (shape < 0)
    assert all(row["passed"] for row in fit_references("generalized_pareto", sample, result))


def test_gumbel_fit_against_analytic_midpoint_quantiles():
    sample = np.array([4. - 1.6 * log(-log(p)) for p in (np.arange(8192) + .5) / 8192])
    sample.setflags(write=False)
    result = fit_extreme(sample, "gev", None)
    assert result["status"] == "fitted"
    assert result["parameters"] == pytest.approx({"location": 4., "scale": 1.6, "shape": 0.}, abs=.003)
    assert result["ks_distance_descriptive"] < .001
    assert result["solver"]["method"] == "brentq_l_skewness"
    assert all(row["passed"] for row in fit_references("gev", sample, result))


def test_archived_synthetic_tail_fit_interval_chart_and_export(tmp_path):
    research = tmp_path / "research.sqlite3"
    identifier, archive = completed(research)
    calculation = archive["result"]["calculation"]
    findings = calculation["findings"]
    assert findings["peaks_over_threshold"]["generalized_pareto"]["status"] == "fitted"
    assert findings["block_maxima"]["gev"]["status"] == "fitted"
    assert findings["block_maxima"]["complete_blocks"] == 200
    sensitivity = findings["threshold_sensitivity"]
    assert [row["threshold"] for row in sensitivity] == [2.5, 3., 4.]
    counts = [findings["peaks_over_threshold"]["strict_exceedances"], *(row["strict_exceedances"] for row in sensitivity)]
    assert all(first > second > 0 for first, second in zip(counts, counts[1:]))
    assert all(row["generalized_pareto"]["status"] == "fitted" for row in sensitivity)
    diagnostics = findings["return_diagnostics"]
    assert diagnostics["mean_excess"][0]["strict_exceedances"] == counts[0]
    for family in ("observed_round_return_levels", "complete_block_return_levels"):
        levels = [row["level"] for row in diagnostics[family]]
        assert levels == sorted(levels)
    assert diagnostics["complete_block_return_levels"][-1]["beyond_sample_length"]
    assert not diagnostics["observed_round_return_levels"][-1]["beyond_sample_length"]
    x, y, *_ = saved_series(calculation)
    assert x == [5, 10, 20] and y == pytest.approx([1 / 2.4] * 3, abs=.07)
    interval = findings["threshold_shape_uncertainty"]
    assert interval["status"] == "available" and interval["shape_95"][0] < 1 / 2.4 < interval["shape_95"][1]
    verification = v4_verification.verify(research, identifier)
    assert verification["passed"], [row for row in verification["references"] if not row["passed"]]
    assert verification["checks"]["extreme_value_references"]
    target = tmp_path / "tail-export.json"
    export(research, identifier, target)
    exported = json.loads(target.read_text(encoding="utf-8"))
    assert exported["summary"]["interval_estimates"][0]["interval"] == interval["shape_95"]
    assert exported["verification"]["references"] == verification["references"]
    assert experiments.read(research, identifier)["result_sha256"] == archive["result_sha256"]


def test_archived_historical_chronology_and_interval_eligibility(tmp_path):
    capture, research, dataset = calendar_fixture(tmp_path)
    capture_hash = sha256(capture.read_bytes()).hexdigest()
    frozen = load_dataset(research, dataset["id"])
    identifier, archive = completed(research, dataset["id"])
    findings = archive["result"]["calculation"]["findings"]
    values = [row.multiplier for row in frozen[1]]
    assert findings["block_maxima"]["maxima"] == [max(values[i:i + 32]) for i in range(0, len(values) - 31, 32)]
    assert findings["block_maxima"]["discarded_final_observations"] == len(values) % 32
    assert findings["threshold_shape_uncertainty"]["status"] == "unavailable"
    verification = v4_verification.verify(research, identifier)
    assert verification["passed"], [row for row in verification["references"] if not row["passed"]]
    assert verification["checks"]["exclusive_observation_cutoff"]
    assert verification["uncertainty"] == []
    assert experiments.read(research, identifier)["result_sha256"] == archive["result_sha256"]
    assert load_dataset(research, dataset["id"]) == frozen and sha256(capture.read_bytes()).hexdigest() == capture_hash


@pytest.mark.parametrize(("section", "changed"), [
    (("peaks_over_threshold", "generalized_pareto", "parameters", "shape"), .9),
    (("return_diagnostics", "mean_excess", 0, "empirical_mean_excess"), 999.),
    (("return_diagnostics", "observed_round_return_levels", 0, "level"), 999.),
    (("return_diagnostics", "complete_block_return_levels", 2, "beyond_sample_length"), False),
    (("block_maxima", "gev", "quantiles", 1), 950.),
    (("threshold_shape_uncertainty", "shape_95", 0), .15),
    (("block_maxima", "discarded_final_observations"), 2),
    (("hill_sensitivity", 0, "hill_shape"), .95),
    (("threshold_sensitivity", 0, "ties_at_threshold"), 1),
    (("threshold_sensitivity", 1, "generalized_pareto", "log_likelihood_at_l_moment_fit"), -10.),
])
def test_tail_reference_rejects_resealed_tamper_even_if_replay_matches(tmp_path, monkeypatch, section, changed):
    research = tmp_path / "research.sqlite3"
    identifier, archive = completed(research)
    altered = deepcopy(archive["result"])
    item = altered["calculation"]["findings"]
    for entry in section[:-1]:
        item = item[entry]
    item[section[-1]] = changed
    with closing(connect(research)) as db, db:
        created, = db.execute("SELECT created FROM v4_experiment_results WHERE experiment=?", (identifier,)).fetchone()
        db.execute("DROP TRIGGER v4_results_no_update")
        db.execute("UPDATE v4_experiment_results SET payload=?,digest=? WHERE experiment=?",
                   (canonical(altered), state_digest([created, altered]), identifier))
    original = v4_verification.calculate

    def matching_replay(*args, **kwargs):
        replay = original(*args, **kwargs)
        replay["calculation"] = altered["calculation"]
        return replay

    monkeypatch.setattr(v4_verification, "calculate", matching_replay)
    checked = v4_verification.verify(research, identifier)
    assert checked["checks"]["reproduced_calculation"]
    assert not checked["passed"] and not checked["checks"]["extreme_value_references"]
    assert any(not row["passed"] for row in checked["references"])


def test_tail_statuses_ties_remainder_and_cancellation():
    tied = np.array([1., 2., 3.] * 64 + [4.])
    constant = np.full(192, 2.)
    for values, threshold, exceedances, ties in ((tied, 2., 65, 64), (constant, 2., 0, 192), (tied, 8., 0, 0)):
        values.setflags(write=False)
        findings = compute(METHOD, values, threshold=threshold, size=8)["findings"]
        peaks, blocks = findings["peaks_over_threshold"], findings["block_maxima"]
        assert (peaks["strict_exceedances"], peaks["ties_at_threshold"]) == (exceedances, ties)
        assert blocks["discarded_final_observations"] == len(values) % 8
        assert findings["threshold_shape_uncertainty"]["status"] == "unavailable"
        assert all(row["passed"] for row in extreme_references(values, findings, threshold, 8, False, no_cancel))
    result = compute(METHOD, constant, threshold=2., size=8)["findings"]
    assert result["block_maxima"]["gev"]["status"] == "constant_sample"
    assert result["peaks_over_threshold"]["generalized_pareto"]["status"] == "insufficient_sample"
    assert all(row["hill_shape"] == 0. for row in result["hill_sensitivity"])
    assert fit_extreme(np.arange(9), "gev", None)["status"] == "insufficient_sample"
    stop = Event()
    stop.set()
    with pytest.raises(ResearchCancelled):
        compute(METHOD, tied, cancel=stop)


def test_gev_location_limit_near_zero():
    from n_crash.extreme_values import gev_location_scale

    mean, second = 8., 2.
    for shape in (-1e-12, 0., 1e-12):
        location, scale = gev_location_scale(mean, second, shape)
        assert scale == pytest.approx(second / log(2), rel=1e-11)
        assert location == pytest.approx(mean - .5772156649015329 * scale, rel=1e-11)
    scale, shape, location = 3., .25, 7.
    p = .9
    quantile = location + scale * expm1(-shape * log(-log(p))) / shape
    assert exp(-(1. + shape * (quantile - location) / scale) ** (-1 / shape)) == pytest.approx(p)


def test_non_pareto_random_controls_do_not_get_a_pareto_interval(tmp_path):
    research = tmp_path / "research.sqlite3"
    identifier, archive = completed(research, synthetic="dependent")
    findings = archive["result"]["calculation"]["findings"]
    assert findings["threshold_shape_uncertainty"]["status"] == "unavailable"
    outcomes = v4_verification.verify(research, identifier)
    assert outcomes["passed"] and outcomes["uncertainty"] == []


def test_threshold_sensitivity_respects_the_multiplier_bound():
    values = np.linspace(1., 10_000_000., 192)
    findings = compute(METHOD, values, threshold=8_000_000., size=8)["findings"]
    assert [row["threshold"] for row in findings["threshold_sensitivity"]] == [10_000_000.]
    assert findings["threshold_sensitivity"][0]["ties_at_threshold"] == 1
    assert findings["threshold_sensitivity"][0]["strict_exceedances"] == 0
    assert all(row["passed"] for row in extreme_references(values, findings, 8_000_000., 8, False, no_cancel))

def test_known_return_levels_and_threshold_boundary():
    sample = {"status": "fitted", "parameters": {"shape": 0., "scale": 2., "location": 0.}}
    rows = return_levels(sample, 200, threshold=5., rate=.01)
    assert rows[0]["status"] == "below_threshold" and rows[0]["level"] is None
    assert rows[1]["status"] == "estimated" and rows[1]["level"] == 5.
    assert rows[2]["level"] == pytest.approx(5. + 2. * log(10))
    assert rows[2]["beyond_sample_length"]
    gev = return_levels(sample, 10)
    assert gev[0]["level"] == pytest.approx(-2. * log(-log(.9)))


def test_return_diagnostics_keeps_legacy_and_unavailable_statuses():
    values = np.full(160, 2.)
    legacy = compute(METHOD, values, threshold=2., size=8)["findings"]
    assert "return_diagnostics" not in legacy
    assert all(row["passed"] for row in return_diagnostic_references(values, legacy, False, no_cancel))
    current = compute(METHOD, values, threshold=2., size=8, tail_diagnostics=True)["findings"]
    diagnostic = current["return_diagnostics"]
    assert not diagnostic["peaks_exceedance_rate"]
    assert diagnostic["mean_excess"][0]["empirical_mean_excess"] is None
    assert all(row["status"] == "fit_unavailable" for row in diagnostic["complete_block_return_levels"])
    assert all(row["passed"] for row in return_diagnostic_references(values, current, True, no_cancel))
    assert not all(row["passed"] for row in return_diagnostic_references(values, legacy, True, no_cancel))
