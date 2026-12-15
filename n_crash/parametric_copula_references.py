"""Independent rank, radial-tail and bootstrap checks for archived copulas."""

from math import acos, asin, cos, erfc, exp, pi, sin, sqrt
from random import Random

import numpy as np
from scipy.integrate import quad
from scipy.special import betainc, ndtri, stdtrit
from scipy.stats import kendalltau

from .dependence_references import copula_reference, kendall_reference
from .model_provenance import state_digest
from .numerical_references import check
from .parametric_copula import ANCHORS, DEGREES, FAMILIES, LIMIT, METHOD, TAILS, VERSION
from .research_control import check_cancelled
from .statistical_references import interpolated_quantile


def student_survival(z, degree):
    mass = float(betainc(degree/2, .5, degree/(degree+z*z)))/2
    return mass if z >= 0 else 1-mass


def radial_tail(family, rho, q):
    """Integrate the radial survival function over the joint-exceedance wedge."""
    student = family == "student-t"
    z = stdtrit(DEGREES, q) if student else ndtri(q)

    def radial(theta):
        radius2 = (z/cos(theta))**2
        return (1+radius2/DEGREES)**(-(DEGREES/2)) if student else exp(-radius2/2)

    mass, _ = quad(radial, acos(rho)/2, pi/2, epsabs=1e-13, epsrel=2e-11)
    return mass/(pi*(1-q))


def bootstrap_reference(runs, width, draws, seed, cancel):
    if all(len(run) <= width for run in runs):
        return []
    rng = Random(seed)
    sampled_rhos = []
    for draw in range(draws):
        check_cancelled(cancel)
        rows = []
        for run in runs:
            sampled = []
            while len(run) > width and len(sampled) < len(run):
                start = rng.randrange(len(run)-width+1)
                sampled.extend(run[start:start+width])
            rows.extend(sampled[:len(run)] if sampled else run)
        # Point tau uses an independent pair count. The bounded bootstrap uses
        # SciPy's optimized rank routine so verification stays responsive.
        tau = kendalltau(*np.asarray(rows).T, variant="b").statistic
        sampled_rhos.append(float(np.clip(sin(pi*float(tau)/2), -LIMIT, LIMIT)) if np.isfinite(tau) else None)
    return sampled_rhos


def verify(calculation, cases, config, cancel=None):
    references = []

    def equal(name, valid):
        references.append(check(METHOD, name, int(bool(valid)), 1))

    def close(name, actual, expected, absolute=2e-9):
        references.append(check(METHOD, name, actual, expected, absolute=absolute))

    try:
        equal("Copula archive version and case identities",
              calculation["version"] == VERSION and calculation["findings"].keys() == cases.keys())
        for name, runs in cases.items():
            check_cancelled(cancel)
            saved = calculation["findings"][name]
            pairs = np.concatenate(runs) if runs else np.empty((0, 2))
            equal(f"{name} frozen pairs and configuration",
                  (saved["pair_counts_by_run"], saved["count"], saved["pair_sha256"], saved["block_width"],
                   saved["seed"], saved["requested_draws"]) ==
                  (list(map(len, runs)), len(pairs), state_digest(pairs.tolist()), config.size, config.seed, config.draws))
            point = kendall_reference(*pairs.T, cancel)["tau_b"] if len(pairs) >= 8 else None
            if point is None:
                equal(f"{name} non-estimable", saved["status"] == "insufficient_or_constant_pairs" and "models" not in saved)
                continue
            rho = float(np.clip(sin(pi*point/2), -LIMIT, LIMIT))
            equal(f"{name} families, rank ties and boundary", saved["status"] == "estimated"
                  and set(saved["models"]) == set(FAMILIES) and copula_reference(*pairs.T, saved["empirical"])
                  and saved["ties"] == [len(pairs)-len(set(col)) for col in pairs.T]
                  and saved["rank_fit"]["at_bound"] == (abs(sin(pi*point/2)) > LIMIT))
            close(f"{name} independent Kendall tau-b", saved["rank_fit"]["kendall_tau_b"], point)
            close(f"{name} fitted latent correlation", saved["rank_fit"]["rho"], rho)
            draws = bootstrap_reference(runs, config.size, config.draws, config.seed, cancel)
            usable = sorted(rho_draw for rho_draw in draws if rho_draw is not None)
            bounds = [interpolated_quantile(usable, q) for q in (.025, .975)] if draws and len(usable)*10 >= len(draws)*9 else None
            equal(f"{name} verified session-block resampling", saved["bootstrap_sha256"] == state_digest(draws)
                  and saved["valid_draws"] == len(usable) and (saved["rho_bootstrap_95"] is None) == (bounds is None))
            if bounds is not None:
                for idx, edge in enumerate(bounds):
                    close(f"{name} correlation interval endpoint {idx+1}", saved["rho_bootstrap_95"][idx], edge)
            for family in FAMILIES:
                item = saved["models"][family]
                prefix = f"{name} {family}"
                gaussian = family == "gaussian"
                equal(f"{prefix} definition and grids", item["family"] == family
                      and item["degrees_of_freedom"] == (None if gaussian else DEGREES)
                      and [(line["u"], line["v"]) for line in item["conditional"]] == list(ANCHORS)
                      and [line["q"] for line in item["finite_upper_tail"]] == list(TAILS))
                close(f"{prefix} correlation", item["rho"], rho)
                close(f"{prefix} median quadrant", item["joint_cdf_at_medians"], .25+asin(rho)/(2*pi))
                for item_anchor, (u, v) in zip(item["conditional"], ANCHORS, strict=True):
                    if gaussian:
                        expected = erfc((ndtri(v)-rho*ndtri(u))/sqrt(2*(1-rho*rho)))/2
                    else:
                        x, y = stdtrit(DEGREES, u), stdtrit(DEGREES, v)
                        expected = student_survival((y-rho*x)/sqrt((DEGREES+x*x)*(1-rho*rho)/(DEGREES+1)), DEGREES+1)
                    close(f"{prefix} conditional survival at {u:g}, {v:g}", item_anchor["p_y_gt_v_given_x_at_u"], expected)
                for line, q in zip(item["finite_upper_tail"], TAILS, strict=True):
                    expected = radial_tail(family, rho, q)
                    close(f"{prefix} finite exceedance at {q:g}", line["p_y_gt_q_given_x_gt_q"], expected)
                    equal(f"{prefix} quadrature and uncertainty availability at {q:g}",
                          0 <= line["quadrature_error"] <= 1e-7 and ("rho_bootstrap_95" in line) == (bounds is not None))
                    if bounds is not None:
                        for idx, edge in enumerate(bounds):
                            close(f"{prefix} tail band {q:g} endpoint {idx+1}", line["rho_bootstrap_95"][idx],
                                  radial_tail(family, edge, q))
                expected = 0. if gaussian else 2*student_survival(sqrt((DEGREES+1)*(1-rho)/(1+rho)), DEGREES+1)
                close(f"{prefix} limiting upper tail", item["limiting_upper_tail"], expected)
    except (TypeError, KeyError, IndexError, ValueError, OverflowError):
        equal("Copula receipt schema", False)
    return references


def historical_reference_pairs(observations):
    from .parametric_copula import MAX_PAIRS

    spans = []
    for left, right in zip(observations, observations[1:]):
        if left.session != right.session:
            spans.append([])
            continue
        if not spans:
            spans.append([])
        spans[-1].append((left.multiplier, right.multiplier))
    first = max(0, sum(map(len, spans))-MAX_PAIRS)
    groups = []
    for span in spans:
        kept = span[first:]
        first = max(0, first-len(span))
        if kept:
            groups.append(np.asarray(kept, dtype=float))
    return {"adjacent development rounds": tuple(groups)}
