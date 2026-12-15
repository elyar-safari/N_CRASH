"""Direct hierarchical posterior sampling for registered synthetic count studies."""

from math import sqrt

import numpy as np
from scipy.special import betaln, logsumexp, ndtri
from scipy.stats import rankdata

from .model_provenance import state_digest
from .research_control import check_cancelled


METHOD = "hierarchical-bayes-sampling"
VERSION = "finite-beta-binomial-hierarchy-1"
MEANS = (.20, .50, .80)
CONCENTRATIONS = (4., 16.)
HYPER_GRID = tuple((mean, concentration) for mean in MEANS for concentration in CONCENTRATIONS)
PRIORS = {"diffuse": (1, 1, 1, 1, 1, 1), "center-weighted": (1, 1, 4, 4, 1, 1)}
CONTROLS = {"balanced": ((8, 12, 16), (16, 24, 32), (6, 7, 7), (12, 12, 12)),
            "heterogeneous": ((3, 12, 27), (18, 24, 32), (3, 6, 9), (12, 12, 12))}
CHAINS = 4
QUANTILES = (.025, .975)
ASSUMPTIONS = ("Synthetic independent binomial groups share finite prior mean and concentration hyperparameters. "
               "Posterior sampling uses independent draws from the exact finite mixture. Credible and predictive "
               "intervals describe this specified generative model.")


def instruments():
    manifest = {"kind": "registered synthetic binomial groups", "version": VERSION, "controls": {
        name: [list(values) for values in control] for name, control in CONTROLS.items()}}
    return dict(manifest, fingerprint=state_digest(manifest))


def chain_diagnostics(values):
    """Rank-normalized split R-hat and initial-positive-pair effective sample size."""
    half = values.shape[1]//2
    split = np.concatenate((values[:, :half], values[:, -half:]))
    size = split.size
    if np.ptp(split) == 0:
        return {"split_rhat": None, "bulk_ess": None, "status": "constant"}
    ranked = ndtri((rankdata(split.ravel())-.375)/(size+.25)).reshape(split.shape)
    centered = ranked-ranked.mean(axis=1, keepdims=True)
    within = float(ranked.var(axis=1, ddof=1).mean())
    if within == 0.:
        return {"split_rhat": None, "bulk_ess": None, "status": "no_within_chain_variation"}
    variance = within*(half-1)/half + float(ranked.mean(axis=1).var(ddof=1))
    folded = np.abs(split-np.median(split))
    ranks = ndtri((rankdata(folded.ravel())-.375)/(size+.25)).reshape(split.shape)
    folded_within = float(ranks.var(axis=1, ddof=1).mean())
    folded_variance = (folded_within*(half-1)/half + float(ranks.mean(axis=1).var(ddof=1)))
    spectral = np.abs(np.fft.rfft(centered, n=2*half, axis=1))**2
    autocov = np.fft.irfft(spectral, n=2*half, axis=1)[:, :half].mean(axis=0)/half
    correlation = 1-(within-autocov)/variance
    correlation[0] = 1.
    autocorrelation_time, limit = -1., float("inf")
    for index in range(0, half-1, 2):
        pair = float(correlation[index]+correlation[index+1])
        if pair <= 0.:
            break
        limit = min(pair, limit)
        autocorrelation_time += 2*limit
    rhat = max(sqrt(variance/within), sqrt(folded_variance/folded_within) if folded_within else 1.)
    return {"split_rhat": rhat, "bulk_ess": min(float(size), size/max(1., autocorrelation_time)), "status": "estimated"}


def sample_case(control, prior, seed, draws, cancel):
    successes, training_n, actual, holdout_n = map(np.asarray, control)
    center, concentration = np.asarray(HYPER_GRID).T
    a = (center*concentration)[:, None]
    b = ((1-center)*concentration)[:, None]
    fit_a, fit_b = a+successes, b+training_n-successes
    log_evidence = np.sum(betaln(fit_a, fit_b)-betaln(a, b), axis=1)
    prior = np.asarray(prior, dtype=float)
    prior /= prior.sum()
    log_mass = np.log(prior)+log_evidence
    weights = np.exp(log_mass-logsumexp(log_mass))
    states, samples, predictions = [], [], []
    for child in np.random.SeedSequence(seed).spawn(CHAINS):
        check_cancelled(cancel)
        rng = np.random.default_rng(child)
        chosen = rng.choice(len(weights), draws, p=weights)
        theta = rng.beta(fit_a[chosen], fit_b[chosen])
        counts = rng.binomial(holdout_n, theta)
        states.append(chosen)
        samples.append(theta)
        predictions.append(counts)
    states, samples, predictions = map(np.asarray, (states, samples, predictions))
    groups = []
    for group, observed in enumerate(actual):
        probabilities = samples[:, :, group]
        counts = predictions[:, :, group]
        low, high = np.quantile(counts, QUANTILES, method="inverted_cdf").tolist()
        groups.append({"posterior_mean": float(probabilities.mean()),
                       "credible_interval_95": np.quantile(probabilities, QUANTILES).tolist(),
                       "predictive_mean": float(counts.mean()),
                       "predictive_interval_95": [low, high], "observed_holdout": int(observed),
                       "observed_in_predictive_interval": bool(low <= observed <= high),
                       "posterior_predictive_tail": float(np.mean(counts >= observed)),
                       "diagnostics": chain_diagnostics(probabilities)})
    return {"prior_weights": prior.tolist(), "posterior_weights": weights.tolist(),
            "samples_sha256": state_digest([states.tolist(), samples.tolist(), predictions.tolist()]),
            "hyper_center_diagnostics": chain_diagnostics(center[states]),
            "groups": groups}


def evaluate(config, *, callback=None, cancel=None):
    draws = max(256, 4*config.draws)
    cases = {}
    for index, (name, control) in enumerate(CONTROLS.items()):
        cases[name] = {prior: sample_case(control, weights, config.seed, draws, cancel)
                       for prior, weights in PRIORS.items()}
        if callback:
            callback((index+1)/len(CONTROLS))
    return {"method": METHOD, "version": VERSION, "sample_size": sum(sum(control[1]) for control in CONTROLS.values()),
            "assumptions": ASSUMPTIONS, "findings": {"hyper_grid": [list(row) for row in HYPER_GRID],
                                                   "chains": CHAINS, "seed": config.seed,
                                                   "draws_per_chain": draws, "cases": cases}}
