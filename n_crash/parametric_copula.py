"""Versioned elliptical copula diagnostics for frozen retrospective pairs."""

from itertools import groupby
from math import asin, ceil, pi, sin, sqrt
from random import Random

import numpy as np
from scipy.integrate import quad
from scipy.stats import kendalltau, norm, t

from .dependence_references import empirical_copula
from .model_provenance import state_digest
from .research_control import check_cancelled


METHOD = "parametric-copula"
VERSION = "elliptical-copula-1"
FAMILIES = ("gaussian", "student-t")
DEGREES = 5
TAILS = (.90, .95, .99)
ANCHORS = ((.25, .50), (.50, .75), (.90, .95))
LIMIT = .995
MAX_PAIRS = 2048
ASSUMPTIONS = ("Elliptical models use the rank association of same-session consecutive pairs. "
               "Student-t degrees of freedom are fixed at five. Model tail probabilities and "
               "session-block intervals are conditional descriptive estimates.")


def instruments(seed, count):
    count = min(MAX_PAIRS, count)
    rng = np.random.default_rng(seed)
    result = {}
    for name, rho, degrees in (("gaussian-independent", 0., None), ("gaussian-dependent", .65, None),
                               ("student-t-dependent", .65, DEGREES)):
        x, residual = rng.standard_normal((2, count))
        y = rho*x + sqrt(1-rho*rho)*residual
        scale = rng.chisquare(degrees, count)**.5/sqrt(degrees) if degrees else 1.
        result[name] = (np.column_stack((x/scale, y/scale)),)
    identity = {name: state_digest(runs[0].tolist()) for name, runs in result.items()}
    return {"kind": "registered synthetic copula controls", "version": VERSION, "seed": seed, "count": count,
            "fingerprint": state_digest(identity), "fixtures": identity}, result


def historical_pairs(observations):
    """Keep capture-session boundaries and cap the latest eligible contiguous pair stream."""
    runs = []
    remaining = MAX_PAIRS
    sessions = [tuple(run) for _, run in groupby(observations, key=lambda row: row.session)]
    for session in reversed(sessions):
        pairs = [(a.multiplier, b.multiplier) for a, b in zip(session, session[1:])]
        if pairs and remaining:
            retained = pairs[-remaining:]
            runs.append(np.asarray(retained))
            remaining -= len(retained)
    return {"adjacent development rounds": tuple(reversed(runs))}


def correlation(pairs):
    if len(pairs) < 8:
        return None
    tau = float(kendalltau(pairs[:, 0], pairs[:, 1], variant="b").statistic)
    if not np.isfinite(tau):
        return None
    raw = sin(pi*tau/2)
    return {"kendall_tau_b": tau, "rho": max(-LIMIT, min(LIMIT, raw)), "at_bound": abs(raw) > LIMIT}


def tail_function(family, rho):
    factor = 1-rho*rho
    residual = norm if family == "gaussian" else t(DEGREES+1)

    def conditional(x, y):
        scale = sqrt(factor) if family == "gaussian" else sqrt((DEGREES+x*x)*factor/(DEGREES+1))
        return float(residual.sf((y-rho*x)/scale))

    return conditional


def family_result(family, rho):
    marginal = norm if family == "gaussian" else t(DEGREES)
    conditional = tail_function(family, rho)
    conditional_results = [{"u": u, "v": v, "p_y_gt_v_given_x_at_u": conditional(marginal.ppf(u), marginal.ppf(v))}
                           for u, v in ANCHORS]
    finite = []
    for q in TAILS:
        limit = marginal.ppf(q)
        probability, error = quad(lambda x: marginal.pdf(x)*conditional(x, limit), limit, np.inf,
                                  epsabs=2e-12, epsrel=2e-10)
        finite.append({"q": q, "p_y_gt_q_given_x_gt_q": probability/(1-q), "quadrature_error": error/(1-q)})
    asymptote = 0. if family == "gaussian" else 2*t.sf(sqrt((DEGREES+1)*(1-rho)/(1+rho)), DEGREES+1)
    return {"family": family, "degrees_of_freedom": None if family == "gaussian" else DEGREES,
            "rho": rho, "joint_cdf_at_medians": .25+asin(rho)/(2*pi), "conditional": conditional_results,
            "finite_upper_tail": finite, "limiting_upper_tail": float(asymptote)}


def block_rhos(runs, width, draws, seed, cancel, callback=None):
    if not any(len(run) > width for run in runs):
        return []
    rng = Random(seed)
    results = []
    for draw in range(draws):
        check_cancelled(cancel)
        parts = []
        for run in runs:
            if len(run) <= width:
                parts.append(run)
                continue
            starts = [rng.randrange(len(run)-width+1) for _ in range(ceil(len(run)/width))]
            parts.append(np.concatenate([run[start:start+width] for start in starts])[:len(run)])
        estimate = correlation(np.concatenate(parts))
        results.append(None if estimate is None else estimate["rho"])
        if callback and draw % 16 == 0:
            callback(draw/draws)
    return results


def case_result(runs, config, cancel, callback=None):
    count = sum(map(len, runs))
    receipt = {"pair_counts_by_run": list(map(len, runs)), "count": count, "block_width": config.size,
               "seed": config.seed, "requested_draws": config.draws}
    pairs = np.concatenate(runs) if runs else np.empty((0, 2))
    receipt["pair_sha256"] = state_digest(pairs.tolist())
    estimate = correlation(pairs)
    if estimate is None:
        return dict(receipt, status="insufficient_or_constant_pairs")
    draws = block_rhos(runs, config.size, config.draws, config.seed, cancel, callback)
    usable = [rho for rho in draws if rho is not None]
    limits = np.quantile(usable, [.025, .975]).tolist() if draws and len(usable)*10 >= len(draws)*9 else None
    models = {}
    for family in FAMILIES:
        check_cancelled(cancel)
        model = family_result(family, estimate["rho"])
        if limits is not None:
            endpoints = [family_result(family, rho)["finite_upper_tail"] for rho in limits]
            for item, lower, upper in zip(model["finite_upper_tail"], *endpoints, strict=True):
                item["rho_bootstrap_95"] = [lower["p_y_gt_q_given_x_gt_q"], upper["p_y_gt_q_given_x_gt_q"]]
        models[family] = model
    return dict(receipt, status="estimated", rank_fit=estimate, ties=[int(count-len(np.unique(column))) for column in pairs.T],
                empirical=empirical_copula(*pairs.T), models=models, rho_bootstrap_95=limits,
                valid_draws=len(usable), bootstrap_sha256=state_digest(draws))


def evaluate(cases, config, *, callback=None, cancel=None):
    findings = {}
    for index, (name, runs) in enumerate(cases.items()):
        progress = None if callback is None else lambda value: callback((index+value)/len(cases))
        findings[name] = case_result(runs, config, cancel, progress)
    if callback:
        callback(1.)
    return {"method": METHOD, "version": VERSION, "assumptions": ASSUMPTIONS,
            "sample_size": sum(item["count"] for item in findings.values()), "findings": findings}
