from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import json
from math import log, tau
from types import SimpleNamespace

import numpy as np
import pytest
from scipy import stats

from n_crash import experiments, v4_verification
from n_crash.datasets import create_dataset, load_dataset
from n_crash.leakage import canonical
from n_crash.model_provenance import state_digest
from n_crash.sequence_references import chronological_spectral_references
from n_crash.statistical_references import information_archive_references, predictive_count_references
from n_crash.storage import connect
from n_crash.v4_diagnostics import chronological_diagnostics, predictive_count_checks, spectral_leakage
from n_crash.v4_math import compute
from n_crash.v4_verification import receipt, verify
from tests.test_registry_calendar import calendar_fixture
from tests.test_v4_numerical_references import archived_job


def no_cancel():
    pass


def window_fixture(tmp_path, frequency):
    # Calendar eligibility excludes the first row of each session.
    logged = 1. + .25 * np.cos(tau * frequency * (np.arange(80) - 1) / 79)
    values = np.exp(logged)
    capture, research, _ = calendar_fixture(tmp_path, multiplier_at=lambda index: float(values[index]))
    manifest = create_dataset(capture, research, "2025-06-02T06:00:00+00:00")
    frozen = load_dataset(research, manifest["id"])
    sample = np.array([item.multiplier for item in frozen[1]])
    sample.setflags(write=False)
    state = {"cohort": manifest["fingerprint"], "window": chronological_diagnostics(sample, 20, 17)["spectral_leakage"]}
    return capture, research, frozen, sample, state


def read_window(path, frozen, values, state):
    path.write_text(canonical({"payload": state, "sha256": state_digest(state)}), encoding="utf-8")
    packet = json.loads(path.read_text(encoding="utf-8"))
    assert state_digest(packet["payload"]) == packet["sha256"]
    assert packet["payload"]["cohort"] == frozen[0]["fingerprint"]
    return chronological_spectral_references(values, packet["payload"]["window"], no_cancel)


@pytest.mark.parametrize(("frequency", "peak"), [(7., 7), (7.35, 7)])
def test_chronological_window_verifies_immutable_aligned_and_off_bin_signals(tmp_path, frequency, peak):
    capture, research, frozen, values, state = window_fixture(tmp_path, frequency)
    originals = [sha256(path.read_bytes()).hexdigest() for path in (capture, research)]
    checked = read_window(tmp_path / "archived-window.json", frozen, values, state)
    assert checked["passed"] and checked["basis"] == "direct DFT"
    assert len(values) == 79 and checked["reference_peak_frequency"] == peak / len(values)
    assert checked["band_radius_bins"] == 2
    if frequency == peak:
        assert checked["rectangular_outside_power_fraction"] < 1e-25
    else:
        assert checked["rectangular_outside_power_fraction"] > checked["hann_outside_power_fraction"] > 0
    assert load_dataset(research, frozen[0]["id"]) == frozen
    assert [sha256(path.read_bytes()).hexdigest() for path in (capture, research)] == originals


def test_window_reference_rejects_resealed_peak_radius_and_fractions(tmp_path):
    _, _, frozen, values, state = window_fixture(tmp_path, 7.35)
    for field, changed in (("peak_frequency", .25), ("band_radius_bins", 3),
                           ("hann_outside_power_fraction", .5), ("rectangular_outside_power_fraction", .5)):
        altered = deepcopy(state)
        altered["window"][field] = changed
        result = read_window(tmp_path / f"resealed-{field}.json", frozen, values, altered)
        assert not result["passed"] and any(not row["passed"] for row in result["references"])


def test_window_reference_boundaries_and_full_spectral_grid():
    values = np.full(32, 2.)
    constant = chronological_spectral_references(values, None, no_cancel)
    assert constant["passed"] and constant["status"] == "constant_cohort"
    assert not chronological_spectral_references(values, {}, no_cancel)["passed"]
    for count, peak in ((253, 51), (256, 128), (50_000, 192)):
        values = np.exp(1 + .1 * np.cos(tau * peak * np.arange(count) / count))
        reference = chronological_spectral_references(values, spectral_leakage(np.log(values)), no_cancel)
        assert reference["passed"] and reference["basis"] == "independently windowed real FFT"
        assert reference["reference_peak_frequency"] == peak / count
        assert reference["hann_outside_power_fraction"] < 1e-20


@pytest.mark.parametrize("label", ["dependent", "independent", "constant"])
def test_information_counts_and_controls(label):
    config = experiments.Configuration(draws=99, seed=33)
    rng = np.random.default_rng(121)
    values = {"dependent": np.tile([1., 2.], 100), "independent": rng.integers(1, 3, size=200).astype(float),
              "constant": np.full(200, 2.)}[label]
    values.setflags(write=False)
    findings = compute("information", values, draws=config.draws, seed=config.seed)["findings"]
    evidence, rows = information_archive_references(values, findings, config, no_cancel)
    assert len(rows) == 14 and all(row["passed"] for row in rows)
    estimate = evidence["point_estimates"]
    if label == "dependent":
        assert findings["permutation_p"] == .01
        assert evidence["joint_entropy_bits"] == pytest.approx(1., abs=2e-5)
        assert estimate["conditional_entropy_bits"] == 0 and estimate["mutual_information_bits"] > .99
    elif label == "independent":
        assert findings["permutation_p"] > .05 and estimate["mutual_information_bits"] < .02
    else:
        assert estimate["permutation_entropy_normalized"] is None
        assert evidence["joint_entropy_bits"] == 0 and estimate["ordinal_ties_excluded"] == 198


def test_information_point_checks_still_run_above_the_shuffle_bound():
    values = np.random.default_rng(74).lognormal(size=538) + 1
    config = SimpleNamespace(draws=4000, seed=42)
    findings = compute("information", values, draws=20)["findings"]
    checked, rows = information_archive_references(values, findings, config, no_cancel)
    assert checked["shuffle_reference"] == "unavailable_above_work_bound"
    assert len(rows) == 9 and all(row["passed"] for row in rows)


def test_resealed_information_measure_fails_with_matching_replay(tmp_path, monkeypatch):
    capture, research, manifest = calendar_fixture(tmp_path)
    frozen = load_dataset(research, manifest["id"])
    identifier, original = archived_job(research, "information", manifest["id"])
    checksum = sha256(capture.read_bytes()).hexdigest()
    altered = deepcopy(original["result"])
    altered["calculation"]["findings"]["jensen_shannon_bits"] = .98
    with closing(connect(research)) as db, db:
        created, = db.execute("SELECT created FROM v4_experiment_results WHERE experiment=?", (identifier,)).fetchone()
        db.execute("DROP TRIGGER v4_results_no_update")
        db.execute("UPDATE v4_experiment_results SET payload=?,digest=? WHERE experiment=?",
                   (canonical(altered), state_digest([created, altered]), identifier))
    original_calculate = v4_verification.calculate

    def compromised_replay(*args, **kwargs):
        replay = original_calculate(*args, **kwargs)
        replay["calculation"] = altered["calculation"]
        return replay

    monkeypatch.setattr(v4_verification, "calculate", compromised_replay)
    checked = verify(research, identifier)
    assert checked["checks"]["reproduced_calculation"]
    assert not checked["passed"] and not checked["checks"]["information_archived_references"]
    assert any(row["check"] == "Archived jensen_shannon_bits" and not row["passed"] for row in checked["references"])
    assert experiments.read(research, identifier)["result"] == altered
    assert load_dataset(research, manifest["id"]) == frozen and sha256(capture.read_bytes()).hexdigest() == checksum


def test_distribution_probability_receipt_preserves_original_calculation(tmp_path):
    path = tmp_path / "research.sqlite3"
    identifier, before = archived_job(path, "distribution")
    report = verify(path, identifier)
    assert report["passed"]
    by_name = {"exponential": stats.expon, "lognormal": stats.lognorm, "pareto": stats.pareto}
    for name, fit in report["distribution_fit_checks"].items():
        evidence = fit["probability_evidence"]
        assert evidence["verified"] and evidence["cdf_endpoints"] == [0., 0., 1.]
        assert evidence["derived_bic"] == pytest.approx(
            fit["free_parameters"] * log(fit["training_rows"]) - 2 * fit["log_likelihood"])
        probabilities = by_name[name].cdf(evidence["quantiles"], *fit["reference_parameters"])
        np.testing.assert_allclose(probabilities, evidence["quantile_probabilities"], rtol=0, atol=2e-13)
    assert receipt(path, identifier)["distribution_fit_checks"] == report["distribution_fit_checks"]
    after = experiments.read(path, identifier)
    assert after["result"] == before["result"] and after["result_sha256"] == before["result_sha256"]

def test_exact_predictive_count_hand_reference_and_tamper():
    values = np.array([1.])
    config = experiments.Configuration(draws=20, prior=(1., 1.))
    results = predictive_count_checks(compute("bayesian", values, draws=20))
    first = results[0]
    assert first["mean_count"] == pytest.approx(1 / 3)
    assert first["variance_count"] == pytest.approx(2 / 9)
    assert first["observed_count_percentile"] == pytest.approx(2 / 3)
    assert first["predictive_count_95"] == [0, 1]
    assert all(row["passed"] for row in predictive_count_references(values, config, results, no_cancel))
    first["predictive_count_95"] = [1, 1]
    checks = predictive_count_references(values, config, results, no_cancel)
    assert [row["check"] for row in checks if not row["passed"]] == ["Exact predictive count 1 discrete quantile 0.025"]


def test_exact_predictive_count_is_integrated_and_preserves_archive(tmp_path):
    path = tmp_path / "research.sqlite3"
    identifier, before = archived_job(path, "bayesian")
    report = verify(path, identifier)
    assert report["passed"] and report["checks"]["posterior_predictive_count_references"]
    assert len(report["posterior_predictive_checks"]) == 3
    assert receipt(path, identifier)["posterior_predictive_checks"] == report["posterior_predictive_checks"]
    assert experiments.read(path, identifier)["result_sha256"] == before["result_sha256"]
