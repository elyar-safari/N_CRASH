"""Independent Beta-binomial marginals and finite-concentration hierarchy checks."""

from itertools import accumulate
from math import exp, fsum, isfinite, lgamma, log

from .bayesian_bands import COUNT_INTERVAL, HYPERPRIOR_VERSION, LABELS, METHOD, PRIORS
from .numerical_references import check
from .statistical_references import beta_binomial_mass


CDF_TOLERANCE = 5e-9


def metric(label, saved, value, *, absolute=5e-9, relative=0., probability=False):
    if type(saved) not in (int, float) or not isfinite(saved) or (probability and not 0. <= saved <= 1.):
        return check(METHOD, f"{label} is finite", 0, 1)
    return check(METHOD, label, saved, value, absolute=absolute, relative=relative)


def rise_log(parameter, count, cancel):
    def terms():
        for index in range(count):
            if index % 1024 == 0:
                cancel()
            yield log(parameter + index)

    return fsum(terms())


def joint_log(alpha, counts, cancel):
    size = sum(counts)
    choose = lgamma(size + 1) - fsum(lgamma(count + 1) for count in counts)
    numerator = fsum(rise_log(shape, count, cancel) for shape, count in zip(alpha, counts, strict=True))
    return choose + numerator - rise_log(sum(alpha), size, cancel)


def marginal_checks(prefix, band, saved, mass, observed):
    cdf = list(accumulate(mass))
    size = len(mass) - 1
    mean = fsum(index * value for index, value in enumerate(mass))
    rows = [
        check(METHOD, f"{prefix} band and normalized mass", int(saved["band"] == band
              and abs(fsum(mass) - 1.) <= 2e-14), 1),
        metric(f"{prefix} expected count", saved["expected_holdout_count"], mean, absolute=1e-8, relative=3e-10),
        metric(f"{prefix} marginal posterior mean", saved["posterior_mean_probability"], mean / size, probability=True),
        metric(f"{prefix} observed-count cumulative probability", saved["observed_count_percentile"], cdf[observed],
               probability=True),
    ]
    interval = saved["marginal_count_95"]
    valid = len(interval) == 2 and all(type(value) is int and 0 <= value <= size for value in interval) and interval[0] <= interval[1]
    rows.append(check(METHOD, f"{prefix} valid count interval", int(valid), 1))
    if valid:
        for probability, endpoint in zip(COUNT_INTERVAL, interval, strict=True):
            close = ((endpoint == 0 or cdf[endpoint - 1] <= probability + CDF_TOLERANCE)
                     and cdf[endpoint] >= probability - CDF_TOLERANCE)
            rows.append(check(METHOD, f"{prefix} discrete endpoint {probability:g}", int(close), 1))
        rows.append(check(METHOD, f"{prefix} observed count coverage",
                          int(saved["observed_count_covered"] is (interval[0] <= observed <= interval[1])), 1))
    return rows, mean


def marginal_references(findings, hierarchical, cancel):
    """Check fixed-prior and hierarchical archived counts after cohort reconciliation."""
    training, holdout = findings["training_counts"], findings["holdout_counts"]
    size = sum(holdout)
    masses, posterior, rows = [], [], []
    for prior, fit in zip(PRIORS, findings["fits"], strict=True):
        alpha = [prior + count for count in training]
        total = sum(alpha)
        posterior.append(alpha)
        family = []
        for a, band, observed, saved in zip(alpha, LABELS, holdout, fit["bands"], strict=True):
            mass = beta_binomial_mass(size, a, total - a, cancel)
            checks, _ = marginal_checks(f"Prior {prior:g} · {band}", band, saved, mass, observed)
            rows.extend(checks)
            if hierarchical:
                family.append(mass)
        if hierarchical:
            masses.append(family)

    if not hierarchical:
        if "hierarchical_prediction" in findings:
            rows.append(check(METHOD, "The analytical hierarchy requires a saved contract version", 0, 1))
        return rows, []

    mixture = findings.get("hierarchical_prediction")
    supported = (isinstance(mixture, dict) and type(mixture.get("version")) is int
                 and mixture["version"] == HYPERPRIOR_VERSION and mixture["concentration_grid"] == list(PRIORS)
                 and mixture["prior_weights"] == [1 / len(PRIORS)] * len(PRIORS))
    mixture_rows = [check(METHOD, "Frozen finite concentration hyperprior", int(supported), 1)]
    if not supported:
        return rows, mixture_rows

    evidence = [joint_log([prior] * len(LABELS), training, cancel) for prior in PRIORS]
    pivot = max(evidence)
    raw_weights = [exp(value - pivot) for value in evidence]
    denominator = fsum(raw_weights)
    weights = [value / denominator for value in raw_weights]
    for prior, saved_log, expected_log, saved_weight, expected_weight in zip(
            PRIORS, mixture["training_log_evidence"], evidence, mixture["posterior_weights"], weights, strict=True):
        mixture_rows.append(metric(f"Prior {prior:g} training count log evidence", saved_log, expected_log, absolute=1e-8))
        mixture_rows.append(metric(f"Prior {prior:g} fitted concentration weight", saved_weight, expected_weight,
                                   absolute=1e-9, probability=True))
    mixture_rows.append(metric("Concentration weight sum", fsum(mixture["posterior_weights"]), 1., absolute=1e-12))
    logs = [joint_log(alpha, holdout, cancel) for alpha in posterior]
    pivot = max(logs)
    expected = pivot + log(fsum(weight * exp(value - pivot) for weight, value in zip(weights, logs, strict=True)))
    mixture_rows.append(metric("Hierarchy joint log probability of held-out counts",
                               mixture["joint_holdout_log_probability"], expected, absolute=1e-8))

    for index, (band, observed, saved) in enumerate(zip(LABELS, holdout, mixture["bands"], strict=True)):
        cancel()
        components = [family[index] for family in masses]
        mass = [fsum(weight * value for weight, value in zip(weights, probabilities, strict=True))
                for probabilities in zip(*components, strict=True)]
        prefix = f"Hierarchy · {band}"
        checks, mean = marginal_checks(prefix, band, saved, mass, observed)
        mixture_rows.extend(checks)
        variance = fsum((k - mean) ** 2 * value for k, value in enumerate(mass))
        mixture_rows.append(metric(f"{prefix} predictive count variance", saved["predictive_count_variance"], variance,
                                   absolute=1e-8, relative=2e-8))
    return rows, mixture_rows
