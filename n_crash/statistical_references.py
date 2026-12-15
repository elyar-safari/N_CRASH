"""Independent references for the archived distribution comparison family."""

from bisect import bisect_left, bisect_right
from collections import Counter
from itertools import accumulate
from math import erfc, exp, factorial, fsum, isfinite, lgamma, log, log1p, log2, sqrt
from statistics import NormalDist, median, pstdev

import numpy as np

from .information_metrics import ENTROPY_RADIUS_SD, MAX_SAMPLE_ENTROPY_OBSERVATIONS, VERSION as INFORMATION_METRICS_VERSION
from .numerical_references import check
from .sequence_references import pacf_references, saved_change_references


FAMILY = ("Mann–Whitney", "KS", "Anderson–Darling", "Kruskal–Wallis", "Median difference permutation")
SAMPLING_WORK_LIMIT = 2_000_000


def probability(value):
    return type(value) in (float, int) and 0 <= value <= 1


def metric(label, actual, expected, *, absolute=0., relative=1e-11, bounded=False):
    valid = probability(actual) if bounded else type(actual) in (int, float) and isfinite(actual)
    if not valid:
        return check("distribution", label, 0, 1)
    return check("distribution", label, actual, expected, absolute=absolute, relative=relative)


def adjustment_references(comparisons, expected_family):
    """Apply the prefix maximum and suffix minimum definitions to named hypotheses."""
    valid_family = isinstance(comparisons, dict) and set(comparisons) == set(expected_family)
    rows = [check("distribution", "Multiple-comparison family membership", int(valid_family), 1)]
    if not valid_family:
        return {"order": []}, rows
    fields = ("p", "holm", "benjamini_hochberg")
    valid = all(isinstance(entry, dict) and all(probability(entry.get(field)) for field in fields)
                for entry in comparisons.values())
    rows.append(check("distribution", "Multiple-comparison probability bounds and fields", int(valid), 1))
    if not valid:
        return {"order": []}, rows
    order = sorted(comparisons, key=lambda name: (comparisons[name]["p"], name))
    raw = [comparisons[name]["p"] for name in order]
    size = len(raw)
    expected = {"holm": [min(1., max(raw[j] * (size - j) for j in range(i + 1))) for i in range(size)],
                "benjamini_hochberg": [min(1., min(raw[j] * size / (j + 1) for j in range(i, size)))
                                       for i in range(size)]}
    for field, calculated in expected.items():
        saved = [comparisons[name][field] for name in order]
        monotone = all(left <= right and (p < q or left == right)
                       for left, right, p, q in zip(saved, saved[1:], raw, raw[1:]))
        rows.append(check("distribution", f"{field} stepwise monotonicity and ties", int(monotone), 1))
        rows.extend(metric(f"{name} {field}", actual, reference, bounded=True)
                    for name, actual, reference in zip(order, saved, calculated, strict=True))
    return {"order": order, "raw": raw, **expected}, rows


def exact_ks_tail(left, right, boundary, cancel):
    """Probability of crossing the observed two-sample ECDF gap under random ranks."""
    if boundary == 0:
        return 1.
    if left == right:
        # Reflection on the symmetric rank lattice, using successive binomial ratios.
        stride = boundary // left
        ratio, factors, sign = 1., [], 1
        for offset in range(1, left + 1):
            ratio *= (left - offset + 1) / (left + offset)
            if offset % stride == 0:
                factors.append(sign * ratio)
                sign = -sign
        return min(1., max(0., 2 * fsum(factors)))
    if left + right > 2400:
        return None
    interior = [0.] * (right + 1)
    interior[0] = 1.
    escaped = []
    for a in range(left + 1):
        cancel()
        for b in range(right + 1):
            remaining = left + right - a - b
            mass = interior[b]
            interior[b] = 0.
            if not mass or not remaining:
                continue
            if a < left:
                step = mass * (left - a) / remaining
                if abs((a + 1) * right - b * left) >= boundary:
                    escaped.append(step)
                else:
                    interior[b] = step
            if b < right:
                step = mass * (right - b) / remaining
                if abs(a * right - (b + 1) * left) >= boundary:
                    escaped.append(step)
                else:
                    interior[b + 1] += step
    return min(1., fsum(escaped))


def two_sample_references(first, second, cancel):
    """Rebuild the ECDF gap and Scholz–Stephens two-sample midrank score."""
    left, right = len(first), len(second)
    count = left + right
    first_counts, second_counts = Counter(first), Counter(second)
    a = b = gap = 0
    summands = []
    for value in sorted(first_counts.keys() | second_counts.keys()):
        x, y = first_counts[value], second_counts[value]
        width = x + y
        pooled_midrank = a + b + width / 2
        delta = count * (a + x / 2) - left * pooled_midrank
        spread = pooled_midrank * (count - pooled_midrank) - count * width / 4
        summands.append(width * delta**2 / spread)
        a, b = a + x, b + y
        gap = max(gap, abs(a * right - b * left))
    cancel()
    h = fsum(1 / j for j in range(1, count))
    partial, terms = 0., []
    # Sum 1/(i*j) for i,j in [2,N-1] with i+j >= N+1.
    for i in range(2, count):
        partial += 1 / (count + 1 - i)
        terms.append(partial / i)
    g = fsum(terms)
    inverse_sizes = 1 / left + 1 / right
    aa = 4 * g - 6 + (10 - 6 * g) * inverse_sizes
    bb = 12 * g + 8 * h - 22 + (2 * g - 14 * h - 4) * inverse_sizes
    cc = 36 * h + 4 + (2 * h - 6) * inverse_sizes
    variance = (((aa * count + bb) * count + cc) * count + 24) / ((count - 1) * (count - 2) * (count - 3))
    unscaled = fsum(summands) * inverse_sizes * (count - 1) / count**2
    ad = (unscaled - 1) / sqrt(variance)
    # Quadratic least-squares fit to log tail probabilities in the published two-sample table.
    ad_p = .25 if ad < .325 else .001 if ad > 6.546 else exp((.01819809457411148 * ad - 1.0082265644652522) * ad - 1.0777702798204851)
    ks_p = exact_ks_tail(left, right, gap, cancel) if max(left, right) <= 10_000 else None
    return {"KS": {"statistic": gap / (left * right), "p": ks_p}, "Anderson–Darling": {"statistic": ad, "p": ad_p}}


def interpolated_quantile(ordered, q):
    index = q * (len(ordered) - 1)
    lower = int(index)
    left, right = ordered[lower], ordered[min(lower + 1, len(ordered) - 1)]
    fraction = index - lower
    return left + (right - left) * fraction if fraction < .5 else right - (right - left) * (1 - fraction)


def distribution_archive_references(values, findings, ranks, seed, draws, cancel):
    """Check additional descriptors, sampling receipts and chronological adjusted p-values."""
    values = list(map(float, values))
    ordered = sorted(values)
    count = len(values)
    varying = ordered[0] != ordered[-1]
    tests = findings.get("chronological_comparisons")
    adjustment, rows = adjustment_references(tests, FAMILY if varying else ())
    middle = median(ordered)
    mad = median(abs(value - middle) for value in ordered)
    outliers = findings.get("outliers_beyond_scaled_3_5_mad")
    if mad > 0:
        rows.append(metric("MAD outlier count", outliers, sum(abs(value - middle) > 3.5 * 1.4826 * mad for value in ordered), relative=0.))
    else:
        rows.append(check("distribution", "MAD outlier count unavailable", int(outliers is None), 1))
    histogram = findings["histogram"]
    logged = [log(value) for value in ordered]
    edges, observed = histogram["log_edges"], histogram["count"]
    expected_edges = ([logged[0] + j * (logged[-1] - logged[0]) / 30 for j in range(31)] if varying
                      else [logged[0] - .5, logged[0] + .5])
    edge_ok = len(edges) == len(expected_edges) and all(abs(x - y) <= 1e-13 for x, y in zip(edges, expected_edges))
    rows.append(check("distribution", "Log histogram edges", int(edge_ok), 1))
    if edge_ok and len(observed) == len(edges) - 1:
        expected = [0] * len(observed)
        for value in logged:
            expected[max(0, min(len(expected) - 1, bisect_right(edges, value) - 1))] += 1
        # log implementations may land on opposite sides of a floating-point edge.
        ambiguous = sum(any(abs(value - edges[j]) <= 8e-15 for j in (index - 1, index) if 0 < j < len(edges) - 1)
                        for value in logged for index in (bisect_right(edges, value),))
        tally_error = sum(abs(a - b) for a, b in zip(observed, expected, strict=True))
        valid = all(type(value) is int and value >= 0 for value in observed)
        rows.append(check("distribution", "Log histogram counts and boundary rounding", int(valid and sum(observed) == count
                          and tally_error <= 2 * ambiguous), 1))
    else:
        rows.append(check("distribution", "Log histogram counts and boundary rounding", 0, 1))

    midpoint = (count + 1) // 2
    raw = {}
    if varying:
        raw.update(two_sample_references(values[:midpoint], values[midpoint:], cancel))
        raw["Mann–Whitney"] = {"p": ranks["mann_whitney"]["p"]}
        raw["Kruskal–Wallis"] = {"p": ranks["kruskal_wallis"]["p"]}
    if count * draws <= SAMPLING_WORK_LIMIT:
        rng = np.random.default_rng(seed)
        bootstrap = []
        for _ in range(draws):
            cancel()
            bootstrap.append(median(values[i] for i in rng.integers(count, size=count)))
        bootstrap.sort()
        for q, actual in zip((.025, .975), findings["median_bootstrap_95"], strict=True):
            rows.append(metric(f"Median bootstrap quantile {q:g}", actual, interpolated_quantile(bootstrap, q)))
        if varying:
            observed_gap = abs(median(values[:midpoint]) - median(values[midpoint:]))
            exceedances = 0
            for _ in range(draws):
                cancel()
                indices = rng.permutation(count)
                gap = abs(median(values[i] for i in indices[:midpoint]) - median(values[i] for i in indices[midpoint:]))
                exceedances += gap >= observed_gap
            raw["Median difference permutation"] = {"statistic": observed_gap, "p": (1 + exceedances) / (1 + draws)}
    if isinstance(tests, dict):
        for name, fields in raw.items():
            if name in ("Mann–Whitney", "Kruskal–Wallis"):
                continue  # Checked in the rank receipt using family-specific rounding bounds.
            entry = tests.get(name)
            for field, reference in fields.items():
                if reference is not None:
                    rows.append(metric(f"{name} raw {field}", entry.get(field) if isinstance(entry, dict) else None,
                                       reference, absolute=1e-300 if field == "p" else 2e-12,
                                       relative=2e-10, bounded=field == "p"))
    return {"adjustment": adjustment, "raw_references": raw, "sampling_work_limit": SAMPLING_WORK_LIMIT,
            "sampling_reconstructed": count * draws <= SAMPLING_WORK_LIMIT}, rows


def beta_fraction(a, b, x):
    """Evaluate the incomplete-beta continued fraction with bounded iterations."""
    def nonzero(value):
        return value if abs(value) >= 1e-280 else 1e-280

    product = d = 1 / nonzero(1 - (a + b) * x / (a + 1))
    c = 1.
    for m in range(1, 2001):
        even = 2 * m
        for coefficient in (m * (b - m) * x / ((a + even - 1) * (a + even)),
                            -(a + m) * (a + b + m) * x / ((a + even) * (a + even + 1))):
            d = 1 / nonzero(1 + coefficient * d)
            c = nonzero(1 + coefficient / c)
            delta = c * d
            product *= delta
        if abs(delta - 1) <= 8e-15:
            return product
    raise ArithmeticError("Beta reference did not converge.")


def beta_probability(a, b, x):
    if x <= 0. or x >= 1.:
        return float(x >= 1.)
    if x > (a + 1) / (a + b + 2):
        return 1 - beta_probability(b, a, 1 - x)
    prefactor = exp(lgamma(a + b) - lgamma(a) - lgamma(b) + a * log(x) + b * log1p(-x))
    return prefactor * beta_fraction(a, b, x) / a


def posterior_references(values, findings, configuration, cancel):
    count = len(values)
    hits = sum(float(value) > configuration.threshold for value in values)
    rows = [check("bayesian", "Frozen strict threshold hit count", findings["hits"], hits),
            check("bayesian", "Frozen strict threshold", findings["threshold_strictly_above"], configuration.threshold)]
    priors = tuple(dict.fromkeys((tuple(configuration.prior), (.5, .5), (1., 1.), (2., 8.))))
    saved = findings["priors"]
    rows.append(check("bayesian", "Archived prior family", int([list(prior) for prior in priors] == [r["prior"] for r in saved]), 1))
    rng = np.random.default_rng(configuration.seed)
    for index, ((a, b), row) in enumerate(zip(priors, saved), 1):
        cancel()
        alpha, beta = a + hits, b + count - hits
        prefix = f"Posterior {index}"
        rows.extend((check("bayesian", prefix + " alpha", row["posterior"][0], alpha),
                     check("bayesian", prefix + " beta", row["posterior"][1], beta),
                     check("bayesian", prefix + " mean", row["mean"], alpha / (alpha + beta), absolute=2e-14)))
        for target, endpoint in zip((.025, .975), row["credible_95"], strict=True):
            mass = beta_probability(alpha, beta, endpoint) if probability(endpoint) else -1.
            # Fractional boundary shapes can round a valid inverse probability to exactly zero or one.
            rounding = ((target <= beta_probability(alpha, beta, np.nextafter(0., 1.))) if endpoint == 0.
                        else (target >= beta_probability(alpha, beta, np.nextafter(1., 0.))) if endpoint == 1. else False)
            rows.append(check("bayesian", f"{prefix} credible endpoint {target:g} forward mass",
                              target if rounding else mass, target, absolute=5e-8))
        probabilities = rng.beta(alpha, beta, configuration.draws)
        replica = rng.binomial(count, probabilities)
        ordered = sorted(map(int, replica))
        for q, actual in zip((.025, .975), row["predictive_count_95"], strict=True):
            rows.append(check("bayesian", f"{prefix} predictive count quantile {q:g}", actual,
                              interpolated_quantile(ordered, q), absolute=3e-11))
        tail = sum(abs(int(value) - count * p) >= abs(hits - count * p) for value, p in zip(replica, probabilities))
        rows.append(check("bayesian", prefix + " posterior predictive tail", row["posterior_predictive_tail"],
                          tail / configuration.draws, absolute=2e-14))
    return rows



def beta_binomial_mass(size, alpha, beta, cancel):
    """Build normalized probabilities from adjacent Beta-binomial mass ratios."""
    logs = [0.]
    for k in range(size):
        if k % 1024 == 0:
            cancel()
        ratio = (size - k) * (alpha + k) / ((k + 1) * (beta + size - k - 1))
        logs.append(logs[-1] + log(ratio))
    mode = max(logs)
    weights = [exp(item - mode) for item in logs]
    divisor = fsum(weights)
    return [weight / divisor for weight in weights]


def predictive_count_references(values, settings, archived_counts, cancel):
    """Reconstruct a Beta-binomial mass by log-ratio recursion and normalize it."""
    count = len(values)
    hits = sum(float(value) > settings.threshold for value in values)
    priors = tuple(dict.fromkeys((tuple(settings.prior), (.5, .5), (1., 1.), (2., 8.))))
    rows = [check("bayesian", "Exact predictive count prior family",
                  int([list(item) for item in priors] == [row.get("prior") for row in archived_counts]), 1)]
    for index, ((a, b), saved) in enumerate(zip(priors, archived_counts), 1):
        alpha, beta = a + hits, b + count - hits
        mass = beta_binomial_mass(count, alpha, beta, cancel)
        cdf = list(accumulate(mass))
        mean = fsum(k * value for k, value in enumerate(mass))
        variance = fsum((k - mean) ** 2 * value for k, value in enumerate(mass))
        prefix = f"Exact predictive count {index}"
        rows.extend((
            check("bayesian", f"{prefix} normalized mass", fsum(mass), 1., absolute=2e-14),
            check("bayesian", f"{prefix} sample size and observed count",
                  int(saved.get("size") == count and saved.get("observed_count") == hits), 1),
            check("bayesian", f"{prefix} mean", saved["mean_count"], mean, absolute=1e-10, relative=2e-10),
            check("bayesian", f"{prefix} variance", saved["variance_count"], variance, absolute=1e-10, relative=2e-9),
            check("bayesian", f"{prefix} observed-count CDF", saved["observed_count_percentile"], cdf[hits],
                  absolute=5e-9),
        ))
        for probability_level, endpoint in zip((.025, .975), saved["predictive_count_95"], strict=True):
            # Adjacent discrete quantiles are indistinguishable when the target is on a CDF jump boundary.
            valid = (type(endpoint) is int and 0 <= endpoint <= count
                     and (endpoint == 0 or cdf[endpoint - 1] <= probability_level + 5e-9)
                     and cdf[endpoint] >= probability_level - 5e-9)
            rows.append(check("bayesian", f"{prefix} discrete quantile {probability_level:g}", int(valid), 1))
    return rows


def wilson_references(calculation):
    method = calculation["method"]
    findings = calculation["findings"]
    trials = findings["trials"] if "trials" in findings else findings["design"]["draws"]
    z = NormalDist().inv_cdf(.975)
    multiplier = 1 + z**2 / trials
    rows = []
    for key, item in findings.items():
        if not isinstance(item, dict) or "interval_95" not in item:
            continue
        rate = item["rate"]
        count = item.get("count", round(rate * trials))
        expected = count / trials
        center = (expected + z**2 / (2 * trials)) / multiplier
        radius = z * sqrt(expected * (1 - expected) / trials + z**2 / (4 * trials**2)) / multiplier
        rows.extend((check(method, f"{key} trial rate", rate, expected, absolute=2e-14),
                     check(method, f"{key} Wilson lower bound", item["interval_95"][0], max(0., center - radius), absolute=2e-13),
                     check(method, f"{key} Wilson upper bound", item["interval_95"][1], min(1., center + radius), absolute=2e-13)))
    return rows


def serial_references(logged, findings, threshold, acf):
    n = len(logged)
    if not acf:
        return []  # The archived numerical centering can retain a machine-rounding residual.
    rows = [check("randomness", f"Archived autocorrelation lag {lag}", actual, expected, absolute=2e-12)
            for lag, (actual, expected) in enumerate(zip(findings["acf"], acf, strict=True), 1)]
    q = n * (n + 2) * fsum(value**2 / (n - lag) for lag, value in enumerate(acf, 1))
    test = findings["tests"]["Ljung–Box"]
    half = q / 2
    tail = exp(-half) * fsum(half**j / factorial(j) for j in range(5))
    rows.extend((check("randomness", "Ljung–Box archived Q", test["effect"], q, absolute=2e-10, relative=2e-12),
                 check("randomness", "Ljung–Box chi-square tail", test["p"], tail, absolute=2e-12)))
    threshold_log = log(threshold)
    labels = [value >= threshold_log for value in logged]
    a = int(sum(labels))
    b = n - a
    if a and b:
        observed = 1 + sum(left != right for left, right in zip(labels, labels[1:]))
        expected = 1 + 2 * a * b / n
        variance = 2 * a * b * (2 * a * b - n) / (n * n * (n - 1))
        if variance > 0:
            test = findings["tests"]["Runs"]
            rows.extend((check("randomness", "Archived threshold runs effect", test["effect"], observed - expected, absolute=2e-12),
                         check("randomness", "Archived threshold runs probability", test["p"],
                               erfc(abs(observed - expected) / sqrt(2 * variance)), absolute=2e-12)))
    return rows


def randomness_diagnostics_references(values, findings, configuration, cancel):
    logged = np.log(values)
    acf, pacf, pacf_rows = pacf_references(logged, findings.get("pacf"))
    change, change_rows = saved_change_references(logged, findings, configuration.draws, configuration.seed, cancel)
    rows = serial_references(logged, findings, configuration.threshold, acf)
    return ({"pacf": pacf, "change_point": change}, rows, pacf_rows, change_rows)


def information_entropy(counts):
    total = sum(counts.values())
    return fsum(-frequency / total * log2(frequency / total) for frequency in counts.values())


def information_contingency(groups):
    pairs = Counter(zip(groups[:-1], groups[1:]))
    left, right = Counter(groups[:-1]), Counter(groups[1:])
    size = len(groups) - 1
    mutual = fsum(count / size * log2(count * size / (left[a] * right[b]))
                  for (a, b), count in pairs.items())
    conditional = fsum(-count / size * log2(count / left[a]) for (a, _), count in pairs.items())
    return pairs, conditional, max(0., mutual)


def information_archive_references(values, findings, configuration, cancel):
    """Recompute archived information from scalar bins, counts and log ratios."""
    values = tuple(map(float, values))
    count = len(values)
    ordered = sorted(values)
    edges = sorted({interpolated_quantile(ordered, q) for q in (.2, .4, .6, .8)})
    groups = np.asarray([bisect_left(edges, value) for value in values], dtype=int)
    levels = Counter(groups)
    cancel()
    pairs, conditional, mutual = information_contingency(groups)
    marginal = information_entropy(levels)
    middle = (count + 1) // 2
    left, right = Counter(groups[:middle]), Counter(groups[middle:])
    half_probabilities = [(left[bin_id] / middle, right[bin_id] / (count - middle))
                          for bin_id in range(len(edges) + 1)]
    divergence = .5 * fsum(probability * log2(probability / ((a + b) / 2))
                           for a, b in half_probabilities for probability in (a, b) if probability > 0)
    ordinals = Counter()
    for index, triple in enumerate(zip(values, values[1:], values[2:])):
        if index % 1024 == 0:
            cancel()
        if len(set(triple)) == 3:
            ordinals[tuple(sorted(range(3), key=triple.__getitem__))] += 1
    estimates = {
        "bins": len(edges) + 1,
        "entropy_bits": marginal,
        "conditional_entropy_bits": conditional,
        "mutual_information_bits": mutual,
        "miller_madow_entropy_bits": marginal + (len(levels) - 1) / (2 * count * log(2)),
        "permutation_entropy_normalized": information_entropy(ordinals) / log2(6) if ordinals else None,
        "ordinal_ties_excluded": count - 2 - sum(ordinals.values()),
        "jensen_shannon_bits": max(0., divergence),
        "redundancy_bits": max(0., log2(len(edges) + 1) - marginal),
    }
    rows = []
    for label, expected in estimates.items():
        actual = findings.get(label)
        if expected is None:
            row = check("information", f"Archived {label} is unavailable", int(label in findings and actual is None), 1)
        elif type(expected) is int:
            row = check("information", f"Archived {label}", int(type(actual) is int and actual == expected), 1)
        elif type(actual) not in (int, float) or not isfinite(actual):
            row = check("information", f"Archived {label} is finite", 0, 1)
        else:
            row = check("information", f"Archived {label}", actual, expected, absolute=2e-12)
        rows.append(row)
    evidence = {
        "bin_edges": edges, "adjacent_pairs": count - 1, "occupied_bins": len(levels),
        "joint_entropy_bits": information_entropy(pairs), "point_estimates": estimates,
        "ordinal_scope": "Strict ordering of three successive observations with tied windows excluded.",
        "scope": "Binned plug-in estimates. The shuffle calibration requires exchangeable observations.",
    }
    if getattr(configuration, "information_metrics_version", None) == INFORMATION_METRICS_VERSION:
        archived = findings.get("extended_metrics")
        extended = extended_information_references(values, groups, pairs, mutual, left, right, archived, cancel)
        rows.extend(extended)
        evidence["extended_metrics"] = {"passed": all(row["passed"] for row in extended), "reference_checks": len(extended)}
    elif "extended_metrics" in findings:
        rows.append(check("information", "Extended information must be configured", 0, 1))
    if count * configuration.draws > SAMPLING_WORK_LIMIT:
        evidence["shuffle_reference"] = "unavailable_above_work_bound"
        return evidence, rows

    rng = np.random.default_rng(configuration.seed)
    null = []
    for _ in range(configuration.draws):
        cancel()
        null.append(information_contingency(rng.permutation(groups))[2])
    null.sort()
    measures = {"null_bias_bits": fsum(null) / len(null),
                "permutation_p": (1 + sum(value >= mutual - 1e-12 for value in null)) / (len(null) + 1)}
    for name, expected in measures.items():
        actual = findings.get(name)
        if type(actual) not in (int, float) or not isfinite(actual):
            rows.append(check("information", f"Information shuffle {name} is finite", 0, 1))
        else:
            rows.append(check("information", f"Information shuffle {name}", actual, expected, absolute=2e-12))
    interval = findings.get("null_interval_95_bits")
    interval_valid = (isinstance(interval, list) and len(interval) == 2
                      and all(type(value) in (int, float) and isfinite(value) for value in interval))
    rows.append(check("information", "Information shuffle interval is well formed", int(interval_valid), 1))
    if interval_valid:
        for q, actual in zip((.025, .975), interval, strict=True):
            rows.append(check("information", f"Information shuffle quantile {q:g}", actual,
                              interpolated_quantile(null, q), absolute=2e-12))
    evidence["shuffle_reference"] = "independent_contingency_on_archived_random_stream"
    return evidence, rows


def extended_information_references(values, groups, pairs, mutual, first_half, second_half, saved, cancel):
    """Compare archived extensions using scalar counts and a direct sample-entropy pair sweep."""
    rows = []

    def require(label, passed):
        rows.append(check("information", label, int(bool(passed)), 1))

    def number(label, actual, expected, *, absolute=2e-12):
        if expected is None:
            require(label, actual is None)
        elif type(actual) in (float, int) and isfinite(actual):
            rows.append(check("information", label, actual, expected, absolute=absolute))
        else:
            require(label, False)

    require("Versioned independent information extensions",
            isinstance(saved, dict) and type(saved.get("version")) is int and saved["version"] == INFORMATION_METRICS_VERSION)
    if not rows[-1]["passed"]:
        return rows
    number("Archived joint entropy in bits", saved["joint_entropy_bits"], information_entropy(pairs))

    normalized = saved["normalized_mutual_information"]
    entropy_product = information_entropy(Counter(groups[:-1])) * information_entropy(Counter(groups[1:]))
    estimate = min(1., mutual / sqrt(entropy_product)) if entropy_product else None
    require("Geometric information normalization and availability",
            normalized["denominator"] == "geometric_mean_of_marginal_entropies" and
            normalized["status"] == ("finite" if estimate is not None else "zero_marginal_entropy"))
    number("Archived normalized mutual information", normalized["estimate"], estimate)

    for direction, first, second in (("first_to_second", first_half, second_half),
                                      ("second_to_first", second_half, first_half)):
        cancel()
        first_count, second_count = sum(first.values()), sum(second.values())
        missing = sum(key not in second for key in first)
        bits = None if missing else max(0., fsum(count / first_count * log2(count * second_count /
                                                                           (second[key] * first_count))
                                                   for key, count in first.items()))
        divergence = saved["directed_kl"][direction]
        require(f"Directed KL {direction} support and availability",
                divergence["status"] == ("positive_infinity" if missing else "finite")
                and type(divergence["unsupported_bins"]) is int and divergence["unsupported_bins"] == missing)
        number(f"Archived directed KL {direction} in bits", divergence["bits"], bits)

    sample = saved["sample_entropy"]
    require("Sample entropy configuration and cohort dimensions",
            sample["observations"] == len(values) and sample["maximum_observations"] == MAX_SAMPLE_ENTROPY_OBSERVATIONS
            and sample["dimension"] == 2 and sample["radius_sd"] == ENTROPY_RADIUS_SD
            and sample["scale"] == "log_multiplier" and sample["distance"] == "Chebyshev"
            and sample["match_rule"] == "inclusive" and sample["overlapping_templates_included"] is True
            and sample["self_matches_included"] is False)
    if len(values) > MAX_SAMPLE_ENTROPY_OBSERVATIONS:
        require("Sample entropy remains unavailable above pair bound", sample["status"] == "above_work_bound"
                and all(sample[key] is None for key in ("tolerance", "templates", "matches_m", "matches_m_plus_one", "nats")))
        return rows

    logged = np.log(values)
    number("Sample entropy radius in log units", sample["tolerance"], ENTROPY_RADIUS_SD * pstdev(map(float, logged)))
    # Evaluate the inclusive boundary with the frozen binary64 preprocessing convention.
    radius = ENTROPY_RADIUS_SD * float(np.std(logged - logged[0]))
    templates = len(values) - 2
    base_pairs, extended_pairs = 0, 0
    for start in range(templates - 1):
        if start % 128 == 0:
            cancel()
        candidates = slice(start + 1, templates)
        base = ((np.abs(logged[candidates] - logged[start]) <= radius)
                & (np.abs(logged[start + 2:templates + 1] - logged[start + 1]) <= radius))
        base_pairs += int(np.count_nonzero(base))
        extended_pairs += int(np.count_nonzero(base & (np.abs(logged[start + 3:templates + 2] - logged[start + 2]) <= radius)))
    require("Sample entropy exact template and match counts",
            all(type(sample[key]) is int and sample[key] == expected for key, expected in
                (("templates", templates), ("matches_m", base_pairs), ("matches_m_plus_one", extended_pairs))))
    expected_status = "no_base_matches" if not base_pairs else "positive_infinity" if not extended_pairs else "finite"
    require("Sample entropy correct finite or unavailable status", sample["status"] == expected_status)
    number("Archived sample entropy in nats", sample["nats"],
           log(base_pairs) - log(extended_pairs) if extended_pairs else None)
    return rows
