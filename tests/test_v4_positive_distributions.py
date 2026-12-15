from contextlib import closing
from copy import deepcopy
from hashlib import sha256
from math import exp, factorial, lgamma, log, log1p

import numpy as np
import pytest
from scipy.integrate import quad

from n_crash import experiments, v4_verification
from n_crash.datasets import load_dataset
from n_crash.leakage import canonical
from n_crash.model_provenance import state_digest
from n_crash.positive_distribution_references import distribution_references, gamma_probability, weibull_probability
from n_crash.positive_distributions import VERSION, distribution_study, fit_profiled
from n_crash.storage import connect
from tests.test_registry_calendar import calendar_fixture
from tests.test_v4_numerical_references import archived_job


def no_cancel():
    pass


def test_gamma_ground_truth_as_sum_of_independent_exponentials():
    draws = np.random.default_rng(971).exponential(2.5, size=(12000, 4)).sum(axis=1)
    sample = np.sort(draws)
    sample.setflags(write=False)
    recorded = distribution_study(sample)
    fit = recorded["fitted_distributions"]["gamma"]
    assert fit["parameters"] == pytest.approx({"shape": 4., "location": 0., "scale": 2.5}, rel=.03)
    for x in (.01, .5, 3., 8., 15., 90.):
        scaled = x / 2.5
        expected = 1 - exp(-scaled) * sum(scaled**index / factorial(index) for index in range(4))
        assert gamma_probability(x, 4., 2.5) == pytest.approx(expected, abs=1e-13)
    reference = distribution_references(sample, recorded, no_cancel)
    assert all(row["passed"] for row in reference), [row for row in reference if not row["passed"]]


def test_weibull_ground_truth_quantiles_and_likelihood():
    shape, scale = 2.5, 5.
    probabilities = (np.arange(8192) + .5) / 8192
    sample = np.array([scale * (-log1p(-p))**(1 / shape) for p in probabilities])
    sample.setflags(write=False)
    recorded = distribution_study(sample)
    fit = recorded["fitted_distributions"]["weibull"]
    assert fit["parameters"] == pytest.approx({"shape": shape, "location": 0., "scale": scale}, rel=.001)
    assert abs(weibull_probability(scale, shape, scale) - (1 - exp(-1))) < 1e-14
    assert fit["aic"] == pytest.approx(4 - 2 * fit["log_likelihood"])
    assert fit["bic"] == pytest.approx(2 * log(len(sample)) - 2 * fit["log_likelihood"])
    reference = distribution_references(sample, recorded, no_cancel)
    assert all(row["passed"] for row in reference), [row for row in reference if not row["passed"]]


@pytest.mark.parametrize(("shape", "scale"), [(.4, 2.), (2.5, 1.3), (130., 2.)])
def test_continuous_normalization_by_density_integration(shape, scale):
    def gamma_density(x):
        return exp((shape - 1) * log(x / scale) - x / scale - lgamma(shape) - log(scale))

    def weibull_density(x):
        power = (x / scale) ** shape
        return exp(log(shape / scale) + (shape - 1) * log(x / scale) - power)

    # Integrate around the modes so narrow high-shape densities remain visible to the quadrature.
    for density, point, upper in ((gamma_density, shape * scale, (shape + 20 * np.sqrt(shape) + 50) * scale),
                                  (weibull_density, scale, scale * 80**(1 / shape))):
        normal, _ = quad(density, 0., upper, points=[point], epsabs=1e-10, limit=300)
        assert normal == pytest.approx(1., abs=2e-8)


def test_constant_and_unresolved_variation_outcomes():
    for sample, expected in ((np.full(60, 2.), "constant_sample"),
                             (np.linspace(2., 2.000001, 60), "shape_outside_supported_range")):
        recorded = distribution_study(sample)
        assert {row["status"] for row in recorded["fitted_distributions"].values()} == {expected}
        assert all(row["passed"] for row in distribution_references(sample, recorded, no_cancel))
    assert fit_profiled(np.arange(1., 25.), "gamma", None)["status"] == "fitted"


def test_immutable_positive_distribution_archive_and_legacy_replay(tmp_path, monkeypatch):
    capture, research, manifest = calendar_fixture(tmp_path)
    frozen = load_dataset(research, manifest["id"])
    capture_checksum = sha256(capture.read_bytes()).hexdigest()
    identifier, archive = archived_job(research, "distribution", manifest["id"])
    assert archive["result"]["configuration"]["distribution_fit_version"] == VERSION
    verified = v4_verification.verify(research, identifier)
    assert verified["passed"] and verified["checks"]["positive_distribution_references"]
    assert v4_verification.receipt(research, identifier)["checks"]["positive_distribution_references"]
    assert experiments.read(research, identifier)["result_sha256"] == archive["result_sha256"]

    def legacy_canonical(value):
        if isinstance(value, dict) and "distribution_fit_version" in value:
            value = {name: setting for name, setting in value.items() if name != "distribution_fit_version"}
        return canonical(value)

    with monkeypatch.context() as old_writer:
        old_writer.setattr(experiments, "canonical", legacy_canonical)
        older, saved = archived_job(research, "distribution", manifest["id"])
    assert "extended_fits" not in saved["result"]["calculation"]["findings"]
    legacy = v4_verification.verify(research, older)
    assert legacy["passed"] and "positive_distribution_references" not in legacy["checks"]
    assert experiments.read(research, older)["result_sha256"] == saved["result_sha256"]
    assert load_dataset(research, manifest["id"]) == frozen and sha256(capture.read_bytes()).hexdigest() == capture_checksum


@pytest.mark.parametrize(("family", "path", "altered"), [
    ("gamma", ("parameters", "shape"), 8.),
    ("gamma", ("quantiles", 2), 9.),
    ("weibull", ("bic",), 4.),
    ("weibull", ("optimization", "profile_score"), .1),
])
def test_resealed_profiled_distribution_fails_despite_matching_replay(tmp_path, monkeypatch, family, path, altered):
    research = tmp_path / "research.sqlite3"
    identifier, archive = archived_job(research, "distribution")
    result = deepcopy(archive["result"])
    fit = result["calculation"]["findings"]["extended_fits"]["fitted_distributions"][family]
    for field in path[:-1]:
        fit = fit[field]
    fit[path[-1]] = altered
    with closing(connect(research)) as db, db:
        created, = db.execute("SELECT created FROM v4_experiment_results WHERE experiment=?", (identifier,)).fetchone()
        db.execute("DROP TRIGGER v4_results_no_update")
        db.execute("UPDATE v4_experiment_results SET payload=?,digest=? WHERE experiment=?",
                   (canonical(result), state_digest([created, result]), identifier))
    original = v4_verification.calculate

    def matching_replay(*args, **kwargs):
        replay = original(*args, **kwargs)
        replay["calculation"] = result["calculation"]
        return replay

    monkeypatch.setattr(v4_verification, "calculate", matching_replay)
    verified = v4_verification.verify(research, identifier)
    assert verified["checks"]["reproduced_calculation"]
    assert not verified["passed"] and not verified["checks"]["positive_distribution_references"]
