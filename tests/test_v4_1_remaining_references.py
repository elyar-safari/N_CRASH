"""Bounded regression fixtures for the new verification references."""

import pytest

mp = pytest.importorskip("mpmath")
pytest.importorskip("PyInstaller")

from scripts.audit_v4_1_remaining_direct import distribution_controls, pacf_controls, ridge_controls
from scripts.audit_v4_1_remaining_estimators import bayesian_contract, calibration_controls, ensemble_controls
from scripts.audit_v4_1_remaining_search import nested_optuna, symbolic_scope


def test_fixed_location_objectives_and_archived_parameter_rejection():
    with mp.workdps(75):
        evidence = distribution_controls()
    assert len(evidence) == 4
    assert all(item["modified_parameter_digest_rejected"] for item in evidence)


def test_pacf_and_archived_ridge_controls(tmp_path):
    with mp.workdps(75):
        pacf = pacf_controls()
        ridge = ridge_controls(tmp_path)
    assert pacf[0]["constant_unavailable"] and all(item["lags"] == 10 for item in pacf[1:])
    assert len(ridge["checks"]) == 8 and ridge["betting_arms_unavailable"]


def test_discrete_and_nested_search_objectives_and_stopping():
    pytest.importorskip("optuna")
    symbolic = symbolic_scope()
    nested = nested_optuna()
    assert len(symbolic["controllers"]) == 3 and symbolic["expired_budget_rejected"]
    assert nested["completed_trials"] > 3 and nested["deadline_and_cancellation"]


def test_calibration_fallback_and_bayesian_contract():
    with mp.workdps(75):
        calibration = calibration_controls()
        bayesian = bayesian_contract()
    assert all(calibration["fallback_checks"].values())
    assert bayesian["finite_native_score_trace"] > 1


def test_ensemble_weighting_matches_archived_tree_predictions():
    evidence = ensemble_controls()
    assert all(item["trees"] == 48 for item in evidence.values())
    assert evidence["Phase 2 balanced Extra Trees"]["pairwise_auc"] > .5
