"""Independent profile, probability and score references for Gamma and Weibull fits."""

from math import copysign, exp, expm1, fsum, isfinite, lgamma, log

from .numerical_references import check
from .positive_distributions import FAMILIES, MAX_ITERATIONS, PROBABILITIES, SHAPE_BRACKET, SHAPE_TOLERANCE, VERSION


METHOD = "distribution"
PROBABILITY_TOLERANCE = 2e-10


def digamma_reference(value):
    """Recurrence to a stable asymptotic expansion, independently of scipy.special."""
    correction = 0.
    while value < 16.:
        correction -= 1. / value
        value += 1.
    z = 1. / value**2
    series = z * (1 / 12 - z * (1 / 120 - z * (1 / 252 - z * (1 / 240 - z / 132))))
    return correction + log(value) - .5 / value - series


def gamma_probability(value, shape, scale):
    if value <= 0.:
        return 0.
    scaled = value / scale
    if scaled == float("inf"):
        return 1.
    factor = exp(shape * log(scaled) - scaled - lgamma(shape))
    tolerance = 8e-15
    if scaled < shape + 1:
        term = total = 1. / shape
        for index in range(1, 2049):
            term *= scaled / (shape + index)
            total += term
            if abs(term) <= tolerance * total:
                return min(1., factor * total)
    else:
        # Lentz's continued fraction evaluates the upper integral directly.
        floor = 1e-280
        base, c = scaled + 1. - shape, 1. / floor
        d = running = 1. / base
        for index in range(1, 2049):
            coefficient = index * (shape - index)
            base += 2
            d = base + coefficient * d
            c = base + coefficient / c
            if abs(d) < floor:
                d = copysign(floor, d)
            if abs(c) < floor:
                c = copysign(floor, c)
            d = 1. / d
            change = c * d
            running *= change
            if abs(change - 1.) <= tolerance:
                return max(0., 1. - factor * running)
    raise ArithmeticError("The independent incomplete Gamma calculation did not converge.")


def weibull_probability(value, shape, scale):
    if value <= 0.:
        return 0.
    log_power = shape * (log(value) - log(scale))
    return -expm1(-exp(log_power)) if log_power < 7. else 1.


def scalar_profiles(ordered, name, cancel):
    count = len(ordered)
    if name == "gamma":
        mean = fsum(ordered) / count
        log_ratio_mean = fsum(log(value / mean) for value in ordered) / count

        def objective(shape):
            cancel()
            return log(shape) - digamma_reference(shape) + log_ratio_mean

        return objective, lambda shape: mean / shape
    largest = ordered[-1]
    offsets = [log(value / largest) for value in ordered]
    mean = fsum(offsets) / count

    def evaluate(shape):
        cancel()
        weights = [exp(shape * value) for value in offsets]
        return fsum(weights), fsum(weight * value for weight, value in zip(weights, offsets, strict=True))

    def objective(shape):
        denominator, numerator = evaluate(shape)
        return 1 / shape + mean - numerator / denominator

    return objective, lambda shape: largest * exp((log(evaluate(shape)[0]) - log(count)) / shape)


def log_likelihood(ordered, name, shape, scale):
    count = len(ordered)
    log_scale = log(scale)
    relative_logs = [log(value / scale) for value in ordered]
    if name == "gamma":
        return (shape - 1) * fsum(relative_logs) - fsum(value / scale for value in ordered) - count * (lgamma(shape) + log_scale)
    return count * (log(shape) - log_scale) + (shape - 1) * fsum(relative_logs) - fsum(exp(shape * value) for value in relative_logs)


def fit_reference(ordered, name, saved, cancel):
    rows = []

    def require(label, expected):
        rows.append(check(METHOD, f"{name} {label}", int(bool(expected)), 1))

    def metric(label, observed, expected, *, absolute=2e-10, relative=2e-10):
        if type(observed) not in (int, float) or not isfinite(observed):
            require(f"{label} is finite", False)
        else:
            rows.append(check(METHOD, f"{name} {label}", observed, expected, absolute=absolute, relative=relative))

    count = len(ordered)
    require("frozen observation count", type(saved["observations"]) is int and saved["observations"] == count)
    if ordered[0] == ordered[-1]:
        require("constant sample rejected", saved["status"] == "constant_sample")
        return rows

    objective, scale_at = scalar_profiles(ordered, name, cancel)
    lower, upper = SHAPE_BRACKET
    scores = objective(lower), objective(upper)
    if not scores[0] > 0. > scores[1]:
        require("shape outside the supported bracket", saved["status"] == "shape_outside_supported_range")
        if saved["status"] == "shape_outside_supported_range":
            for index, (observed, expected) in enumerate(zip(saved["bracket_scores"], scores, strict=True)):
                metric(f"out-of-range bracket score {index}", observed, expected)
        return rows

    require("has an interior fitted shape", saved["status"] == "fitted")
    if saved["status"] != "fitted":
        return rows
    for _ in range(55):
        middle = (lower + upper) / 2
        if objective(middle) > 0.:
            lower = middle
        else:
            upper = middle
    shape = (lower + upper) / 2
    scale = scale_at(shape)
    params = saved["parameters"]
    metric("independent profile shape", params["shape"], shape, absolute=2e-9)
    metric("independent profile scale", params["scale"], scale, absolute=2e-9)
    require("fixed zero location and positive shape and scale", params["location"] == 0.
            and SHAPE_BRACKET[0] < params["shape"] < SHAPE_BRACKET[1] and params["scale"] > 0.)
    if not rows[-1]["passed"]:
        return rows

    archived_shape, archived_scale = params["shape"], params["scale"]
    likelihood = log_likelihood(ordered, name, archived_shape, archived_scale)
    metric("log likelihood at the verified parameters", saved["log_likelihood"], likelihood, absolute=1e-8)
    metric("AIC with two free parameters", saved["aic"], 4 - 2 * likelihood, absolute=2e-8)
    metric("BIC with two free parameters", saved["bic"], 2 * log(count) - 2 * likelihood, absolute=2e-8)

    cdf = gamma_probability if name == "gamma" else weibull_probability
    require("normalized support", saved["support"] == [0., None]
            and cdf(-1., archived_shape, archived_scale) == cdf(0., archived_shape, archived_scale) == 0.
            and cdf(float("inf"), archived_shape, archived_scale) == 1.)
    require("quantile probability grid", saved["quantile_probabilities"] == list(PROBABILITIES))
    quantiles = saved["quantiles"]
    positive = all(type(value) in (int, float) and isfinite(value) and value > 0. for value in quantiles)
    require("ordered positive quantiles", positive and all(a < b for a, b in zip(quantiles, quantiles[1:])))
    if positive:
        for expected, value in zip(PROBABILITIES, quantiles, strict=True):
            rows.append(check(METHOD, f"{name} independent CDF of archived {expected:g} quantile",
                              cdf(value, archived_shape, archived_scale), expected, absolute=PROBABILITY_TOLERANCE))
    distance = 0.
    for rank, value in enumerate(ordered):
        if rank % 256 == 0:
            cancel()
        probability = cdf(value, archived_shape, archived_scale)
        distance = max(distance, probability - rank / count, (rank + 1) / count - probability)
    metric("descriptive KS distance", saved["ks_distance_descriptive"], distance, relative=0.)

    optimization = saved["optimization"]
    require("solver and iteration ledger", optimization["solver"] == "brentq_profile_shape"
            and optimization["shape_bracket"] == list(SHAPE_BRACKET)
            and optimization["shape_absolute_tolerance"] == SHAPE_TOLERANCE
            and optimization["iteration_budget"] == MAX_ITERATIONS and type(optimization["iterations"]) is int
            and 1 <= optimization["iterations"] <= MAX_ITERATIONS and type(optimization["objective_calls"]) is int
            and optimization["objective_calls"] == optimization["iterations"] + 1)
    for index, (observed, expected) in enumerate(zip(optimization["bracket_scores"], scores, strict=True)):
        metric(f"bracket score {index}", observed, expected)
    metric("recorded profile score residual", optimization["profile_score"], objective(archived_shape), relative=0.)
    metric("verified first-order profile condition", optimization["profile_score"], 0., relative=0.)
    return rows


def distribution_references(values, saved, cancel):
    valid = (isinstance(saved, dict) and saved.get("version") == VERSION
             and set(saved.get("fitted_distributions", {})) == set(FAMILIES))
    rows = [check(METHOD, "Versioned positive distribution family membership", int(valid), 1)]
    if valid:
        ordered = sorted(map(float, values))
        for name in FAMILIES:
            cancel()
            rows.extend(fit_reference(ordered, name, saved["fitted_distributions"][name], cancel))
    return rows
