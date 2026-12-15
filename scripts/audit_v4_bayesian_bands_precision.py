"""Check archived Bayesian band predictions against high-precision closed forms."""

import argparse
from copy import deepcopy
from hashlib import file_digest
import json
from pathlib import Path

import mpmath as mp

from n_crash import experiments, v4_verification
from n_crash.datasets import load_dataset
from tests.test_registry_calendar import calendar_fixture


TOL = mp.mpf("2e-9")
BANDS = (1.5, 2.5, 6., 12.)
PRIORS = (".5", "1", "2")


def peak_counts(alpha, counts):
    size = sum(counts)
    log_coefficient = mp.loggamma(size + 1) - mp.fsum(mp.loggamma(v + 1) for v in counts)
    log_changes = mp.fsum(mp.loggamma(a + c) - mp.loggamma(a) for a, c in zip(alpha, counts, strict=True))
    return mp.exp(log_coefficient + log_changes + mp.loggamma(sum(alpha)) - mp.loggamma(sum(alpha) + size))


def marginal(n, a, b):
    baseline = mp.beta(a, b)
    return [mp.binomial(n, k) * mp.beta(a+k, b+n-k) / baseline for k in range(n+1)]


def check_row(saved, masses, observed):
    quantiles = []
    for probability in (mp.mpf("0.025"), mp.mpf("0.975")):
        total = mp.mpf(0)
        for index, mass in enumerate(masses):
            total += mass
            if total >= probability:
                quantiles.append(index)
                break
    mean = mp.fsum(index * mass for index, mass in enumerate(masses))
    variance = mp.fsum((index - mean)**2 * mass for index, mass in enumerate(masses))
    n = len(masses)-1
    finite_checks = {
        "normalization": abs(mp.fsum(masses) - 1) < mp.mpf("1e-55"),
        "interval": saved["marginal_count_95"] == quantiles,
        "mean": abs(saved["expected_holdout_count"] - mean) < TOL,
        "mean_probability": abs(saved["posterior_mean_probability"] - mean / n) < TOL,
        "observed_percentile": abs(saved["observed_count_percentile"] - mp.fsum(masses[:observed+1])) < TOL,
        "covered": saved["observed_count_covered"] == (quantiles[0] <= observed <= quantiles[1]),
    }
    if "predictive_count_variance" in saved:
        finite_checks["variance"] = abs(saved["predictive_count_variance"] - variance) < TOL
    return finite_checks


def verify(findings, train, holdout):
    n = sum(holdout)
    verified = []
    with mp.workdps(70):
        hierarchy = findings["hierarchical_prediction"]
        training_likelihoods = [peak_counts([mp.mpf(prior)]*4, train) for prior in PRIORS]
        weights = [value / mp.fsum(training_likelihoods) for value in training_likelihoods]
        all_masses = []
        joint_predictive = []
        for prior, fit in zip(PRIORS, findings["fits"], strict=True):
            concentrations = [mp.mpf(prior) + count for count in train]
            assert all(actual == expected for actual, expected in zip(fit["posterior_concentrations"],
                                                                      concentrations, strict=True))
            p = peak_counts(concentrations, holdout)
            joint_predictive.append(p)
            verified.append(abs(fit["joint_holdout_log_probability"] - mp.log(p)) < TOL)
            masses = [marginal(n, a, sum(concentrations) - a) for a in concentrations]
            all_masses.append(masses)
            for saved, mass, observed in zip(fit["bands"], masses, holdout, strict=True):
                verified.extend(check_row(saved, mass, observed).values())
        joint_mixture = mp.fsum(w * value for w, value in zip(weights, joint_predictive, strict=True))
        verified.append(abs(hierarchy["joint_holdout_log_probability"] - mp.log(joint_mixture)) < TOL)
        verified.extend(abs(saved - reference) < TOL
                        for saved, reference in zip(hierarchy["posterior_weights"], weights, strict=True))
        verified.extend(abs(saved - mp.log(probability)) < TOL for saved, probability in zip(
            hierarchy["training_log_evidence"], training_likelihoods, strict=True))
        for index, (saved, observed) in enumerate(zip(hierarchy["bands"], holdout, strict=True)):
            mass = [mp.fsum(weights[i] * all_masses[i][index][k] for i in range(len(PRIORS))) for k in range(n+1)]
            verified.extend(check_row(saved, mass, observed).values())
    return verified


def bins(observations):
    counts = [0]*4
    for row in observations:
        counts[sum(row.multiplier >= bound for bound in (2., 5., 10.))] += 1
    return counts


def run(folder, shifted):
    folder.mkdir()
    next_index = iter(range(14*80))

    def value(_):
        index = next(next_index)
        if shifted and index >= 11*80:
            return BANDS[-1]
        return BANDS[index % 4] if not shifted else BANDS[0 if index % 20 else 2]

    capture, research, manifest = calendar_fixture(folder, multiplier_at=value)
    with capture.open("rb") as stream:
        before = file_digest(stream, "sha256").hexdigest()
    frozen = load_dataset(research, manifest["id"])
    observations = frozen[1]
    split = len(observations) * 3 // 4
    train = bins(row for row in observations[:split] if row.available < observations[split].start)
    holdout = bins(observations[split:])
    job = experiments.create(research, "High-precision conjugate posterior audit", "bayesian_bands",
                             dataset=manifest["id"])
    experiments.request(research, job, "queued")
    assert experiments.run_one(research) == job
    archive = experiments.read(research, job)
    verified = v4_verification.verify(research, job)
    assert verified["passed"] and verified["checks"]["bayesian_band_hierarchy"]
    findings = archive["result"]["calculation"]["findings"]
    checks = verify(findings, train, holdout)
    assert all(checks)
    forged = deepcopy(findings)
    forged["hierarchical_prediction"]["bands"][0]["predictive_count_variance"] += 1.
    assert not all(verify(forged, train, holdout))
    with capture.open("rb") as stream:
        assert before == file_digest(stream, "sha256").hexdigest()
    assert load_dataset(research, manifest["id"]) == frozen
    return {"dataset_sha256": manifest["fingerprint"], "result_sha256": archive["result_sha256"],
            "training_counts": train, "held_out_counts": holdout, "high_precision_checks": len(checks),
            "changed_variance_rejected": True, "archived_analysis": findings}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="A new directory for disposable inputs and receipt")
    output = parser.parse_args().output
    output.mkdir(parents=True)
    report = {name: run(output / name, shifted) for name, shifted in (("balanced", False), ("shifted_rare", True))}
    (output / "high-precision-bayesian-bands.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print({label: row["high_precision_checks"] for label, row in report.items()})


if __name__ == "__main__":
    main()
