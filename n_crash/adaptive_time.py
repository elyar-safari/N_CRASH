"""Causal Istanbul calendar features and adaptive replay models."""

from collections import defaultdict
from datetime import datetime
from heapq import heappop, heappush
import math

import numpy as np
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import RBF, WhiteKernel
from sklearn.linear_model import Ridge
from sklearn.preprocessing import SplineTransformer

from .formula_library import COLUMNS, Fitted, Method, linear_formula, next_library_features, replay_matrix, requires_history
from .istanbul import ISTANBUL
from .model_provenance import numeric_input_identity, state_digest
from .optimizer_evidence import OptimizerStopped, fitted_optimizer, observe_convergence_warnings


TIME_DEFINITIONS = {
    "local_year": "Istanbul civil year",
    "local_month": "Istanbul calendar month",
    "local_day": "Istanbul day of month",
    "local_weekday": "Istanbul weekday, Monday zero",
    "local_hour": "Istanbul hour",
    "local_minute": "Istanbul minute",
    "local_second": "Istanbul second",
    "local_clock_seconds": "Seconds after midnight in Istanbul",
    "iso_week": "ISO week number in Istanbul",
    "unix_seconds": "UTC Unix timestamp at the replay boundary",
    "elapsed_round_seconds": "Seconds since previous recorded start",
    "weekly_sin": "Sine of continuous Istanbul week phase",
    "weekly_cos": "Cosine of continuous Istanbul week phase",
    "same_clock_recent_log": "Mean log result in same Istanbul window on recent earlier dates",
    "same_clock_older_log": "Mean log result in same Istanbul window on preceding earlier dates",
    "same_clock_recent_count": "Number of recent earlier-date window outcomes received before the cutoff",
    "same_clock_older_count": "Number of older earlier-date window outcomes received before the cutoff",
    "same_clock_date_shift": "Difference between recent and older same-clock log means",
    "recent_log_shift": "Short trailing log mean minus longer trailing log mean",
}
TIME_COLUMNS = (*COLUMNS, *TIME_DEFINITIONS)
LEVEL_PROCESS_RATIO = .04
LEVEL_NOISE_FLOOR = 1e-8
GAUSSIAN_PROCESS_MAX_ROWS = 256
CALENDAR_CLOCK_TERMS = ("(local_clock_seconds / 86400)²", "(local_clock_seconds / 86400)³")
SWITCHING_WINDOW = 12
SWITCHING_MIN_ROWS = 60
SWITCHING_MAX_ROWS = 400
SWITCHING_MAX_ITERATIONS = 200
TIME_LIBRARY = (
    Method("Calendar polynomial", ("local_clock_seconds", "local_weekday", "local_day"), "calendar-polynomial"),
    Method("Harmonic regression", ("hour_sin", "hour_cos", "hour_sin_2", "hour_cos_2", "weekly_sin", "weekly_cos"),
           "adaptive-linear"),
    Method("Calendar and recent date interaction", ("same_clock_recent_log", "same_clock_older_log",
           "same_clock_date_shift", "same_clock_recent_count", "elapsed_round_seconds", "recent_log_shift",
           "local_year", "local_month", "local_day", "local_weekday", "local_hour", "local_minute", "local_second",
           "iso_week", "unix_seconds", "hour_sin", "hour_cos", "weekly_sin", "weekly_cos"), "adaptive-linear"),
    Method("Additive calendar splines", ("hour_sin", "hour_cos", "weekly_sin", "weekly_cos", "same_clock_recent_log"),
           "splines"),
    Method("Calendar Gaussian process", ("hour_sin", "hour_cos", "weekly_sin", "weekly_cos", "same_clock_recent_log"),
           "gaussian-process"),
    Method("Adaptive Bayesian date regression", ("same_clock_recent_log", "same_clock_date_shift",
           "recent_log_shift", "weekly_sin", "weekly_cos"), "adaptive-bayes"),
    Method("Rolling state-space level", (), "kalman"),
    Method("Time-varying calendar coefficients", ("hour_sin", "hour_cos", "weekly_sin", "weekly_cos",
           "same_clock_recent_log", "same_clock_date_shift"), "recent-fit"),
    Method("Markov switching regression", (), "switching"),
)


def clock_position(start, width):
    local = datetime.fromtimestamp(start // 1_000_000, ISTANBUL)
    second = local.hour * 3600 + local.minute * 60 + local.second
    return local, local.date().toordinal(), second, (second + width // 2) % 86400 // width


def write_time_features(target, row_start, position, previous, past, history_by_clock, recent_days):
    local, day, second, bucket = position
    week = 2 * math.pi * (local.weekday() + second / 86400) / 7
    elapsed = ((row_start - previous.start) / 1e6 if previous is not None and
               previous.available < row_start else np.nan)
    target[:13] = (local.year, local.month, local.day, local.weekday(), local.hour, local.minute, local.second,
                   second, local.isocalendar().week, row_start / 1e6, elapsed, math.sin(week), math.cos(week))
    sums, counts = [0., 0.], [0, 0]
    for lag in range(1, 2 * recent_days + 1):
        score, count = history_by_clock.get((day-lag, bucket), (0., 0))
        period = int(lag > recent_days)
        sums[period] += score
        counts[period] += count
    means = [score / count if count else np.nan for score, count in zip(sums, counts)]
    past = past[np.isfinite(past)]
    delta = past[-8:].mean() - past.mean() if len(past) >= 8 else np.nan
    target[13:] = [*means, *counts, means[0] - means[1], delta]


def add_result(history, day, bucket, multiplier):
    cell = history[day, bucket]
    cell[0] += math.log(multiplier)
    cell[1] += 1


def next_temporal_features(rounds, cutoff, session, threshold, *, window_minutes, recent_days):
    """Create the announced round's pre-start input without a target score."""
    released = sorted((row for row in rounds if row.start < cutoff and row.available < cutoff),
                      key=lambda row: row.available)
    base, past = next_library_features(released, cutoff, session, threshold)
    width = window_minutes * 60
    position = clock_position(cutoff, width)
    history = defaultdict(lambda: [0., 0])
    for row in released:
        _, day, _, bucket = clock_position(row.start, width)
        if position[1] - 2 * recent_days <= day < position[1] and bucket == position[3]:
            add_result(history, day, bucket, row.multiplier)
    extra = np.full(len(TIME_DEFINITIONS), np.nan)
    previous = next((row for row in reversed(rounds) if row.start < cutoff), None)
    write_time_features(extra, cutoff, position, previous, past, history, recent_days)
    return np.concatenate((base, extra))[None, :], past[None, :]


def temporal_matrix(rounds, threshold, check, *, window_minutes, recent_days):
    base, history, times = replay_matrix(rounds, threshold, check)
    extra = np.full((len(rounds), len(TIME_DEFINITIONS)), np.nan)
    width = 60 * window_minutes
    positions = [clock_position(row.start, width) for row in rounds]
    history_by_clock = defaultdict(lambda: [0., 0])
    pending = []
    for i, (row, position) in enumerate(zip(rounds, positions)):
        if i % 256 == 0:
            check()
        if i:
            heappush(pending, (rounds[i-1].available, i-1))
        newest = None
        while pending and pending[0][0] < row.start:
            newest, prior = heappop(pending)
            _, day, _, bucket = positions[prior]
            add_result(history_by_clock, day, bucket, rounds[prior].multiplier)
        if newest is not None:
            times[i] = max(newest, times[i] if times[i] is not None else newest)
        write_time_features(extra[i], row.start, position, rounds[i-1] if i else None, history[i],
                            history_by_clock, recent_days)
    # The conservative ledger records the most recent release seen at each row,
    # including results held in the calendar aggregates.
    released = None
    for i, instant in enumerate(times):
        if instant is not None:
            released = instant if released is None else max(released, instant)
        times[i] = released
    return np.column_stack((base, extra)), history, times


def local_level(history, fallback, noise):
    forecasts = np.full(len(history), math.log(fallback))
    uncertainty = np.full(len(history), noise)
    for values in history.T:
        available = np.isfinite(values)
        uncertainty[available] += noise * LEVEL_PROCESS_RATIO
        gain = uncertainty[available] / (uncertainty[available] + noise)
        forecasts[available] += gain * (values[available] - forecasts[available])
        uncertainty[available] *= 1. - gain
    return np.exp(forecasts)


def switching_predictions(past, transition, intercept, slope, noise):
    weights = np.full((len(past), 2), .5)
    for left, right in zip(past[:, -SWITCHING_WINDOW:-1].T, past[:, 1-SWITCHING_WINDOW:].T):
        known = np.isfinite(left) & np.isfinite(right)
        mean = intercept + slope * left[known, None]
        density = -.5 * ((right[known, None] - mean)**2 / noise + np.log(noise))
        density -= density.max(axis=1, keepdims=True)
        updated = (weights[known] @ transition) * np.exp(density)
        weights[known] = updated / updated.sum(axis=1, keepdims=True)
    previous = past[:, -1, None]
    return np.exp(np.sum((weights @ transition) * (intercept + slope * previous), axis=1))


def switching(history, y, *, maxiter=SWITCHING_MAX_ITERATIONS):
    from statsmodels.tools.sm_exceptions import ConvergenceWarning
    from statsmodels.tsa.regime_switching.markov_regression import MarkovRegression

    known = np.flatnonzero(np.isfinite(history[:, -1]))[-SWITCHING_MAX_ROWS:]
    if len(known) < SWITCHING_MIN_ROWS:
        raise ValueError("Markov switching needs 60 consecutive-history training rows.")
    response = np.log(y[known])
    lag = history[known, -1]
    centered = lag - lag.mean()
    sum_squares = centered @ centered
    if sum_squares <= 1e-12 or response.var() <= 1e-12:
        raise ValueError("Markov switching needs varying outcomes and lagged inputs.")
    common_slope = (centered @ (response - response.mean())) / sum_squares
    residual = response - common_slope * lag
    lower, upper = np.quantile(residual, [.25, .75])
    variance = max(float(residual.var()), 1e-6)
    initial = {"p[0->0]": .9, "p[1->0]": .1, "const[0]": lower, "const[1]": upper,
               "x1[0]": common_slope, "x1[1]": common_slope,
               "sigma2[0]": variance, "sigma2[1]": variance}
    model = MarkovRegression(response, k_regimes=2, trend="c", exog=lag, switching_variance=True)
    model.initialize_known(np.array([.5, .5]))
    options = {"method": "bfgs", "maxiter": maxiter, "em_iter": 0, "search_reps": 0, "gtol": 1.0000000000000001e-05,
               "epsilon": 1.4901161193847656e-08}
    start = [float(initial[name]) for name in model.param_names]
    settings = {**options, "precision": response.dtype.name, "training_rows": len(y),
                "subset_positions": known.tolist(), "state_initialization": [.5, .5],
                "initial_parameters": dict(zip(model.param_names, start)), "gradient_norm": "infinity",
                "k_regimes": 2, "trend": "c", "switching_variance": True,
                "transformed_fit_inputs": {"design": numeric_input_identity(model.exog),
                                           "response": numeric_input_identity(model.endog)}}
    # A pooled AR fit provides a scale-aware deterministic starting point. Skip
    # the implicit EM initializer that can enter a nearly singular state.
    try:
        with observe_convergence_warnings(ConvergenceWarning) as observed:
            fitted = model.fit(start_params=start, disp=False, **options)
    except (RuntimeError, ValueError, np.linalg.LinAlgError) as error:
        stopping = {"status": "backend_error", "convergence_warnings": observed}
        raise OptimizerStopped("Markov switching could not fit a stable two-regime model.",
                               fitted_optimizer("switching", settings, stopping, None)) from error
    observed_fit = fitted.mle_retvals
    flag = int(observed_fit["warnflag"]) if "warnflag" in observed_fit else None
    likelihood = float(fitted.llf) if np.isfinite(fitted.llf) else None
    stopping = {"status": "backend_converged", "convergence_warnings": observed, "warnflag": flag,
                "log_likelihood": likelihood, "iterations": None,
                "function_evaluations": observed_fit.get("fcalls"), "gradient_evaluations": observed_fit.get("gcalls")}
    if not observed_fit.get("converged", False) or likelihood is None:
        stopping["status"] = "iteration_limit" if flag == 1 else "backend_nonconvergence"
        raise OptimizerStopped("Markov switching regression did not converge to a finite likelihood.",
                               fitted_optimizer("switching", settings, stopping, None))
    params = dict(zip(fitted.model.param_names, map(float, fitted.params)))
    transition = np.asarray(fitted.model.regime_transition_matrix(fitted.params))[:, :, 0]
    if not np.isfinite(fitted.params).all() or not np.allclose(transition.sum(axis=0), 1):
        stopping["status"] = "invalid_fitted_state"
        raise OptimizerStopped("Markov switching regression returned a degenerate transition matrix.",
                               fitted_optimizer("switching", settings, stopping, None))
    intercept = np.array([params[f"const[{i}]"] for i in range(2)])
    slope = np.array([params[f"x1[{i}]"] for i in range(2)])
    noise = np.maximum([params[f"sigma2[{i}]"] for i in range(2)], 1e-8)

    def predict(x, past):
        return switching_predictions(past, transition.T, intercept, slope, noise), np.zeros(len(past), dtype=bool)

    params["transition"] = transition.T.tolist()
    diagnostics = {"converged": True, "log_likelihood": likelihood, "training_rows": len(known),
                   "evaluations": int(observed_fit.get("fcalls", 0)), "iteration_limit": maxiter,
                   "initial_parameters": {key: float(value) for key, value in initial.items()},
                   "optimization": fitted_optimizer("switching", settings, stopping, params)}
    return Fitted("exp(weighted two-regime AR(1) log forecast)", params, 18, predict, requires_history(1), diagnostics)


def calendar_polynomial_design(values):
    clock = values[:, 0] / 86400
    return np.column_stack((values, clock**2, clock**3))


def fit_calendar_polynomial(method, values, y):
    names = [*method.features, *CALENDAR_CLOCK_TERMS]
    model = linear_formula(calendar_polynomial_design(values), y, names, "ar")

    def predict(matrix, past):
        return model.predict(calendar_polynomial_design(matrix), past)

    return Fitted(model.expression, model.parameters, model.complexity, predict, convergence=model.convergence)


def fit_time_method(method, x, history, y):
    kind = method.kind
    if kind == "switching":
        return switching(history, y)
    if kind == "kalman":
        prior = float(np.median(y))
        noise = max(float(np.var(np.log(y))), LEVEL_NOISE_FLOOR)
        return Fitted("exp(Kalman local level of verified past log results)",
                      {"prior": prior, "noise": noise, "process_ratio": LEVEL_PROCESS_RATIO}, 7,
                      lambda matrix, past: (local_level(past, prior, noise), np.zeros(len(matrix), dtype=bool)),
                      requires_history(1))
    indices = [TIME_COLUMNS.index(name) for name in method.features]
    values = x[:, indices]
    names = list(method.features)
    if kind in ("splines", "gaussian-process", "recent-fit"):
        return smoothed(kind, values, y, indices, names)
    model = (fit_calendar_polynomial(method, values, y) if kind == "calendar-polynomial" else
             linear_formula(values, y, names, "bayes" if kind == "adaptive-bayes" else "ar"))

    def predict(matrix, past):
        return model.predict(matrix[:, indices], past)

    return Fitted(model.expression, model.parameters, model.complexity, predict, convergence=model.convergence)


def smoothed(kind, values, y, indices, names):
    settings = {"training_rows": len(y), "precision": values.dtype.name, "response": "log"}
    log_response = np.log(y)
    if kind == "splines":
        from .formula_reference import spline_reference

        transform = SplineTransformer(n_knots=4, degree=2, include_bias=False).fit(values)
        basis = transform.transform(values)
        with observe_convergence_warnings() as observed:
            model = Ridge(alpha=10.).fit(basis, log_response)
        parameters = {"knots": [spline.t.tolist() for spline in transform.bsplines_],
                      "coefficients": model.coef_.tolist(), "intercept": float(model.intercept_), "names": names}
        forecast = lambda data: model.predict(transform.transform(data))
        sample = values[np.linspace(0, len(values)-1, min(16, len(values)), dtype=int)]
        if not np.allclose(spline_reference(sample, parameters), np.exp(forecast(sample)), rtol=1e-12, atol=1e-12):
            raise ValueError("Stored spline parameters differ from independent basis evaluation.")
        expression = "exp(intercept + sum of quadratic spline terms)"
        solver = getattr(model, "solver_", None)
        iterations = getattr(model, "n_iter_", None)
        settings.update(transform=transform.get_params(deep=False), ridge=model.get_params(deep=False),
                        knots_sha256=state_digest(parameters["knots"]), basis_columns=basis.shape[1],
                        transformed_fit_inputs={"spline_input": numeric_input_identity(values),
                                                "design": numeric_input_identity(basis),
                                                "response": numeric_input_identity(log_response)})
        status = "solver_warning" if observed else ("direct_solution" if solver in ("cholesky", "svd")
                                                     else "completed_without_convergence_warning")
        stopping = {"status": status, "reported_solver": solver,
                    "iterations": None if iterations is None else np.asarray(iterations).tolist(),
                    "convergence_warnings": observed}
    elif kind == "gaussian-process":
        subset = np.linspace(0, len(y)-1, min(GAUSSIAN_PROCESS_MAX_ROWS, len(y)), dtype=int)
        model = GaussianProcessRegressor(kernel=RBF(1.) + WhiteKernel(.8), optimizer=None, normalize_y=True)
        with observe_convergence_warnings() as observed:
            model.fit(values[subset], log_response[subset])
        parameters = {"kernel": str(model.kernel_), "centers": model.X_train_.tolist(),
                      "weights": model.alpha_.tolist(), "target_log_mean": float(np.mean(log_response[subset])),
                      "target_log_scale": float(np.std(log_response[subset])), "names": names}
        forecast = model.predict
        expression = "exp(mean log outcome + scaled radial-kernel sum)"
        options = model.get_params(deep=False)
        settings.update({**options, "kernel": str(model.kernel_), "subset_count": len(subset),
                         "subset_positions_sha256": state_digest(subset.tolist()),
                         "transformed_fit_inputs": {"design": numeric_input_identity(model.X_train_),
                                                    "response": numeric_input_identity(model.y_train_)}})
        stopping = {"status": "fixed_kernel_cholesky", "iterations": None, "convergence_warnings": observed,
                    "log_marginal_likelihood": float(model.log_marginal_likelihood_value_)}
    else:
        # Fit a fixed ridge prior, then scale its clock terms by the recent-vs-
        # older local shift available at each prediction cutoff.
        model = linear_formula(values, y, names, "ar")
        coefficients = np.array(model.parameters["coefficients"])
        intercept = model.parameters["intercept"]
        parameters = dict(model.parameters, modulation_limit=.5)
        forecast = lambda data: (intercept + data @ coefficients +
                                 np.clip(data[:, -1], -.5, .5) * (data[:, :4] @ coefficients[:4]))
        expression = "exp(base log formula + clipped recent date shift × harmonic contribution)"
        diagnostics = model.convergence
        diagnostics["optimization"]["stopping"]["state_sha256"] = state_digest(parameters)
        return Fitted(expression, parameters, 2 + len(names) * 4,
                      lambda matrix, past: (np.exp(forecast(matrix[:, indices])), np.zeros(len(matrix), dtype=bool)),
                      convergence=diagnostics)
    return Fitted(expression, parameters, 2 + len(names) * 4,
                  lambda matrix, past: (np.exp(forecast(matrix[:, indices])), np.zeros(len(matrix), dtype=bool)),
                  convergence={"optimization": fitted_optimizer(kind, settings, stopping, parameters)})
