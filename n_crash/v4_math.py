"""Bounded statistical research methods shared by experiments and the desktop."""

from dataclasses import dataclass
import math
from warnings import catch_warnings, simplefilter

import numpy as np
from scipy import signal, stats

from .bayesian_bands import METHOD as BAYESIAN_BANDS, fit_bands
from .automatic_discovery import METHOD as DISCOVERY_METHOD
from .extreme_values import METHOD as EXTREME_VALUES, tail_study
from .historical_coverage import ASSUMPTIONS as COVERAGE_ASSUMPTIONS, METHOD as HISTORICAL_COVERAGE, MINIMUM as COVERAGE_MINIMUM
from .hierarchical_bayes_sampling import ASSUMPTIONS as HIERARCHY_ASSUMPTIONS, METHOD as HIERARCHY_SAMPLING
from .recurrence_study import ASSUMPTIONS as RECURRENCE_ASSUMPTIONS, METHOD as RECURRENCE
from .parametric_copula import ASSUMPTIONS as COPULA_ASSUMPTIONS, METHOD as PARAMETRIC_COPULA
from .historical_regimes import ASSUMPTIONS as REGIME_ASSUMPTIONS, METHOD as HISTORICAL_REGIMES
from .information_metrics import extended_metrics
from .observation_likelihood import ASSUMPTIONS as INSTRUMENT_ASSUMPTIONS, METHOD as OBSERVATION_LIKELIHOOD, SELECTION_METHOD
from .positive_distributions import distribution_study
from .registry_eval import METHOD as FORMULA_REGISTRY
from .research_statistics import adjusted_pvalues, entropy, statistical_report
from .tail_uncertainty import ASSUMPTIONS as TAIL_UNCERTAINTY_ASSUMPTIONS, METHOD as TAIL_UNCERTAINTY
from .temporal_ablation import METHOD as TEMPORAL_ABLATION
from .temporal_research import ASSUMPTIONS as TEMPORAL_ASSUMPTIONS, METHOD as TEMPORAL_RESEARCH
from .v4_simulation import EXACT_SIMULATIONS, discrete_simulation


@dataclass(frozen=True)
class Method:
    title: str
    assumption: str
    minimum: int


METHODS = {
    DISCOVERY_METHOD: Method("Automatic formula discovery", "Search frozen inputs for mathematical expressions.", 70),
    FORMULA_REGISTRY: Method("Formula Registry evaluation", "Chronological comparison on an immutable development cohort.", 2),
    TEMPORAL_ABLATION: Method("Temporal feature ablation", "Matched chronological Ridge fits on a frozen development cohort.", 70),
    "distribution": Method("Distribution and inference", "IID intervals and grouped tests require independent sampling. "
                           "Fits use location zero and their KS distances are descriptive.", 12),
    OBSERVATION_LIKELIHOOD: Method("Rounded and censored likelihood", INSTRUMENT_ASSUMPTIONS, 160),
    SELECTION_METHOD: Method("Synthetic instrument model comparison", INSTRUMENT_ASSUMPTIONS, 160),
    "bayesian": Method("Bayesian threshold rate", "Beta-binomial model with conditionally exchangeable trials. "
                       "The analytical posterior needs no Markov chain.", 1),
    BAYESIAN_BANDS: Method("Bayesian multiplier bands", "Dirichlet–multinomial model with three fixed symmetric priors. "
                           "The first three quarters fit the model and the chronological suffix checks predictive counts.", 12),
    HIERARCHY_SAMPLING: Method("Hierarchical Bayesian sampling", HIERARCHY_ASSUMPTIONS, 0),
    RECURRENCE: Method("Recurrence and seasonal diagnostics", RECURRENCE_ASSUMPTIONS, 24),
    PARAMETRIC_COPULA: Method("Gaussian and Student-t copulas", COPULA_ASSUMPTIONS, 16),
    TEMPORAL_RESEARCH: Method("Chronological temporal research", TEMPORAL_ASSUMPTIONS, 24),
    HISTORICAL_REGIMES: Method("Historical regime comparison", REGIME_ASSUMPTIONS, 128),
    "information": Method("Information theory", "Binned plug-in estimators depend on quantiles and sample size. "
                          "The shuffle null requires an exchangeable sequence.", 12),
    "randomness": Method("Randomness and independence", "Tests use observed round order. "
                         "Gaps and nonstationarity can change interpretation.", 40),
    "spectral": Method("Spectral and temporal", "The round-index spectrum treats each adjacent observation as one step. "
                        "Wall-clock spectra use a bounded Lomb–Scargle grid on original timestamps.", 16),
    EXTREME_VALUES: Method("Extreme-value diagnostics", "Strict threshold exceedances and complete observed-round blocks. "
                           "Tail fits use L-moments and their KS distances are descriptive.", 160),
    TAIL_UNCERTAINTY: Method("Historical tail uncertainty", TAIL_UNCERTAINTY_ASSUMPTIONS, 160),
    HISTORICAL_COVERAGE: Method("Historical interval coverage", COVERAGE_ASSUMPTIONS, COVERAGE_MINIMUM),
    "simulation": Method("Monte Carlo verification", "Independent seeded synthetic trials estimate method behavior "
                         "under the configured generating process.", 0),
    "simulation_binomial": Method("Monte Carlo · exact Bernoulli test", "Independent Bernoulli trials use probabilities "
                                   "0.50 under the null and 0.65 under the alternative.", 0),
    "simulation_paired_sign": Method("Monte Carlo · paired sign test", "Each pair shares a Gaussian baseline. "
                                      "Independent normal differences have standard deviation 1 and a shift of 0.35 "
                                      "under the alternative.", 0),
}
VERSION = "v4-math-1"
SIMULATION_METHODS = ("simulation", *EXACT_SIMULATIONS)


def _result_number(value):
    return float(value) if math.isfinite(value) else None


def distribution(values, seed, draws):
    n = len(values)
    ordered = np.sort(values)
    ranks = np.unique(np.linspace(0, n - 1, min(256, n), dtype=int))
    bins = np.linspace(np.log(ordered[0]), np.log(ordered[-1]), 31) if ordered[-1] > ordered[0] else 1
    histogram, edges = np.histogram(np.log(values), bins=bins)
    rng = np.random.default_rng(seed)
    bootstrap = [np.median(rng.choice(values, size=n, replace=True)) for _ in range(draws)]
    median = float(np.median(values))
    mad = float(np.median(np.abs(values - median)))
    fits = {}
    if ordered[0] != ordered[-1]:
        for name, family in (("lognormal", stats.lognorm), ("exponential", stats.expon), ("pareto", stats.pareto)):
            params = family.fit(values, floc=0)
            distance = stats.kstest(values, family.cdf, args=params).statistic
            likelihood = np.sum(family.logpdf(values, *params))
            fits[name] = {"parameters": list(map(float, params)), "ks_distance": float(distance),
                          "aic": _result_number(2 * (len(params) - 1) - 2 * likelihood)}
    first, second = np.array_split(values, 2)
    tests = {}
    if ordered[0] != ordered[-1]:
        mw = stats.mannwhitneyu(first, second, alternative="two-sided")
        ks = stats.ks_2samp(first, second)
        with catch_warnings():
            simplefilter("ignore", UserWarning)
            ad = stats.anderson_ksamp((first, second))
        kw = stats.kruskal(*np.array_split(values, 4))
        tests = {name: {"statistic": float(entry.statistic), "p": float(entry.pvalue)}
                 for name, entry in (("Mann–Whitney", mw), ("KS", ks), ("Anderson–Darling", ad), ("Kruskal–Wallis", kw))}
        tests["Mann–Whitney"]["rank_biserial"] = float(2 * mw.statistic / (len(first) * len(second)) - 1)
        observed = abs(np.median(first) - np.median(second))
        exceedances = 0
        for _ in range(draws):
            a, b = np.array_split(rng.permutation(values), 2)
            exceedances += abs(np.median(a) - np.median(b)) >= observed
        tests["Median difference permutation"] = {"statistic": float(observed),
                                                  "p": float((1 + exceedances) / (1 + draws))}
        p_values = {name: item["p"] for name, item in tests.items()}
        for name, item in tests.items():
            item["holm"] = adjusted_pvalues(p_values)[name]
            item["benjamini_hochberg"] = adjusted_pvalues(p_values, fdr=True)[name]
    tail = np.min(ordered[-max(3, n // 10):])
    excess = np.log(values[values >= tail] / tail)
    return {"mean": float(values.mean()), "std": float(values.std(ddof=1)), "median": median,
            "median_bootstrap_95": np.quantile(bootstrap, [.025, .975]).tolist(), "median_absolute_deviation": mad,
            "outliers_beyond_scaled_3_5_mad": int(np.count_nonzero(np.abs(values - median) > 3.5 * 1.4826 * mad))
            if mad > 0 else None, "quantile_probabilities": [0, .1, .25, .5, .75, .9, .99, 1],
            "quantiles": np.quantile(values, [0, .1, .25, .5, .75, .9, .99, 1]).tolist(),
            "ecdf": {"value": ordered[ranks].tolist(),
                     "probability": (np.searchsorted(ordered, ordered[ranks], side="right") / n).tolist()},
            "histogram": {"log_edges": edges.tolist(), "count": histogram.tolist()},
            "tail": {"floor": float(tail), "n": len(excess),
                     "pareto_index": float(1 / excess.mean()) if excess.mean() > 0 else None},
            "fits": fits, "chronological_comparisons": tests}


def bayesian(values, threshold, draws, seed, prior):
    hits = int(np.count_nonzero(values > threshold))
    n = len(values)
    rng = np.random.default_rng(seed)
    rows = []
    for a, b in dict.fromkeys((prior, (.5, .5), (1., 1.), (2., 8.))):
        post_a, post_b = a + hits, b + n - hits
        posterior = stats.beta(post_a, post_b)
        simulated = rng.beta(post_a, post_b, draws)
        replicate = rng.binomial(n, simulated)
        rows.append({"prior": [a, b], "posterior": [post_a, post_b],
                     "mean": float(posterior.mean()), "credible_95": posterior.ppf([.025, .975]).tolist(),
                     "predictive_count_95": np.quantile(replicate, [.025, .975]).tolist(),
                     "posterior_predictive_tail": float(np.mean(np.abs(replicate - n * simulated)
                                                                >= np.abs(hits - n * simulated)))})
    return {"hits": hits, "threshold_strictly_above": threshold, "priors": rows,
            "posterior_density": {"p": np.linspace(.005, .995, 199).tolist(),
                                  "density": stats.beta(*rows[0]["posterior"]).pdf(np.linspace(.005, .995, 199)).tolist()}}


def information(values, draws, seed, *, extended=False, cancel=None):
    n = len(values)
    edges = np.unique(np.quantile(values, [.2, .4, .6, .8]))
    groups = np.searchsorted(edges, values)
    bins = len(edges) + 1

    def components(grouped):
        a = np.bincount(grouped[:-1], minlength=bins)
        b = np.bincount(grouped[1:], minlength=bins)
        joint = np.bincount(grouped[:-1] * bins + grouped[1:], minlength=bins * bins)
        return entropy(a), entropy(b), entropy(joint)

    left, right, joint = components(groups)
    observed = max(0., left + right - joint)
    rng = np.random.default_rng(seed)
    null = []
    for _ in range(draws):
        a, b, both = components(rng.permutation(groups))
        null.append(max(0., a + b - both))
    x, y = np.array_split(groups, 2)
    left_p = np.bincount(x, minlength=bins) / len(x)
    right_p = np.bincount(y, minlength=bins) / len(y)
    mixture = (left_p + right_p) / 2
    windows = np.lib.stride_tricks.sliding_window_view(values, 3)
    untied = windows[np.all(np.diff(np.sort(windows, axis=1), axis=1) != 0, axis=1)]
    order = np.argsort(untied, axis=1)
    ordinal = np.bincount(order[:, 0] * 9 + order[:, 1] * 3 + order[:, 2])
    result = {"bins": bins, "entropy_bits": entropy(np.bincount(groups)), "conditional_entropy_bits": joint - left,
            "mutual_information_bits": observed, "null_bias_bits": float(np.mean(null)),
            "null_interval_95_bits": np.quantile(null, [.025, .975]).tolist(),
            "permutation_p": (1 + sum(item >= observed - 1e-12 for item in null)) / (draws + 1),
            "miller_madow_entropy_bits": entropy(np.bincount(groups)) + (len(np.unique(groups)) - 1) / (2 * n * math.log(2)),
            "permutation_entropy_normalized": entropy(ordinal) / math.log2(6) if len(untied) else None,
            "ordinal_ties_excluded": len(windows) - len(untied),
            "jensen_shannon_bits": max(0., entropy(mixture) - (entropy(left_p) + entropy(right_p)) / 2),
            "redundancy_bits": max(0., math.log2(bins) - entropy(np.bincount(groups)))}
    if extended:
        result["extended_metrics"] = extended_metrics(values, left, right, joint, observed, left_p, right_p, cancel)
    return result


def spectral(values, timestamps):
    logged = np.log(values)
    frequencies, power = signal.periodogram(logged, window="hann", scaling="density")
    _, rectangular = signal.periodogram(logged, window="boxcar", scaling="density")
    strongest = int(np.argmax(power[1:]) + 1) if np.ptp(logged) else None
    keep = np.unique(np.r_[np.linspace(0, len(power) - 1, min(512, len(power)), dtype=int),
                           [] if strongest is None else [strongest]]).astype(int)
    result = {"round_index": {"unit": "cycles per observed round", "frequency": frequencies[keep].tolist(),
                              "hann_psd": power[keep].tolist(), "rectangular_psd": rectangular[keep].tolist(),
                              "peak_frequency": float(frequencies[strongest]) if strongest else None}}
    if timestamps is not None:
        seconds = (np.asarray(timestamps, dtype=np.int64) - timestamps[0]) / 1e6
        intervals = np.diff(seconds)
        if np.any(intervals <= 0):
            raise ValueError("Wall-clock timestamps must be strictly increasing.")
        upper = 0.5 / np.median(intervals)
        lower = 1 / seconds[-1]
        result["wall_clock"] = {"unit": "Hz", "median_interval_seconds": float(np.median(intervals)),
                                "maximum_gap_seconds": float(intervals.max())}
        if upper > lower and np.ptp(logged) > 0:
            grid = np.linspace(lower, upper, 256)
            lomb = signal.lombscargle(seconds, logged - logged.mean(), 2 * np.pi * grid, normalize=True)
            result["wall_clock"].update(frequency=grid.tolist(), normalized_power=lomb.tolist())
    return result


def synthetic(kind, seed, n):
    rng = np.random.default_rng(seed)
    if kind == "iid":
        return 1 + rng.pareto(2.4, n)
    if kind == "dependent":
        return np.exp(np.abs(signal.lfilter([1], [1, -.76], rng.normal(0, .3, n))))
    if kind == "shift":
        return 1 + rng.exponential(np.repeat([1, 3], [n // 2, n - n // 2]))
    if kind == "periodic":
        return np.exp(1 + .25 * np.sin(2 * np.pi * np.arange(n) / 16))
    raise ValueError("Unknown synthetic control.")


def simulation(seed, size, draws, checkpoint=None, resume=None):
    seeds = np.random.SeedSequence(seed).spawn(draws)
    completed, covered, rejected, power = (0, 0, 0, 0) if resume is None else resume
    if not 0 <= completed <= draws or any(not 0 <= value <= completed for value in (covered, rejected, power)):
        raise ValueError("Invalid simulation checkpoint.")
    for index, trial_seed in enumerate(seeds[completed:], completed):
        rng = np.random.default_rng(trial_seed)
        a, b = rng.standard_normal((2, size))
        test = stats.ttest_1samp(a, 0)
        low, high = test.confidence_interval()
        covered += low <= 0 <= high
        rejected += test.pvalue < .05
        power += stats.ttest_1samp(b + .35, 0).pvalue < .05
        if checkpoint and ((index + 1) % 8 == 0 or index + 1 == draws):
            checkpoint((index + 1) / draws, [index + 1, int(covered), int(rejected), int(power)])
    summary = {}
    for name, count in (("coverage", covered), ("false_positive_rate", rejected), ("power_at_shift_0_35", power)):
        interval = stats.binomtest(int(count), draws).proportion_ci(method="wilson")
        summary[name] = {"rate": float(count / draws), "interval_95": [interval.low, interval.high]}
    return dict(summary, trials=draws, n=size, generator="numpy SeedSequence, standard normal")


def compute(method, values=(), *, timestamps=None, seed=42, draws=199, threshold=2., size=64, prior=(1., 1.),
            checkpoint=None, resume=None, band_purge=(), tail_iid=False, cancel=None, extended_information=False,
            extended_distribution=False, hierarchical_bands=False, tail_diagnostics=False, student_t=False,
            gaussian_mixture=False):
    specification = METHODS.get(method)
    if specification is None:
        raise ValueError("Unknown research method.")
    if type(seed) is not int or not 0 <= seed < 2**32 or type(draws) is not int or not 20 <= draws <= 1999:
        raise ValueError("Choose an integer seed in [0, 2³²) and 20–1999 draws.")
    if not math.isfinite(threshold) or not 1 < threshold <= 10_000_000:
        raise ValueError("Choose a finite threshold above 1× and at most 10,000,000×.")
    if len(prior) != 2 or any(not math.isfinite(value) or not .01 <= value <= 10_000 for value in prior):
        raise ValueError("Choose two prior parameters between .01 and 10000.")
    values = np.asarray(values, dtype=float)
    if values.ndim != 1 or not specification.minimum <= len(values) <= 50_000 or (
            not np.isfinite(values).all() or np.any(values < 1) or np.any(values > 10_000_000)):
        raise ValueError(f"Choose {specification.minimum}–50,000 finite observations from 1× to 10,000,000×.")
    if timestamps is not None and len(timestamps) != len(values):
        raise ValueError("The timestamps must align with the observations.")
    if type(size) is not int or not 8 <= size <= 4096:
        unit = "a complete block length" if method == EXTREME_VALUES else "a simulation sample size"
        raise ValueError(f"Choose {unit} between 8 and 4096.")
    if checkpoint and resume is None:
        checkpoint(0)
    if method == "simulation":
        details = simulation(seed, size, draws, checkpoint, resume)
    elif method in EXACT_SIMULATIONS:
        details = discrete_simulation(method, seed, size, draws, checkpoint, resume)
    elif method == "distribution":
        details = distribution(values, seed, draws)
        if extended_distribution:
            if checkpoint:
                checkpoint(.7)
            details["extended_fits"] = distribution_study(values, cancel)
        if student_t:
            from .student_distribution import fit

            details["log_student_t_fit"] = fit(values, cancel)
        if gaussian_mixture:
            from .gaussian_mixture_distribution import fit

            details["log_gaussian_mixture"] = fit(values, cancel)
    elif method == "bayesian":
        details = bayesian(values, threshold, draws, seed, tuple(prior))
    elif method == BAYESIAN_BANDS:
        details = fit_bands(values, band_purge, hierarchical=hierarchical_bands, cancel=cancel)
    elif method == "information":
        details = information(values, draws, seed, extended=extended_information, cancel=cancel)
    elif method == "randomness":
        details = statistical_report(values, threshold, seed, draws)
    elif method == EXTREME_VALUES:
        details = tail_study(values, threshold, size, synthetic_iid_pareto=tail_iid, cancel=cancel, checkpoint=checkpoint,
                             include_return_diagnostics=tail_diagnostics)
    else:
        details = spectral(values, timestamps)
    if checkpoint:
        checkpoint(1)
    return {"method": method, "version": VERSION, "sample_size": len(values),
            "assumptions": specification.assumption, "findings": details}
