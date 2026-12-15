from contextlib import closing
from copy import deepcopy
from hashlib import sha256

import numpy as np
import pytest

from n_crash import experiments, registry_eval, v4_verification
from n_crash.datasets import load_dataset
from n_crash.leakage import canonical
from n_crash.linear_fit_references import huber_objective, ridge_references
from n_crash.model_provenance import state_digest
from n_crash.registry_history import groups
from n_crash.storage import connect
from tests.test_final_formula_integration import execute
from tests.test_v4_registry_evaluation import frozen_registry_fixture


def test_ridge_first_order_conditions_on_rank_deficient_design():
    inputs = np.linspace(-2., 2., 97)
    design = np.column_stack((inputs, inputs, np.zeros(len(inputs))))
    target = 4. + 3 * inputs
    slope = (3 * (inputs @ inputs)) / (2 * (inputs @ inputs) + 1.)
    checks = ridge_references(design, target, np.array([slope, slope, 0.]), 4.)
    assert all(row["passed"] for row in checks)
    assert checks[0]["augmented_design_condition"] > 1
    assert not all(row["passed"] for row in ridge_references(design, target, np.array([2., 1., 0.]), 4.))


def test_huber_scalar_gradient_and_boundary_against_finite_differences():
    design = [[1.5, -.5], [0., 1.], [-1., -1.5], [0., 0.]]
    target = [1.8, 4.5, -2., 2.35]
    # The final error is at epsilon times scale.
    state = np.array([.5, .8, 1., 1.])
    epsilon, alpha = 1.35, .0001

    def evaluate(vector):
        return huber_objective(design, target, vector[:2], *vector[2:], epsilon, alpha)

    objective, analytical = evaluate(state)
    assert objective > 0
    h = 2e-6
    numerical = [(evaluate(state + step)[0] - evaluate(state - step)[0]) / (2 * h)
                 for step in np.eye(len(state)) * h]
    assert analytical == pytest.approx(numerical, abs=2e-6, rel=2e-6)


@pytest.mark.parametrize("name", ["Huber regression", "Polynomial regression"])
def test_frozen_registry_optimizer_math_preserves_archived_result(tmp_path, name):
    capture, research, manifest, *_ = frozen_registry_fixture(tmp_path)
    digest = sha256(capture.read_bytes()).hexdigest()
    frozen = load_dataset(research, manifest["id"])
    config = registry_eval.Configuration((("model:" + name, "1"),), evaluation_version=registry_eval.WINDOW_VERSION,
                                        feature_groups=("multipliers", "calendar", "round"))
    identifier, archive = execute(research, registry_eval.METHOD, manifest, config)
    verified = v4_verification.verify(research, identifier)
    assert verified["passed"], [item for item in verified["references"] if not item["passed"]]
    assert verified["checks"]["exclusive_observation_cutoff"]
    checks = verified["references"]
    assert any("frozen optimizer settings and transformed fit inputs" in item["check"] for item in checks)
    if name.startswith("Huber"):
        evidence = next(item for item in checks if "fitted_objective" in item)
        assert evidence["fitted_objective"] < evidence["starting_objective"]
        assert evidence["projected_gradient_maximum"] >= 0
    else:
        evidence = next(item for item in checks if "augmented_design_condition" in item)
        assert evidence["augmented_design_condition"] >= 1
    assert experiments.read(research, identifier)["result_sha256"] == archive["result_sha256"]
    assert load_dataset(research, manifest["id"]) == frozen and sha256(capture.read_bytes()).hexdigest() == digest


@pytest.mark.parametrize("name", ["Huber regression", "Polynomial regression"])
def test_registry_optimizer_rejects_resealed_calculation_with_matching_replay(tmp_path, monkeypatch, name):
    _, research, manifest, *_ = frozen_registry_fixture(tmp_path)
    config = registry_eval.Configuration((("model:" + name, "1"),), evaluation_version=registry_eval.WINDOW_VERSION,
                                        feature_groups=("multipliers", "calendar", "round"))
    identifier, archive = execute(research, registry_eval.METHOD, manifest, config)
    changed = deepcopy(archive)
    row, = groups(changed)["multiplier"]["candidates"]
    convergence, params = row["convergence"], row["parameters"]
    if name.startswith("Huber"):
        # Scale affects the objective and gradient while leaving the saved point predictions intact.
        params["scale"] *= 1_000_000.
        row["parameter_sha256"] = state_digest(params)
        convergence["optimization"]["stopping"]["state_sha256"] = state_digest(params)
    else:
        # This retains a self-consistent optimizer envelope and all of the saved predictions.
        convergence["optimization"]["settings"]["effective"]["alpha"] = 5.
    result = changed["result"]
    with closing(connect(research)) as db, db:
        created, = db.execute("SELECT created FROM v4_experiment_results WHERE experiment=?", (identifier,)).fetchone()
        db.execute("DROP TRIGGER v4_results_no_update")
        db.execute("UPDATE v4_experiment_results SET payload=?,digest=? WHERE experiment=?",
                   (canonical(result), state_digest([created, result]), identifier))
    real_calculate = v4_verification.calculate

    def matching_replay(*args, **kwargs):
        replay = real_calculate(*args, **kwargs)
        replay["calculation"] = result["calculation"]
        return replay

    monkeypatch.setattr(v4_verification, "calculate", matching_replay)
    outcome = v4_verification.verify(research, identifier)
    assert outcome["checks"]["reproduced_calculation"]
    assert not outcome["passed"]
    assert any(item["check"].startswith("Huber" if name.startswith("Huber") else "Polynomial")
               and not item["passed"] for item in outcome["references"])
