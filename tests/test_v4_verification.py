from contextlib import closing
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path

import numpy as np
import pytest
from scipy import stats

from n_crash import experiments
from n_crash.datasets import DEVELOPMENT_END, create_dataset, decode_dataset
from n_crash.leakage import canonical
from n_crash.model_provenance import state_digest
from n_crash.power_study import _normal_to_laplace, _stationary_ar1, independent_serial_controls, power_study
from n_crash.research_data import Round, fingerprint, microseconds
from n_crash.feature_store import VERSION as FEATURE_VERSION
from n_crash.storage import connect
from n_crash.v4_diagnostics import chronological_diagnostics, information_uncertainty, supplementary_references
from n_crash.v4_reports import export
from n_crash.v4_verification import PROTOCOL_SHA256, receipt, reference_checks, verify
from scripts.benchmark_v4_lineage import seed as seed_capture


def test_independent_reference_kernels_and_sealed_protocol():
    protocol = Path(__file__).resolve().parents[1] / "docs" / "STABILIZATION_RESEARCH_PROTOCOL.md"
    audited_bytes = protocol.read_bytes()
    assert sha256(audited_bytes).hexdigest() == PROTOCOL_SHA256 or sha256(
        audited_bytes.replace(b"\r\n", b"\n")).hexdigest() == (
        "cbcee0ed1a49a805e57d91b64efe955f221c25eb776e5e9be7f9d133daf9f172")
    checks = reference_checks()
    assert len(checks) == 9
    assert all(check["passed"] for check in checks)


def test_verification_archives_match_and_rejects_corrupt_result(tmp_path):
    store = tmp_path / "research.sqlite3"

    def complete(name):
        identifier = experiments.create(store, name, "bayesian", config=experiments.Configuration(draws=20))
        experiments.request(store, identifier, "queued")
        experiments.run_one(store)
        return identifier

    first = complete("Verify")
    result = verify(store, first)
    assert result["passed"] and result["same_runtime_packages"]
    assert all(result["checks"].values())
    assert receipt(store, first)["result_sha256"] == experiments.read(store, first)["result_sha256"]
    assert experiments.read(store, first)["experiment"]["state"] == "verified"

    corrupted = complete("Tamper fixture")
    with closing(connect(store)) as db, db:
        db.execute("DROP TRIGGER v4_results_no_update")
        db.execute("UPDATE v4_experiment_results SET digest=? WHERE experiment=?", ("bad", corrupted))
    assert not verify(store, corrupted)["passed"]
    assert not receipt(store, corrupted)["passed"]
    assert next(job for job in experiments.jobs(store) if job["id"] == corrupted)["state"] == "rejected"


def test_retrospective_controls_and_validly_checksummed_cutoff_contamination():
    uniform = chronological_diagnostics(np.ones(64), 39, 20)
    assert uniform["stationarity"]["availability"] == "Constant series"
    assert uniform["change_point"] is None and uniform["chronological_half_divergence_bits"] == 0
    shift = chronological_diagnostics(np.r_[np.ones(32), np.full(32, 2.)], 79, 20)
    assert shift["change_point"]["candidate_boundary_after_round"] == 32
    assert shift["change_point"]["global_permutation_p"] == pytest.approx(1 / 80)
    assert shift["chronological_half_divergence_bits"] == pytest.approx(1.)
    assert all(row["passed"] for row in supplementary_references())

    cutoff = microseconds(DEVELOPMENT_END)
    # The immutable digest and content fingerprint agree. The receipt is exactly on the excluded boundary.
    row = Round("feed-1", cutoff - 2, cutoff - 1, cutoff, 2., 1)
    payload = {"version": 1, "kind": "historical-development", "feature_schema": FEATURE_VERSION,
               "research_cutoff": DEVELOPMENT_END, "fingerprint": fingerprint([row]),
               "observations": [dict(identifier=row.identifier, start=row.start, crash=row.crash, available=row.available,
                                     multiplier=row.multiplier, session=row.session)]}
    with pytest.raises(ValueError, match="chronology"):
        decode_dataset({"id": state_digest(payload), "created": DEVELOPMENT_END, "payload": canonical(payload)})


def test_randomness_archive_explains_each_test_without_changing_calculation(tmp_path):
    store = tmp_path / "research.sqlite3"
    identifier = experiments.create(store, "Randomness assumptions", "randomness",
                                    config=experiments.Configuration(draws=20, synthetic_count=144, synthetic="iid"))
    experiments.request(store, identifier, "queued")
    assert experiments.run_one(store) == identifier
    archived = experiments.read(store, identifier)
    verified = verify(store, identifier)
    assert verified["passed"]
    target = tmp_path / "randomness.json"
    before = sha256(store.read_bytes()).hexdigest()
    export(store, identifier, target)
    output = json.loads(target.read_text(encoding="utf-8"))
    assumptions = output["summary"]["test_assumptions"]
    available = archived["result"]["calculation"]["findings"]["tests"]
    assert len(assumptions["tests"]) == 18
    assert {name for name, row in assumptions["tests"].items() if row["available"]} == set(available)
    assert "Gaussian random walk" in assumptions["tests"]["Dickey–Fuller unit-root Monte Carlo"]["limitations"]
    assert "exchangeability" in assumptions["tests"]["CUSUM change point permutation"]["limitations"]
    assert assumptions == verified["test_assumptions"] == output["verification"]["test_assumptions"]
    battery = verified["randomness_simulation"]
    assert battery == output["verification"]["randomness_simulation"]
    assert battery["version"] == "randomness-full-family-1" and battery["sample_size"] == 144
    curves = {item["test"]: item for item in battery["curves"]}
    assert curves.keys() == assumptions["tests"].keys()
    assert curves["Autocorrelation lag 1"]["power"][-1]["rate"] > .9
    assert curves["Dickey–Fuller unit-root Monte Carlo"]["false_positive"]["rate"] < .15
    assert all(isfinite(curve["critical_value"]) for curve in curves.values())
    assert power_study(144, battery["seed"], full_family=True) == battery
    assert all(0 <= point["interval95"][0] <= point["rate"] <= point["interval95"][1] <= 1
               for curve in curves.values() for point in [curve["false_positive"], *curve["power"]])
    controls = verified["randomness_serial_controls"]
    assert controls == output["verification"]["randomness_serial_controls"] == independent_serial_controls(144, battery["seed"])
    generators = controls["generators"]
    assert [group["marginal"] for group in generators] == ["Gaussian", "Laplace"]
    assert len({tuple(key) for group in generators for key in group["stream_keys"].values()}) == 6
    for group in generators:
        assert len(group["tests"]) == 13
        lag_one = next(test for test in group["tests"] if test["test"] == "Autocorrelation lag 1")
        assert lag_one["iid_rejection"]["rate"] < .15
        assert lag_one["dependent_rejection"]["rate"] > .9
    assert output["result"] == archived["result"] and output["result_sha256"] == archived["result_sha256"]
    assert sha256(store.read_bytes()).hexdigest() == before


def test_serial_controls_match_stationary_recurrence_and_laplace_quantile():
    seed = 32
    correlation = .65
    draws = np.random.default_rng(seed).standard_normal(5)
    expected = [draws[0]]
    for draw in draws[1:]:
        expected.append(correlation * expected[-1] + (1 - correlation**2)**.5 * draw)
    actual = _stationary_ar1(np.random.default_rng(seed), len(draws), correlation)
    np.testing.assert_allclose(actual, expected, rtol=0, atol=1e-15)
    probes = np.linspace(-5, 5, 11)
    expected_laplace = stats.laplace.ppf(stats.norm.cdf(probes), scale=2**-.5)
    np.testing.assert_allclose(_normal_to_laplace(probes), expected_laplace, rtol=1e-10, atol=1e-14)


def test_information_uncertainty_preserves_frozen_estimates_and_reports_ties(tmp_path):
    capture = tmp_path / "capture.sqlite3"
    store = tmp_path / "research.sqlite3"
    seed_capture(capture, 144)
    dataset = create_dataset(capture, store)
    identifier = experiments.create(store, "Historical information control", "information", dataset=dataset["id"],
                                    config=experiments.Configuration(draws=20, seed=47))
    experiments.request(store, identifier, "queued")
    assert experiments.run_one(store) == identifier
    saved_calculation = experiments.read(store, identifier)
    outcome = verify(store, identifier)
    assert outcome["passed"] and outcome["checks"]["information_reference_estimates"]
    uncertainty = outcome["information_uncertainty"]
    assert uncertainty["dataset_fingerprint"] == dataset["fingerprint"]
    assert uncertainty["dataset_id"] == dataset["id"]
    assert uncertainty["observations"] == 144 and uncertainty["bootstrap_pairs_per_draw"] < 143
    rows = uncertainty["binning_sensitivity"]
    assert [row["requested_bins"] for row in rows] == [3, 5, 8]
    assert len({row["measurements"]["mutual_information_bits"]["estimate"] for row in rows}) == 3
    for row in rows:
        assert len(row["measurements"]) == 7 and row["adjacent_pairs"] == 143
        for measure in row["measurements"].values():
            low, high = measure["finite_sample_95"]
            assert isfinite(low) and low <= high and measure["valid_draws"] == 99
    assert receipt(store, identifier)["information_uncertainty"] == uncertainty
    target = tmp_path / "information.json"
    export(store, identifier, target)
    assert json.loads(target.read_text(encoding="utf-8"))["verification"]["information_uncertainty"] == uncertainty
    assert experiments.read(store, identifier)["result_sha256"] == saved_calculation["result_sha256"]
    constant = information_uncertainty(np.full(12, 2.), 47)["binning_sensitivity"][0]
    assert constant["ordinal_ties_excluded"] == 10 and constant["occupied_bins"] == 1
    assert constant["measurements"]["permutation_entropy_normalized"] == {
        "estimate": None, "finite_sample_95": None, "valid_draws": 0}
    assert constant["measurements"]["mutual_information_bits"]["finite_sample_95"] == [0., 0.]
    periodic = information_uncertainty(np.tile([1., 2., 3.], 48), 47)["binning_sensitivity"][0]
    assert periodic["measurements"]["entropy_bits"]["estimate"] == pytest.approx(np.log2(3))
    assert periodic["measurements"]["conditional_entropy_bits"]["estimate"] == pytest.approx(0.)
    assert periodic["measurements"]["jensen_shannon_bits"]["estimate"] == pytest.approx(0.)


def test_bayesian_bands_preserve_historical_archive_and_export(tmp_path):
    capture = tmp_path / "capture.sqlite3"
    store = tmp_path / "research.sqlite3"
    seed_capture(capture, 80)
    with closing(connect(capture)) as db, db:
        boundary = db.execute("SELECT started FROM rounds WHERE round_id='feed-61'").fetchone()[0]
        db.execute("UPDATE raw_messages SET observed=? WHERE id=60", (boundary,))
    dataset = create_dataset(capture, store)
    job = experiments.create(store, "Bayesian multiplier bands", "bayesian_bands", dataset=dataset["id"],
                             config=experiments.Configuration(draws=20))
    experiments.request(store, job, "queued")
    assert experiments.run_one(store) == job
    original = experiments.read(store, job)
    verification = verify(store, job)
    assert verification["passed"] and len(verification["references"]) == 4
    archived = verification["bayesian_band_holdout"]
    assert archived["dataset_fingerprint"] == dataset["fingerprint"]
    assert archived["training_prefix_observations"] == 60 and archived["purged_training_observations"] == 1
    assert archived["fitting_observations"] == 59 and archived["holdout_observations"] == 20
    assert sum(archived["training_counts"]) == 59 and sum(archived["holdout_counts"]) == 20
    assert archived["partition"]["purged_training_indices"] == [59]
    assert archived["partition"]["holdout_start"] == boundary
    assert archived["partition"]["training_sha256"] != archived["partition"]["holdout_sha256"]
    assert len(verification["uncertainty"]) == 4
    target = tmp_path / "intervals.json"
    before = sha256(store.read_bytes()).hexdigest()
    export(store, job, target)
    exported = json.loads(target.read_text(encoding="utf-8"))
    assert exported["result_sha256"] == original["result_sha256"]
    assert exported["verification"]["bayesian_band_holdout"] == archived
    assert sha256(store.read_bytes()).hexdigest() == before
