"""Reconstruct historical tail uncertainty with scalar fits and quantile checks."""

from math import isclose
from random import Random

from .extreme_references import fit_references, scalar_quantile
from .model_provenance import state_digest
from .numerical_references import check
from .statistical_references import interpolated_quantile
from .tail_uncertainty import METHOD, evaluate


def scalar_draws(runs, length, count, seed):
    random = Random(seed)
    for _ in range(count):
        selected, recorded = [], []
        for run in runs:
            indices, starts = [], []
            if len(run) <= length:
                selected.append(run)
            else:
                while len(indices) < len(run):
                    start = random.randrange(len(run)-length+1)
                    starts.append(start)
                    remaining = min(length, len(run)-len(indices))
                    indices.extend(start+offset for offset in range(remaining))
                selected.append(tuple(run[index] for index in indices))
            recorded.append(starts)
        yield tuple(selected), recorded


def reference(saved, observations, config, cancel=None):
    fit_checks = 0
    level_checks = 0
    errors = []

    def capture(family, sample, threshold, exposure, rate, fitted, levels):
        nonlocal fit_checks, level_checks
        checks = fit_references(family, sample, fitted, threshold=threshold)
        fit_checks += len(checks)
        if any(not row["passed"] for row in checks) and len(errors) < 10:
            errors.extend(row["check"] for row in checks if not row["passed"])
        for level in levels:
            period = level["period"]
            matched = level["beyond_sample_length"] is (period > exposure)
            if fitted["status"] != "fitted":
                matched &= level["status"] == "fit_unavailable" and level["level"] is None
            elif 1 / period > rate:
                matched &= level["status"] == "below_threshold" and level["level"] is None
            else:
                state = fitted["parameters"]
                value = (threshold or 0.) + scalar_quantile(family, 1 - 1/period/rate,
                                                           state["shape"], state["location"], state["scale"])
                endpoint = fitted["support"][1]
                matched &= (level["status"] == "estimated"
                            and isclose(level["level"], value, rel_tol=2e-9, abs_tol=1e-9)
                            and (endpoint is None or level["level"] <= (threshold or 0.)+endpoint))
            if not matched and len(errors) < 10:
                errors.append(f"{family} return level at period {period}")
            level_checks += 1

    replay = evaluate(observations, config, cancel=cancel, inspect_fit=capture,
                      quantile=lambda values, p: interpolated_quantile(sorted(values), p), draw_source=scalar_draws)
    valid = []

    def compare(a, b):
        if isinstance(a, dict) and isinstance(b, dict) and a.keys() == b.keys():
            return all(compare(a[key], b[key]) for key in a)
        if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
            return all(compare(x, y) for x, y in zip(a, b, strict=True))
        if type(a) is float and type(b) is float:
            return isclose(a, b, rel_tol=2e-12, abs_tol=2e-12)
        return type(a) is type(b) and a == b

    valid.append(check(METHOD, "Cohort, session resamples and percentile bounds independently reconstructed",
                       int(compare(saved, replay)), 1))
    valid.append(dict(check(METHOD, "Scalar fitted parameters and support checks passed", int(not errors), 1),
                      fit_checks=fit_checks, return_level_checks=level_checks, discrepancies=errors,
                      reference_sha256=state_digest(replay)))
    return valid
