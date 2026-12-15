from math import comb, log2, prod

import numpy as np
import pytest

from n_crash.v4_math import compute, synthetic


def test_descriptive_statistics_and_corrections():
    values = list(range(1, 25))
    result = compute("distribution", values, draws=30)["findings"]
    assert result["mean"] == 12.5
    assert result["std"] == pytest.approx((24 * 25 / 12) ** .5)
    assert result["ecdf"]["probability"][-1] == 1
    assert sum(result["histogram"]["count"]) == 24
    assert result["fits"]["exponential"]["parameters"] == [0., 12.5]
    assert result["chronological_comparisons"]["Mann–Whitney"]["rank_biserial"] == -1
    assert all(test["holm"] >= test["p"] for test in result["chronological_comparisons"].values())


def test_analytical_bayesian_update_and_constant_data():
    result = compute("bayesian", [1, 2, 3, 4], draws=30, prior=(2, 4))["findings"]
    assert result["hits"] == 2
    assert result["priors"][0]["posterior"] == [4, 6]
    assert result["priors"][0]["mean"] == pytest.approx(.4)
    constant = compute("distribution", [3.] * 24, draws=30)["findings"]
    assert constant["median_bootstrap_95"] == [3., 3.]
    assert constant["fits"] == {}


def test_bayesian_bands_exact_joint_probability_and_marginals():
    training = [1.5] * 4 + [2.] * 3 + [5.] * 2 + [10.] * 3
    result = compute("bayesian_bands", [*training, 1., 2., 5., 10.])["findings"]
    assert result["training_counts"] == [4, 3, 2, 3] and result["holdout_counts"] == [1, 1, 1, 1]
    uniform = result["fits"][1]
    concentrations = [5, 4, 3, 4]
    assert uniform["posterior_concentrations"] == concentrations
    assert np.exp(uniform["joint_holdout_log_probability"]) == pytest.approx(24 * prod(concentrations) / prod(range(16, 20)))
    for mass, band in zip(concentrations, uniform["bands"], strict=True):
        probabilities = [comb(4, hits) * prod(range(mass, mass + hits)) * prod(range(16 - mass, 20 - mass - hits))
                         / prod(range(16, 20)) for hits in range(5)]
        cdf = np.cumsum(probabilities)
        assert band["marginal_count_95"] == np.searchsorted(cdf, [.025, .975]).tolist()
        assert band["observed_count_percentile"] == pytest.approx(cdf[1])
    changed = compute("bayesian_bands", [*training, 10., 10., 10., 10.])["findings"]
    assert [fit["posterior_concentrations"] for fit in changed["fits"]] == [
        fit["posterior_concentrations"] for fit in result["fits"]]


def test_information_distinguishes_independent_and_planted_binary_sequences():
    rng = np.random.default_rng(72)
    iid = compute("information", rng.integers(1, 3, 2048), draws=99)["findings"]
    alternating = compute("information", [1., 2.] * 1024, draws=99)["findings"]
    assert iid["mutual_information_bits"] < .02
    assert alternating["mutual_information_bits"] > .99
    assert alternating["entropy_bits"] == pytest.approx(log2(2))
    assert alternating["conditional_entropy_bits"] == pytest.approx(0., abs=1e-10)
    assert alternating["permutation_p"] == pytest.approx(.01)
    assert alternating["ordinal_ties_excluded"] == 2046


def test_spectral_unit_and_monte_carlo_ground_truth():
    periodic = synthetic("periodic", 42, 128)
    time = [index * 2_000_000 + index % 3 * 100_000 for index in range(128)]
    result = compute("spectral", periodic, timestamps=time)["findings"]
    assert result["round_index"]["peak_frequency"] == pytest.approx(1 / 16)
    wall = result["wall_clock"]
    assert wall["frequency"][int(np.argmax(wall["normalized_power"]))] == pytest.approx(1 / 32, abs=.0015)
    assert compute("simulation", seed=15, draws=100) == compute("simulation", seed=15, draws=100)
    findings = compute("simulation", seed=72, draws=200)["findings"]
    coverage = findings["coverage"]["rate"]
    assert .87 <= coverage <= .99
    assert 1 - coverage == pytest.approx(findings["false_positive_rate"]["rate"])
    assert findings["power_at_shift_0_35"]["rate"] > .65
