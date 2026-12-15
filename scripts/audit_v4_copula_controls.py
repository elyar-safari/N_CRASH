"""Verify selected Gaussian and Student-t copula diagnostics on synthetic inputs."""

import argparse
from hashlib import sha256
import json
from math import asin, erf, erfc, exp, pi, sqrt
from pathlib import Path

import mpmath as mp
import numpy as np
from scipy.integrate import quad
from scipy.special import ndtr, stdtr
from scipy.stats import norm, t

from n_crash.dependence_references import copula_reference, empirical_copula
from n_crash.historical_diagnostics import distance_correlation
from n_crash.temporal_diagnostics import wilson


SEED = 82731
COUNT = 30000
DF = 5
TAIL_QUANTILES = (.90, .95, .99)
RHO = .65


def gaussian_tail(x):
    return .5 * erfc(x / sqrt(2))


def marginal_threshold(family, probability):
    return float(norm.ppf(probability) if family == "gaussian" else t.ppf(probability, DF))


def conditional_tail(family, rho, x, y):
    if family == "gaussian":
        scale = sqrt(1 - rho*rho)
        return gaussian_tail((y - rho*x) / scale)
    scale = sqrt((DF + x*x) * (1 - rho*rho) / (DF + 1))
    return float(t.sf((y - rho*x) / scale, DF + 1))


def copula_tail(family, rho, q):
    z = marginal_threshold(family, q)
    pdf = norm.pdf if family == "gaussian" else lambda x: t.pdf(x, DF)
    joint, error = quad(lambda x: pdf(x) * conditional_tail(family, rho, x, z), z, np.inf,
                        epsabs=1e-12, epsrel=1e-11)
    return joint / (1 - q), error / (1 - q)


def student_survival(z, df):
    half = mp.betainc(mp.mpf(df)/2, mp.mpf(".5"), 0, df/(df+z*z), regularized=True)/2
    return half if z >= 0 else 1-half


def scalar_reference(family, rho, q):
    with mp.workdps(40):
        correlation = mp.mpf(str(rho))
        complement = mp.sqrt(1-correlation**2)
        tail = 1-mp.mpf(str(q))
        if family == "gaussian":
            z = mp.sqrt(2) * mp.erfinv(2*mp.mpf(str(q))-1)
            mass = mp.quad(lambda x: mp.exp(-x*x/2)/mp.sqrt(2*mp.pi)
                           * mp.erfc((z-correlation*x)/(complement*mp.sqrt(2)))/2, [z, mp.inf])
        else:
            z = mp.findroot(lambda x: student_survival(x, DF)-tail, float(t.ppf(q, DF)))
            normalizer = mp.gamma(mp.mpf(DF+1)/2)/(mp.sqrt(DF*mp.pi)*mp.gamma(mp.mpf(DF)/2))

            def kernel(x):
                factor = (1+x*x/DF)**(-mp.mpf(DF+1)/2)
                scale = mp.sqrt((DF+x*x)/(DF+1))*complement
                return normalizer*factor*student_survival((z-correlation*x)/scale, DF+1)

            mass = mp.quad(kernel, [z, mp.inf])
        return float(mass/tail)


def generate(family, rho, seed):
    rng = np.random.default_rng(seed)
    x, free = rng.normal(size=(2, COUNT))
    y = rho*x + sqrt(1-rho*rho)*free
    if family == "gaussian":
        return ndtr(x), ndtr(y)
    scale = np.sqrt(rng.chisquare(DF, size=COUNT)/DF)
    return stdtr(DF, x/scale), stdtr(DF, y/scale)


def run(family, rho, seed):
    x, y = generate(family, rho, seed)
    x.flags.writeable = False
    y.flags.writeable = False
    digest = sha256(np.stack((x, y)).astype("<f8").tobytes()).hexdigest()
    fit = empirical_copula(x[:512], y[:512])
    assert copula_reference(x[:512], y[:512], fit)
    forged = dict(fit, counts=[list(entry) for entry in fit["counts"]])
    forged["counts"][0][0] += 1
    assert not copula_reference(x[:512], y[:512], forged)
    center = float(np.mean((x <= .5) & (y <= .5)))
    truth = .25+asin(rho)/(2*pi)
    assert abs(center-truth) < .012

    tails = []
    for q in TAIL_QUANTILES:
        exact, reported_quad_error = copula_tail(family, rho, q)
        reference = scalar_reference(family, rho, q)
        assert abs(exact-reference) < 3e-9
        eligible = int(np.count_nonzero(x > q))
        joint = int(np.count_nonzero((x > q) & (y > q)))
        assert eligible > 0
        bounds = wilson(joint, eligible)
        tails.append({"quantile": q, "conditioning_count": eligible, "joint_count": joint,
                      "observed": joint/eligible, "wilson_95": bounds,
                      "conditional_probability": exact, "quadrature_error": reported_quad_error,
                      "independent_absolute_error": abs(exact-reference)})

    asymptote = 0.
    if family == "student-t":
        argument = sqrt((DF+1)*(1-rho)/(1+rho))
        asymptote = float(2*t.sf(argument, DF+1))
        with mp.workdps(55):
            assert abs(asymptote-2*student_survival(mp.mpf(argument), DF+1)) < 2e-15
    assert digest == sha256(np.stack((x, y)).astype("<f8").tobytes()).hexdigest()
    return {"snapshot_sha256": digest, "distribution": family, "rho": rho, "n": COUNT,
            "quadrant_reference": truth, "observed_quadrant": center,
            "asymptotic_upper_tail_coefficient": asymptote, "tails": tails,
            "empirical_rank_reference": fit["reference_passed"], "altered_empirical_counts_rejected": True,
            "small_sample_distance_correlation": distance_correlation(x[:512], y[:512])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="A new JSON receipt file")
    output = parser.parse_args().output
    settings = (("gaussian", 0.), ("gaussian", RHO), ("student-t", 0.), ("student-t", RHO))
    reports = [run(family, rho, SEED+index) for index, (family, rho) in enumerate(settings)]
    assert all(abs(entry["conditional_probability"]-(1-entry["quantile"])) < 2e-9 for entry in reports[0]["tails"])
    assert reports[2]["asymptotic_upper_tail_coefficient"] > 0
    axis = np.linspace(-1, 1, 401)
    assert abs(distance_correlation(axis, axis)-1) < 2e-14
    assert abs(np.corrcoef(axis, axis*axis)[0,1]) < 2e-14 and distance_correlation(axis, axis*axis) > .25
    with output.open("x", encoding="utf-8") as stream:
        json.dump({"version": 1, "fixtures": reports, "nonlinear_distance_control": True}, stream, indent=2)
        stream.write("\n")


if __name__ == "__main__":
    main()
