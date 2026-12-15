from contextlib import closing
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
import json
from math import comb, exp, factorial, prod

import numpy as np
import pytest

from n_crash import experiments, v4_verification
from n_crash.bayesian_band_references import marginal_references
from n_crash.bayesian_bands import HYPERPRIOR_VERSION, PRIORS
from n_crash.datasets import load_dataset
from n_crash.leakage import canonical
from n_crash.model_provenance import state_digest
from n_crash.storage import connect
from n_crash.v4_math import compute
from n_crash.v4_reports import export
from n_crash.v4_visuals import render_diagnostic
from tests.test_registry_calendar import calendar_fixture
from tests.test_v4_numerical_references import archived_job


def rising(value, count):
    return prod(value + index for index in range(count))


def composition_probability(parameters, counts):
    count = sum(counts)
    alternatives = factorial(count) // prod(factorial(item) for item in counts)
    return alternatives * prod(rising(a, n) for a, n in zip(parameters, counts, strict=True)) / rising(sum(parameters), count)


def test_hierarchical_counts_match_exact_rational_predictive_mixture():
    training = [1.5] * 4 + [2.] * 3 + [5.] * 2 + [10.] * 3
    values = [*training, 1., 2., 5., 10.]
    findings = compute("bayesian_bands", values, hierarchical_bands=True)["findings"]
    mixture = findings["hierarchical_prediction"]
    concentrations = [[Fraction(prior)] * 4 for prior in PRIORS]
    evidence = [composition_probability(alpha, findings["training_counts"]) for alpha in concentrations]
    weights = [value / sum(evidence) for value in evidence]
    assert mixture["posterior_weights"] == pytest.approx(list(map(float, weights)), rel=1e-12)
    posterior = [[value + count for value, count in zip(alpha, findings["training_counts"], strict=True)]
                 for alpha in concentrations]
    held = [composition_probability(alpha, findings["holdout_counts"]) for alpha in posterior]
    assert exp(mixture["joint_holdout_log_probability"]) == pytest.approx(float(sum(w * x for w, x in zip(weights, held))))
    for index, entry in enumerate(mixture["bands"]):
        size = 4
        mass = [sum(weight * comb(size, k) * rising(alpha[index], k) * rising(sum(alpha) - alpha[index], size - k)
                    / rising(sum(alpha), size) for weight, alpha in zip(weights, posterior, strict=True))
                for k in range(size + 1)]
        expected = sum(k * mass[k] for k in range(size + 1))
        assert sum(mass) == 1 and entry["expected_holdout_count"] == pytest.approx(float(expected))
        assert entry["observed_count_percentile"] == pytest.approx(float(sum(mass[:2])))
        assert entry["predictive_count_variance"] == pytest.approx(float(sum((k - expected)**2 * mass[k] for k in range(size + 1))))
    different_holdout = compute("bayesian_bands", [*training, 10., 10., 10., 10.], hierarchical_bands=True)["findings"]
    assert different_holdout["hierarchical_prediction"]["posterior_weights"] == mixture["posterior_weights"]
    assert different_holdout["hierarchical_prediction"]["training_log_evidence"] == mixture["training_log_evidence"]
    fixed, checks = marginal_references(findings, True, lambda: None)
    assert all(row["passed"] for row in fixed + checks)


def test_band_hierarchy_preserves_frozen_cohort_and_exports_both_interval_families(tmp_path, monkeypatch):
    capture, research, dataset = calendar_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
    original = load_dataset(research, dataset["id"])
    identifier, archive = archived_job(research, "bayesian_bands", dataset["id"])
    result = v4_verification.verify(research, identifier)
    assert archive["result"]["configuration"]["band_hyperprior_version"] == HYPERPRIOR_VERSION
    assert result["passed"] and result["checks"]["exclusive_observation_cutoff"]
    assert result["checks"]["bayesian_band_hierarchy"] and result["checks"]["bayesian_band_marginals"]
    assert len(result["references"]) == 4 and len(result["hierarchical_uncertainty"]) == 4
    target = tmp_path / "hierarchical-bands.json"
    export(research, identifier, target)
    output = json.loads(target.read_text(encoding="utf-8"))
    assert output["summary"]["hierarchical_interval_estimates"] == result["hierarchical_uncertainty"]
    drawing, caption = render_diagnostic(research, archive, "hierarchical-uncertainty")
    assert drawing.startswith(b"\x89PNG") and "finite concentration hierarchy" in caption

    def legacy_canonical(value):
        if isinstance(value, dict) and "band_hyperprior_version" in value:
            value = {name: setting for name, setting in value.items() if name != "band_hyperprior_version"}
        return canonical(value)

    with monkeypatch.context() as old_writer:
        old_writer.setattr(experiments, "canonical", legacy_canonical)
        legacy, old = archived_job(research, "bayesian_bands", dataset["id"])
    legacy_result = v4_verification.verify(research, legacy)
    assert legacy_result["passed"] and legacy_result["checks"]["bayesian_band_marginals"]
    assert "hierarchical_uncertainty" not in legacy_result and "bayesian_band_hierarchy" not in legacy_result["checks"]
    assert old["result_sha256"] == experiments.read(research, legacy)["result_sha256"]
    assert archive["result_sha256"] == experiments.read(research, identifier)["result_sha256"]
    assert load_dataset(research, dataset["id"]) == original and sha256(capture.read_bytes()).hexdigest() == before


@pytest.mark.parametrize(("path", "value", "expected"), [
    (("hierarchical_prediction", "posterior_weights", 0), .99, "bayesian_band_hierarchy"),
    (("hierarchical_prediction", "bands", 0, "predictive_count_variance"), 10_000., "bayesian_band_hierarchy"),
    (("hierarchical_prediction", "joint_holdout_log_probability"), -1000., "bayesian_band_hierarchy"),
    (("fits", 0, "bands", 0, "marginal_count_95", 0), -1, "bayesian_band_marginals"),
])
def test_bayesian_band_references_reject_resealed_values_with_matching_replay(tmp_path, monkeypatch, path, value, expected):
    research = tmp_path / "research.sqlite3"
    identifier, archive = archived_job(research, "bayesian_bands")
    packet = deepcopy(archive["result"])
    field = packet["calculation"]["findings"]
    for key in path[:-1]:
        field = field[key]
    field[path[-1]] = value
    with closing(connect(research)) as db, db:
        created, = db.execute("SELECT created FROM v4_experiment_results WHERE experiment=?", (identifier,)).fetchone()
        db.execute("DROP TRIGGER v4_results_no_update")
        db.execute("UPDATE v4_experiment_results SET payload=?,digest=? WHERE experiment=?",
                   (canonical(packet), state_digest([created, packet]), identifier))
    original = v4_verification.calculate

    def matched_replay(*args, **kwargs):
        replay = original(*args, **kwargs)
        replay["calculation"] = packet["calculation"]
        return replay

    monkeypatch.setattr(v4_verification, "calculate", matched_replay)
    result = v4_verification.verify(research, identifier)
    assert result["checks"]["reproduced_calculation"] and not result["passed"] and not result["checks"][expected]


def test_concentration_hierarchy_is_finite_on_maximum_imbalanced_sample():
    sample = np.r_[np.ones(37_500), np.full(12_500, 100.)]
    sample.setflags(write=False)
    calculation = compute("bayesian_bands", sample, hierarchical_bands=True)
    findings = calculation["findings"]
    fixed, mixture = marginal_references(findings, True, lambda: None)
    assert len(fixed) == 96 and len(mixture) == 45
    assert all(row["passed"] for row in fixed + mixture)
