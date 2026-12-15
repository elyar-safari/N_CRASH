"""Scalar probability and numerical optimizer references for the fixed five-degree model."""

from math import atan, exp, expm1, fsum, isfinite, log, log1p, pi, sin, sqrt, ulp
from statistics import median

from .numerical_references import check
from .student_distribution import BOUNDS, CALLS, GRADIENT_TOLERANCE, ITERATIONS, LINE_SEARCH_STEPS, PROBABILITIES, VERSION


METHOD = "distribution"
NORMALIZATION = 8 / (3 * pi * sqrt(5))


def distribution_probability(value):
    # z = sqrt(5) tan(theta) gives a cosine-to-the-fourth density in theta.
    angle = atan(value / sqrt(5))
    return .5 + (angle + 2 * sin(2 * angle) / 3 + sin(4 * angle) / 12) / pi


def reference(values, saved, cancel):
    rows = []

    def require(description, matches):
        rows.append(check(METHOD, f"Log-Student-t {description}", int(bool(matches)), 1))

    def metric(description, value, expected, *, absolute=2e-10, relative=2e-10):
        if type(value) not in (int, float) or not isfinite(value):
            require(f"{description} is finite", False)
        else:
            rows.append(check(METHOD, f"Log-Student-t {description}", value, expected, absolute=absolute, relative=relative))

    if not isinstance(saved, dict):
        require("saved result is available", False)
        return rows
    logged = sorted(map(log, values))
    count = len(logged)
    require("version, fixed degrees and sample size", saved.get("version") == VERSION
            and saved.get("observations") == count and saved.get("degrees_of_freedom") == 5)
    width = logged[-1] - logged[0]
    if width <= 64 * ulp(max(1., logged[-1])):
        reason = "constant_log_sample" if not width else "insufficient_log_resolution"
        require("log resolution guard", saved.get("status") == reason)
        return rows
    center = (logged[0] + logged[-1]) / 2
    normalized = [(value - center) / width for value in logged]
    starts = ((median(normalized), log(.2)), (fsum(normalized) / count, log(.5)))

    def objective(location, log_scale):
        cancel()
        standardized = [(value - location) * exp(-log_scale) for value in normalized]
        return log_scale + 3 * fsum(log1p(z * z / 5) for z in standardized) / count

    options = saved["optimization"]
    require("optimizer settings", options["method"] == "L-BFGS-B with analytical gradient"
            and options["bounds"] == [list(pair) for pair in BOUNDS] and options["iteration_budget"] == ITERATIONS
            and options["objective_call_budget"] == CALLS and options["line_search_steps"] == LINE_SEARCH_STEPS
            and options["stationary_gradient_limit"] == GRADIENT_TOLERANCE)
    metric("log midrange", options["location_log_midrange"], center, relative=0.)
    metric("log range", options["scale_log_range"], width, relative=0.)
    attempts = options["attempts"]
    require("two archived initializations", len(attempts) == len(starts))
    if len(attempts) != len(starts):
        return rows

    eligible = []
    for index, (attempt, start) in enumerate(zip(attempts, starts, strict=True)):
        location, log_scale = attempt["final"]
        final = (location, log_scale)
        within = all(lower <= value <= upper for value, (lower, upper) in zip(final, BOUNDS, strict=True))
        require(f"attempt {index} constraint bounds", within)
        if not within:
            return rows
        interior = all(lower < value < upper for value, (lower, upper) in zip(final, BOUNDS, strict=True))
        require(f"attempt {index} bound status", attempt["interior"] is interior)
        for field, actual, expected in zip(("location", "log scale"), attempt["initial"], start, strict=True):
            metric(f"attempt {index} initial {field}", actual, expected, absolute=1e-13, relative=0.)
        optimum = objective(*final)
        metric(f"attempt {index} objective", attempt["objective"], optimum)
        require(f"attempt {index} budget and stop", type(attempt["iterations"]) is int and 0 <= attempt["iterations"] <= ITERATIONS
                and type(attempt["objective_calls"]) is int and 1 <= attempt["objective_calls"] <= CALLS + LINE_SEARCH_STEPS
                and type(attempt["solver_status"]) is int and attempt["converged"] is (attempt["solver_status"] == 0))
        # Compute the central changes as log ratios to avoid subtracting nearly equal objectives.
        scale = exp(log_scale)
        step = 1e-4
        standardized_offsets = [(value - location) / scale for value in normalized]
        location_delta = fsum(log1p(-4 * value * step / (5 + (value + step)**2)) for value in standardized_offsets)
        high_scale = exp(2 * step)
        scale_delta = fsum(log1p(value**2 * high_scale * expm1(-4 * step) / (5 + value**2 * high_scale))
                           for value in standardized_offsets)
        archived_gradient = attempt["gradient"]
        metric(f"attempt {index} scaled location gradient", archived_gradient[0] * scale,
               3 * location_delta / (2 * step * count), absolute=2e-8)
        metric(f"attempt {index} log-scale gradient", archived_gradient[1], 1 + 3 * scale_delta / (2 * step * count),
               absolute=2e-8)
        valid = (interior and attempt["converged"] and attempt["iterations"] <= ITERATIONS
                 and attempt["objective_calls"] <= CALLS and max(map(abs, archived_gradient)) <= GRADIENT_TOLERANCE)
        require(f"attempt {index} selection eligibility", attempt["eligible"] is valid)
        if valid:
            eligible.append((optimum, index))
            require(f"attempt {index} improves the initial objective", optimum <= objective(*start) + 1e-10)

    if not eligible:
        require("no eligible interior optimum", saved["status"] == "no_verified_interior_fit")
        return rows
    selected = options.get("selected_attempt")
    eligible_objectives = {index: value for value, index in eligible}
    selected_valid = type(selected) is int and selected in eligible_objectives
    require("selected eligible optimum", selected_valid and eligible_objectives[selected] <= min(eligible_objectives.values()) + 1e-10)
    if not selected_valid:
        return rows
    relative_location, relative_scale = attempts[selected]["final"]
    location = center + width * relative_location
    scale = width * exp(relative_scale)
    if saved["status"] == "insufficient_quantile_resolution":
        recovered = []
        for probability in PROBABILITIES:
            lower, upper = -10., 10.
            for _ in range(65):
                point = (lower + upper) / 2
                if distribution_probability(point) < probability:
                    lower = point
                else:
                    upper = point
            recovered.append(exp(location + scale * ((lower + upper) / 2)))
        require("quantile round-trip precision guard", any(a >= b for a, b in zip(recovered, recovered[1:]))
                or any(abs(distribution_probability((log(x) - location) / scale) - probability) > 2e-9
                       for x, probability in zip(recovered, PROBABILITIES, strict=True)))
        return rows
    require("fit and positive support", saved["status"] == "fitted" and saved.get("support") == [0., None] and scale > 0.)
    if saved["status"] != "fitted":
        return rows
    metric("physical log location", saved["parameters"]["log_location"], location, relative=0.)
    metric("physical log scale", saved["parameters"]["log_scale"] / scale, 1., relative=0.)
    metric("mass below observed floor", saved["probability_below_capture_floor"], distribution_probability(-location / scale))
    standardized = [(value - location) / scale for value in logged]
    likelihood = count * (log(NORMALIZATION) - log(scale)) - fsum(logged) - 3 * fsum(
        log1p(value * value / 5) for value in standardized)
    metric("change-of-variables log likelihood", saved["log_likelihood"], likelihood, absolute=1e-7)
    metric("AIC with fixed degrees", saved["aic"], 4 - 2 * likelihood, absolute=1e-7)
    metric("BIC with fixed degrees", saved["bic"], 2 * log(count) - 2 * likelihood, absolute=1e-7)
    distance = 0.
    for index, value in enumerate(standardized):
        if index % 256 == 0:
            cancel()
        probability = distribution_probability(value)
        distance = max(distance, probability - index / count, (index + 1) / count - probability)
    metric("descriptive KS", saved["ks_distance_descriptive"], distance, relative=0.)
    require("quantile grid", saved["quantile_probabilities"] == list(PROBABILITIES))
    records = zip(saved["quantiles"], saved["quantile_cdf"], saved["quantile_survival"],
                  saved["quantile_density"], PROBABILITIES, strict=True)
    for index, (x, cdf, survival, density, expected) in enumerate(records):
        if type(x) not in (int, float) or not isfinite(x) or x <= 0:
            require(f"positive finite quantile {index}", False)
            continue
        z = (log(x) - location) / scale
        p = distribution_probability(z)
        metric(f"quantile inversion {index}", p, expected, absolute=2.1e-9, relative=0.)
        metric(f"CDF {index}", cdf, p)
        metric(f"survival {index}", survival, distribution_probability(-z))
        metric(f"positive density {index}", density, NORMALIZATION / ((1 + z * z / 5)**3 * x * scale))
    return rows
