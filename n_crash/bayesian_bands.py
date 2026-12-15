"""Analytical Bayesian model for ordered historical multiplier bands."""

from bisect import bisect_right
from math import fsum, isclose, lgamma, log

import numpy as np
from scipy.special import gammaln, logsumexp
from scipy.stats import betabinom

from .research_control import check_cancelled


METHOD = "bayesian_bands"
EDGES = (2., 5., 10.)
LABELS = ("1–2×", "2–5×", "5–10×", "10× and above")
PRIORS = (.5, 1., 2.)
HYPERPRIOR_VERSION = 1
COUNT_INTERVAL = (.025, .975)


def training_purge(observations):
    split = len(observations) * 3 // 4
    holdout_start = observations[split].start
    return [index for index, observation in enumerate(observations[:split]) if observation.available >= holdout_start]


def count_summary(mass, band, count, probability, expected):
    distribution = np.minimum(1., np.cumsum(mass / mass.sum()))
    interval = np.searchsorted(distribution, COUNT_INTERVAL).tolist()
    return {"band": band, "posterior_mean_probability": float(probability),
            "expected_holdout_count": float(expected), "marginal_count_95": interval,
            "observed_count_percentile": float(distribution[count]),
            "observed_count_covered": bool(interval[0] <= count <= interval[1])}


def hierarchical_counts(train, holdout, fits, masses):
    """An exact finite hyperprior over the existing concentration sensitivity grid."""
    total = int(train.sum())
    bands, size = len(LABELS), int(holdout.sum())
    log_multinomial = gammaln(total + 1) - gammaln(train + 1).sum()
    log_evidence = np.array([log_multinomial + gammaln(bands * prior) - gammaln(bands * prior + total)
                             + (gammaln(prior + train) - gammaln(prior)).sum() for prior in PRIORS])
    weights = np.exp(log_evidence - logsumexp(log_evidence))
    grid = np.arange(size + 1)
    marginal_mass = np.einsum("p,pbk->bk", weights, masses)
    predictions = []
    for band, count, mass in zip(LABELS, holdout, marginal_mass, strict=True):
        mass /= mass.sum()
        expected = float(grid @ mass)
        row = count_summary(mass, band, count, expected / size, expected)
        row["predictive_count_variance"] = float(np.square(grid - expected) @ mass)
        predictions.append(row)
    joint = [fit["joint_holdout_log_probability"] for fit in fits]
    return {"version": HYPERPRIOR_VERSION, "concentration_grid": list(PRIORS),
            "prior_weights": [1 / len(PRIORS)] * len(PRIORS),
            "training_log_evidence": log_evidence.tolist(), "posterior_weights": weights.tolist(),
            "joint_holdout_log_probability": float(logsumexp(joint, b=weights)), "bands": predictions,
            "scope": "Exact finite concentration hierarchy. Posterior weights use fitting counts only. "
                     "Marginal intervals use the chronological holdout size and the conditional exchangeability assumption."}


def fit_bands(values, purged_indices=(), *, hierarchical=False, cancel=None):
    """Fit on the chronological prefix and score counts from the separate suffix."""
    split = len(values) * 3 // 4
    tags = np.searchsorted(EDGES, values, side="right")
    keep = np.ones(split, dtype=bool)
    purged = list(purged_indices)
    if purged != sorted(set(purged)) or any(type(index) is not int or not 0 <= index < split for index in purged):
        raise ValueError("Invalid Bayesian multiplier-band training exclusions.")
    keep[purged] = False
    if not keep.any():
        raise ValueError("No Bayesian multiplier-band training observations were available before the holdout.")
    train = np.bincount(tags[:split][keep], minlength=len(LABELS))
    holdout = np.bincount(tags[split:], minlength=len(LABELS))
    size = len(values) - split
    grid = np.arange(size + 1)
    fits, component_masses = [], []
    for prior in PRIORS:
        check_cancelled(cancel)
        posterior = prior + train
        total = posterior.sum()
        constant = gammaln(size + 1) - gammaln(holdout + 1).sum()
        log_score = constant + gammaln(total) - gammaln(total + size)
        log_score += (gammaln(posterior + holdout) - gammaln(posterior)).sum()
        predictions, fitted_masses = [], []
        for count, alpha, band in zip(holdout, posterior, LABELS, strict=True):
            mass = betabinom.pmf(grid, size, alpha, total - alpha)
            predictions.append(count_summary(mass, band, count, alpha / total, size * alpha / total))
            if hierarchical:
                fitted_masses.append(mass / mass.sum())
        if hierarchical:
            component_masses.append(fitted_masses)
        fits.append({"symmetric_prior_concentration": prior, "posterior_concentrations": posterior.tolist(),
                     "joint_holdout_log_probability": float(log_score), "bands": predictions})
    result = {"version": "dirichlet-multinomial-bands-1", "bounds": list(EDGES), "band_labels": list(LABELS),
            "training_prefix_observations": split, "purged_training_observations": len(purged),
            "fitting_observations": split - len(purged), "holdout_observations": size, "training_counts": train.tolist(),
            "holdout_counts": holdout.tolist(), "fits": fits,
            "scope": "Fixed multiplier bands and a chronological holdout. Historical training outcomes must have arrived "
                     "before the holdout begins. The predictive model assumes conditionally exchangeable band assignments. "
                     "Marginal intervals describe the counts for individual bands."}
    if hierarchical:
        check_cancelled(cancel)
        result["hierarchical_prediction"] = hierarchical_counts(train, holdout, fits, component_masses)
    return result


def band_references(values, findings, purged_indices=()):
    """Reconcile archived split membership and log probabilities using rising factorials."""
    split = len(values) * 3 // 4
    size = len(values) - split

    def counts(cohort):
        output = [0] * len(LABELS)
        for value in cohort:
            output[bisect_right(EDGES, value)] += 1
        return output

    excluded = set(purged_indices)
    train = counts(value for index, value in enumerate(values[:split]) if index not in excluded)
    held = counts(values[split:])
    partition_matches = (findings["bounds"] == list(EDGES) and findings["band_labels"] == list(LABELS)
                         and findings["training_prefix_observations"] == split
                         and findings["purged_training_observations"] == len(excluded)
                         and findings["fitting_observations"] == split - len(excluded) and findings["holdout_observations"] == size
                         and findings["training_counts"] == train and findings["holdout_counts"] == held)
    checks = [{"method": METHOD, "check": "Fixed bands and chronological partition counts", "actual": int(partition_matches),
               "reference": 1, "absolute_tolerance": 0, "passed": partition_matches}]
    log_multinomial = lgamma(size + 1) - fsum(lgamma(count + 1) for count in held)
    for prior, fit in zip(PRIORS, findings["fits"], strict=True):
        concentrations = [prior + count for count in train]
        total = sum(concentrations)
        numerator = fsum(fsum(log(value + step) for step in range(count))
                         for value, count in zip(concentrations, held, strict=True))
        expected = log_multinomial + numerator - fsum(log(total + step) for step in range(size))
        observed = fit["joint_holdout_log_probability"]
        tolerance = 1e-8
        probabilities_match = all(isclose(row["posterior_mean_probability"], alpha / total, abs_tol=1e-12, rel_tol=0.)
                                  for row, alpha in zip(fit["bands"], concentrations, strict=True))
        checks.append({"method": METHOD, "check": f"Joint predictive count probability with prior {prior:g}",
                       "actual": observed, "reference": expected, "absolute_tolerance": tolerance,
                       "passed": (fit["symmetric_prior_concentration"] == prior and probabilities_match
                                  and fit["posterior_concentrations"] == concentrations
                                  and isclose(observed, expected, abs_tol=tolerance, rel_tol=0.))})
    return checks
