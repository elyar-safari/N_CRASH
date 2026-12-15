"""Causal replay features and independently fitted mathematical models."""

from collections import defaultdict, deque
from dataclasses import dataclass
from functools import partial
from heapq import heappop, heappush
import math

import numpy as np
from scipy import signal, stats
from scipy.optimize import least_squares
from sklearn.linear_model import BayesianRidge, HuberRegressor, QuantileRegressor, Ridge

from .bayesian_predictive import fitted_posterior
from .formula_expression import complexity, evaluate, notation
from .model_provenance import numeric_input_identity, state_digest
from .optimizer_evidence import (OptimizerStopped, arima_stopping, conditional_arima_settings, fitted_optimizer,
                                 hmm_stopping, linear_formula_receipt, observe_convergence_warnings, receipt)
from .research_data import FEATURES, make_features, write_features

EXTRA_FEATURES = {
    "arithmetic_8": "Arithmetic mean over up to eight available session results",
    "geometric_8": "Geometric mean over up to eight available session results",
    "harmonic_8": "Harmonic mean over up to eight available session results",
    "weighted_8": "Linearly recency-weighted moving average over eight results",
    "exponential_8": "Exponentially weighted moving average over eight results, decay 0.7",
    "rolling_median_8": "Median of the last eight available session results",
    "variance_8": "Population variance of the last eight available session results",
    "deviation_8": "Population standard deviation of the last eight available session results",
    "haar_detail_8": "Haar contrast of the latest and earlier four log results",
    "haar_detail_4": "Haar contrast of the latest and earlier two log results",
    "session_mean_64": "Log arithmetic mean on the log-result scale over up to 64 available session results",
    "session_median_64": "Median log result over up to 64 available session results",
    "session_rate_64": "Share reaching the chosen threshold over up to 64 available session results",
    "hour_sin_2": "Second harmonic of Istanbul local time of day at forecast cutoff",
    "hour_cos_2": "Second harmonic of Istanbul local time of day at forecast cutoff",
}
DEFINITIONS = {**FEATURES, **EXTRA_FEATURES}
COLUMNS = tuple(DEFINITIONS)
WINDOW = 64
TINY = 1e-12
DIRECT_WINDOW = 8
POINT_BUCKETS = (2., 5., 10.)
MARKOV_MINIMUM = 8
POINT_HMM_OPTIONS = {"n_components": 2, "n_features": 4, "n_iter": 35, "tol": .001,
                     "startprob_prior": 1.1, "transmat_prior": 1.1, "emissionprob_prior": 1.1}
POINT_HMM_MIN_PAIRS = 24
POINT_HMM_MAX_PAIRS = 1600
POINT_HMM_WINDOW = 8
STREAK_WINDOW = 3
STREAK_THRESHOLD = 2.
STREAK_PRIOR_WEIGHT = 12
ROLLING_TRIM = .1
ROLLING_HALF_LIFE = 8
ROLLING_BLOCKS = 4
TREND_WINDOW = 4
TREND_STEP = .5
TREND_CLIP = .25
ARIMA_MAX_EVALUATIONS = 35
WEIGHTS = np.arange(1., 9.)
DIRECT_EXPONENTIAL_DECAY = .7
DECAY = DIRECT_EXPONENTIAL_DECAY ** np.arange(7, -1, -1)


def write_library_features(target, history, observations, threshold):
    sine, cosine = target[COLUMNS.index("hour_sin")], target[COLUMNS.index("hour_cos")]
    target[-2:] = [2 * sine * cosine, cosine**2 - sine**2]
    if not observations:
        return
    values = np.asarray(observations)
    with np.errstate(over="ignore", invalid="ignore"):
        logs = np.log(values)
        history[-len(logs):] = logs
        raw = values[-8:]
        variance = np.var(raw)
        target[len(FEATURES):-2] = (
            np.mean(raw), np.exp(logs[-8:].mean()), len(raw) / np.sum(1 / raw),
            np.average(raw, weights=WEIGHTS[:len(raw)]), np.average(raw, weights=DECAY[-len(raw):]),
            np.median(raw), variance, np.sqrt(variance),
            (logs[-4:].mean() - logs[-8:-4].mean()) / 2 if len(logs) >= 8 else np.nan,
            (logs[-2:].mean() - logs[-4:-2].mean()) / math.sqrt(2) if len(logs) >= 4 else np.nan,
            logs.mean(), np.median(logs), np.mean(values >= threshold),
        )


def next_library_features(released, cutoff, session, threshold):
    """Build one row from outcomes already sorted by verified receipt time."""
    basic = np.full(len(FEATURES), np.nan, dtype=np.float32)
    recent = [row for row in released[-32:] if row.session == session and cutoff - row.available <= 60_000_000]
    write_features(basic, cutoff, recent, threshold)
    target = np.full(len(COLUMNS), np.nan, dtype=float)
    target[:len(FEATURES)] = basic
    history = np.full(WINDOW, np.nan)
    observations = [row.multiplier for row in released if row.session == session][-WINDOW:]
    write_library_features(target, history, observations, threshold)
    return target, history


def replay_matrix(rounds, threshold, check, *, raw_history=None):
    matrix, times = make_features(rounds, threshold)
    output = np.full((len(rounds), len(COLUMNS)), np.nan, dtype=float)
    output[:, :len(FEATURES)] = matrix
    history = np.full((len(rounds), WINDOW), np.nan, dtype=float)
    available = defaultdict(lambda: deque(maxlen=WINDOW))
    pending = []
    for index, row in enumerate(rounds):
        if index % 256 == 0:
            check()
        if index:
            previous = rounds[index - 1]
            heappush(pending, (previous.available, index - 1))
        while pending and pending[0][0] < row.start:
            instant, prior = heappop(pending)
            earlier = rounds[prior]
            available[earlier.session].append((instant, earlier.multiplier))
        earlier = available.get(row.session)
        if earlier:
            times[index] = max(times[index] or earlier[-1][0], earlier[-1][0])
            if times[index] >= row.start:
                raise ValueError("A historical feature crosses the forecast cutoff.")
        observations = [pair[1] for pair in earlier] if earlier else ()
        if raw_history is not None and observations:
            trailing = observations[-raw_history.shape[1]:]
            raw_history[index, -len(trailing):] = trailing
        write_library_features(output[index], history[index], observations, threshold)
    if np.isinf(output).any():
        raise ValueError("Computed feature overflow. Inspect the source multipliers.")
    return output, history, times


@dataclass(frozen=True)
class Method:
    name: str
    features: tuple = ()
    kind: str = "linear"
    settings: tuple = ()


ROLLING_FORMULAS = {
    "Trimmed moving average": ("trimmed", 32, 8, "Mean after trimming the lowest and highest 10% of recent results"),
    "Winsorized moving average": ("winsorized", 32, 8, "Mean after capping recent results at their 10th and 90th percentiles"),
    "Exponentially weighted geometric mean": ("decay-geometric", 32, 4, "exp(weighted mean of log results, half-life 8)"),
    "Exponentially weighted median": ("decay-median", 32, 4, "Weighted median of recent results, half-life 8"),
    "Median of block medians": ("blocks", 32, 12, "Median of the medians of four consecutive history blocks"),
    "Damped log trend": ("damped-trend", 16, 8, "exp(mean of last four log results + bounded half-step log slope)"),
}


LIBRARY = (
    *(Method(name, (column,), "direct") for name, column in (
        ("Arithmetic mean", "arithmetic_8"), ("Geometric mean", "geometric_8"),
        ("Harmonic mean", "harmonic_8"), ("Weighted moving average", "weighted_8"),
        ("Exponential moving average", "exponential_8"), ("Rolling median", "rolling_median_8"),
    )),
    Method("Rolling variance", ("variance_8",)),
    Method("Standard deviation", ("deviation_8",)),
    Method("Polynomial regression", ("lag_1",), "polynomial"),
    Method("Exponential regression", ("lag_1",), "exponential"),
    Method("Logarithmic regression", ("lag_1",), "linear"),
    Method("Power-law regression", ("lag_1",), "power"),
    Method("Quantile regression", ("lag_1", "median_8", "hour_sin", "hour_cos"), "quantile"),
    Method("Fourier analysis", ("hour_sin", "hour_cos", "hour_sin_2", "hour_cos_2", "weekday_sin", "weekday_cos")),
    Method("Haar wavelet analysis", ("haar_detail_8", "haar_detail_4", "median_8")),
    Method("Autoregression", ("lag_1", "lag_2", "lag_3"), "ar"),
    Method("ARIMA", (), "arima", (1, 1, 1, 0)),
    Method("SARIMA", (), "arima", (1, 1, 1, 8)),
    Method("Bayesian regression", ("lag_1", "median_8", "entropy_8", "session_rate_64", "hour_sin", "hour_cos"), "bayes"),
    Method("Lognormal distribution fit", (), "distribution"),
    Method("Shifted exponential maximum likelihood", (), "likelihood"),
    Method("Markov chain", (), "markov"),
    Method("Hidden Markov model", (), "hmm"),
    *(Method(name, (), "robust-rolling", settings) for name, settings in ROLLING_FORMULAS.items()),
    Method("Streak-conditioned median", (), "streak-median"),
    Method("Huber regression", ("lag_1", "median_8", "entropy_8", "hour_sin", "hour_cos"), "huber"),
)


def arima_fit(history, y, period, *, diagnostics=None, max_evaluations=ARIMA_MAX_EVALUATIONS):
    # Each training target is paired only with its verified past. Reset the
    # conditional innovations at the beginning of each bounded replay window.
    settings = conditional_arima_settings(period, max_evaluations)
    usable = np.flatnonzero(np.isfinite(history[:, -max(12, period + 4)]))
    rows = usable[-settings["maximum_training_windows"]:]
    if len(rows) < 24:
        raise ValueError("Insufficient contiguous training history for conditional ARIMA.")
    past = history[rows, -settings["history_width"]:]
    points = np.column_stack((past, np.log(y[rows])))
    offset = np.argmax(np.isfinite(points), axis=1)
    groups = {int(first): points[offset == first, first:] for first in np.unique(offset)}
    settings["transformed_fit_inputs"] = {"conditional_windows": numeric_input_identity(points),
                                          "source_rows": numeric_input_identity(rows),
                                          "first_finite_positions": numeric_input_identity(offset)}

    def residuals(params):
        phi, theta, seasonal = (*params, 0.)[:3]
        output = []
        for series in groups.values():
            differenced = np.diff(series, axis=1)
            lag = np.zeros_like(differenced)
            lag[:, 1:] = differenced[:, :-1]
            innovation = differenced - phi * lag
            if period:
                innovation[:, period:] -= seasonal * differenced[:, :-period]
                innovation[:, period + 1:] += phi * seasonal * differenced[:, :-period - 1]
            errors = signal.lfilter([1.], [1., theta], innovation, axis=1)
            output.extend(errors[:, -1])
        return output

    options = {name: settings[name] for name in
               ("bounds", "max_nfev", "method", "jac", "loss", "ftol", "xtol", "gtol", "x_scale", "f_scale")}
    initial = np.asarray(settings["initial"])
    initial_errors = np.asarray(residuals(initial))
    result = least_squares(residuals, initial, **options)
    observed = {"solver_status": int(result.status), "evaluations": int(result.nfev),
                "jacobian_evaluations": result.njev, "optimality": float(result.optimality),
                "training_windows": len(points), "initial_cost": float(.5 * (initial_errors @ initial_errors)),
                "final_cost": float(result.cost), "final_coefficients": result.x.tolist(), "message": str(result.message)}
    evidence = receipt("conditional_arima", settings, arima_stopping(settings, observed))
    if diagnostics is not None:
        diagnostics.update(success=bool(result.success), cost=float(result.cost), evaluations=result.nfev,
                           optimality=float(result.optimality), status=result.status, message=str(result.message),
                           training_windows=len(points), bounds=settings["bounds"], max_evaluations=max_evaluations,
                           optimization=evidence)
    if not result.success:
        raise OptimizerStopped("Conditional ARIMA optimization did not converge.", evidence)
    return result.x


def arima_predict(history, params, period):
    phi, theta, seasonal = (*params, 0.)[:3]
    prediction = np.full(len(history), np.nan)
    usable = np.isfinite(history[:, -max(12, period + 4)])
    past = history[usable, -32:]
    if not len(past):
        return prediction
    offset = np.argmax(np.isfinite(past), axis=1)
    output = np.empty(len(past))
    for first in np.unique(offset):
        chosen = offset == first
        values = past[chosen, first:]
        differences = np.diff(values, axis=1)
        previous = np.zeros_like(differences)
        previous[:, 1:] = differences[:, :-1]
        innovation = differences - phi * previous
        delta = phi * differences[:, -1]
        if period:
            innovation[:, period:] -= seasonal * differences[:, :-period]
            innovation[:, period + 1:] += phi * seasonal * differences[:, :-period - 1]
            delta += seasonal * (differences[:, -period] - phi * differences[:, -period - 1])
        errors = signal.lfilter([1.], [1., theta], innovation, axis=1)
        output[chosen] = np.exp(values[:, -1] + delta + theta * errors[:, -1])
    prediction[usable] = output
    return prediction


@dataclass
class Fitted:
    expression: str
    parameters: dict
    complexity: int
    predict: object
    supports: object = None
    convergence: dict | None = None


def requires_history(minimum):
    return lambda _, past: np.isfinite(past[:, -minimum])


def affine_fit(values, y):
    center = float(np.median(values))
    scale = float(np.std(values))
    normalized = (values - center) / max(scale, TINY)
    bounded = np.minimum(y, np.quantile(y, .95))
    slope = float(np.mean((normalized - normalized.mean()) * (bounded - bounded.mean())))
    slope /= (float(np.var(normalized)) + .02) * max(scale, TINY)
    return float(np.median(y - slope * values)), slope


def symbolic_prediction(tree, columns, intercept, slope, matrix, _):
    values, guarded = evaluate(tree, matrix, columns)
    return intercept + slope * values, guarded


def fitted_expression(tree, x, y, columns=COLUMNS):
    values, protected = evaluate(tree, x, columns)
    if protected.mean() > .01:
        raise ValueError("Numerical protection affected over 1% of training rows.")
    intercept, slope = affine_fit(values, y)
    parameters = {"intercept": intercept, "slope": slope, "tree": tree}
    evidence = fitted_optimizer("symbolic_affine", {"training_rows": len(y), "precision": values.dtype.name,
                               "maximum_protection_fraction": .01, "response_winsor_quantile": .95,
                               "slope_penalty": .02, "scale_floor": TINY},
                               {"status": "direct_robust_affine", "iterations": None,
                                "protection_fraction": float(protected.mean())}, parameters)

    return Fitted(f"{intercept:.12g} + {slope:.12g} × {notation(tree)}",
                  parameters, complexity(tree) + 4,
                  partial(symbolic_prediction, tree, columns, intercept, slope), convergence={"optimization": evidence})


def linear_formula(matrix, y, names, kind, *, record_solver_parameters=False):
    exponential = kind in ("exponential", "power", "ar")
    center = np.median(matrix, axis=0)
    scale = np.std(matrix, axis=0)
    scale[scale < TINY] = 1.
    normalized = (matrix - center) / scale
    response = np.log(y) if exponential else y
    if kind == "bayes":
        model = BayesianRidge(compute_score=True)
        solver = "bayesian_evidence_maximization"
    elif kind == "quantile":
        model = QuantileRegressor(quantile=.5, alpha=.001, solver="highs")
        solver = model.solver
    elif kind == "huber":
        model = HuberRegressor(epsilon=1.35, max_iter=300)
        solver = "L-BFGS-B"
    else:
        model = Ridge(alpha=1.)
        solver = None
    diagnostics = {"estimator": type(model).__name__}
    settings = {"estimator": diagnostics["estimator"], "effective": model.get_params(deep=False),
                "training_rows": len(y), "feature_count": len(names), "response": "log" if exponential else "raw",
                "precision": normalized.dtype.name, "normalization": "median_center_population_std",
                "transformed_fit_inputs": {"design": numeric_input_identity(normalized),
                                           "response": numeric_input_identity(response)}}
    try:
        with observe_convergence_warnings() as observed:
            model.fit(normalized, response)
    except TypeError as error:
        # QuantileRegressor can emit the native failure status before encountering a missing LP solution.
        if kind != "quantile" or not observed:
            raise
        evidence = linear_formula_receipt(settings, diagnostics, solver, observed, None, None)
        raise OptimizerStopped("Quantile linear programming did not return fitted coefficients.", evidence) from error
    if solver is None:
        solver = getattr(model, "solver_", None)
    if (iterations := getattr(model, "n_iter_", None)) is not None:
        diagnostics["iterations"] = np.asarray(iterations).tolist()
    scores = None
    if kind == "bayes":
        diagnostics.update(noise_precision=float(model.alpha_), coefficient_precision=float(model.lambda_))
        if model.compute_score:
            scores = [float(value) if np.isfinite(value) else None for value in model.scores_]
    coefficients = model.coef_ / scale
    intercept = float(model.intercept_ - coefficients @ center)
    parameters = {"intercept": intercept, "coefficients": coefficients.tolist(),
                  "variables": names, "response": settings["response"]}
    if record_solver_parameters and kind == "huber":
        parameters["scale"] = float(model.scale_)
    diagnostics["optimization"] = linear_formula_receipt(settings, diagnostics, solver, observed, scores, parameters)
    if kind == "bayes":
        diagnostics["posterior"] = fitted_posterior(model, center, scale, parameters)
    expression = " + ".join([f"{intercept:.12g}", *(f"{c:.12g} × {n}" for c, n in zip(coefficients, names))])
    if exponential:
        expression = f"exp({expression})"

    def predict(values, _):
        z = intercept + values @ coefficients
        if exponential:
            with np.errstate(over="ignore"):
                z = np.exp(z)
        return z, np.zeros(len(z), dtype=bool)

    return Fitted(expression, parameters,
                  1 + 3 * len(names) + 2 * exponential, predict, convergence=diagnostics)


def states(history):
    return np.searchsorted(np.log(POINT_BUCKETS), history)


def rolling_point(operation, logs):
    if operation == "decay-geometric":
        weights = 2. ** (-np.arange(len(logs) - 1, -1, -1) / ROLLING_HALF_LIFE)
        return float(np.exp(np.average(logs, weights=weights)))
    if operation == "damped-trend":
        time = np.arange(len(logs), dtype=float) - (len(logs) - 1) / 2
        slope = float(np.dot(time, logs) / np.dot(time, time))
        return float(np.exp(logs[-TREND_WINDOW:].mean() + np.clip(TREND_STEP * slope, -TREND_CLIP, TREND_CLIP)))
    values = np.exp(logs)
    if operation == "trimmed":
        return float(stats.trim_mean(values, ROLLING_TRIM))
    if operation == "winsorized":
        return float(np.clip(values, *np.quantile(values, [ROLLING_TRIM, 1 - ROLLING_TRIM])).mean())
    if operation == "blocks":
        return float(np.median([np.median(block) for block in np.array_split(values, ROLLING_BLOCKS)]))
    order = np.argsort(values)
    weights = 2. ** (-np.arange(len(logs) - 1, -1, -1) / ROLLING_HALF_LIFE)
    selected = np.searchsorted(np.cumsum(weights[order]), .5 * weights.sum())
    return float(values[order[selected]])


def rolling_predictions(history, operation, window, minimum):
    result = np.full(len(history), np.nan)
    for i, values in enumerate(history[:, -window:]):
        present = values[np.isfinite(values)]
        if len(present) >= minimum:
            result[i] = rolling_point(operation, present)
    return result


def fit_robust_rolling(method, y):
    operation, window, minimum, expression = method.settings
    def forecast(_, history):
        return rolling_predictions(history, operation, window, minimum), np.zeros(len(history), dtype=bool)

    return Fitted(expression, {"window": window, "min_history": minimum}, 7, forecast, requires_history(minimum))


def streak_bucket(history):
    trailing = history[:, -STREAK_WINDOW:][:, ::-1]
    under_two = np.isfinite(trailing) & (trailing < np.log(STREAK_THRESHOLD))
    return np.cumprod(under_two, axis=1).sum(axis=1)


def point_group_receipt(kind, rows, groups, response, parameters, *, next_buckets=None):
    inputs = {"source_rows": numeric_input_identity(rows), "prior_groups": numeric_input_identity(groups),
              "matched_response": numeric_input_identity(response[rows]), "training_response": numeric_input_identity(response)}
    settings = {"training_rows": len(response), "matched_rows": len(rows), "precision": "float64"}
    if kind == "markov":
        inputs["next_buckets"] = numeric_input_identity(next_buckets)
        settings.update(history_width=1, boundaries=list(POINT_BUCKETS), minimum_bucket_rows=MARKOV_MINIMUM,
                        transition_pseudocount=1)
    else:
        settings.update(history_width=STREAK_WINDOW, threshold=STREAK_THRESHOLD, prior_weight=STREAK_PRIOR_WEIGHT)
    settings["transformed_fit_inputs"] = inputs
    return fitted_optimizer(kind, settings, {"status": "closed_form_group_statistics", "iterations": None}, parameters)


def fit_streak(history, y, *, capture_inputs=False):
    baseline = float(np.median(y))
    available = np.isfinite(history[:, -1])
    groups = streak_bucket(history)
    medians = np.full(4, np.nan)
    counts = []
    for bucket in range(4):
        sample = y[available & (groups == bucket)]
        count = len(sample)
        counts.append(count)
        if count:
            medians[bucket] = (count * np.median(sample) + STREAK_PRIOR_WEIGHT * baseline) / (count + STREAK_PRIOR_WEIGHT)

    def forecast(_, past):
        result = np.where(np.isfinite(past[:, -1]), medians[streak_bucket(past)], np.nan)
        return result, np.zeros(len(result), dtype=bool)

    parameters = {"shrinkage_prior": baseline, "group_medians": [float(v) if np.isfinite(v) else None for v in medians],
                  "counts": counts}
    convergence = None
    if capture_inputs:
        rows = np.flatnonzero(available)
        convergence = {"optimization": point_group_receipt("streak-median", rows, groups[rows], y, parameters)}
    return Fitted("Shrinkage median by trailing run below 2× (0, 1, 2, 3+)", parameters, 10, forecast,
                  lambda _, past: np.isfinite(past[:, -1]) & np.isfinite(medians[streak_bucket(past)]), convergence)


def hmm_predictions(past, starting, transition, emission, representatives):
    posterior = np.tile(starting, (len(past), 1))
    observed = np.zeros(len(past), dtype=bool)
    for column in past[:, -POINT_HMM_WINDOW:].T:
        available = np.isfinite(column)
        updated = np.where(observed[:, None], posterior @ transition, posterior)
        updated *= emission[:, states(column)].T
        updated /= np.maximum(updated.sum(axis=1, keepdims=True), TINY)
        posterior[available] = updated[available]
        observed |= available
    weighted = posterior @ transition @ emission
    buckets = (np.cumsum(weighted, axis=1) < .5).sum(axis=1)
    return np.where(observed, representatives[np.minimum(buckets, 3)], np.nan)


def state_formula(history, y, seed, kind, *, capture_inputs=False, check_fit=None):
    training = states(np.log(y))
    if len(np.unique(training)) < 2:
        raise ValueError("Fewer than two occupied outcome states.")
    convergence = None
    if kind == "markov":
        previous = states(history[:, -1])
        transitions = np.ones((4, 4))
        mask = np.isfinite(history[:, -1])
        np.add.at(transitions, (previous[mask], training[mask]), 1)
        groups = [y[mask & (previous == i)] for i in range(4)]
        conditional = np.array([np.median(group) if len(group) >= MARKOV_MINIMUM else np.nan for group in groups])
        transition = transitions / transitions.sum(axis=1, keepdims=True)

        def forecast(past):
            return np.where(np.isfinite(past[:, -1]), conditional[states(past[:, -1])], np.nan)

        expression = "median(Y | previous available multiplier bucket)"
        params = {"buckets": list(map(int, POINT_BUCKETS)),
                  "conditional_medians": [float(v) if np.isfinite(v) else None for v in conditional],
                  "transition": transition.tolist()}
        if capture_inputs:
            rows = np.flatnonzero(mask)
            convergence = {"optimization": point_group_receipt("markov", rows, previous[rows], y, params,
                                                               next_buckets=training[rows])}
        support = lambda _, past: np.isfinite(past[:, -1]) & np.isfinite(conditional[states(past[:, -1])])
    else:
        from hmmlearn.base import ConvergenceMonitor
        from hmmlearn.hmm import CategoricalHMM

        model = CategoricalHMM(random_state=seed, **POINT_HMM_OPTIONS)
        if check_fit is not None:
            class CheckedMonitor(ConvergenceMonitor):
                def report(self, log_prob):
                    check_fit()
                    super().report(log_prob)

            model.monitor_ = CheckedMonitor(model.tol, model.n_iter, model.verbose)
        # Fit on consecutive within-session symbol pairs confirmed by the causal
        # replay. Independent length-2 segments avoid joining disjoint sessions.
        mask = np.isfinite(history[:, -1])
        subset = np.flatnonzero(mask)[-POINT_HMM_MAX_PAIRS:]
        pairs = np.column_stack([states(history[subset, -1]), training[subset]])
        if len(pairs) < POINT_HMM_MIN_PAIRS:
            raise ValueError("Insufficient available training pairs for the HMM.")
        effective = model.get_params(deep=False)
        model.fit(pairs.reshape(-1, 1), [2] * len(pairs))
        objectives = [float(value) if np.isfinite(value) else None for value in model.monitor_.history]
        settings = {"effective": effective, "training_rows": len(y), "subsequence_count": len(pairs), "segment_length": 2,
                    "subset_positions_sha256": state_digest(subset.tolist())}
        if capture_inputs:
            settings["transformed_fit_inputs"] = {
                "source_rows": numeric_input_identity(subset),
                "packed_symbols": numeric_input_identity(pairs.reshape(-1, 1)),
                "segment_lengths": numeric_input_identity(np.full(len(pairs), 2, dtype=np.intp)),
            }
        stopping = hmm_stopping(effective, model.monitor_.iter, objectives)
        if not model.monitor_.converged or model.monitor_.iter == model.n_iter:
            evidence = receipt("formula_hmm", settings, {**stopping, "state_sha256": None})
            raise OptimizerStopped("HMM did not reach the convergence tolerance.", evidence)
        convergence = {"iterations": model.monitor_.iter, "converged": bool(model.monitor_.converged),
                       "log_likelihood": [float(value) for value in model.monitor_.history], "seed": seed,
                       "training_pairs": len(pairs), "tolerance": model.tol, "iteration_limit": model.n_iter}
        representatives = np.array([np.median(y[training == i]) if np.any(training == i) else np.nan
                                    for i in range(4)])
        starting, transition, emission = model.startprob_, model.transmat_, model.emissionprob_

        def forecast(past):
            return hmm_predictions(past, starting, transition, emission, representatives)

        expression = "bucket-median of filtered HMM predictive state distribution"
        params = {"buckets": list(map(int, POINT_BUCKETS)), "starting": starting.tolist(), "transition": transition.tolist(),
                  "emission": emission.tolist(),
                  "bucket_medians": [float(v) if np.isfinite(v) else None for v in representatives]}
        convergence["optimization"] = receipt("formula_hmm", settings, {**stopping, "state_sha256": state_digest(params)})
        support = lambda _, past: np.isfinite(past[:, -1]) & np.isfinite(forecast(past))

    return Fitted(expression, params, 8 if kind == "markov" else 18,
                  lambda _, past: (forecast(past), np.zeros(len(past), dtype=bool)), support, convergence)


def polynomial_inputs(values, coordinate=0):
    term = values[:, coordinate]
    return np.column_stack((values, term**2, term**3))


def fit_method(method, matrix, history, y, seed, *, capture_inputs=False, check_fit=None):
    kind = method.kind
    if kind == "robust-rolling":
        return fit_robust_rolling(method, y)
    if kind == "streak-median":
        return fit_streak(history, y, capture_inputs=capture_inputs)
    if kind in ("hmm", "markov"):
        return state_formula(history, y, seed, kind, capture_inputs=capture_inputs, check_fit=check_fit)
    if kind in ("distribution", "likelihood"):
        if kind == "distribution":
            shape, _, scale = stats.lognorm.fit(y, floc=0)
            estimate = float(stats.lognorm.median(shape, scale=scale))
            params = {"shape": shape, "scale": scale}
            expression = f"Lognormal median = {estimate:.12g}"
        else:
            _, scale = stats.expon.fit(y - 1, floc=0)
            estimate = 1 + math.log(2) * float(scale)
            params = {"shift": 1., "scale": scale}
            expression = f"1 + log(2) × {scale:.12g}"
        evidence = fitted_optimizer("point_distribution", {"family": "lognormal" if kind == "distribution" else "exponential",
                                   "location": 0., "input_shift": 0. if kind == "distribution" else 1.,
                                   "precision": y.dtype.name, "training_rows": len(y)},
                                   {"status": "analytical_fixed_location_mle", "iterations": None}, params)
        return Fitted(expression, params, 3,
                      lambda x, _: (np.full(len(x), estimate), np.zeros(len(x), dtype=bool)),
                      convergence={"optimization": evidence})
    if kind == "arima":
        _, _, _, period = method.settings
        diagnostics = {}
        params = arima_fit(history, y, period, diagnostics=diagnostics)
        expression = (f"exp(log lag₁ + {params[0]:.12g} × Δlog lag₁ + {params[1]:.12g} × ε₁)"
                      if not period else
                      f"SARIMA(1,1,1) × (1,0,0)₈ on log multiplier · φ={params[0]:.12g}, "
                      f"θ={params[1]:.12g}, Φ={params[2]:.12g}")
        return Fitted(expression, {"order": method.settings, "coefficients": params.tolist()},
                      10 if period else 7,
                      lambda x, past: (arima_predict(past, params, period), np.zeros(len(x), dtype=bool)),
                      requires_history(max(12, period + 4)), diagnostics)
    columns = [COLUMNS.index(column) for column in method.features]
    names = list(method.features)
    if kind == "direct":
        return Fitted(names[0], {"window": DIRECT_WINDOW}, 1,
                      lambda x, _: (x[:, columns[0]], np.zeros(len(x), dtype=bool)),
                      lambda x, _: np.isfinite(x[:, columns[0]]))
    if kind == "exponential":
        names = ["exp(lag_1)"]
    if kind == "polynomial":
        names.extend(["lag_1²", "lag_1³"])

    def inputs(x):
        values = x[:, columns]
        if kind == "polynomial":
            values = polynomial_inputs(values)
        if kind == "exponential":
            values = np.exp(values)
        return values

    fit = linear_formula(inputs(matrix), y, names, kind)
    return Fitted(fit.expression, fit.parameters, fit.complexity,
                  lambda x, past: fit.predict(inputs(x), past), convergence=fit.convergence)
