from contextlib import closing
from copy import deepcopy
from hashlib import sha256

import pytest

from n_crash import experiments, v4_verification
from n_crash.datasets import load_dataset
from n_crash.leakage import canonical
from n_crash.model_provenance import state_digest
from n_crash.research_statistics import adjusted_pvalues
from n_crash.statistical_references import adjustment_references, beta_probability, posterior_references
from n_crash.storage import connect
from n_crash.v4_math import compute
from tests.test_registry_calendar import calendar_fixture
from tests.test_v4_numerical_references import archived_job


def test_multiple_comparison_order_and_stepwise_ties_match_hand_calculation():
    tests = {name: {"p": p, "holm": a, "benjamini_hochberg": b} for name, p, a, b in (
        ("e", .8, .8, .8), ("b", .01, .05, .025), ("d", .1, .2, .125),
        ("a", .01, .05, .025), ("c", .03, .09, .05))}
    result, rows = adjustment_references(tests, "abcde")
    assert result["order"] == list("abcde") and all(row["passed"] for row in rows)
    for value in (-1e-20, 1.01, True, None, float("nan"), float("inf")):
        invalid = deepcopy(tests)
        invalid["a"]["p"] = value
        _, rejected = adjustment_references(invalid, "abcde")
        assert not rejected[-1]["passed"]
    for invalid in ({**tests, "f": tests["e"]}, {name: row for name, row in tests.items() if name != "e"}):
        assert not adjustment_references(invalid, "abcde")[1][0]["passed"]
    one_test = {"a": {"p": 0., "holm": 0., "benjamini_hochberg": 0.}}
    assert all(row["passed"] for row in adjustment_references(one_test, "a")[1])


def test_consolidated_statistics_and_adjustments_verify_the_frozen_archive(tmp_path):
    capture, research, manifest = calendar_fixture(tmp_path)
    capture_hash = sha256(capture.read_bytes()).hexdigest()
    inputs = load_dataset(research, manifest["id"])
    job, original = archived_job(research, "distribution", manifest["id"])
    checked = v4_verification.verify(research, job)
    assert checked["passed"] and checked["checks"]["distribution_archive_references"]
    evidence = checked["distribution_statistical_checks"]
    assert len(evidence["adjustment"]["order"]) == len(evidence["raw_references"]) == 5
    assert all(item["p"] is not None for item in evidence["raw_references"].values())
    assert evidence["sampling_reconstructed"]
    assert experiments.read(research, job)["result"] == original["result"]
    assert load_dataset(research, manifest["id"]) == inputs
    assert sha256(capture.read_bytes()).hexdigest() == capture_hash


def test_resealed_adjusted_and_raw_probabilities_are_independently_rejected(tmp_path, monkeypatch):
    capture, research, manifest = calendar_fixture(tmp_path)
    capture_hash = sha256(capture.read_bytes()).hexdigest()
    for field, failure in (("holm", "KS holm"), ("benjamini_hochberg", "KS benjamini_hochberg"), ("p", "KS raw p")):
        job, original = archived_job(research, "distribution", manifest["id"])
        altered = deepcopy(original["result"])
        tests = altered["calculation"]["findings"]["chronological_comparisons"]
        tests["KS"][field] = .913
        if field == "p":
            raw = {name: row["p"] for name, row in tests.items()}
            for correction, fdr in (("holm", False), ("benjamini_hochberg", True)):
                for name, value in adjusted_pvalues(raw, fdr=fdr).items():
                    tests[name][correction] = value
            assert all(row["passed"] for row in adjustment_references(tests, tests)[1])
        with closing(connect(research)) as db, db:
            created, = db.execute("SELECT created FROM v4_experiment_results WHERE experiment=?", (job,)).fetchone()
            guard, = db.execute("SELECT sql FROM sqlite_schema WHERE name='v4_results_no_update'").fetchone()
            db.execute("DROP TRIGGER v4_results_no_update")
            db.execute("UPDATE v4_experiment_results SET payload=?,digest=? WHERE experiment=?",
                       (canonical(altered), state_digest([created, altered]), job))
            db.execute(guard)
        with monkeypatch.context() as patch:
            patch.setattr(v4_verification, "calculate", lambda *args, **kwargs: altered)
            checked = v4_verification.verify(research, job)
        assert checked["checks"]["reproduced_calculation"] and checked["checks"]["dataset_identity"]
        assert not checked["passed"] and not checked["checks"]["distribution_archive_references"]
        assert failure in {row["check"] for row in checked["references"] if not row["passed"]}
        assert experiments.read(research, job)["result"] == altered
        assert v4_verification.receipt(research, job)["references"] == checked["references"]
    assert sha256(capture.read_bytes()).hexdigest() == capture_hash


def test_beta_uncertainty_uniform_ground_truth_and_fractional_boundary():
    assert beta_probability(1., 1., .975) == pytest.approx(.975)
    assert beta_probability(2., 1., .8) == pytest.approx(.64)
    config = experiments.Configuration(draws=20, prior=(.01, .01))
    values = (1.,) * 12
    calculation = compute("bayesian", values, draws=config.draws, seed=config.seed, prior=config.prior)
    assert all(row["passed"] for row in posterior_references(values, calculation["findings"], config, lambda: None))
    with pytest.raises(ValueError, match="finite observations"):
        compute("distribution", (float("inf"),) * 12)
