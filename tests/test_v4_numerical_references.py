from contextlib import closing
from copy import deepcopy
from hashlib import sha256
from fractions import Fraction
from math import comb, erf, erfc, expm1, isclose, log, sqrt, tau

import numpy as np
import pytest

from n_crash import experiments, v4_verification
from n_crash.datasets import create_dataset, load_dataset
from n_crash.leakage import canonical
from n_crash.model_provenance import state_digest
from n_crash.numerical_references import distribution_references, fixed_location_fit, rank_references, spectral_references
from n_crash.storage import connect
from n_crash.v4_math import compute
from n_crash.v4_verification import receipt, verify
from tests.test_registry_calendar import calendar_fixture


def archived_job(path, method, dataset=None):
    identifier = experiments.create(path, "Frozen reference fixture", method, dataset=dataset,
                                    config=experiments.Configuration(draws=20, synthetic="periodic", synthetic_count=96))
    experiments.request(path, identifier, "queued")
    assert experiments.run_one(path) == identifier
    return identifier, experiments.read(path, identifier)


def test_historical_spectral_and_distribution_references_verify_frozen_inputs(tmp_path):
    capture, research, manifest = calendar_fixture(tmp_path)
    stored = sha256(capture.read_bytes()).hexdigest()
    frozen = load_dataset(research, manifest["id"])
    for method, expected_label in (("spectral", "Independent sine-cosine projection"),
                                   ("distribution", "Right-continuous empirical CDF")):
        identifier, before = archived_job(research, method, manifest["id"])
        result = verify(research, identifier)
        assert result["passed"] and result["checks"]["independent_references"]
        assert any(expected_label in entry["check"] and entry["passed"] for entry in result["references"])
        if method == "distribution":
            assert result["checks"]["distribution_fit_references"]
            assert result["checks"]["distribution_rank_references"]
            ranks = result["distribution_rank_checks"]
            assert ranks["tie_groups"] > 0 and 0 < ranks["tie_correction"] < 1
            assert ranks["mann_whitney"]["group_sizes"] == [553, 553]
            assert ranks["kruskal_wallis"]["group_sizes"] == [277, 277, 276, 276]
            fits = result["distribution_fit_checks"]
            assert set(fits) == {"lognormal", "exponential", "pareto"}
            for name, fitted in fits.items():
                assert fitted["parameters_match"] and fitted["ks_distance_match"] and fitted["aic_match"]
                assert fitted["aic"] == pytest.approx(2 * fitted["free_parameters"] - 2 * fitted["log_likelihood"])
                assert any(row["check"] == f"{name} AIC" and row["passed"] for row in result["references"])
        assert receipt(research, identifier)["references"] == result["references"]
        after = experiments.read(research, identifier)
        assert after["result_sha256"] == before["result_sha256"] and after["result"] == before["result"]
    assert load_dataset(research, manifest["id"]) == frozen
    assert sha256(capture.read_bytes()).hexdigest() == stored


def test_spectrum_reference_rejects_resealed_power_without_rewriting_archive(tmp_path):
    path = tmp_path / "research.sqlite3"
    identifier, original = archived_job(path, "spectral")
    altered = original["result"]
    altered["calculation"]["findings"]["round_index"]["hann_psd"][0] = 1.
    with closing(connect(path)) as db, db:
        saved, = db.execute("SELECT created FROM v4_experiment_results WHERE experiment=?", (identifier,)).fetchone()
        db.execute("DROP TRIGGER v4_results_no_update")
        db.execute("UPDATE v4_experiment_results SET payload=?,digest=? WHERE experiment=?",
                   (canonical(altered), state_digest([saved, altered]), identifier))
    outcome = verify(path, identifier)
    assert not outcome["passed"] and not outcome["checks"]["independent_references"]
    assert any(entry["check"] == "DFT bin 0 hann_psd" and not entry["passed"] for entry in outcome["references"])
    assert experiments.read(path, identifier)["result"] == altered


def test_spectral_normalization_and_zero_spread_cases():
    n = 32
    values = np.exp(1. + .25 * np.cos(2 * np.pi * 4 * np.arange(n) / n))
    values.setflags(write=False)
    findings = compute("spectral", values)["findings"]
    assert isclose(findings["round_index"]["rectangular_psd"][4], n * .25**2 / 2, abs_tol=1e-12)
    assert isclose(findings["round_index"]["hann_psd"][4], n * .25**2 / 3, abs_tol=1e-12)
    assert all(row["passed"] for row in spectral_references(values, None, findings, lambda: None))
    constant = np.full(n, 2.)
    constant.setflags(write=False)
    findings = compute("distribution", constant, draws=20)["findings"]
    assert all(row["passed"] for row in distribution_references(constant, findings, lambda: None))
    times = list(range(0, n * 1_000_000, 1_000_000))
    spectrum = compute("spectral", constant, timestamps=times)["findings"]
    assert spectrum["round_index"]["peak_frequency"] is None and "frequency" not in spectrum["wall_clock"]
    assert all(row["passed"] for row in spectral_references(constant, times, spectrum, lambda: None))


def test_fixed_location_fit_hand_calculation_with_ties():
    values = (2., 2., 8., 8.)
    log_two = log(2.)
    fixtures = (
        ("lognormal", (log_two, 0., 4.), .5 * erf(1 / sqrt(2.)),
         -4 * (log(4.) + log(log_two) + .5 * log(tau) + .5)),
        ("exponential", (0., 5.), -expm1(-.4), -4 * (log(5.) + 1.)),
        ("pareto", (1 / log_two, 0., 2.), .5,
         4 * log(1 / (2 * log_two)) - 2 * (1 / log_two + 1) * log(4.)),
    )
    for name, expected_parameters, expected_distance, expected_log_likelihood in fixtures:
        parameters, distance, log_likelihood = fixed_location_fit(name, values)
        assert parameters == pytest.approx(expected_parameters, rel=1e-14)
        assert distance == pytest.approx(expected_distance, abs=1e-15)
        assert log_likelihood == pytest.approx(expected_log_likelihood, rel=1e-14)


def test_distribution_fit_archive_rejects_resealed_changes_even_if_replay_agrees(tmp_path, monkeypatch):
    capture, research, manifest = calendar_fixture(tmp_path)
    capture_digest = sha256(capture.read_bytes()).hexdigest()
    frozen = load_dataset(research, manifest["id"])
    for name, key, changed_value, expected_check in (
        ("lognormal", "parameters", 1.1, "lognormal shape"),
        ("exponential", "ks_distance", .999, "exponential KS distance"),
        ("pareto", "aic", 101., "pareto AIC"),
        ("pareto", "aic", None, "pareto AIC is finite"),
    ):
        identifier, archived = archived_job(research, "distribution", manifest["id"])
        altered = deepcopy(archived["result"])
        fit = altered["calculation"]["findings"]["fits"][name]
        if key == "parameters":
            fit[key][0] *= changed_value
        else:
            fit[key] = changed_value
        with closing(connect(research)) as db, db:
            created, = db.execute("SELECT created FROM v4_experiment_results WHERE experiment=?", (identifier,)).fetchone()
            guard, = db.execute("SELECT sql FROM sqlite_schema WHERE name='v4_results_no_update'").fetchone()
            db.execute("DROP TRIGGER v4_results_no_update")
            resealed = state_digest([created, altered])
            db.execute("UPDATE v4_experiment_results SET payload=?,digest=? WHERE experiment=?",
                       (canonical(altered), resealed, identifier))
            db.execute(guard)
        with monkeypatch.context() as patch:
            patch.setattr(v4_verification, "calculate", lambda *args, **kwargs: altered)
            checked = verify(research, identifier)
        assert checked["result_sha256"] == resealed and checked["checks"]["reproduced_calculation"]
        assert checked["checks"]["dataset_identity"] and checked["checks"]["exclusive_observation_cutoff"]
        assert not checked["passed"] and not checked["checks"]["distribution_fit_references"]
        assert not checked["checks"]["independent_references"]
        failed = [entry["check"] for entry in checked["references"] if not entry["passed"]]
        assert failed == [expected_check]
        assert receipt(research, identifier)["references"] == checked["references"]
        stored = experiments.read(research, identifier)
        assert stored["experiment"]["state"] == "rejected"
        assert stored["result_sha256"] == resealed and stored["result"] == altered
    assert load_dataset(research, manifest["id"]) == frozen
    assert sha256(capture.read_bytes()).hexdigest() == capture_digest


def test_empirical_cdf_rejects_resealed_coordinate_with_the_same_probability(tmp_path, monkeypatch):
    capture, research, manifest = calendar_fixture(tmp_path)
    frozen = load_dataset(research, manifest["id"])
    capture_digest = sha256(capture.read_bytes()).hexdigest()
    identifier, archived = archived_job(research, "distribution", manifest["id"])
    altered = deepcopy(archived["result"])
    archive_ecdf = altered["calculation"]["findings"]["ecdf"]
    distinct = sorted({row.multiplier for row in frozen[1]})
    low, high = distinct[:2]
    assert archive_ecdf["value"][0] == low
    midpoint = (low + high) / 2
    assert low < midpoint < high
    archive_ecdf["value"][0] = midpoint
    with closing(connect(research)) as db, db:
        created, = db.execute("SELECT created FROM v4_experiment_results WHERE experiment=?", (identifier,)).fetchone()
        guard, = db.execute("SELECT sql FROM sqlite_schema WHERE name='v4_results_no_update'").fetchone()
        db.execute("DROP TRIGGER v4_results_no_update")
        resealed = state_digest([created, altered])
        db.execute("UPDATE v4_experiment_results SET payload=?,digest=? WHERE experiment=?",
                   (canonical(altered), resealed, identifier))
        db.execute(guard)
    monkeypatch.setattr(v4_verification, "calculate", lambda *args, **kwargs: altered)
    checked = verify(research, identifier)
    assert checked["checks"]["reproduced_calculation"] and checked["result_sha256"] == resealed
    assert not checked["passed"] and not checked["checks"]["independent_references"]
    failed = [entry["check"] for entry in checked["references"] if not entry["passed"]]
    assert failed == ["Empirical CDF coordinates match the frozen sampled order statistics"]
    assert experiments.read(research, identifier)["result"] == altered
    assert load_dataset(research, manifest["id"]) == frozen and sha256(capture.read_bytes()).hexdigest() == capture_digest


def test_constant_distribution_archive_has_no_fit_or_aic(tmp_path):
    capture, research, manifest = calendar_fixture(tmp_path, constant_multiplier=2.)
    capture_digest = sha256(capture.read_bytes()).hexdigest()
    identifier, archived = archived_job(research, "distribution", manifest["id"])
    checked = verify(research, identifier)
    assert checked["passed"] and checked["checks"]["distribution_fit_references"]
    assert checked["checks"]["distribution_rank_references"]
    assert checked["distribution_rank_checks"]["status"] == "constant_cohort"
    assert checked["distribution_rank_checks"]["tie_correction"] == 0.
    assert checked["distribution_fit_checks"] == archived["result"]["calculation"]["findings"]["fits"] == {}
    assert experiments.read(research, identifier)["result_sha256"] == archived["result_sha256"]
    assert sha256(capture.read_bytes()).hexdigest() == capture_digest


def test_tied_chronological_rank_references_match_hand_calculation():
    values = (2., 1., 2., 5., 5., 3., 1., 3., 3., 4., 5., 6., 6.)
    # The tied midranks yield quarter sums 18.5, 17.5, 20 and 35 and first-half sum 36.
    tie_factor = Fraction(353, 364)
    rank_square_sum = Fraction(37, 2)**2 / 4 + Fraction(35, 2)**2 / 3 + Fraction(20**2 + 35**2, 3)
    raw_h = Fraction(12, 13 * 14) * rank_square_sum - 42
    h = raw_h / tie_factor
    variance = Fraction(7 * 6 * 14, 12) * tie_factor
    mann = {"statistic": 8., "rank_biserial": float(Fraction(-13, 21)),
            "p": erfc(12.5 / sqrt(2 * variance))}
    kw = {"statistic": float(h), "p": 0.09891885297033669}
    evidence, rows = rank_references(values, {"Mann–Whitney": mann, "Kruskal–Wallis": kw}, lambda: None)
    assert evidence["tie_groups"] == 5 and evidence["tie_sum"] == 66
    assert evidence["tie_correction"] == float(tie_factor)
    assert evidence["mann_whitney"]["group_sizes"] == [7, 6]
    assert evidence["mann_whitney"]["null_variance"] == pytest.approx(variance)
    assert evidence["kruskal_wallis"]["group_sizes"] == [4, 3, 3, 3]
    assert evidence["kruskal_wallis"]["uncorrected_h"] == pytest.approx(raw_h)
    assert all(row["passed"] for row in rows), [row for row in rows if not row["passed"]]


def test_rank_reference_exact_untied_archive(tmp_path):
    capture, research, _ = calendar_fixture(tmp_path, multiplier_at=lambda index: 1. + index)
    manifest = create_dataset(capture, research, "2025-06-01T06:03:37+00:00")
    frozen = load_dataset(research, manifest["id"])
    capture_digest = sha256(capture.read_bytes()).hexdigest()
    identifier, archived = archived_job(research, "distribution", manifest["id"])
    checked = verify(research, identifier)
    assert checked["passed"] and checked["checks"]["distribution_rank_references"]
    ranks = checked["distribution_rank_checks"]
    assert ranks["observations"] == 17 and ranks["tie_groups"] == 0 and ranks["tie_correction"] == 1.
    mann = ranks["mann_whitney"]
    assert mann["group_sizes"] == [9, 8] and mann["p_method"] == "exact rank allocations"
    assert mann["statistic"] == 0. and mann["rank_biserial"] == -1.
    assert mann["p"] == 2 / comb(17, 9)
    assert receipt(research, identifier)["distribution_rank_checks"] == ranks
    assert experiments.read(research, identifier)["result_sha256"] == archived["result_sha256"]
    assert load_dataset(research, manifest["id"]) == frozen
    assert sha256(capture.read_bytes()).hexdigest() == capture_digest


def test_rank_archive_rejects_resealed_changes_even_if_replay_agrees(tmp_path, monkeypatch):
    capture, research, _ = calendar_fixture(tmp_path, multiplier_at=lambda index: float(1 + (index * 7 % 9) // 3 + index // 20))
    manifest = create_dataset(capture, research, "2025-06-02T06:00:00+00:00")
    frozen = load_dataset(research, manifest["id"])
    capture_digest = sha256(capture.read_bytes()).hexdigest()
    for name, field, expected_failure in (
        ("Mann–Whitney", "statistic", "Mann–Whitney first-half U"),
        ("Mann–Whitney", "p", "Mann–Whitney two-sided p-value"),
        ("Kruskal–Wallis", "statistic", "Kruskal–Wallis tie-corrected H"),
        ("Kruskal–Wallis", "p", "Kruskal–Wallis p-value"),
    ):
        identifier, archived = archived_job(research, "distribution", manifest["id"])
        altered = deepcopy(archived["result"])
        comparisons = altered["calculation"]["findings"]["chronological_comparisons"]
        ranks, rows = rank_references([row.multiplier for row in frozen[1]], comparisons, lambda: None)
        assert all(row["passed"] for row in rows)
        if name == "Kruskal–Wallis" and field == "statistic":
            comparisons[name][field] = ranks["kruskal_wallis"]["uncorrected_h"]
        elif name == "Mann–Whitney" and field == "p":
            mann = ranks["mann_whitney"]
            first, second = mann["group_sizes"]
            uncorrected_variance = first * second * (ranks["observations"] + 1) / 12
            comparisons[name][field] = erfc((abs(mann["statistic"] - first * second / 2) - .5) / sqrt(2 * uncorrected_variance))
        else:
            comparisons[name][field] += .5
        with closing(connect(research)) as db, db:
            created, = db.execute("SELECT created FROM v4_experiment_results WHERE experiment=?", (identifier,)).fetchone()
            guard, = db.execute("SELECT sql FROM sqlite_schema WHERE name='v4_results_no_update'").fetchone()
            db.execute("DROP TRIGGER v4_results_no_update")
            resealed = state_digest([created, altered])
            db.execute("UPDATE v4_experiment_results SET payload=?,digest=? WHERE experiment=?",
                       (canonical(altered), resealed, identifier))
            db.execute(guard)
        with monkeypatch.context() as patch:
            patch.setattr(v4_verification, "calculate", lambda *args, **kwargs: altered)
            checked = verify(research, identifier)
        assert checked["result_sha256"] == resealed and checked["checks"]["reproduced_calculation"]
        assert checked["checks"]["dataset_identity"] and checked["checks"]["exclusive_observation_cutoff"]
        assert not checked["passed"] and not checked["checks"]["distribution_rank_references"]
        failures = {row["check"] for row in checked["references"] if not row["passed"]}
        assert expected_failure in failures
        if field == "statistic":
            assert failures == {expected_failure}
        stored = experiments.read(research, identifier)
        assert stored["experiment"]["state"] == "rejected"
        assert stored["result"] == altered and stored["result_sha256"] == resealed
    assert load_dataset(research, manifest["id"]) == frozen
    assert sha256(capture.read_bytes()).hexdigest() == capture_digest
