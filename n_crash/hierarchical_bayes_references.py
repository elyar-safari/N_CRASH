"""Independent finite-mixture and sampled trace checks for the synthetic hierarchy."""

from math import comb, isfinite, sqrt
from statistics import NormalDist, mean, median, variance

import mpmath as mp
import numpy as np
from scipy.special import betainc
from scipy.stats import rankdata

from .hierarchical_bayes_sampling import CHAINS, CONTROLS, HYPER_GRID, METHOD, PRIORS, VERSION
from .model_provenance import state_digest
from .numerical_references import check
from .research_control import check_cancelled


def exact_case(control, relative_weights):
    hits, n, _, trials = control
    parameters, marginal = [], []
    with mp.workdps(42):
        for (center, concentration), weight in zip(HYPER_GRID, relative_weights, strict=True):
            a = mp.mpf(str(center))*concentration
            b = (1-mp.mpf(str(center)))*concentration
            posterior = [(a+k, b+size-k) for k, size in zip(hits, n, strict=True)]
            marginal.append(mp.mpf(weight)*mp.fprod(mp.beta(x, y)/mp.beta(a, b) for x, y in posterior))
            parameters.append(posterior)
        masses = [weight/mp.fsum(marginal) for weight in marginal]
        groups = []
        for index, size in enumerate(trials):
            pairs = [component[index] for component in parameters]
            expected = mp.fsum(w*a/(a+b) for w, (a, b) in zip(masses, pairs, strict=True))
            predictive = [comb(size, k)*mp.fsum(
                w*mp.beta(a+k, b+size-k)/mp.beta(a, b)
                for w, (a, b) in zip(masses, pairs, strict=True)) for k in range(size+1)]
            groups.append((float(expected), np.asarray(pairs, dtype=float), np.cumsum(predictive, dtype=float)))
    return np.asarray(masses, dtype=float), groups


def scalar_rhat(values):
    n = len(values[0])//2
    half = [part for chain in values for part in (chain[:n], chain[-n:])]
    if np.ptp(half) == 0:
        return None
    flat = np.asarray(half).ravel()
    normal = NormalDist()
    scores = []
    for positions in (flat, np.abs(flat-median(flat))):
        ranks = rankdata(positions)
        transformed = [normal.inv_cdf(float((rank-.375)/(len(ranks)+.25))) for rank in ranks]
        groups = [transformed[start:start+n] for start in range(0, len(transformed), n)]
        within = mean(map(variance, groups))
        scores.append(sqrt((n-1)/n+variance(list(map(mean, groups)))/within) if within else None)
    return None if scores[0] is None else max(value for value in scores if value is not None)


def trace_reference(control, weights, seed, draws):
    hits, n, _, trials = control
    a = np.array([float(center*strength) for center, strength in HYPER_GRID])
    b = np.array([(1-center)*strength for center, strength in HYPER_GRID])
    states, probabilities, counts = [], [], []
    for index in range(CHAINS):
        rng = np.random.default_rng(np.random.SeedSequence(seed, spawn_key=(index,)))
        state = rng.choice(len(weights), draws, p=weights)
        left = a[state, None]+hits
        right = b[state, None]+np.asarray(n)-hits
        theta = rng.beta(left, right)
        states.append(state.tolist())
        probabilities.append(theta.tolist())
        counts.append(rng.binomial(trials, theta).tolist())
    return states, probabilities, counts


def verify(calculation, config, cancel=None):
    rows = []

    def match(name, passed):
        rows.append(check(METHOD, name, int(bool(passed)), 1))

    try:
        findings = calculation["findings"]
        draws = max(256, 4*config.draws)
        match("Hierarchical sampling version and immutable settings",
              calculation["version"] == VERSION and findings["hyper_grid"] == [list(row) for row in HYPER_GRID]
              and findings["chains"] == CHAINS and findings["draws_per_chain"] == draws and findings["seed"] == config.seed
              and findings["cases"].keys() == CONTROLS.keys())
        tolerance = sqrt(np.log(2/.0001)/(2*CHAINS*draws))
        for name, control in CONTROLS.items():
            match(f"{name} prior sensitivity definitions", findings["cases"][name].keys() == PRIORS.keys())
            for label, relative_weights in PRIORS.items():
                check_cancelled(cancel)
                saved = findings["cases"][name][label]
                prefix = f"{name} {label}"
                weights, targets = exact_case(control, relative_weights)
                match(f"{prefix} exact finite posterior weights",
                      np.allclose(saved["prior_weights"], np.asarray(relative_weights)/sum(relative_weights), atol=1e-14, rtol=0)
                      and np.allclose(saved["posterior_weights"], weights, atol=2e-13, rtol=0))
                # Rebuild the discrete and continuous draws with the saved binary64
                # weights after checking those weights against analytic integrals.
                states, probabilities, counts = trace_reference(control, saved["posterior_weights"], config.seed, draws)
                match(f"{prefix} replayed posterior and predictive draws",
                      saved["samples_sha256"] == state_digest([states, probabilities, counts]))
                match(f"{prefix} group count", len(saved["groups"]) == len(targets))
                centers = np.asarray([mean for mean, _ in HYPER_GRID])[np.asarray(states)]
                diagnostics_match(rows, prefix+" hyperparameter", saved["hyper_center_diagnostics"], centers)
                for position, (row, (expected, params, predictive)) in enumerate(zip(saved["groups"], targets, strict=True)):
                    x = np.asarray(probabilities)[:, :, position]
                    observed = control[2][position]
                    y = np.asarray(counts)[:, :, position]
                    prefix_group = f"{prefix} group {position+1}"
                    lo, hi = row["credible_interval_95"]
                    cdf = [float(weights @ betainc(*params.T, coordinate)) for coordinate in (lo, hi)]
                    expected_predictive_mean = sum(index*mass for index, mass in enumerate(np.diff(np.r_[0., predictive])))
                    match(f"{prefix_group} sampled mean and analytic expectation",
                          abs(row["posterior_mean"]-mean(x.ravel())) < 2e-14
                          and abs(row["posterior_mean"]-expected) <= tolerance)
                    match(f"{prefix_group} credible interval and analytic probability coordinates",
                          0. < lo < hi < 1.
                          and np.allclose([lo, hi], np.quantile(x, [.025, .975]), rtol=0, atol=1e-13)
                          and max(abs(p-q) for p,q in zip(cdf, (.025,.975), strict=True)) <= tolerance)
                    left, right = row["predictive_interval_95"]
                    limits = np.sort(y.ravel())[[int(np.ceil(q*y.size))-1 for q in (.025, .975)]].tolist()
                    match(f"{prefix_group} posterior predictive counts",
                          [left, right] == limits and row["observed_holdout"] == observed
                          and row["observed_in_predictive_interval"] == (left <= observed <= right)
                          and abs(row["predictive_mean"]-mean(map(int,y.ravel()))) < 2e-14
                          and abs(row["predictive_mean"]-expected_predictive_mean) <= tolerance*(len(predictive)-1)
                          and abs(row["posterior_predictive_tail"]-float(np.mean(y >= observed))) < 2e-14
                          and abs(row["posterior_predictive_tail"]-(1-predictive[observed-1])) <= tolerance)
                    diagnostics_match(rows, prefix_group, row["diagnostics"], x)
    except (IndexError, KeyError, TypeError, ValueError, OverflowError):
        match("Bayesian sampling archive schema", False)
    return rows


def diagnostics_match(rows, prefix, diagnostic, values):
    expected = scalar_rhat(values)
    status = diagnostic["status"]
    half = values.shape[1]//2
    ess = diagnostic["bulk_ess"]
    if expected is None:
        passed = status in ("constant", "no_within_chain_variation") and ess is None and diagnostic["split_rhat"] is None
    else:
        # Independently compute a short-lag autocovariance sequence on the
        # direct IID chains, then apply the same positive-pair definition.
        from scipy.special import ndtri

        halves = np.concatenate((values[:, :half], values[:, -half:]))
        z = ndtri((rankdata(halves.ravel())-.375)/(halves.size+.25)).reshape(halves.shape)
        average = z.mean(axis=1)
        within = float(z.var(axis=1, ddof=1).mean())
        marginal = within*(half-1)/half+float(average.var(ddof=1))
        centered = z-average[:, None]
        total, floor = -1., float("inf")
        for lag in range(0, half-1, 2):
            pair = 0.
            for k in (lag, lag+1):
                product = float(np.sum(centered[:, :half-k]*centered[:, k:])/centered.size)
                pair += 1. if k == 0 else 1-(within-product)/marginal
            if pair <= 0.:
                break
            floor = min(floor, pair)
            total += 2*floor
        reference = halves.size/max(1., total)
        passed = (status == "estimated" and abs(diagnostic["split_rhat"]-expected) < 1e-11
                  and isfinite(ess) and abs(ess-reference) < 1e-8)
    rows.append(check(METHOD, f"{prefix} independent split R-hat and ESS", int(passed), 1))
