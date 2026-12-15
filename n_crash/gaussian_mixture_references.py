"""Independent scalar checks for a saved two-component log-Gaussian mixture."""

from math import erfc, exp, fsum, isfinite, log, log1p, pi, sqrt, ulp

from .gaussian_mixture_distribution import (GAIN_TOLERANCE, ITERATION_BUDGET, PARAMETER_TOLERANCE, PROBABILITIES,
                                           VARIANCE_FLOOR, VERSION, WEIGHT_FLOOR)
from .numerical_references import check


FIELDS = ("weights", "means", "variances")


def step(sample, row, cancel):
    cancel()
    inverse_variance = [1 / var for var in row["variances"]]
    offset = [log(weight) - .5 * log(2 * pi * var)
              for weight, var in zip(row["weights"], row["variances"], strict=True)]
    a, b = row["means"]
    density, left, right = [], [], []
    for index, value in enumerate(sample):
        if index % 4096 == 0:
            cancel()
        first = offset[0] - .5 * (value - a)**2 * inverse_variance[0]
        second = offset[1] - .5 * (value - b)**2 * inverse_variance[1]
        total = max(first, second) + log1p(exp(-abs(first - second)))
        density.append(total)
        left.append(exp(first - total))
        right.append(exp(second - total))
    average = fsum(density) / len(sample)
    weights, means, variances = [], [], []
    for component in (left, right):
        mass = fsum(component)
        if not mass:
            return average, None
        mean = fsum(w * value for w, value in zip(component, sample, strict=True)) / mass
        variance = fsum(w * (value - mean)**2 for w, value in zip(component, sample, strict=True)) / mass
        weights.append(mass / len(sample))
        means.append(mean)
        variances.append(max(VARIANCE_FLOOR, variance))
    return average, dict(weights=weights, means=means, variances=variances)


def cdf(value, components):
    return fsum(.5 * weight * erfc((mean - value) / (scale * sqrt(2.))) for weight, mean, scale in components)


def reference(values, saved, cancel):
    rows = []

    def require(label, valid):
        rows.append(check("distribution", f"Log-Gaussian mixture {label}", int(bool(valid)), 1))

    def metric(label, actual, expected, *, absolute=2e-10, relative=2e-10):
        if type(actual) not in (int, float) or not isfinite(actual):
            require(f"{label} is finite", False)
        else:
            rows.append(check("distribution", f"Log-Gaussian mixture {label}", actual, expected,
                              absolute=absolute, relative=relative))

    if not isinstance(saved, dict):
        require("saved result is available", False)
        return rows
    logged = sorted(map(log, values))
    count = len(logged)
    origin, width = logged[0], logged[-1] - logged[0]
    require("version and frozen cohort length", saved.get("version") == VERSION and saved.get("observations") == count)
    if width <= 64 * ulp(max(1., logged[-1])):
        expected = "constant_log_sample" if not width else "insufficient_log_resolution"
        require("log resolution guard", saved["status"] == expected)
        return rows
    options = saved["optimization"]
    metric("minimum logged observation", options["log_minimum"], origin, relative=0.)
    metric("logged observation range", options["log_range"], width, relative=0.)
    history = options["history"]
    ledger_valid = (options["method"] == "constrained expectation maximization" and len(history) > 0
                    and options["updates"] == len(history) - 1 <= ITERATION_BUDGET
                    and options["iteration_budget"] == ITERATION_BUDGET and options["variance_floor"] == VARIANCE_FLOOR
                    and options["minimum_resolved_weight"] == WEIGHT_FLOOR
                    and options["likelihood_gain_tolerance"] == GAIN_TOLERANCE
                    and options["parameter_tolerance"] == PARAMETER_TOLERANCE)
    require("optimizer settings and update count", ledger_valid)
    if not ledger_valid:
        return rows
    sample = [(x - origin) / width for x in logged]
    mean = fsum(sample) / count
    variance = max(VARIANCE_FLOOR, fsum((value - mean)**2 for value in sample) / count)
    starts = []
    for p in (.25, .75):
        position = (count - 1) * p
        index = int(position)
        starts.append(sample[index] + (position - index) * (sample[index + 1] - sample[index]))
    previous = None
    expected = dict(weights=[.5, .5], means=starts, variances=[variance, variance])
    stopping = None
    for index, row in enumerate(history):
        require(f"update {index} continues from a valid previous state", expected is not None and stopping is None)
        if expected is None or stopping is not None:
            return rows
        in_domain = (all(len(row[name]) == 2 and all(isfinite(item) for item in row[name]) for name in FIELDS)
                     and all(0 < weight <= 1 for weight in row["weights"])
                     and all(0 <= mean <= 1 + 1e-12 for mean in row["means"])
                     and all(var >= VARIANCE_FLOOR for var in row["variances"]))
        require(f"update {index} constrained component values", in_domain)
        if not in_domain:
            return rows
        for field in FIELDS:
            error = max(abs(value - known) for value, known in zip(row[field], expected[field], strict=True))
            metric(f"update {index} {field} reconstruct independently", error, 0., absolute=3e-10, relative=0.)
        objective, expected = step(sample, row, cancel)
        metric(f"update {index} log density", row["mean_log_density"], objective)
        if previous is not None:
            gain = objective - previous["objective"]
            drift = max(abs(a - b) for field in FIELDS for a, b in zip(row[field], previous[field], strict=True))
            if gain < -1e-10:
                stopping = "numerical_descent"
            elif gain <= GAIN_TOLERANCE and drift <= PARAMETER_TOLERANCE:
                separation = max(abs(row["means"][0] - row["means"][1]), abs(row["variances"][0] - row["variances"][1]))
                stopping = ("fitted" if min(row["weights"]) >= WEIGHT_FLOOR and separation > PARAMETER_TOLERANCE
                            else "components_unresolved")
        previous = dict(row, objective=objective)
    if stopping != "fitted":
        terminal = stopping or ("component_underflow" if expected is None else "iteration_budget_exhausted")
        require("optimizer termination evidence", saved["status"] == terminal
                and (terminal != "iteration_budget_exhausted" or options["updates"] == ITERATION_BUDGET))
        return rows
    components = sorted(zip(row["weights"], row["means"], map(sqrt, row["variances"]), strict=True),
                        key=lambda component: (component[1], component[2]))
    if saved["status"] == "insufficient_quantile_resolution":
        recovered = []
        for p in PROBABILITIES:
            lower, upper = -12., 13.
            for _ in range(70):
                mid = (lower + upper) / 2
                if cdf(mid, components) < p:
                    lower = mid
                else:
                    upper = mid
            recovered.append(exp(origin + width * (lower + upper) / 2))
        require("quantile round-trip resolution guard", any(a >= b for a, b in zip(recovered, recovered[1:]))
                or any(abs(cdf((log(x) - origin) / width, components) - p) > 2e-9
                       for x, p in zip(recovered, PROBABILITIES, strict=True)))
        return rows
    require("fitted positive support and quantile grid", saved["status"] == "fitted" and saved.get("support") == [0., None]
            and saved.get("quantile_probabilities") == list(PROBABILITIES))
    if saved["status"] != "fitted":
        return rows
    for index, (recorded, (weight, mean, scale)) in enumerate(zip(saved["components"], components, strict=True)):
        metric(f"component {index} normalized weight", recorded["weight"], weight)
        metric(f"component {index} log location", recorded["log_location"], origin + width * mean)
        metric(f"component {index} log scale", recorded["log_scale"] / (width * scale), 1., relative=0.)
    metric("mass below observed floor", saved["probability_below_capture_floor"], cdf(-origin / width, components))
    likelihood = count * (previous["objective"] - log(width)) - fsum(logged)
    metric("change-of-variables log likelihood", saved["log_likelihood"], likelihood, absolute=1e-7)
    metric("AIC", saved["aic"], 10 - 2 * likelihood, absolute=1e-7)
    metric("BIC", saved["bic"], 5 * log(count) - 2 * likelihood, absolute=1e-7)
    distance = 0.
    for index, x in enumerate(sample):
        if index % 4096 == 0:
            cancel()
        probability = cdf(x, components)
        distance = max(distance, probability - index / count, (index + 1) / count - probability)
    metric("descriptive KS", saved["ks_distance_descriptive"], distance, relative=0.)
    records = zip(saved["quantiles"], saved["quantile_cdf"], saved["quantile_survival"],
                  saved["quantile_density"], PROBABILITIES, strict=True)
    for index, (value, cumulative, survival, density, p) in enumerate(records):
        if type(value) not in (int, float) or not isfinite(value) or value <= 0:
            require(f"positive finite quantile {index}", False)
            continue
        x = (log(value) - origin) / width
        probability = cdf(x, components)
        metric(f"quantile inversion {index}", probability, p, absolute=2.1e-9, relative=0.)
        metric(f"cumulative probability {index}", cumulative, probability)
        expected_survival = fsum(.5 * weight * erfc((x - mean) / (scale * sqrt(2.)))
                                 for weight, mean, scale in components)
        metric(f"survival probability {index}", survival, expected_survival)
        expected_density = fsum(weight * exp(-.5 * ((x - mean) / scale)**2) / scale for weight, mean, scale in components)
        metric(f"positive density {index}", density, expected_density / (sqrt(2 * pi) * width * value))
    return rows
