from contextlib import closing
from copy import deepcopy
from hashlib import sha256
from math import log, sqrt

import numpy as np
import pytest

from n_crash import experiments, v4_verification
from n_crash.datasets import create_dataset, load_dataset
from n_crash.leakage import canonical
from n_crash.model_provenance import state_digest
from n_crash.sequence_references import chronological_change_references, levinson_durbin, pacf_references
from n_crash.statistical_references import randomness_diagnostics_references
from n_crash.storage import connect
from n_crash.v4_diagnostics import chronological_diagnostics
from n_crash.v4_math import compute
from tests.test_registry_calendar import calendar_fixture
from tests.test_v4_numerical_references import archived_job


def shift_cohort(tmp_path):
    capture, research, _ = calendar_fixture(tmp_path, multiplier_at=lambda index: 1. if index < 40 else 2.)
    manifest = create_dataset(capture, research, "2025-06-02T06:00:00+00:00")
    return capture, research, manifest["id"]


def test_levinson_durbin_matches_ar1_and_two_lag_hand_solution():
    assert levinson_durbin([.5**lag for lag in range(1, 11)]) == pytest.approx([.5] + [0.] * 9)
    assert levinson_durbin([.5, .1]) == pytest.approx([.5, -.2])


def test_immutable_shift_archive_verifies_pacf_and_cusum(tmp_path):
    capture, research, dataset = shift_cohort(tmp_path)
    capture_hash = sha256(capture.read_bytes()).hexdigest()
    frozen = load_dataset(research, dataset)
    job, original = archived_job(research, "randomness", dataset)
    checked = v4_verification.verify(research, job)
    assert checked["passed"] and checked["checks"]["archived_pacf"] and checked["checks"]["archived_change_point"]
    diagnostic = checked["randomness_diagnostic_checks"]
    samples = [item.multiplier for item in frozen[1]]
    left, count = samples.count(1.), len(samples)
    change = diagnostic["change_point"]
    assert change["candidate_index"] == left - 1
    assert change["scaled_score"] == pytest.approx(log(2.) * left * (count - left) / (count * sqrt(count)))
    assert change["global_permutation_p"] == 1 / 21 and change["exceedances"] == 0
    assert len(diagnostic["pacf"]["reference"]) == 10 and diagnostic["pacf"]["status"] == "available"
    assert v4_verification.receipt(research, job)["randomness_diagnostic_checks"] == diagnostic
    assert experiments.read(research, job)["result_sha256"] == original["result_sha256"]
    assert load_dataset(research, dataset) == frozen and sha256(capture.read_bytes()).hexdigest() == capture_hash


def test_constant_inputs_preserve_undefined_and_legacy_pacf():
    config = experiments.Configuration(draws=20)
    for value, n in ((1., 64), (2., 41), (3., 77)):
        values = (value,) * n
        findings = compute("randomness", values, draws=config.draws)["findings"]
        evidence, _, pacf, change = randomness_diagnostics_references(values, findings, config, lambda: None)
        assert evidence["pacf"]["status"] == evidence["change_point"]["status"] == "constant_cohort"
        assert all(row["passed"] for row in (*pacf, *change))
    logged = np.full(50, .1)
    evidence = pacf_references(logged, [None] * 10)[1]
    assert evidence["legacy_centering_residual"]  # An older binary64 mean leaves a uniform residual here.
    assert all(row["passed"] for row in pacf_references(logged, evidence["reference"])[2])


def test_seeded_cusum_replays_previous_shuffle_stream_and_interior_tail():
    values = (1., 2., 3., 4., 2.) * 8 + (2., 4., 6., 7., 4.)
    config = experiments.Configuration(seed=72, draws=20)
    findings = compute("randomness", values, seed=config.seed, draws=config.draws)["findings"]
    diagnostics, _, _, rows = randomness_diagnostics_references(values, findings, config, lambda: None)
    change = diagnostics["change_point"]
    assert change["candidate_index"] == 36 and change["exceedances"] == 6
    assert change["global_permutation_p"] == 7 / 21 and all(row["passed"] for row in rows)


def test_trimmed_chronological_cusum_verifies_score_and_rejects_shifted_boundary():
    values = (1.,) * 32 + (2.,) * 32
    report = chronological_diagnostics(values, 79, 20)["change_point"]
    rows = chronological_change_references(values, report, 79, 20, lambda: None)
    assert all(row["passed"] for row in rows)
    assert rows[0]["reference"] == 32 and rows[1]["reference"] == pytest.approx(4.)
    assert rows[-1]["reference"] == 1 / 80
    altered = {**report, "candidate_boundary_after_round": 31}
    assert [row["check"] for row in chronological_change_references(values, altered, 79, 20, lambda: None)
            if not row["passed"]] == ["Chronological CUSUM boundary after round"]
    assert chronological_change_references((1.,) * 64, None, 20, 10, lambda: None)[0]["passed"]


def test_resealed_sequence_diagnostics_fail_independently_of_ordinary_replay(tmp_path, monkeypatch):
    capture, research, dataset = shift_cohort(tmp_path)
    capture_hash = sha256(capture.read_bytes()).hexdigest()
    frozen = load_dataset(research, dataset)
    for field, expected_check in (("pacf", "Archived PACF lag 10"),
                                 ("boundary", "Archived CUSUM boundary index"),
                                 ("effect", "Archived CUSUM scaled score"),
                                 ("p", "Archived CUSUM permutation probability")):
        job, original = archived_job(research, "randomness", dataset)
        altered = deepcopy(original["result"])
        findings = altered["calculation"]["findings"]
        if field == "pacf":
            findings["pacf"][-1] += .25
        elif field == "boundary":
            findings["cusum_candidate_index"] -= 1
        else:
            findings["tests"]["CUSUM change point permutation"][field] = .75
        with closing(connect(research)) as db, db:
            saved, = db.execute("SELECT created FROM v4_experiment_results WHERE experiment=?", (job,)).fetchone()
            guard, = db.execute("SELECT sql FROM sqlite_schema WHERE name='v4_results_no_update'").fetchone()
            resealed = state_digest([saved, altered])
            db.execute("DROP TRIGGER v4_results_no_update")
            db.execute("UPDATE v4_experiment_results SET payload=?,digest=? WHERE experiment=?",
                       (canonical(altered), resealed, job))
            db.execute(guard)
        with monkeypatch.context() as patch:
            patch.setattr(v4_verification, "calculate", lambda *args, **kwargs: altered)
            checked = v4_verification.verify(research, job)
        assert checked["checks"]["reproduced_calculation"] and checked["checks"]["exclusive_observation_cutoff"]
        assert not checked["passed"] and not checked["checks"]["independent_references"]
        assert [row["check"] for row in checked["references"] if not row["passed"]] == [expected_check]
        assert checked["result_sha256"] == resealed
        stored = experiments.read(research, job)
        assert stored["experiment"]["state"] == "rejected" and stored["result"] == altered
    assert load_dataset(research, dataset) == frozen and sha256(capture.read_bytes()).hexdigest() == capture_hash
