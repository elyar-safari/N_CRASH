"""Seeded operating curves under stated synthetic alternatives."""

import math
from warnings import catch_warnings, simplefilter

import numpy as np
from scipy import signal, special, stats


SERIAL_TESTS = (*(f"Autocorrelation lag {lag}" for lag in range(1, 11)), "Ljung–Box", "Runs",
                "Lag-1 mutual information permutation")


def _serial(values, full_family=False):
    from .research_statistics import autocorrelations, mutual_information

    acf = autocorrelations(values, 10)
    n = len(values)
    signs = values >= 0
    positives = signs.sum()
    expected_runs = 1 + 2 * positives * (n - positives) / n
    groups = np.searchsorted(np.quantile(values, [.2, .4, .6, .8]), values)
    lags = [abs(value) for value in acf] if full_family else [abs(acf[0])]
    return [*lags, n * (n + 2) * sum(a * a / (n - i) for i, a in enumerate(acf, 1)),
            abs(1 + np.count_nonzero(signs[1:] != signs[:-1]) - expected_runs),
            mutual_information(groups[:-1], groups[1:], 5)]


def _shift(values):
    before, after = np.array_split(values, 2)
    jumps = np.abs(np.cumsum(values - values.mean()))
    with catch_warnings():
        simplefilter("ignore", UserWarning)
        anderson = stats.anderson_ksamp([before, after]).statistic
    return [stats.ks_2samp(before, after).statistic, anderson,
            stats.kruskal(*np.array_split(values, 4)).statistic, jumps.max() / math.sqrt(len(values))]


def _rejection(curves, critical):
    count = np.count_nonzero(curves > critical, axis=0)
    n = len(curves)
    ratio = count / n
    z = 1.96
    center = (ratio + z * z / (2 * n)) / (1 + z * z / n)
    half = z * np.sqrt(ratio * (1 - ratio) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return [{"rate": float(p), "interval95": [max(0., float(c - h)), min(1., float(c + h))]}
            for p, c, h in zip(ratio, center, half)]


def _stationary_ar1(rng, sample_size, correlation):
    innovations = rng.standard_normal(sample_size)
    innovations[1:] *= math.sqrt(1 - correlation**2)
    return signal.lfilter([1.], [1., -correlation], innovations)


def _normal_to_laplace(values):
    # Evaluate through the lower tail for both signs to avoid subtracting a CDF from one.
    return -np.sign(values) * np.log(2 * special.ndtr(-np.abs(values))) / math.sqrt(2)


def independent_serial_controls(sample_size, seed, repetitions=96, *, check=None):
    """Measure rejection under independent and serially dependent draws with the same marginal."""
    size = min(sample_size, 512)
    if size < 40:
        raise ValueError("Serial controls need at least 40 rounds.")
    correlation = .65
    alpha = .05
    # The namespace keeps these streams distinct from default_rng(seed) in the earlier power study.
    study_seed = np.random.SeedSequence(seed, spawn_key=(17, 10))
    generators = []
    for family, family_seed in zip(("Gaussian", "Laplace"), study_seed.spawn(2), strict=True):
        phases = ("null_calibration", "null_evaluation", "dependent_evaluation")
        streams = dict(zip(phases, family_seed.spawn(len(phases)), strict=True))

        def draw(phase):
            rng = np.random.default_rng(streams[phase])
            statistics = []
            for _ in range(repetitions):
                if check is not None:
                    check()
                if phase == "dependent_evaluation":
                    values = _stationary_ar1(rng, size, correlation)
                    if family == "Laplace":
                        values = _normal_to_laplace(values)
                elif family == "Laplace":
                    values = rng.laplace(scale=1 / math.sqrt(2), size=size)
                else:
                    values = rng.standard_normal(size)
                statistics.append(_serial(values, full_family=True))
            return np.asarray(statistics)

        critical = np.quantile(draw("null_calibration"), 1 - alpha, axis=0, method="higher")
        null = _rejection(draw("null_evaluation"), critical)
        dependent = _rejection(draw("dependent_evaluation"), critical)
        generators.append({
            "marginal": family, "mean": 0., "variance": 1.,
            "alternative": "Stationary Gaussian AR(1)" if family == "Gaussian" else
                           "Stationary Gaussian AR(1) mapped through the normal CDF and Laplace quantile",
            "stream_keys": {phase: list(stream.spawn_key) for phase, stream in streams.items()},
            "tests": [{"test": name, "critical_value": float(threshold), "iid_rejection": iid,
                       "dependent_rejection": alternative}
                      for name, threshold, iid, alternative in zip(SERIAL_TESTS, critical, null, dependent, strict=True)],
        })
    return {"version": "randomness-serial-controls-1", "sample_size": size, "seed": seed, "rng": "numpy PCG64",
            "trials_per_phase": repetitions, "nominal_alpha": alpha, "latent_ar1_correlation": correlation,
            "calibration": "The higher empirical null quantile is evaluated on separate IID and dependent draws. "
                           "Rates use strict exceedance and Wilson 95 percent binomial intervals.",
            "scope": "Synthetic serial dependence at matched marginal distributions. The AR(1) correlation applies "
                     "to the latent Gaussian series before the Laplace transformation.",
            "generators": generators}


def power_study(sample_size, seed=42, repetitions=96, *, full_family=False, check=None):
    """Calibrate each synthetic statistic at nominal .05 with an independent null."""
    from .research_statistics import df_statistic

    n = min(sample_size, 512)
    if n < 40:
        raise ValueError("Power simulation needs at least 40 rounds.")
    rng = np.random.default_rng(seed)

    def serial_data(strength):
        return signal.lfilter([math.sqrt(1 - strength * strength)], [1., -strength],
                              rng.normal(size=n + 32))[32:]

    def shift_data(strength):
        values = rng.normal(size=n)
        values[n // 2:] += strength
        return values

    def stationarity_data(strength):
        return signal.lfilter([1.], [1., -(1 - strength)], rng.normal(size=n))

    if full_family:
        serial_names = SERIAL_TESTS
        shift_names = ("Kolmogorov–Smirnov between halves", "Anderson–Darling between halves",
                       "Distribution stability across four blocks", "CUSUM change point permutation")
        unit_root = "Dickey–Fuller unit-root Monte Carlo"
    else:
        serial_names = ("Lag-one ACF", "Ljung–Box", "Threshold runs", "Lag-one mutual information")
        shift_names = ("Kolmogorov–Smirnov", "Anderson–Darling", "Four-block rank shift", "CUSUM")
        unit_root = "Dickey–Fuller"
    groups = (
        ("Gaussian AR(1) coefficient", (.1, .3, .6), serial_data, lambda values: _serial(values, full_family), serial_names),
        ("Gaussian midpoint mean shift in standard deviations", (.2, .5, 1.),
         shift_data, _shift, shift_names),
        ("Mean reversion from Gaussian unit root", (.02, .08, .25), stationarity_data,
         lambda values: [-df_statistic(values)], (unit_root,)),
    )
    curves = []
    for scenario, effects, generate, evaluate, names in groups:
        def draw(strength):
            if check is not None:
                check()
            return np.asarray([evaluate(generate(strength)) for _ in range(repetitions)])

        critical = np.quantile(draw(0.), .95, axis=0, method="higher")
        null = _rejection(draw(0.), critical)
        power = [_rejection(draw(effect), critical) for effect in effects]
        for index, name in enumerate(names):
            curve = {"test": name, "alternative": scenario, "false_positive": null[index],
                     "power": [dict(row[index], effect=effect) for effect, row in zip(effects, power)]}
            if full_family:
                curve["critical_value"] = float(critical[index])
            curves.append(curve)
    report = {"sample_size": n, "repetitions_per_point": repetitions, "alpha": .05,
              "seed": seed, "curves": curves}
    if full_family:
        report.update(version="randomness-full-family-1", precision="binary64", rng="numpy PCG64",
                      scope="Synthetic operating characteristics for individual statistics. The Gaussian unit-root null "
                            "is separate from the independent stationary nulls.",
                      calibration="Separate seeded null samples estimate critical values and rejection rates. "
                                  "The synthetic thresholds and intervals apply to these simulations.",
                      design={"serial": "Standard normal innovations, 32 warm-up samples, and threshold zero for runs.",
                              "shift": "Independent standard normal samples with a preselected midpoint.",
                              "unit_root": "Gaussian innovations in a level series initialized at zero.",
                              "critical_value": "Higher 0.95 empirical null quantile with strict exceedance.",
                              "rate_interval": "Wilson 95 percent binomial interval for each simulated rate."})
    return report
