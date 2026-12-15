"""Checkpointed Monte Carlo controls with exact discrete reference distributions."""

from math import log, log1p

import numpy as np
from scipy import special, stats


EXACT_SIMULATIONS = ("simulation_binomial", "simulation_paired_sign")


def _alternative_probability(method):
    return .65 if method == "simulation_binomial" else float(special.ndtr(.35))


def _mass(counts, size, probability):
    log_choose = special.gammaln(size + 1) - special.gammaln(counts + 1) - special.gammaln(size - counts + 1)
    return np.exp(log_choose + counts * log(probability) + (size - counts) * log1p(-probability))


def discrete_simulation(method, seed, size, draws, checkpoint=None, resume=None):
    identity = {"method": method, "seed": seed, "observations_per_trial": size, "draws": draws}
    completed, covered, rejected, power = 0, 0, 0, 0
    if resume is not None:
        if not isinstance(resume, dict) or resume.get("design") != identity:
            raise ValueError("Simulation checkpoint has a different design or configuration.")
        counts = resume.get("counts")
        if not isinstance(counts, list) or len(counts) != 4 or any(type(value) is not int for value in counts):
            raise ValueError("Simulation checkpoint counts are invalid.")
        completed, covered, rejected, power = counts
        if not (0 <= completed <= draws and 0 <= covered <= completed and 0 <= rejected <= completed
                and 0 <= power <= completed and covered + rejected == completed):
            raise ValueError("Simulation checkpoint counts are inconsistent.")

    alpha = .05
    design_index = EXACT_SIMULATIONS.index(method)
    alternative_probability = _alternative_probability(method)
    observations = np.arange(size + 1)
    tail = np.minimum(stats.binom.cdf(observations, size, .5), stats.binom.sf(observations - 1, size, .5))
    rejected_counts = tail < alpha / 2
    seeds = np.random.SeedSequence(seed, spawn_key=(19, design_index)).spawn(draws)

    def draw(state, shifted):
        rng = np.random.default_rng(state)
        if method == "simulation_binomial":
            return rng.binomial(size, alternative_probability if shifted else .5)
        baseline = rng.normal(0, 4, size=size)
        paired = baseline + rng.normal(.35 if shifted else 0., 1., size=size)
        return int(np.count_nonzero(paired > baseline))

    for index, seed_state in enumerate(seeds[completed:], completed):
        null_seed, alternative_seed = seed_state.spawn(2)
        null_rejected = bool(rejected_counts[draw(null_seed, False)])
        covered += not null_rejected
        rejected += null_rejected
        power += bool(rejected_counts[draw(alternative_seed, True)])
        if checkpoint and ((index + 1) % 8 == 0 or index + 1 == draws):
            checkpoint((index + 1) / draws, {"design": identity, "counts": [index + 1, covered, rejected, power]})

    findings = {}
    exact_size = float(stats.binom.pmf(observations[rejected_counts], size, .5).sum())
    exact_power = min(1., float(stats.binom.pmf(observations[rejected_counts], size, alternative_probability).sum()))
    for name, count, exact in (("coverage", covered, 1 - exact_size), ("false_positive_rate", rejected, exact_size),
                               ("power", power, exact_power)):
        interval = stats.binomtest(count, draws).proportion_ci(method="wilson")
        findings[name] = {"count": count, "rate": count / draws, "interval_95": [interval.low, interval.high],
                          "exact_reference": exact}
    return dict(findings, design=identity, alternative_probability=alternative_probability, alpha=alpha,
                generator="numpy PCG64 with a separate spawned stream for each trial condition",
                threshold_rule="Two-sided equal-tail binomial test. Coverage inverts the same exact test.")


def simulation_references(method, findings):
    """Check the exact archived rates by summing independent log-space binomial masses."""
    size = findings["design"]["observations_per_trial"]
    counts = np.arange(size + 1)
    null = _mass(counts, size, .5)
    # The null at 0.5 has symmetric tails, so one cumulative sum supplies both directions.
    rejected = np.cumsum(null)[np.minimum(counts, size - counts)] < findings["alpha"] / 2
    size_reference = float(np.sum(null[rejected]))
    alt = _mass(counts, size, _alternative_probability(method))
    references = {"coverage": 1 - size_reference, "false_positive_rate": size_reference,
                  "power": min(1., float(np.sum(alt[rejected])))}
    return [{"method": method, "check": f"Exact {name.replace('_', ' ')} under the stated discrete design",
             "actual": findings[name]["exact_reference"], "reference": expected, "absolute_tolerance": 1e-10,
             "passed": abs(findings[name]["exact_reference"] - expected) <= 1e-10}
            for name, expected in references.items()]
