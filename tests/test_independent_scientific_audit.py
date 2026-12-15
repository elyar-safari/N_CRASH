from dataclasses import replace

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("sklearn")

from n_crash import phase2, research_models
from n_crash.fairness import verify_reveal
from n_crash.leakage import audit_training
from n_crash.phase2_statistics import conformal_report
from n_crash.research_data import FEATURES, Round, make_features, split_indices, utc_text
from n_crash.sequence_models import fit_transform_features
from scripts.audit_feature_cutoffs import mismatches


@pytest.fixture
def observations():
    rng = np.random.default_rng(717)
    return [
        Round(str(i), i * 9_000_000, i * 9_000_000 + 1_000_000,
              i * 9_000_000 + 1_000_000 + (8_000_000 if i % 31 == 0 else i % 17),
              float(1 + value), 1 + (i >= 303))
        for i, value in enumerate(rng.exponential(1.5, 500))
    ]


def inspect(rounds, times, partitions, matrix=None, *, names=FEATURES, dependencies=research_models.FITTING):
    return audit_training(rounds, times, partitions, feature_names=names, allowed_features=FEATURES,
                          fit_dependencies=dependencies, matrix=matrix, threshold=2.)


def test_full_cutoff_replay_detects_unsampled_label_leakage(observations):
    rounds = observations
    matrix, times = make_features(rounds, 2.)
    partitions, _ = split_indices(rounds)
    assert inspect(rounds, times, partitions, matrix)["passed"]
    assert list(mismatches(rounds, matrix, times, 2.)) == []
    for part in partitions.values():
        for index in (part[0], part[1]):
            contaminated = matrix.copy()
            # Put the actual outcome plus a sentinel in a registered lag column.
            contaminated[index, 0] = 100 + (rounds[index].multiplier >= 2.)
            result = inspect(rounds, times, partitions, contaminated)
            assert not result["passed"]
            assert result["issues"] == [
                f"Registered features could not be reproduced at chronological row {index + 1}."
            ]
            assert list(mismatches(rounds, contaminated, times, 2.)) == [(index, [0], False)]


def test_impossible_metadata_and_exact_boundary_are_rejected(observations):
    rounds = observations.copy()
    # Make one train outcome arrive exactly at the first validation cutoff.
    first_validation = int(.55 * len(rounds))
    last_train = first_validation - 1
    rounds[last_train] = replace(rounds[last_train], available=rounds[first_validation].start)
    partitions, purged = split_indices(rounds)
    matrix, times = make_features(rounds, 2.)
    assert purged["train"] >= 1 and last_train not in partitions["train"]
    assert times[first_validation] < rounds[first_validation].start
    assert inspect(rounds, times, partitions, matrix)["passed"]
    assert list(mismatches(rounds, matrix, times, 2.)) == []
    unsafe = dict(partitions, train=[*partitions["train"], last_train])
    assert any("unavailable at the start" in issue for issue in inspect(rounds, times, unsafe)["issues"])
    equal_receipts = times.copy()
    equal_receipts[first_validation] = rounds[first_validation].start
    assert not inspect(rounds, equal_receipts, partitions)["passed"]
    assert not inspect(rounds, times, partitions, names=[*FEATURES, "post_crash_target"])["passed"]
    assert not inspect(rounds, times, partitions, dependencies=dict(research_models.FITTING, model=["holdout"]))["passed"]
    duplicate = rounds.copy()
    duplicate[2] = replace(duplicate[2], identifier=duplicate[1].identifier)
    assert not inspect(duplicate, times, partitions)["passed"]
    overlap = dict(partitions, validation=[partitions["train"][-1], *partitions["validation"]])
    assert not inspect(rounds, times, overlap)["passed"]
    bad_clock = rounds.copy()
    bad_clock[2] = replace(bad_clock[2], crash=bad_clock[3].start)
    assert any("boundaries overlap" in issue for issue in inspect(bad_clock, times, partitions)["issues"])


def test_holdout_poisoning_preserves_fits_selection_and_calibration(observations, monkeypatch):
    rounds = observations
    partitions, _ = split_indices(rounds)
    train, _, calibration, holdout = [np.array(part) for part in partitions.values()]
    original_make = make_features
    changed = [replace(row, multiplier=(1.05 if row.multiplier >= 2. else 900.))
               if i >= holdout[0] else row for i, row in enumerate(rounds)]
    original_matrix, _ = original_make(rounds, 2.)
    fit_calls = []

    def poisoned_features(values, threshold):
        matrix, times = original_make(values, threshold)
        matrix[holdout[1::3], 1:5] = np.nan
        matrix[holdout[2::3], 2] = 1.e6
        return matrix, times

    # Deliberately bypass the provenance gate here to stress fitter isolation
    # with impossible evaluation covariates. The preceding tests exercise the gate.
    monkeypatch.setattr(research_models, "audit_training", lambda *a, **kw: {"passed": True})
    monkeypatch.setattr(phase2, "audit_training", lambda *a, **kw: {"passed": True})
    original_logistic = research_models.LogisticRegression
    original_isotonic = research_models.IsotonicRegression

    class AuditedLogistic(original_logistic):
        def fit(self, x, y, *args, **kwargs):
            fit_calls.append(("logit", x.copy(), y.copy()))
            return super().fit(x, y, *args, **kwargs)

    class AuditedIsotonic(original_isotonic):
        def fit(self, x, y, *args, **kwargs):
            fit_calls.append(("isotonic", x.copy(), y.copy()))
            return super().fit(x, y, *args, **kwargs)

    monkeypatch.setattr(research_models, "LogisticRegression", AuditedLogistic)
    monkeypatch.setattr(research_models, "IsotonicRegression", AuditedIsotonic)
    original = research_models.benchmark(rounds, 2.)
    original_calls = fit_calls.copy()
    assert any(kind == "isotonic" for kind, _, _ in original_calls)
    fit_calls.clear()
    monkeypatch.setattr(research_models, "make_features", poisoned_features)
    shifted = research_models.benchmark(changed, 2.)
    assert original["selected_on_validation"] == shifted["selected_on_validation"]
    assert original["models"]["Logistic regression"]["holdout"] != shifted["models"]["Logistic regression"]["holdout"]
    assert len(fit_calls) == len(original_calls)
    for before, after in zip(original_calls, fit_calls):
        assert before[0] == after[0]
        np.testing.assert_allclose(before[1], after[1], rtol=0, atol=1e-12)
        np.testing.assert_array_equal(before[2], after[2])

    poisoned_matrix, _ = poisoned_features(changed, 2.)
    np.testing.assert_array_equal(fit_transform_features(original_matrix, train)[:holdout[0]],
                                  fit_transform_features(poisoned_matrix, train)[:holdout[0]])
    monkeypatch.setattr(phase2, "save_run", lambda path, result, configuration, version: result)
    monkeypatch.setattr(phase2, "load_rounds", lambda *a, **kw: (rounds, {}))
    cutoff = utc_text(max(row.available for row in rounds) + 1)
    first = phase2.run_phase2(None, cutoff=cutoff, trials=3)
    monkeypatch.setattr(phase2, "load_rounds", lambda *a, **kw: (changed, {}))
    monkeypatch.setattr(phase2, "make_features", poisoned_features)
    second = phase2.run_phase2(None, cutoff=cutoff, trials=3)
    assert first["status"] == second["status"] == "completed"
    for key in ("artifact_sha256", "artifact", "model_id", "baseline_probability", "optimization", "feature_study"):
        assert first[key] == second[key], key
    assert first["metrics"]["holdout"] != second["metrics"]["holdout"]
    assert "adversarial" in second  # This separate domain classifier intentionally trains on holdout covariates.
    logs = lambda rows: np.log([row.multiplier for row in rows])
    first_ci = conformal_report(logs(rounds), train, calibration, holdout, 42)
    second_ci = conformal_report(logs(changed), train, calibration, holdout, 42)
    assert first_ci["holdout"]["90"]["residual_quantile_log"] == second_ci["holdout"]["90"]["residual_quantile_log"]
    assert first_ci["holdout"]["90"]["coverage"] != second_ci["holdout"]["90"]["coverage"]


@pytest.mark.parametrize("commitment,revealed,key", [
    ("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", "abc", None),
    ("b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7", "Hi There", "\x0b" * 20),
    ("5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843", "what do ya want for nothing?", "Jefe"),
])
def test_published_sha_and_hmac_vectors(commitment, revealed, key):
    assert verify_reveal(commitment, revealed, key=key)["matched"]
    assert not verify_reveal(commitment, revealed + "!", key=key)["matched"]
