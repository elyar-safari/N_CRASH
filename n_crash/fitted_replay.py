"""Restore registered and symbolic fitted point kernels from immutable archives."""

from contextlib import closing
from dataclasses import dataclass
from functools import partial
from math import log

import numpy as np
from scipy.spatial.distance import cdist

from .adaptive_time import TIME_LIBRARY, local_level, switching_predictions
from .bayesian_predictive import BAYESIAN_KINDS, Posterior, restore_posterior, verify_holdout
from .datasets import research_cutoff
from .formula_expression import SYMBOLIC_VERSION, archived_symbolic_tree
from .formula_lab import impute, point_outputs, supported_indices
from .formula_library import (Fitted, LIBRARY, WINDOW, arima_predict, hmm_predictions, requires_history,
                              rolling_predictions, states, streak_bucket, symbolic_prediction)
from .formula_reference import spline_reference
from .formula_registry import definitions
from .model_provenance import state_digest
from .optimizer_evidence import (fitted_optimizer, hmm_stopping, receipt, verify_arima, verify_calendar_optimizer,
                                 verify_linear_formula, verify_probability_calibration)
from .research import ADAPTIVE_VERSION, CATALOG_VERSION, FORMULA_VERSION, decode_run
from .storage import connect


MODELS = {f"model:{method.name}": method for method in (*LIBRARY, *TIME_LIBRARY)}
LINEAR = {"linear", "polynomial", "exponential", "power", "quantile", "ar", "bayes", "huber",
          "calendar-polynomial", "adaptive-linear", "adaptive-bayes", "recent-fit"}
EXP_RESPONSE = {"exponential", "power", "ar", "calendar-polynomial", "adaptive-linear", "recent-fit"}


def present_number(value):
    if type(value) not in (float, int) or not np.isfinite(value):
        raise ValueError("The archived fitted state requires a finite number.")
    return float(value)


def numeric_vector(value, size):
    if not isinstance(value, (list, tuple)) or len(value) != size:
        raise ValueError("The archived fitted state has incompatible dimensions.")
    return np.array([present_number(item) for item in value])


def nullable_medians(state, key):
    medians = state[key]
    if not isinstance(medians, (list, tuple)) or len(medians) != 4:
        raise ValueError("The archived fitted state has incompatible dimensions.")
    return np.array([np.nan if value is None else present_number(value) for value in medians])


def probability_rows(value, height, width):
    if not isinstance(value, list) or len(value) != height:
        raise ValueError("The archived probabilities have incompatible dimensions.")
    rows = np.array([numeric_vector(row, width) for row in value])
    if np.any(rows < 0.) or np.any(rows > 1.) or not np.allclose(rows.sum(axis=1), 1., rtol=0., atol=1e-8):
        raise ValueError("The archived probability rows must each sum to one.")
    return rows


def affine_kernel(method, state, positions):
    kind = method.kind
    names = list(method.features)
    if kind == "polynomial":
        names.extend(("lag_1²", "lag_1³"))
    elif kind == "exponential":
        names = ["exp(lag_1)"]
    elif kind == "calendar-polynomial":
        names.extend(("(local_clock_seconds / 86400)²", "(local_clock_seconds / 86400)³"))
    exponential = kind in EXP_RESPONSE
    if state["variables"] != names or state["response"] != ("log" if exponential else "raw"):
        raise ValueError("The archived affine feature transforms are incompatible with the registered method.")
    intercept = present_number(state["intercept"])
    coefficients = numeric_vector(state["coefficients"], len(names))
    if kind == "recent-fit" and state["modulation_limit"] != .5:
        raise ValueError("The archived clock modulation is incompatible with this method.")

    def evaluate(matrix, _):
        values = matrix[:, positions]
        if kind == "polynomial":
            values = np.column_stack((values, values**2, values**3))
        elif kind == "exponential":
            values = np.exp(values)
        elif kind == "calendar-polynomial":
            clock = values[:, 0] / 86400
            values = np.column_stack((values, clock**2, clock**3))
        points = intercept + values @ coefficients
        if kind == "recent-fit":
            points += np.clip(values[:, -1], -.5, .5) * (values[:, :4] @ coefficients[:4])
        return np.exp(points) if exponential else points

    return evaluate


def state_kernel(method, state, columns):
    kind = method.kind
    positions = [columns.index(name) for name in method.features]
    if kind in LINEAR:
        return affine_kernel(method, state, positions), None
    if kind == "direct" and state["window"] == 8:
        return lambda matrix, _: matrix[:, positions[0]], lambda matrix, _: np.isfinite(matrix[:, positions[0]])
    if kind == "arima" and tuple(state["order"]) == method.settings:
        period = method.settings[-1]
        parameters = numeric_vector(state["coefficients"], 3 if period else 2)
        if np.any(np.abs(parameters) > .95):
            raise ValueError("The archived coefficients exceed the fitted ARIMA bounds.")
        return lambda _, history: arima_predict(history, parameters, period), requires_history(max(12, period + 4))
    if kind == "robust-rolling":
        operation, window, minimum, _ = method.settings
        if state["window"] != window or state["min_history"] != minimum:
            raise ValueError("The archived rolling window differs from the registered method.")
        return lambda _, history: rolling_predictions(history, operation, window, minimum), requires_history(minimum)
    if kind in ("markov", "streak-median"):
        if kind == "markov" and state["buckets"] != [2, 5, 10]:
            raise ValueError("The archived outcome buckets differ from the registered method.")
        medians = nullable_medians(state, "conditional_medians" if kind == "markov" else "group_medians")
        groups = (lambda history: states(history[:, -1])) if kind == "markov" else streak_bucket
        return (lambda _, history: medians[groups(history)],
                lambda _, history: np.isfinite(history[:, -1]) & np.isfinite(medians[groups(history)]))
    if kind == "hmm" and state["buckets"] == [2, 5, 10]:
        initial = probability_rows([state["starting"]], 1, 2)[0]
        transition = probability_rows(state["transition"], 2, 2)
        emission = probability_rows(state["emission"], 2, 4)
        representatives = nullable_medians(state, "bucket_medians")

        def predict(_, history):
            return hmm_predictions(history, initial, transition, emission, representatives)

        return predict, lambda matrix, history: np.isfinite(history[:, -1]) & np.isfinite(predict(matrix, history))
    if kind == "switching":
        transition = probability_rows(state["transition"], 2, 2)
        intercept, slope, noise = (numeric_vector([state[f"{name}[{i}]"] for i in range(2)], 2)
                                   for name in ("const", "x1", "sigma2"))
        if np.any(noise <= 0.):
            raise ValueError("The archived regime variance must be positive.")
        return (lambda _, history: switching_predictions(history, transition, intercept, slope, np.maximum(noise, 1e-8)),
                requires_history(1))
    if kind in ("distribution", "likelihood"):
        scale = present_number(state["scale"])
        if scale <= 0 or (kind == "distribution" and present_number(state["shape"]) <= 0):
            raise ValueError("The archived fitted distribution parameters are outside their domain.")
        value = scale if kind == "distribution" else present_number(state["shift"]) + log(2.) * scale
        return lambda matrix, _: np.full(len(matrix), value), None
    if kind == "kalman" and state["process_ratio"] == .04:
        prior, noise = present_number(state["prior"]), present_number(state["noise"])
        if min(prior, noise) <= 0:
            raise ValueError("The archived Kalman parameters are outside their domain.")
        return lambda _, history: local_level(history, prior, noise), requires_history(1)
    if kind in ("splines", "gaussian-process") and state["names"] == list(method.features):
        if kind == "splines":
            return lambda matrix, _: spline_reference(matrix[:, positions], state), None
        centers = np.array([numeric_vector(center, len(positions)) for center in state["centers"]])
        weights = numeric_vector(state["weights"], len(centers))
        mean, scale = present_number(state["target_log_mean"]), present_number(state["target_log_scale"])
        if not 1 <= len(centers) <= 256 or scale < 0:
            raise ValueError("The archived Gaussian process state is outside its domain.")
        if state["kernel"] != "RBF(length_scale=1) + WhiteKernel(noise_level=0.8)":
            raise ValueError("The archived Gaussian process kernel is not the registered fixed kernel.")
        return lambda matrix, _: np.exp(mean + scale * (np.exp(-cdist(matrix[:, positions], centers, "sqeuclidean") / 2)
                                                       @ weights)), None
    raise ValueError("This fitted-state family or parameterization has no verified archive restorer.")


@dataclass(frozen=True)
class RestoredFit:
    columns: tuple
    medians: np.ndarray
    kernel: Fitted
    run_id: str
    record_sha256: str
    parameter_sha256: str
    posterior: Posterior | None = None
    predictive_holdout_verified: bool = False

    def evaluate(self, matrix, history, *, columns):
        matrix, history = np.asarray(matrix, dtype=float), np.asarray(history, dtype=float)
        if tuple(columns) != self.columns or matrix.ndim != 2 or matrix.shape[1] != len(self.columns):
            raise ValueError("Probe columns must match the archived preprocessing order.")
        if history.shape != (len(matrix), WINDOW) or np.isinf(history).any() or np.isinf(matrix).any():
            raise ValueError(f"Use one {WINDOW}-position log-history row per probe with finite values or missing entries.")
        indices = supported_indices(self.kernel, matrix, history, np.arange(len(matrix)))
        raw, points, guarded = point_outputs(self.kernel, matrix, history, indices, self.medians)
        return {"indices": indices.tolist(), "raw": raw.tolist(), "points": points.tolist(), "guarded": guarded.tolist()}

    def predictive_distribution(self, matrix, *, columns):
        if self.posterior is None:
            raise ValueError("The archive has no Bayesian predictive covariance.")
        matrix = np.asarray(matrix, dtype=float)
        if tuple(columns) != self.columns or matrix.ndim != 2 or matrix.shape[1] != len(self.columns):
            raise ValueError("Probe columns must match the archived preprocessing order.")
        mean, deviation = self.posterior.predict(impute(matrix, self.medians))
        return {"mean": mean.tolist(), "standard_deviation": deviation.tolist()}


def restore_candidate(path, run_id, candidate_id):
    with closing(connect(path, read_only=True)) as db:
        row = db.execute("SELECT * FROM research_runs WHERE id=?", (run_id,)).fetchone()
        archive = decode_run(row)
    return restore_archive_candidate(archive, candidate_id, row["digest"] if row is not None else None)


def restore_archive_candidate(archive, candidate_id, record_sha256):
    """Restore a candidate from an already integrity-checked research record."""
    if (archive is None or archive["version"] not in (FORMULA_VERSION, CATALOG_VERSION, ADAPTIVE_VERSION)
            or "fit_provenance" not in archive):
        raise ValueError("The selected archive lacks supported fitted-state provenance.")
    entries = archive.get("candidates", archive.get("frozen_candidates", ()))
    matches = [candidate for candidate in entries if candidate.get("id") == candidate_id]
    if len(matches) != 1:
        raise ValueError("Select one uniquely recorded fitted candidate.")
    candidate = matches[0]
    key = candidate.get("live_key")
    if not isinstance(key, str):
        raise ValueError("The archived formula and version have no verified restorer.")
    symbolic = key.startswith("symbol:")
    version = SYMBOLIC_VERSION if symbolic else None
    if key in MODELS:
        version = definitions()[key].version
    if version is None or candidate.get("formula_version") != version:
        raise ValueError("The archived formula and version have no verified restorer.")
    state = candidate.get("parameters")
    parameter_hash = candidate.get("parameter_sha256")
    if not isinstance(state, dict) or not parameter_hash or state_digest(state) != parameter_hash:
        raise ValueError("The archived fitted parameters are missing or fail their checksum.")
    posterior = None
    predictive_holdout_verified = False
    try:
        preprocessing = candidate["preprocessing"]
        convergence = candidate.get("convergence") or {}
        names = preprocessing["columns"]
        if not isinstance(names, list) or not names or any(type(name) is not str for name in names) or len(names) != len(set(names)):
            raise ValueError("The archive has invalid preprocessing columns.")
        columns = tuple(names)
        medians = numeric_vector(preprocessing["median_fill"], len(columns))
        medians.setflags(write=False)
        partition = archive.get("fitted_inputs", {}).get("training_partition", {})
        optimization = convergence.get("optimization")
        if symbolic:
            tree = archived_symbolic_tree(state["tree"], columns)
            if key != f"symbol:{state_digest(tree)[:16]}":
                raise ValueError("The archived symbolic program does not match its formula identity.")
            intercept, slope = present_number(state["intercept"]), present_number(state["slope"])
            predict = partial(symbolic_prediction, tree, columns, intercept, slope)
            supports = None
            kind = "symbolic"
        else:
            method = MODELS[key]
            kind = method.kind
            evaluate, supports = state_kernel(method, state, columns)
            if optimization is not None and method.kind == "arima":
                verify_arima(optimization, method.settings[-1], state["coefficients"])
            def predict(matrix, history):
                with np.errstate(over="ignore", invalid="ignore"):
                    return evaluate(matrix, history), np.zeros(len(matrix), dtype=bool)
        if optimization is not None and kind in LINEAR | {"splines", "gaussian-process", "switching",
                                                          "distribution", "likelihood", "symbolic", "hmm"}:
            verify_formula_optimizer(kind, convergence, state, partition.get("training_count"))
        posterior_state = convergence.get("posterior")
        holdout = candidate.get("holdout") or {}
        predictive_evidence = holdout.get("posterior_predictive")
        if posterior_state is not None:
            if kind not in BAYESIAN_KINDS:
                raise ValueError("The archived posterior is present on a different formula family.")
            posterior = restore_posterior(posterior_state, state, columns, convergence)
        if predictive_evidence is not None:
            if posterior is None:
                raise ValueError("The archived Bayesian holdout lacks a fitted posterior.")
            research_cutoff(archive["dataset"]["cutoff"])
            predictive_holdout_verified = verify_holdout(
                predictive_evidence, posterior_state["sha256"], holdout, archive.get("holdout_observations"))
        if calibration := candidate.get("calibration_optimization"):
            verify_probability_calibration(calibration, candidate["calibration"])
        training_calibration = candidate.get("training_calibration", {})
        if calibration := training_calibration.get("optimization"):
            verify_probability_calibration(calibration, training_calibration["parameters"])
        for fold in candidate.get("expanding_replay", ()):
            if (calibration := fold.get("calibration_optimization")) and "calibration" in fold:
                verify_probability_calibration(calibration, fold["calibration"])
            diagnostics = fold.get("convergence") or {}
            if optimization is not None and kind in LINEAR | {"splines", "gaussian-process", "switching",
                                                              "distribution", "likelihood", "symbolic", "hmm"}:
                if fold.get("parameters") is not None and diagnostics.get("optimization") is not None:
                    verify_formula_optimizer(kind, diagnostics, fold["parameters"], fold["training"])
            if diagnostics.get("posterior") is not None:
                if kind not in BAYESIAN_KINDS:
                    raise ValueError("The archived fold posterior is present on a different formula family.")
                restore_posterior(diagnostics["posterior"], fold["parameters"], columns, diagnostics)
    except (KeyError, TypeError, OverflowError) as error:
        raise ValueError("The archived fitted parameters or preprocessing are incomplete.") from error

    fit = Fitted(candidate.get("expression", key), state, candidate.get("complexity", 0), predict, supports,
                 convergence=candidate.get("convergence"))
    return RestoredFit(columns, medians, fit, archive["id"], record_sha256, parameter_hash, posterior,
                       predictive_holdout_verified)


def verify_formula_optimizer(kind, diagnostics, state, training_rows):
    optimization = diagnostics["optimization"]
    if kind in LINEAR:
        verify_linear_formula(optimization, kind, diagnostics, state, training_rows)
    elif kind == "symbolic":
        settings, stopping = optimization["settings"], optimization["stopping"]
        if (optimization != fitted_optimizer("symbolic_affine", settings, stopping, state)
                or settings["maximum_protection_fraction"] != .01 or settings["response_winsor_quantile"] != .95
                or settings["slope_penalty"] != .02 or settings["scale_floor"] != 1e-12
                or (training_rows is not None and settings["training_rows"] != training_rows)
                or stopping["status"] != "direct_robust_affine" or stopping["iterations"] is not None
                or not 0. <= stopping["protection_fraction"] <= .01):
            raise ValueError("The symbolic optimizer receipt conflicts with the fitted state.")
    elif kind == "hmm":
        settings, stopping = optimization["settings"], optimization["stopping"]
        expected = hmm_stopping(settings["effective"], stopping["iterations"], stopping["log_likelihood"])
        if (optimization != receipt("formula_hmm", settings, {**expected, "state_sha256": state_digest(state)})
                or diagnostics["iterations"] != expected["iterations"]
                or not 24 <= settings["subsequence_count"] <= min(settings["training_rows"], 1600)
                or settings["segment_length"] != 2
                or (training_rows is not None and settings["training_rows"] != training_rows)):
            raise ValueError("The HMM optimizer receipt conflicts with the fitted state.")
    elif kind in ("distribution", "likelihood"):
        settings, stopping = optimization["settings"], optimization["stopping"]
        family, shift = ("lognormal", 0.) if kind == "distribution" else ("exponential", 1.)
        if (settings["family"] != family or settings["input_shift"] != shift or settings["location"] != 0.
                or settings["precision"] not in ("float32", "float64") or type(settings["training_rows"]) is not int
                or settings["training_rows"] < 1 or (training_rows is not None and settings["training_rows"] != training_rows)
                or stopping["status"] != "analytical_fixed_location_mle" or stopping["iterations"] is not None
                or optimization != fitted_optimizer("point_distribution", settings, stopping, state)):
            raise ValueError("The distribution optimizer receipt conflicts with the fitted state.")
    else:
        verify_calendar_optimizer(optimization, kind, state, training_rows)
