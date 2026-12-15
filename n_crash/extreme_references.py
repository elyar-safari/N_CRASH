"""Independent checks for archived extreme-value study results."""

from math import exp, expm1, fsum, isfinite, lgamma, log, log1p, pi

from .extreme_values import (FIT_PROBABILITIES, HILL_PERCENTAGES, MAX_MULTIPLIER, METHOD, MINIMUM_FIT,
                             RETURN_DIAGNOSTICS_VERSION, RETURN_PERIODS, SHAPE_ITERATIONS, SHAPE_RANGE,
                             SHAPE_TOLERANCE, THRESHOLD_FACTORS, VERSION)
from .numerical_references import check


def numeric(label, observed, expected, *, absolute=2e-10, relative=2e-10):
    if type(observed) not in (int, float) or not isfinite(observed):
        return check(METHOD, label, 0, 1)
    return check(METHOD, label, observed, expected, absolute=absolute, relative=relative)


def moments(ordered):
    """Compute unbiased probability-weighted moments with scalar combinatorial weights."""
    count = len(ordered)
    origin = ordered[0]
    shifted = [value - origin for value in ordered]
    beta0 = fsum(shifted) / count
    beta1 = fsum(j * x for j, x in enumerate(shifted)) / (count * (count - 1))
    beta2 = fsum(j * (j - 1) * x for j, x in enumerate(shifted)) / (count * (count - 1) * (count - 2))
    return origin + beta0, 2 * beta1 - beta0, 6 * (beta2 - beta1) + beta0


def gev_l_skewness(shape):
    denominator = expm1(shape * log(2))
    return 2 * (expm1(shape * log(3)) / denominator if denominator else log(3) / log(2)) - 3


def gev_coefficients(shape):
    """L1 = location + scale times the first coefficient, L2 = scale times the second."""
    euler = .5772156649015329
    if abs(shape) < 1e-4:
        linear = (pi**2 / 6 + euler**2) / 2
        quadratic = (euler**3 + euler * pi**2 / 2 + 2 * 1.2020569031595943) / 6
        first = euler + shape * (linear + shape * quadratic)
        second = log(2) * (1 + shape * (euler + log(2) / 2 +
                                        shape * (linear + euler * log(2) / 2 + log(2)**2 / 6)))
        return first, second
    log_gamma = lgamma(1 - shape)
    return expm1(log_gamma) / shape, exp(log_gamma) * expm1(shape * log(2)) / shape


def scalar_transform(value, shape, location, scale):
    z = (value - location) / scale
    return log1p(shape * z) / shape if shape else z


def scalar_cdf(family, transformed):
    if family == "generalized_pareto":
        return -expm1(-transformed)
    return exp(-exp(-transformed)) if transformed > -log(745) else 0.


def scalar_quantile(family, probability, shape, location, scale):
    transformed = -log1p(-probability) if family == "generalized_pareto" else -log(-log(probability))
    return location + scale * (expm1(shape * transformed) / shape if shape else transformed)


def fit_references(family, sample, saved, *, threshold=None):
    label = "GPD" if family == "generalized_pareto" else "GEV"
    if threshold is not None:
        label += f" at {threshold:g}×"
    rows = []

    def require(name, condition):
        rows.append(check(METHOD, f"{label} {name}", int(bool(condition)), 1))

    def number(name, observed, expected, **tolerances):
        rows.append(numeric(f"{label} {name}", observed, expected, **tolerances))

    def status(expected):
        require("fit status", saved["status"] == expected)

    count = len(sample)
    require("fit sample size", type(saved["count"]) is int and saved["count"] == count)
    if count < MINIMUM_FIT:
        status("insufficient_sample")
        require("minimum sample size", saved.get("minimum") == MINIMUM_FIT)
        return rows
    ordered = sorted(map(float, sample))
    if ordered[0] == ordered[-1]:
        status("constant_sample")
        return rows

    l1, l2, l3 = moments(ordered)
    lower, upper = SHAPE_RANGE
    if family == "generalized_pareto":
        shape = 2 - l1 / l2
        if not lower < shape < upper:
            status("shape_outside_supported_range")
            return rows
        location, scale = 0., l1 * (1 - shape)
    else:
        skewness = l3 / l2
        if not gev_l_skewness(lower) < skewness < gev_l_skewness(upper):
            status("shape_outside_supported_range")
            return rows
        for _ in range(55):
            mid = (lower + upper) / 2
            if gev_l_skewness(mid) < skewness:
                lower = mid
            else:
                upper = mid
        shape = (lower + upper) / 2
        first, second = gev_coefficients(shape)
        scale = l2 / second
        location = l1 - scale * first

    if scale <= 0 or min(1 + shape * (ordered[index] - location) / scale for index in (0, -1)) <= 0:
        status("observations_outside_fitted_support")
        return rows
    status("fitted")
    if saved["status"] != "fitted":
        return rows

    for index, (observed, expected) in enumerate(zip(saved["sample_l_moments"], (l1, l2, l3), strict=True), 1):
        number(f"sample L{index}", observed, expected, absolute=max(1e-12, abs(l1) * 2e-14))
    params = saved["parameters"]
    number("shape", params["shape"], shape)
    # A 1e-11 shape stopping tolerance can amplify into large absolute differences at the multiplier limit.
    number("location", params["location"], location, absolute=max(2e-10, l2 * 1e-9))
    number("scale", params["scale"], scale)
    saved_lower, saved_upper = saved["support"]
    if family == "generalized_pareto":
        number("lower support", saved_lower, 0., absolute=0., relative=0.)
    elif params["shape"] > 0:
        number("lower support", saved_lower, params["location"] - params["scale"] / params["shape"])
    else:
        require("unbounded lower support", saved_lower is None)
    if params["shape"] < 0:
        number("upper support", saved_upper, params["location"] - params["scale"] / params["shape"])
    else:
        require("unbounded upper support", saved_upper is None)
    number("minimum support margin",
           min(1 + params["shape"] * (ordered[i] - params["location"]) / params["scale"] for i in (0, -1)),
           min(1 + shape * (ordered[i] - location) / scale for i in (0, -1)), absolute=1e-9)
    require("quantile probability grid", saved["quantile_probabilities"] == list(FIT_PROBABILITIES))
    for probability, observed in zip(FIT_PROBABILITIES, saved["quantiles"], strict=True):
        number(f"quantile {probability:g}", observed, scalar_quantile(family, probability, shape, location, scale),
               absolute=max(2e-10, l2 * 1e-9))
    # Compare the statistic at the archived parameters after checking those parameters against the independent fit.
    # The two samples can be arbitrarily close to a finite support endpoint.
    xi, loc, sigma = (params[name] for name in ("shape", "location", "scale"))
    transformed = [scalar_transform(value, xi, loc, sigma) for value in ordered]
    cdf = [scalar_cdf(family, t) for t in transformed]
    distance = max(max(probability - rank / count, (rank + 1) / count - probability)
                   for rank, probability in enumerate(cdf))
    number("descriptive KS distance", saved["ks_distance_descriptive"], distance)
    if family == "generalized_pareto":
        likelihood = -count * log(sigma) - (1 + xi) * fsum(transformed)
        parameters = 2
    else:
        likelihood = -count * log(sigma) - fsum((1 + xi) * t + exp(-t) for t in transformed)
        parameters = 3
    number("log likelihood at L-moment fit", saved["log_likelihood_at_l_moment_fit"], likelihood, absolute=5e-10)
    require("free parameters", type(saved["free_parameters"]) is int and saved["free_parameters"] == parameters)

    solver = saved["solver"]
    if family == "generalized_pareto":
        require("closed-form solver", solver == {"method": "closed_form_l_moment_match"})
    else:
        require("solver settings and bounded work", solver["method"] == "brentq_l_skewness"
                and solver["shape_bracket"] == list(SHAPE_RANGE) and solver["absolute_shape_tolerance"] == SHAPE_TOLERANCE
                and solver["max_iterations"] == SHAPE_ITERATIONS and type(solver["iterations"]) is int
                and 1 <= solver["iterations"] <= SHAPE_ITERATIONS and type(solver["objective_calls"]) is int
                and solver["objective_calls"] == solver["iterations"] + 1)
        number("solver objective residual", solver["residual"], gev_l_skewness(params["shape"]) - l3 / l2)
        require("solver convergence", abs(solver["residual"]) <= 1e-9)
    return rows


def chi_square_even_cdf(value, half_degrees, cancel):
    """Even-degree chi-square CDF as the complement of a Poisson lower tail."""
    half = value / 2
    log_half = log(half)

    def terms():
        for index in range(half_degrees):
            if index % 512 == 0:
                cancel()
            yield exp(-half + index * log_half - lgamma(index + 1))

    return 1 - fsum(terms())


def extreme_references(values, saved, threshold, block_size, synthetic_iid_pareto, cancel):
    """Reconstruct released samples and all archived tail evidence using scalar checks."""
    ordered = sorted(map(float, values))
    excess = [value - threshold for value in ordered if value > threshold]
    maxima = [float(max(values[i:i + block_size])) for i in range(0, len(values) - block_size + 1, block_size)]
    peaks, blocks = saved["peaks_over_threshold"], saved["block_maxima"]
    conditions = {
        "Extreme-value study version": saved["study_version"] == VERSION,
        "Fixed threshold": peaks["threshold"] == threshold,
        "Strict exceedances and threshold ties": type(peaks["strict_exceedances"]) is int
        and peaks["strict_exceedances"] == len(excess) and type(peaks["ties_at_threshold"]) is int
        and peaks["ties_at_threshold"] == sum(value == threshold for value in ordered),
        "Complete chronological block dimensions": type(blocks["block_size_observed_rounds"]) is int
        and blocks["block_size_observed_rounds"] == block_size and type(blocks["complete_blocks"]) is int
        and blocks["complete_blocks"] == len(maxima) and type(blocks["discarded_final_observations"]) is int
        and blocks["discarded_final_observations"] == len(ordered) % block_size,
        "Retained block maxima in time order": blocks["maxima"] == maxima,
    }
    rows = [check(METHOD, label, int(passed), 1) for label, passed in conditions.items()]

    for percentage, row in zip(HILL_PERCENTAGES, saved["hill_sensitivity"], strict=True):
        cancel()
        count = len(ordered) * percentage // 100
        floor = ordered[-count - 1]
        top = ordered[-count:]
        counts_correct = (type(row["tail_percent"]) is int and row["tail_percent"] == percentage
                          and type(row["upper_order_statistics"]) is int and row["upper_order_statistics"] == count
                          and type(row["tied_at_floor_in_top_k"]) is int
                          and row["tied_at_floor_in_top_k"] == sum(value == floor for value in top))
        rows.extend((check(METHOD, f"Hill {percentage}% sample and ties", int(counts_correct), 1),
                     numeric(f"Hill {percentage}% floor", row["order_statistic_floor"], floor, absolute=0., relative=0.),
                     numeric(f"Hill {percentage}% shape", row["hill_shape"],
                             fsum(log1p((value - floor) / floor) for value in top) / count)))
    rows.extend(fit_references("generalized_pareto", excess, peaks["generalized_pareto"], threshold=threshold))
    sensitivity_thresholds = [threshold * factor for factor in THRESHOLD_FACTORS
                              if threshold * factor <= MAX_MULTIPLIER]
    for cutoff, entry in zip(sensitivity_thresholds, saved["threshold_sensitivity"], strict=True):
        cancel()
        strict = [value - cutoff for value in ordered if value > cutoff]
        passed = (entry["threshold"] == cutoff and type(entry["strict_exceedances"]) is int
                  and entry["strict_exceedances"] == len(strict) and type(entry["ties_at_threshold"]) is int
                  and entry["ties_at_threshold"] == sum(value == cutoff for value in ordered))
        rows.append(check(METHOD, f"Threshold sensitivity at {cutoff:g}× membership", int(passed), 1))
        rows.extend(fit_references("generalized_pareto", strict, entry["generalized_pareto"], threshold=cutoff))
    cancel()
    rows.extend(fit_references("gev", maxima, blocks["gev"]))

    interval = saved["threshold_shape_uncertainty"]
    has_interval = synthetic_iid_pareto and bool(excess)
    expected_status = "available" if has_interval else "unavailable"
    rows.append(check(METHOD, "Fixed-threshold interval eligibility", int(interval["status"] == expected_status), 1))
    if not has_interval:
        rows.append(check(METHOD, "Unavailable uncertainty has no synthetic interval",
                          int(set(interval) == {"status", "reason"}), 1))
    elif interval["status"] == "available":
        count = len(excess)
        log_sum = fsum(log1p(value / threshold) for value in excess)
        rows.append(check(METHOD, "Conditional Pareto sampling model",
                          int(interval["model"] == "fixed-threshold conditional IID Pareto"
                              and type(interval["conditional_exceedances"]) is int
                              and interval["conditional_exceedances"] == count), 1))
        rows.append(numeric("Conditional Pareto shape", interval["shape"], log_sum / count))
        low, high = interval["shape_95"]
        valid = all(type(value) in (int, float) and isfinite(value) and value > 0 for value in (low, high)) and low < high
        rows.append(check(METHOD, "Conditional Pareto interval endpoint order", int(valid), 1))
        if valid:
            for endpoint, target in ((low, .975), (high, .025)):
                rows.append(numeric(f"Conditional Pareto interval CDF at {target:g}",
                                    chi_square_even_cdf(2 * log_sum / endpoint, count, cancel), target, absolute=1e-8))
    return rows

def return_diagnostic_references(values, findings, enabled, cancel):
    archived = findings.get("return_diagnostics")
    if not enabled:
        return [check(METHOD, "Legacy EVT result has its original contract", int(archived is None), 1)]
    if not isinstance(archived, dict):
        return [check(METHOD, "Versioned EVT return diagnostics present", 0, 1)]
    rows = []

    def require(label, valid):
        rows.append(check(METHOD, label, int(bool(valid)), 1))

    def compare(label, actual, expected):
        if expected is None:
            require(label, actual is None)
        else:
            rows.append(numeric(label, actual, expected))

    require("EVT return diagnostics version", archived["version"] == RETURN_DIAGNOSTICS_VERSION)
    peaks, blocks = findings["peaks_over_threshold"], findings["block_maxima"]
    for entry, saved in zip((peaks, *findings["threshold_sensitivity"]), archived["mean_excess"], strict=True):
        cancel()
        threshold = entry["threshold"]
        misses = [float(value) - threshold for value in values if value > threshold]
        require("Mean-excess population", saved["threshold"] == threshold
                and type(saved["strict_exceedances"]) is int and saved["strict_exceedances"] == len(misses))
        compare(f"Empirical mean excess above {threshold:g}", saved["empirical_mean_excess"],
                fsum(misses) / len(misses) if misses else None)
        fit = entry["generalized_pareto"]
        model_mean = None
        if fit["status"] == "fitted":
            # The fitted GPD's first L-moment is its mean.
            model_mean = fit["sample_l_moments"][0]
        compare(f"Fitted mean excess above {threshold:g}", saved["fitted_mean_excess"], model_mean)

    threshold = peaks["threshold"]
    rate = sum(value > threshold for value in values) / len(values)
    compare("Observed threshold exceedance rate", archived["peaks_exceedance_rate"], rate)
    exposures = len(values)
    families = ((archived["observed_round_return_levels"], peaks["generalized_pareto"], exposures, rate, threshold),
                (archived["complete_block_return_levels"], blocks["gev"], len(blocks["maxima"]), 1., None))
    for entries, fit, count, mass, floor in families:
        label = "GPD round" if floor is not None else "GEV block"
        for period, row in zip(RETURN_PERIODS, entries, strict=True):
            cancel()
            probability = 1. / period
            require(f"{label} return-level period and sample flag", type(row["period"]) is int
                    and row["period"] == period and row["beyond_sample_length"] is (period > count))
            compare(f"{label} {period} exceedance probability", row["exceedance_probability"], probability)
            expected = None
            status = "fit_unavailable"
            if fit["status"] == "fitted":
                if probability > mass:
                    status = "below_threshold"
                else:
                    params = fit["parameters"]
                    shape, scale = params["shape"], params["scale"]
                    if floor is None:
                        coordinate = -log(-log1p(-probability))
                        location = params["location"]
                    else:
                        coordinate = log(mass * period)
                        location = floor
                    expected = location + scale * (expm1(shape * coordinate) / shape if shape else coordinate)
                    status = "estimated"
            require(f"{label} {period} return-level status", row["status"] == status)
            compare(f"{label} {period} return level", row["level"], expected)
    return rows
