"""Retrospective diagnostics and independent controls for archived studies."""

from math import exp, fsum, inf, isclose, isfinite, log, log1p, log2, nextafter
from statistics import NormalDist
from warnings import catch_warnings, simplefilter

import numpy as np
from scipy.signal import periodogram
from scipy.stats import betabinom, chi2, expon, lognorm, pareto
from statsmodels.tsa.stattools import adfuller, kpss

from .bayesian_bands import METHOD as BAYESIAN_BANDS
from .extreme_values import METHOD as EXTREME_VALUES
from .hierarchical_bayes_sampling import METHOD as HIERARCHY_SAMPLING
from .parametric_copula import METHOD as PARAMETRIC_COPULA
from .historical_coverage import METHOD as HISTORICAL_COVERAGE
from .research_statistics import adjusted_pvalues, entropy
from .model_provenance import state_digest
from .numerical_references import check as numerical_check, fixed_location_fit
from .tail_uncertainty import METHOD as TAIL_UNCERTAINTY
from .v4_simulation import EXACT_SIMULATIONS


def cusum(logged, draws, seed):
    n = len(logged)
    deviation = logged.std()
    if not deviation:
        return None
    centered = logged - logged.mean()
    margin = max(2, n // 10)
    stop = n - margin + 1

    def scores(values):
        return np.abs(np.cumsum(values)[margin - 1:stop - 1]) / (deviation * n**.5)

    observed = scores(centered)
    index = int(np.argmax(observed))
    peak = observed[index]
    rng = np.random.default_rng(seed)
    ties = sum(scores(rng.permutation(centered)).max() >= peak - 1e-12 for _ in range(draws))
    return {"candidate_boundary_after_round": index + margin, "score": float(peak),
            "global_permutation_p": (ties + 1) / (draws + 1), "draws": draws,
            "null": "Exchangeable observations. Serial dependence can invalidate the permutation calibration."}


def chronological_diagnostics(values, draws, seed):
    logged = np.log(values)
    if logged.ndim != 1 or len(logged) < 32 or not np.isfinite(logged).all():
        raise ValueError("Chronological diagnostics require at least 32 finite multiplier observations.")
    before, after = np.array_split(logged, 2)
    edges = np.unique(np.quantile(logged, [.2, .4, .6, .8]))
    left = np.bincount(np.searchsorted(edges, before), minlength=len(edges) + 1) / len(before)
    right = np.bincount(np.searchsorted(edges, after), minlength=len(edges) + 1) / len(after)
    divergence = max(0., entropy((left + right) / 2) - (entropy(left) + entropy(right)) / 2)
    stationarity = {}
    if np.ptp(logged):
        try:
            with catch_warnings():
                simplefilter("ignore", UserWarning)
                a, a_p, a_lag, *_ = adfuller(logged, maxlag=min(12, len(logged) // 4), autolag="AIC")
                k, k_p, k_lag, _ = kpss(logged, regression="c", nlags="auto")
            stationarity = {"adf": {"score": float(a), "p": float(a_p), "lags": int(a_lag), "null": "Unit root"},
                            "kpss": {"score": float(k), "p": float(k_p), "lags": int(k_lag),
                                     "null": "Level stationarity", "p_note": "Published reference table bounds apply"}}
        except (ValueError, np.linalg.LinAlgError):
            stationarity = {"availability": "Numerically degenerate series"}
    else:
        stationarity = {"availability": "Constant series"}
    return {"observations": len(logged), "analysis_scale": "ln(multiplier)", "sequence_unit": "Observed rounds",
            "chronological_half_divergence_bits": divergence,
            "median_change_log_units": float(np.median(after) - np.median(before)),
            "stationarity": stationarity, "change_point": cusum(logged, draws, seed),
            "spectral_leakage": spectral_leakage(logged),
            "limitations": "Retrospective diagnostics. Gaps can alter interpretation. These tests provide no forecast."}


def spectral_leakage(logged):
    """Measure positive-frequency power outside a shared dominant-peak band."""
    if not np.ptp(logged):
        return None
    frequencies, hann = periodogram(logged, window="hann", scaling="density")
    _, rectangular = periodogram(logged, window="boxcar", scaling="density")
    peak = int(np.argmax(hann[1:]) + 1)
    bins = np.arange(1, len(frequencies))
    outside = np.abs(bins - peak) > 2
    return {"peak_frequency": float(frequencies[peak]), "band_radius_bins": 2,
            "hann_outside_power_fraction": float(hann[bins[outside]].sum() / hann[1:].sum()),
            "rectangular_outside_power_fraction": float(rectangular[bins[outside]].sum() / rectangular[1:].sum()),
            "scope": "Round-index window comparison. Gaps and other spectral components affect the measured fractions."}


def uncertainty(calculation, *, hierarchical=False):
    method, findings = calculation["method"], calculation["findings"]
    if hierarchical:
        fit = findings.get("hierarchical_prediction") if method == BAYESIAN_BANDS else None
        return [{"metric": row["band"], "estimate": row["expected_holdout_count"], "interval": row["marginal_count_95"],
                 "meaning": "95% marginal predictive count interval under the finite concentration hierarchy"}
                for row in fit["bands"]] if fit else []
    if method == "bayesian":
        return [{"metric": "Historical rate", "estimate": row["mean"], "interval": row["credible_95"],
                 "meaning": "95% posterior credible interval", "prior": row["prior"]} for row in findings["priors"]]
    if method == BAYESIAN_BANDS:
        uniform = next(fit for fit in findings["fits"] if fit["symmetric_prior_concentration"] == 1.)
        return [{"metric": row["band"], "estimate": row["expected_holdout_count"], "interval": row["marginal_count_95"],
                 "meaning": "95% marginal predictive interval for the holdout count under the uniform prior"}
                for row in uniform["bands"]]
    if method == HIERARCHY_SAMPLING:
        return [{"metric": f"{case} · {prior} · group {index}", "estimate": group["posterior_mean"],
                 "interval": group["credible_interval_95"], "meaning": "95% hierarchical posterior credible interval"}
                for case, priors in findings["cases"].items() for prior, fit in priors.items()
                for index, group in enumerate(fit["groups"], 1)]
    if method == PARAMETRIC_COPULA:
        return [{"metric": f"{case} · {family} · {100*row['q']:.0f}%", "estimate": row["p_y_gt_q_given_x_gt_q"],
                 "interval": row["rho_bootstrap_95"], "meaning": "Descriptive 95% session-block parameter interval mapped to tail probability"}
                for case, item in findings.items() for family, fit in item.get("models", {}).items()
                for row in fit["finite_upper_tail"] if "rho_bootstrap_95" in row]
    if method == "historical-regime-comparison":
        return [{"metric": name, "estimate": row["estimate"], "interval": row["bootstrap_percentile_95"],
                 "meaning": "Marginal 95% percentile interval from paired capture-session blocks"}
                for name, row in findings["inference"].get("tests", {}).items()]
    if method == "distribution":
        return [{"metric": "Median", "estimate": findings["median"], "interval": findings["median_bootstrap_95"],
                 "meaning": "95% IID percentile bootstrap interval"}]
    if method == HISTORICAL_COVERAGE:
        if grid := findings.get("block_length_sensitivity"):
            return [{"metric": f"{level}% target · {length} rounds", "estimate": findings["coverage"][level]["coverage"],
                     "interval": row["coverage_block_95"], "block_length": length,
                     "meaning": "95% within-session moving-block percentile interval for observed holdout coverage",
                     "status": row["coverage_resampling_status"]}
                    for length in grid["lengths"] for level, row in grid["entries"][str(length)]["coverage"].items()
                    if row["coverage_block_95"] is not None]
        return [{"metric": f"{level}% target", "estimate": row["coverage"], "interval": row["coverage_block_95"],
                 "meaning": "95% within-session moving-block percentile interval for observed holdout coverage",
                 "status": row["coverage_resampling_status"]} for level, row in findings["coverage"].items()
                if row.get("coverage_block_95") is not None]
    if method == TAIL_UNCERTAINTY:
        # A fixed display length keeps every historical sensitivity result available in the archive.
        sampled = findings["bootstrap"]["16"].get("summary", {})
        keys = (f"gpd-{findings['thresholds'][0]:g}", f"gev-{findings['reference_maxima_width']}")
        entries = []
        for key in keys:
            point = findings["point_fits"][key]
            limits = sampled.get(key, {}).get("return_levels", {})
            for estimate in point["levels"]:
                period = estimate["period"]
                interval = limits.get(str(period), {}).get("limits")
                if estimate["level"] is None or interval is None:
                    continue
                unit = "observed rounds" if key.startswith("gpd") else "complete blocks"
                entries.append({"metric": f"{key.upper()} · {period} {unit}", "estimate": estimate["level"],
                                "interval": interval,
                                "meaning": "Descriptive 95% session-block return-level interval at 16 rounds"})
        return entries
    if method == EXTREME_VALUES:
        shape = findings["threshold_shape_uncertainty"]
        if shape["status"] == "available":
            return [{"metric": "Pareto tail shape", "estimate": shape["shape"], "interval": shape["shape_95"],
                     "meaning": "95% conditional interval under the fixed-threshold synthetic IID Pareto design"}]
    if method == "simulation" or method in EXACT_SIMULATIONS:
        power_key = "power" if method in EXACT_SIMULATIONS else "power_at_shift_0_35"
        return [{"metric": name, "estimate": findings[name]["rate"], "interval": findings[name]["interval_95"],
                 "meaning": "95% Wilson interval over independent simulation trials"}
                for name in ("coverage", "false_positive_rate", power_key)]
    return []


def predictive_count_checks(calculation):
    """Exact predictive count diagnostics for the existing Beta-binomial model."""
    if calculation["method"] != "bayesian":
        return []
    size = calculation["sample_size"]
    findings = calculation["findings"]
    hits = findings["hits"]
    rows = []
    for row in findings["priors"]:
        alpha, beta = row["posterior"]
        predictive = betabinom(size, alpha, beta)
        mean = size * alpha / (alpha + beta)
        rows.append({"prior": row["prior"], "size": size, "observed_count": hits,
                     "mean_count": mean, "variance_count": float(predictive.var()),
                     "predictive_count_95": [int(value) for value in predictive.ppf([.025, .975])],
                     "observed_count_percentile": float(predictive.cdf(hits)),
                     "scope": "Retrospective model check under conditional exchangeability. Historical observations "
                              "fit this posterior and the diagnostic provides no forecast."})
    return rows


def observed_assumptions(values, timestamps):
    if len(values) != len(timestamps) or not len(values):
        raise ValueError("Assumption evidence requires a matched nonempty chronological cohort.")
    logarithms = np.log(values)
    spacing = np.diff(np.asarray(timestamps, dtype=np.int64))
    if np.any(spacing <= 0):
        raise ValueError("Assumption evidence requires increasing observation timestamps.")
    first, second = logarithms[:-1], logarithms[1:]
    lag = None
    if len(first) >= 2 and first.std() > 0 and second.std() > 0:
        lag = float(np.corrcoef(first, second)[0, 1])
    return {"distinct_multipliers": len(np.unique(values)), "adjacent_pairs": len(spacing),
            "maximum_start_gap_seconds": float(spacing.max() / 1e6) if len(spacing) else None,
            "lag_one_log_correlation": lag,
            "interpretation": "Descriptive sample diagnostics. Independence and exchangeability remain unestablished."}


def serial_dependence_check(values):
    sample = np.log(np.asarray(values, dtype=float))
    n = len(sample)
    sample -= sample.mean() if n else 0.
    denominator = sample @ sample
    if n < 24 or denominator <= 0 or not np.isfinite(denominator):
        return {"status": "unavailable", "observations": n,
                "reason": "Requires at least 24 finite, nonconstant log multipliers."}
    lags = np.arange(1, min(n // 5, 10) + 1)
    correlations = [sample[:-lag] @ sample[lag:] / denominator for lag in lags]
    q = float(n * (n + 2) * np.sum(np.square(correlations) / (n - lags)))
    p = float(chi2.sf(q, len(lags)))
    return {"status": "dependence_detected" if p < .05 else "inconclusive", "test": "Ljung–Box on log multipliers",
            "observations": n, "lags": lags.tolist(), "statistic": q, "p_value": p, "alpha": .05,
            "scope": "Uses observation order and asymptotic calibration. Independence and exchangeability remain unestablished."}


def distribution_probability_checks(name, family, parameters, ordered, log_likelihood):
    """Check normalized support and independently inverted quantiles at a verified fit."""
    scale = parameters[-1]
    lower = scale if name == "pareto" else 0.
    probabilities = (.01, .5, .99)
    if name == "lognormal":
        normal = NormalDist()
        reference = [scale * exp(parameters[0] * normal.inv_cdf(p)) for p in probabilities]
    elif name == "exponential":
        reference = [-scale * log1p(-p) for p in probabilities]
    else:
        reference = [scale * exp(-log1p(-p) / parameters[0]) for p in probabilities]

    below = nextafter(lower, -inf) if name == "pareto" else -scale
    points = (below, lower, inf)
    cdf = [float(value) for value in family.cdf(points, *parameters)]
    support = [numerical_check("distribution", f"{name} {label}", value, expected, absolute=1e-14)
               for label, value, expected in zip(("CDF below support", "CDF at lower support", "CDF at infinity"),
                                                  cdf, (0., 0., 1.), strict=True)]
    support.append(numerical_check("distribution", f"{name} density below support",
                                   float(family.pdf(below, *parameters)), 0.))
    actual = [float(value) for value in family.ppf(probabilities, *parameters)]
    quantiles = [numerical_check("distribution", f"{name} quantile {p:g}", value, expected,
                                 relative=2e-11, absolute=1e-13)
                 for p, value, expected in zip(probabilities, actual, reference, strict=True)]
    free_parameters = len(parameters) - 1
    fitted_log_likelihood = fsum(map(float, family.logpdf(ordered, *parameters)))
    bic = free_parameters * log(len(ordered)) - 2 * log_likelihood
    likelihood = numerical_check("distribution", f"{name} log likelihood at verified fit", fitted_log_likelihood,
                                 log_likelihood, relative=2e-11, absolute=5e-10)
    fit_bic = free_parameters * log(len(ordered)) - 2 * fitted_log_likelihood
    bic_check = numerical_check("distribution", f"{name} derived BIC", fit_bic, bic, relative=2e-11, absolute=5e-10)
    evidence = {
        "model_lower_support": lower, "cdf_endpoints": cdf, "quantile_probabilities": list(probabilities),
        "quantiles": actual, "reference_quantiles": reference, "derived_bic": bic if isfinite(bic) else None,
        "bic_source": "Independently reconstructed log likelihood and free-parameter count. Derived for this receipt.",
        "observation_model": "Continuous, uncensored fixed-location density fit to released outcomes. "
                             "Rounding, missing results and right censoring were not modeled.",
        "verified": all(row["passed"] for row in (*support, *quantiles, likelihood, bic_check)),
    }
    return evidence, [*support, *quantiles, likelihood, bic_check]


def distribution_fit_checks(calculation, values, seed, cancel):
    """Compare archived fits with scalar MLEs, CDFs and log-likelihoods."""
    ordered = sorted(map(float, values))
    count = len(ordered)
    families = (("lognormal", lognorm, ("shape", "fixed location", "scale")),
                ("exponential", expon, ("fixed location", "scale")),
                ("pareto", pareto, ("shape", "fixed location", "scale")))
    applicable = ordered[0] != ordered[-1]
    fits = calculation["findings"].get("fits")
    expected_names = {name for name, _, _ in families} if applicable else set()
    rows = [numerical_check("distribution", "Archived fit families match cohort variation",
                            int(isinstance(fits, dict) and set(fits) == expected_names), 1)]
    if not applicable:
        return {}, rows

    missing = object()

    def compare(label, actual, reference, *, absolute=1e-11, relative=1e-11):
        if reference is None:
            return numerical_check("distribution", f"{label} unavailable", int(actual is None), 1)
        if type(actual) not in (float, int) or not isfinite(actual):
            return numerical_check("distribution", f"{label} is finite", 0, 1)
        return numerical_check("distribution", label, actual, reference, absolute=absolute, relative=relative)

    result = {}
    for index, (name, family, keys) in enumerate(families):
        cancel()
        recorded = fits.get(name) if isinstance(fits, dict) else None
        recorded = recorded if isinstance(recorded, dict) else {}
        expected, ks_distance, log_likelihood = fixed_location_fit(name, ordered)
        free_parameters = len(keys) - 1
        aic = 2 * free_parameters - 2 * log_likelihood if isfinite(log_likelihood) else None
        if aic is not None and not isfinite(aic):
            aic = None
        raw = recorded.get("parameters")
        if isinstance(raw, list) and len(raw) == len(keys):
            parameters = [compare(f"{name} {key}", actual, reference,
                                  absolute=0. if key == "fixed location" else 1e-11)
                          for key, actual, reference in zip(keys, raw, expected, strict=True)]
        else:
            parameters = [numerical_check("distribution", f"{name} parameter vector size", 0, 1)]
        ks = compare(f"{name} KS distance", recorded.get("ks_distance", missing), ks_distance)
        aic_check = compare(f"{name} AIC", recorded.get("aic", missing), aic, absolute=5e-10)
        rows.extend((*parameters, ks, aic_check))
        record = {"fit": "fixed_location_analytical_mle", "precision": "float64", "location": 0,
                  "state_sha256": state_digest(raw), "parameters_match": all(row["passed"] for row in parameters),
                  "reference_parameters": list(expected), "training_rows": count, "ks_distance": ks_distance,
                  "ks_distance_match": ks["passed"], "free_parameters": free_parameters,
                  "log_likelihood": log_likelihood if isfinite(log_likelihood) else None,
                  "aic": aic, "aic_match": aic_check["passed"],
                  "iteration_budget": None, "objective_history_available": False}
        probability_evidence, probability_rows = distribution_probability_checks(
            name, family, expected, ordered, log_likelihood)
        record["probability_evidence"] = probability_evidence
        rows.extend(probability_rows)
        if count <= 5000:
            draws = 99
            rng = np.random.default_rng([seed, index])
            greater = 0
            for _ in range(draws):
                cancel()
                sample = sorted(map(float, family.rvs(*expected, size=count, random_state=rng)))
                if sample[0] <= 0. or not isfinite(sample[-1]) or sample[0] == sample[-1]:
                    record["goodness_of_fit"] = {"status": "descriptive_only", "reason": "A refit draw was degenerate."}
                    break
                _, simulated_distance, _ = fixed_location_fit(name, sample)
                greater += simulated_distance >= ks_distance
            else:
                record["goodness_of_fit"] = {"method": "parametric bootstrap with refitting", "draws": draws,
                                             "p_value": (greater + 1) / (draws + 1),
                                             "scope": "Conditional on the fixed-location IID model and continuous observations."}
        else:
            record["goodness_of_fit"] = {"status": "descriptive_only", "reason": "Bootstrap bound is 5,000 observations."}
        result[name] = record
    return result, rows


def information_repeatability(values, seed):
    """Compare adjacent-state information across held-apart chronological blocks."""
    values = np.asarray(values, dtype=float)
    if len(values) < 80 or len(np.unique(values)) < 2:
        return {"status": "insufficient_variation_or_pairs", "minimum_observations": 80}
    left, right = np.array_split(values, 2)
    rng = np.random.default_rng(seed)

    def information(tags, bins):
        first, second = tags[:-1], tags[1:]
        return max(0., entropy(np.bincount(first)) + entropy(np.bincount(second)) -
                   entropy(np.bincount(first * bins + second)))

    def evaluate(sample, bins):
        point = information(sample, bins)
        draws = 99
        exceedances = sum(information(rng.permutation(sample), bins) >= point - 1e-12 for _ in range(draws))
        block = max(4, int(len(sample) ** (1 / 3)))
        pair_ids = np.arange(len(sample) - 1)
        origins = rng.integers(0, len(pair_ids), size=(draws, (len(pair_ids) + block - 1) // block))
        intervals = []
        pairs = sample[:-1] * bins + sample[1:]
        for row in origins:
            indices = ((row[:, None] + np.arange(block)) % len(pairs)).ravel()[:len(pairs)]
            joint = np.bincount(pairs[indices], minlength=bins * bins).reshape((bins, bins))
            intervals.append(max(0., entropy(joint.sum(0)) + entropy(joint.sum(1)) - entropy(joint.ravel())))
        return {"pairs": len(pairs), "mutual_information_bits": point,
                "block_bootstrap_95_bits": np.quantile(intervals, [.025, .975]).tolist(),
                "block_pairs": block, "shuffle_p": (exceedances + 1) / (draws + 1), "draws": draws}

    sensitivities = []
    for requested in (3, 5, 8):
        edges = np.unique(np.quantile(left, np.arange(1, requested) / requested))
        bins = len(edges) + 1
        before, after = [evaluate(np.searchsorted(edges, samples), bins) for samples in (left, right)]
        sensitivities.append({"requested_bins": requested, "effective_bins": bins, "edges": edges.tolist(),
                              "first_development_block": before, "second_development_block": after})
    registered = sensitivities[1]
    threshold = .05
    repeats = all(registered[key]["shuffle_p"] < threshold
                  for key in ("first_development_block", "second_development_block"))
    return {"status": "repeated_on_two_development_blocks" if repeats else "repetition_not_demonstrated",
            "main_requested_bins": 5, "shuffle_alpha": threshold, "binning_sensitivity": sensitivities,
            "scope": "Bins fit in the first block and are reused in the second. Circular pair-block intervals describe "
                     "finite-sample uncertainty conditional on local stationarity and fixed bins. Shuffle p-values require "
                     "exchangeability under their null. The three bin counts are descriptive sensitivity probes."}


def _information_metrics(values, split, adjacent, requested_bins):
    edges = np.unique(np.quantile(values, np.arange(1, requested_bins) / requested_bins))
    bins = len(edges) + 1
    tags = np.searchsorted(edges, values)
    frequency = np.bincount(tags, minlength=bins)
    left = tags[:-1][adjacent]
    right = tags[1:][adjacent]
    joint = np.bincount(left * bins + right, minlength=bins**2).reshape(bins, bins)
    left_entropy = entropy(joint.sum(axis=1))
    right_entropy = entropy(joint.sum(axis=0))
    joint_entropy = entropy(joint.ravel())
    first = np.bincount(tags[:split], minlength=bins) / split
    second = np.bincount(tags[split:], minlength=bins) / (len(tags) - split)
    windows = np.lib.stride_tricks.sliding_window_view(values, 3)[adjacent[:-1] & adjacent[1:]]
    order = np.argsort(windows, axis=1)
    ordered = np.take_along_axis(windows, order, axis=1)
    untied = order[np.all(np.diff(ordered, axis=1) > 0, axis=1)]
    ordinal_counts = np.bincount(untied @ [9, 3, 1])
    occupied = int(np.count_nonzero(frequency))
    level_entropy = entropy(frequency)
    metrics = {
        "entropy_bits": level_entropy,
        "conditional_entropy_bits": max(0., joint_entropy - left_entropy),
        "mutual_information_bits": max(0., left_entropy + right_entropy - joint_entropy),
        "miller_madow_entropy_bits": level_entropy + (occupied - 1) / (2 * len(values) * np.log(2)),
        "permutation_entropy_normalized": entropy(ordinal_counts) / log2(6) if len(untied) else None,
        "jensen_shannon_bits": max(0., entropy((first + second) / 2) - (entropy(first) + entropy(second)) / 2),
        "redundancy_bits": max(0., log2(bins) - level_entropy),
    }
    return metrics, {"requested_bins": requested_bins, "effective_bins": bins, "occupied_bins": occupied,
                     "edges": edges.tolist(), "adjacent_pairs": int(joint.sum()), "ordinal_windows": len(windows),
                     "ordinal_ties_excluded": len(windows) - len(untied)}


def information_uncertainty(values, seed, *, check=None):
    """Estimate finite-sample uncertainty for the measures in an archived information study."""
    values = np.asarray(values, dtype=float)
    if len(values) < 12:
        raise ValueError("Information uncertainty requires at least 12 observations.")
    size = len(values)
    split = (size + 1) // 2
    block = max(3, int(size ** (1 / 3)))
    rng = np.random.default_rng(np.random.SeedSequence(seed, spawn_key=(16, 1)))
    requested = (3, 5, 8)
    points = [_information_metrics(values, split, np.ones(size - 1, dtype=bool), bins) for bins in requested]
    draws = 99
    samples = [{name: [] for name in metrics} for metrics, _ in points]
    sizes = (split, size - split)
    spans = [np.arange(length) % block for length in sizes]
    segments = [np.arange(length) // block for length in sizes]
    bootstrap_adjacent = np.concatenate((np.diff(segments[0]) == 0, [False], np.diff(segments[1]) == 0))
    for _ in range(draws):
        if check is not None:
            check()
        blocks = []
        for source, positions, offsets in zip((values[:split], values[split:]), segments, spans, strict=True):
            starts = rng.integers(0, len(source) - block + 1, size=positions[-1] + 1)
            blocks.append(source[starts[positions] + offsets])
        sample = np.concatenate(blocks)
        for bins, history in zip(requested, samples, strict=True):
            measurements, _ = _information_metrics(sample, split, bootstrap_adjacent, bins)
            for name, value in measurements.items():
                if value is not None:
                    history[name].append(value)
    sensitivity = []
    for (metrics, design), history in zip(points, samples, strict=True):
        sensitivity.append(dict(design, measurements={
            name: {"estimate": value, "finite_sample_95": np.quantile(history[name], [.025, .975]).tolist()
                   if history[name] else None, "valid_draws": len(history[name])}
            for name, value in metrics.items()
        }))
    return {"version": "information-uncertainty-1", "observations": size, "seed": seed, "precision": "binary64",
            "draws": draws, "block_observations": block, "chronological_half_sizes": list(sizes),
            "bootstrap_pairs_per_draw": int(np.count_nonzero(bootstrap_adjacent)), "binning_sensitivity": sensitivity,
            "scope": "Moving blocks sampled within each chronological half. Quantile bins are refit for each draw. "
                     "Pair and ordinal estimates exclude joins between resampled blocks. Percentile intervals rely on "
                     "adequate within-half coverage and local stationarity at the chosen block length."}


def supplementary_references():
    """Compare finite-sample corrections and retrospective diagnostics to known controls."""
    p = {"a": .01, "b": .03, "c": .06}
    change = cusum(np.r_[np.zeros(16), np.ones(16)], 39, 15)
    controls = (
        ("distribution", "Holm adjusted p at the second rank", adjusted_pvalues(p)["b"], .06),
        ("distribution", "BH adjusted p at the second rank", adjusted_pvalues(p, fdr=True)["b"], .045),
        ("spectral", "Known level change after round 16", float(change["candidate_boundary_after_round"]), 16.),
        ("spectral", "Constant series has no identifiable change", float(cusum(np.ones(32), 20, 15) is not None), 0.),
        ("information", "Disjoint categorical supports have one bit of JS divergence",
         entropy([.5, .5]) - fsum((entropy([1, 0]), entropy([0, 1]))) / 2, 1.),
    )
    return [{"method": method, "check": label, "actual": value, "reference": expected, "absolute_tolerance": 1e-12,
             "passed": isclose(value, expected, rel_tol=0, abs_tol=1e-12)}
            for method, label, value, expected in controls]
