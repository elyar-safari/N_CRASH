"""Optimizer settings and observed stopping evidence for archived research fits."""

from contextlib import contextmanager
import math
from sys import float_info
from threading import Lock, get_ident
import warnings

import numpy as np
from sklearn.exceptions import ConvergenceWarning

from .model_provenance import state_digest


SCHEMA = 1
LOGISTIC_SETTINGS = {"solver", "C", "max_iter", "tol", "fit_intercept", "class_weight", "dual", "random_state", "warm_start"}
HMM_SETTINGS = {"n_components", "n_features", "n_iter", "tol", "random_state", "implementation", "params", "init_params",
                "startprob_prior", "transmat_prior", "emissionprob_prior"}
ADAM_SETTINGS = {"lr", "betas", "eps", "weight_decay", "amsgrad", "maximize"}
LINEAR_SOLVERS = {
    "Ridge": {"alpha", "copy_X", "fit_intercept", "max_iter", "positive", "random_state", "solver", "tol"},
    "BayesianRidge": {"alpha_1", "alpha_2", "alpha_init", "compute_score", "copy_X", "fit_intercept",
                      "lambda_1", "lambda_2", "lambda_init", "max_iter", "tol", "verbose"},
    "HuberRegressor": {"alpha", "epsilon", "fit_intercept", "max_iter", "tol", "warm_start"},
    "QuantileRegressor": {"alpha", "fit_intercept", "quantile", "solver", "solver_options"},
}
_fit_warning_lock = Lock()


def receipt(kind, settings, stopping):
    return {"schema_version": SCHEMA, "kind": kind, "settings": settings, "stopping": stopping}


class OptimizerStopped(ValueError):
    def __init__(self, message, evidence):
        super().__init__(message)
        self.evidence = evidence


@contextmanager
def observe_convergence_warnings(*categories):
    """Collect native solver warnings from the fitting thread and re-emit them."""
    observed, forwarded = [], []
    fitting_thread = get_ident()
    categories = categories or (ConvergenceWarning,)
    try:
        with _fit_warning_lock, warnings.catch_warnings():
            show_warning = warnings.showwarning

            def capture(message, category, filename, lineno, file=None, line=None):
                if get_ident() == fitting_thread and issubclass(category, categories):
                    observed.append(str(message))
                    forwarded.append((message, category, filename, lineno))
                else:
                    show_warning(message, category, filename, lineno, file, line)

            warnings.showwarning = capture
            for category in categories:
                warnings.simplefilter("always", category)
            yield observed
    finally:
        for warning in forwarded:
            warnings.warn_explicit(*warning)


def fitted_optimizer(kind, settings, stopping, state):
    """Bind a versioned solver observation to the original parameter artifact."""
    return receipt(kind, settings, {**stopping, "objective_history_available": False,
                                    "state_sha256": state_digest(state) if state is not None else None})


def verify_calendar_optimizer(evidence, kind, state, training_count):
    try:
        settings, stopping = evidence["settings"], evidence["stopping"]
        count = settings["training_rows"]
        if (type(count) is not int or count < 1 or (training_count is not None and count != training_count)
                or evidence != fitted_optimizer(kind, settings, stopping, state)
                or settings["precision"] not in ("float32", "float64")
                or not isinstance(stopping["convergence_warnings"], list)
                or any(type(item) is not str for item in stopping["convergence_warnings"])):
            raise ValueError("Calendar optimizer evidence conflicts with the fitted archive.")
        if kind == "splines":
            transform = settings["transform"]
            valid = (transform["degree"] == 2 and transform["n_knots"] == 4 and not transform["include_bias"]
                     and settings["ridge"]["alpha"] == 10.
                     and settings["knots_sha256"] == state_digest(state["knots"])
                     and stopping["status"] in ("direct_solution", "completed_without_convergence_warning", "solver_warning"))
        elif kind == "gaussian-process":
            size = len(state["centers"])
            positions = np.linspace(0, count - 1, size, dtype=int).tolist()
            valid = (type(settings["subset_count"]) is int and settings["subset_count"] == size == min(count, 256)
                     and settings["subset_positions_sha256"] == state_digest(positions)
                     and settings["kernel"] == state["kernel"] and settings["optimizer"] is None
                     and stopping["status"] == "fixed_kernel_cholesky"
                     and math.isfinite(stopping["log_marginal_likelihood"]))
        else:
            positions = settings["subset_positions"]
            valid = (type(settings["maxiter"]) is int and settings["maxiter"] > 0 and settings["method"] == "bfgs"
                     and positions == sorted(set(positions)) and 60 <= len(positions) <= min(400, count)
                     and all(type(i) is int and 0 <= i < count for i in positions)
                     and stopping["status"] == "backend_converged" and stopping["warnflag"] == 0
                     and math.isfinite(stopping["log_likelihood"]))
        if not valid:
            raise ValueError("Calendar optimizer evidence conflicts with the fitted archive.")
    except (KeyError, TypeError, OverflowError) as error:
        raise ValueError("The calendar optimizer evidence is incomplete.") from error


def linear_formula_receipt(settings, diagnostics, solver, observed, history, state):
    estimator, effective = settings["estimator"], settings["effective"]
    iterations = diagnostics.get("iterations")
    limit = effective.get("max_iter")
    if estimator == "QuantileRegressor":
        limit = (effective["solver_options"] or {}).get("maxiter")
    reached = limit is not None and (iterations == limit or iterations == [limit])
    if estimator == "BayesianRidge":
        status = "iteration_limit" if reached else "coefficient_tolerance"
    elif estimator == "Ridge" and solver in ("cholesky", "svd") and not observed:
        status = "direct_solution"
    elif estimator == "QuantileRegressor" and any("\nStatus is 1:" in message for message in observed):
        status = "solver_reported_limit"
    elif observed:
        status = "solver_failed" if state is None else ("iteration_limit" if reached else "solver_warning")
    elif reached:
        status = "iteration_budget_reached"
    else:
        status = "completed_without_convergence_warning"
    stopping = {"status": status, "reported_solver": solver, "iterations": iterations,
                "iteration_budget": limit, "iteration_budget_reached": reached if iterations is not None else None,
                "convergence_warnings": observed,
                "objective_history_available": history is not None,
                "objective": "log_marginal_likelihood" if history is not None else None, "objective_history": history,
                "state_sha256": state_digest(state) if state is not None else None}
    if estimator == "BayesianRidge":
        stopping.update(noise_precision=diagnostics["noise_precision"],
                        coefficient_precision=diagnostics["coefficient_precision"])
    return receipt("formula_linear", settings, stopping)


def verify_linear_formula(evidence, kind, diagnostics, state, training_rows=None):
    """Check an archived receipt against its registered fit and frozen parameters."""
    estimator = {"bayes": "BayesianRidge", "adaptive-bayes": "BayesianRidge", "huber": "HuberRegressor",
                 "quantile": "QuantileRegressor"}.get(kind, "Ridge")
    error_message = "The linear formula optimizer receipt conflicts with the archived fit."
    try:
        settings, stopping = evidence["settings"], evidence["stopping"]
        effective, rows = settings["effective"], settings["training_rows"]
        solver, history = stopping["reported_solver"], stopping["objective_history"]
        iterations, observed = stopping["iterations"], stopping["convergence_warnings"]
        if (settings["estimator"] != estimator or diagnostics["estimator"] != estimator
                or set(effective) != LINEAR_SOLVERS[estimator]
                or type(rows) is not int or rows < 1 or (training_rows is not None and rows != training_rows)
                or settings["feature_count"] != len(state["coefficients"])
                or settings["response"] != state["response"]
                or settings["normalization"] != "median_center_population_std"
                or settings["precision"] not in ("float32", "float64")
                or not isinstance(observed, list) or any(type(message) is not str or not message for message in observed)
                or (solver is not None and (type(solver) is not str or not solver))
                or iterations != diagnostics.get("iterations")):
            raise ValueError(error_message)
        if estimator in ("BayesianRidge", "HuberRegressor"):
            limit = effective["max_iter"]
            if (type(limit) is not int or type(iterations) is not int or not 0 <= iterations <= limit
                    or not math.isfinite(effective["tol"]) or effective["tol"] < 0):
                raise ValueError(error_message)
        if estimator == "BayesianRidge":
            if (solver != "bayesian_evidence_maximization" or iterations < 1
                    or (history is not None) is not effective["compute_score"]
                    or (history is not None and (not isinstance(history, list) or len(history) != iterations + 1
                                                 or any(value is not None and not math.isfinite(value) for value in history)))
                    or any(not math.isfinite(diagnostics[key]) or diagnostics[key] <= 0
                           for key in ("noise_precision", "coefficient_precision"))):
                raise ValueError(error_message)
        elif history is not None:
            raise ValueError(error_message)
        if ((estimator == "HuberRegressor" and solver != "L-BFGS-B")
                or (estimator == "QuantileRegressor" and
                    (solver != effective["solver"] or type(iterations) is not int or iterations < 0))
                or (estimator == "Ridge" and (effective["solver"] != "auto" and effective["solver"] != solver
                    or (solver in ("cholesky", "svd") and iterations is not None)
                    or (iterations is not None and (not isinstance(iterations, list) or len(iterations) != 1
                                                    or type(iterations[0]) is not int or iterations[0] < 0))))):
            raise ValueError(error_message)
        if evidence != linear_formula_receipt(settings, diagnostics, solver, observed, history, state):
            raise ValueError(error_message)
    except (KeyError, TypeError, OverflowError) as error:
        raise ValueError("The linear formula optimizer receipt is incomplete.") from error


def conditional_arima_settings(period, max_evaluations):
    return {"solver": "scipy.optimize.least_squares", "method": "trf", "jac": "2-point", "loss": "linear",
            "ftol": 1e-8, "xtol": 1e-8, "gtol": 1e-8, "x_scale": 1., "f_scale": 1.,
            "initial": [0.] * (3 if period else 2), "bounds": [-.95, .95], "max_nfev": max_evaluations,
            "precision": "float64", "seasonal_period": period, "maximum_training_windows": 768, "history_width": 32}


def arima_stopping(settings, observed):
    reasons = {-1: "invalid_solver_input", 0: "evaluation_limit", 1: "gradient_tolerance",
               2: "cost_tolerance", 3: "parameter_tolerance", 4: "cost_and_parameter_tolerance"}
    code = observed["solver_status"]
    evaluations = observed["evaluations"]
    windows = observed["training_windows"]
    if (type(code) is not int or code not in reasons or type(evaluations) is not int
            or not 1 <= evaluations <= settings["max_nfev"] or (code == 0 and evaluations != settings["max_nfev"])
            or type(windows) is not int or not 24 <= windows <= settings["maximum_training_windows"]
            or any(not math.isfinite(observed[key]) or observed[key] < 0
                   for key in ("initial_cost", "final_cost", "optimality"))
            or observed["final_cost"] > observed["initial_cost"] + 1e-12 * max(1., observed["initial_cost"])):
        raise ValueError("Invalid conditional ARIMA optimizer observations.")
    return {**observed, "status": reasons[code], "converged": code > 0, "objective_history_available": False}


def verify_arima(evidence, period, coefficients):
    try:
        settings, stopping = evidence["settings"], evidence["stopping"]
        budget = settings["max_nfev"]
        expected = conditional_arima_settings(period, budget)
        if inputs := settings.get("transformed_fit_inputs"):
            count = stopping["training_windows"]
            shapes = {"conditional_windows": [count, expected["history_width"] + 1],
                      "source_rows": [count], "first_finite_positions": [count]}
            if set(inputs) != set(shapes) or any(inputs[name]["shape"] != shape for name, shape in shapes.items()):
                raise ValueError("The conditional ARIMA receipt conflicts with the fitted windows.")
            expected["transformed_fit_inputs"] = inputs
        if (type(budget) is not int or budget < 1 or settings != expected
                or evidence != receipt("conditional_arima", settings, arima_stopping(settings, stopping))
                or not stopping["converged"] or len(coefficients) != len(settings["initial"])
                or stopping["final_coefficients"] != list(coefficients)
                or any(not -.95 <= value <= .95 for value in coefficients)):
            raise ValueError("The conditional ARIMA receipt conflicts with the archived fit.")
    except (KeyError, TypeError) as error:
        raise ValueError("The conditional ARIMA receipt is incomplete.") from error


def logistic_stopping(settings, iterations, warnings):
    limit = settings["max_iter"]
    if (type(limit) is not int or limit < 0 or not isinstance(iterations, list) or not iterations
            or any(type(value) is not int or not 0 <= value <= limit for value in iterations)
            or (warnings is not None and (not isinstance(warnings, list) or any(type(text) is not str for text in warnings)))):
        raise ValueError("Invalid archived logistic solver observations.")
    reached = any(value == limit for value in iterations)
    status = "iteration_limit" if reached else "completed_without_convergence_warning"
    if not reached:
        if warnings is None:
            status = "warning_capture_unavailable"
        elif warnings:
            status = "solver_warning"
    return {"status": status, "iterations": iterations, "iteration_limit_reached": reached,
            "convergence_warnings": warnings}


def verify_probability_calibration(evidence, parameters):
    try:
        settings, stopping = evidence["settings"], evidence["stopping"]
        rows, positives = settings["training_rows"], settings["positive_rows"]
        if (type(rows) is not int or rows < 1 or type(positives) is not int or not 0 <= positives <= rows
                or not math.isfinite(settings["event_threshold"]) or settings["event_threshold"] <= 1
                or len(parameters) != 2 or any(not math.isfinite(value) for value in parameters)):
            raise ValueError("Invalid calibration fit settings or parameters.")
        if settings["solver"] == "lbfgs":
            expected = logistic_stopping(settings["effective"], stopping["iterations"], stopping["convergence_warnings"])
            if (not 0 < positives < rows or settings["effective"]["solver"] != "lbfgs"
                    or settings["effective"]["C"] != 1.):
                raise ValueError("Calibration settings conflict with the binary logistic fit.")
        else:
            prior = (positives + 1) / (rows + 2)
            reason = "single_class" if positives in (0, rows) else "constant_log_points"
            expected = {"status": reason, "iterations": None}
            if settings["solver"] != "laplace_smoothed_rate" or list(parameters) != [math.log(prior / (1 - prior)), 0.]:
                raise ValueError("Calibration parameters conflict with the smoothed rate.")
        if evidence != fitted_optimizer("formula_probability_calibration", settings, expected, parameters):
            raise ValueError("The calibration receipt conflicts with the fitted parameters.")
    except (KeyError, TypeError, OverflowError) as error:
        raise ValueError("The calibration optimizer evidence is incomplete.") from error


def hmm_stopping(settings, iterations, history):
    limit, tolerance = settings["n_iter"], settings["tol"]
    if (type(iterations) is not int or type(limit) is not int or not 0 < iterations <= limit
            or not math.isfinite(tolerance) or tolerance <= 0 or not isinstance(history, list)
            or len(history) != iterations or any(value is not None and not math.isfinite(value) for value in history)):
        raise ValueError("Invalid archived Hidden Markov objective history.")
    reached = iterations == limit
    complete = all(value is not None for value in history)
    improvement = history[-1] - history[-2] if len(history) >= 2 and complete else None
    decreased = improvement is not None and improvement < -math.sqrt(float_info.epsilon)
    tolerance_met = improvement is not None and not decreased and improvement < tolerance
    if not complete:
        status = "nonfinite_objective"
    elif decreased:
        status = "objective_decrease"
    elif reached:
        status = "iteration_limit"
    elif tolerance_met:
        status = "tolerance_met"
    else:
        status = "stopping_reason_unreported"
    return {"status": status, "objective": "monitor_log_likelihood", "iterations": iterations, "log_likelihood": history,
            "final_improvement": improvement, "iteration_limit_reached": reached, "tolerance_met": tolerance_met}


def neural_stopping(settings, losses, rows, updates):
    epochs, batch = settings["epoch_limit"], settings["batch_size"]
    if (type(epochs) is not int or epochs < 1 or type(batch) is not int or batch < 1
            or type(rows) is not int or rows < 1 or type(updates) is not int or updates != epochs * ((rows + batch - 1) // batch)
            or not isinstance(losses, list) or len(losses) != epochs
            or any(not math.isfinite(value) or value < 0 for value in losses)):
        raise ValueError("Invalid archived neural optimization counts or losses.")
    return {"status": "fixed_epoch_budget", "epochs_completed": len(losses), "optimizer_steps": updates,
            "training_rows": rows, "epoch_losses": losses, "convergence_tested": False}


def tree_stopping(budget, rounds, best_iteration, early_stopping_configured, history):
    if (type(budget) is not int or type(rounds) is not int or not 1 <= rounds <= budget
            or (best_iteration is not None and (type(best_iteration) is not int or best_iteration < 0))
            or type(early_stopping_configured) is not bool or not isinstance(history, dict)
            or any(not isinstance(metrics, dict) or any(
                       not isinstance(values, list) or any(not math.isfinite(value) for value in values)
                       for values in metrics.values()) for metrics in history.values())):
        raise ValueError("Invalid archived tree training observations.")
    status = "fixed_round_budget" if rounds == budget else "backend_stopped_before_budget"
    if rounds < budget and early_stopping_configured and best_iteration is not None:
        status = "backend_reported_early_stop"
    return {"status": status, "rounds_completed": rounds, "backend_best_iteration": best_iteration,
            "early_stopping_configured": early_stopping_configured, "objective_history": history,
            "objective_history_available": bool(history)}


def model_optimization(kind, state, sequence_settings, training_rows):
    if not isinstance(state, dict):
        raise ValueError("The archived optimization model state is malformed.")
    evidence = state.get("optimization")
    if evidence is None:
        if kind == "logistic":
            available = {key: state[key] for key in ("solver", "c", "iteration_limit", "tolerance", "iterations") if key in state}
        elif kind == "hmm":
            available = {key: state[key] for key in ("seed", "segment_lengths", "convergence") if key in state}
        elif kind == "neural":
            settings = {key: sequence_settings[key] for key in ("epochs", "batch", "learning_rate") if key in sequence_settings}
            available = {"training": state["training"]} if state.get("training") else {}
            if settings:
                available["benchmark_settings"] = settings
        else:
            available = {"format": state["format"]} if "format" in state else {}
            if isinstance(state.get("trees"), list):
                available["stored_tree_count"] = len(state["trees"])
        return {"status": "legacy_partial" if available else "unavailable", "recorded": available}

    try:
        if not isinstance(evidence, dict) or evidence["schema_version"] != SCHEMA or evidence["kind"] != kind:
            raise ValueError("The archived optimization receipt version or family is incompatible.")
        settings, observed = evidence["settings"], evidence["stopping"]
        if not isinstance(settings, dict) or not isinstance(observed, dict):
            raise ValueError("The archived optimization settings or stopping evidence is malformed.")
        if kind == "logistic":
            expected = logistic_stopping(settings, state["iterations"], observed["convergence_warnings"])
            matches = LOGISTIC_SETTINGS <= settings.keys() and all(settings[key] == state[old] for key, old in (
                ("solver", "solver"), ("C", "c"), ("max_iter", "iteration_limit"), ("tol", "tolerance")))
        elif kind == "hmm":
            history = state["convergence"]
            expected = hmm_stopping(settings, history["iterations"], history["log_likelihood"])
            matches = (HMM_SETTINGS <= settings.keys() and settings["n_iter"] == history["iteration_limit"]
                       and settings["tol"] == history["tolerance"]
                       and settings["random_state"] == state["seed"] and sum(state["segment_lengths"]) == training_rows)
        elif kind == "neural":
            training = state["training"]
            expected = neural_stopping(settings, training["epoch_losses"], observed["training_rows"], observed["optimizer_steps"])
            parameters = settings["parameters"]
            matches = (isinstance(parameters, dict) and ADAM_SETTINGS <= parameters.keys()
                       and len(parameters["betas"]) == 2 and all(0 <= beta < 1 for beta in parameters["betas"])
                       and math.isfinite(parameters["eps"]) and parameters["eps"] > 0.
                       and math.isfinite(parameters["weight_decay"]) and parameters["weight_decay"] >= 0.
                       and settings["optimizer"] == training["optimizer"] and settings["objective"] == "BCEWithLogitsLoss"
                       and settings["objective_reduction"] == "mean" and settings["learning_rate_schedule"] == "constant"
                       and settings["shuffle"] == "numpy.default_rng.permutation"
                       and settings["seed"] == training["seed"] and settings["device"] == training["device"]
                       and settings["epoch_limit"] == sequence_settings["epochs"] and settings["batch_size"] == sequence_settings["batch"]
                       and parameters["lr"] == sequence_settings["learning_rate"] and observed["training_rows"] == training_rows)
        else:
            provider = settings["provider"]
            expected = tree_stopping(settings["requested_rounds"], observed["rounds_completed"],
                                     observed["backend_best_iteration"], observed["early_stopping_configured"],
                                     observed["objective_history"])
            formats = {"CatBoost": "catboost-cbm", "LightGBM": "lightgbm-text", "XGBoost": "xgboost-ubj"}
            matches = (bool(settings["effective"]) and settings["training_rows"] == training_rows and
                       (formats[provider] == state["format"] if provider in formats else
                        provider in ("RandomForestClassifier", "ExtraTreesClassifier") and
                        len(state["trees"]) == observed["rounds_completed"]))
            if provider == "LightGBM":
                matches = matches and state["state"].count("\nTree=") == observed["rounds_completed"]
        if not matches or observed != expected:
            raise ValueError("The archived optimizer stopping evidence conflicts with the recorded fit.")
    except (KeyError, TypeError, OverflowError) as error:
        raise ValueError("The archived optimizer evidence is incomplete.") from error
    return {"status": "verified", **evidence}
