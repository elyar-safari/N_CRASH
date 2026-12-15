"""Session-bounded retrospective tail uncertainty on a frozen development cohort."""

from hashlib import sha256
from itertools import groupby
from math import ceil
from random import Random

import numpy as np

from .extreme_values import MAX_MULTIPLIER, RETURN_PERIODS, THRESHOLD_FACTORS, fit_extreme, return_levels
from .leakage import canonical
from .model_provenance import state_digest
from .research_control import check_cancelled


METHOD = "historical-tail-uncertainty"
VERSION = "session-tail-uncertainty-1"
LENGTHS = (8, 16, 32, 64)
ASSUMPTIONS = ("Noncircular moving blocks stay within retained capture sessions. The intervals are conditional "
               "descriptive bootstrap percentiles. Return levels describe marginal frequency and do not "
               "identify the timing of future observations.")


def settings(config):
    thresholds = [config.threshold, *(config.threshold*factor for factor in THRESHOLD_FACTORS
                                        if config.threshold*factor <= MAX_MULTIPLIER)]
    widths = sorted({max(8, config.size//2), config.size, min(4096, config.size*2)})
    return thresholds, widths


def capture_runs(observations):
    if not observations or any(row.session <= 0 for row in observations):
        raise ValueError("Historical tail uncertainty requires recorded capture sessions.")
    return tuple(tuple(row.multiplier for row in group) for _, group in groupby(observations, key=lambda row: row.session))


def draws_by_session(runs, length, draws, seed):
    rng = Random(seed)
    for _ in range(draws):
        runs_selected = []
        starts_record = []
        for run in runs:
            count = len(run)
            if count <= length:
                runs_selected.append(run)
                starts_record.append([])
                continue
            starts = [rng.randrange(count-length+1) for _ in range(ceil(count/length))]
            starts_record.append(starts)
            values = tuple(value for start in starts for value in run[start:start+length])[:count]
            runs_selected.append(values)
        yield tuple(runs_selected), starts_record


def tail_fits(runs, thresholds, widths, cancel=None, inspect_fit=None):
    values = np.concatenate(runs)
    results = {}
    for threshold in thresholds:
        sample = values[values > threshold] - threshold
        results[f"gpd-{threshold:g}"] = measure(sample, "generalized_pareto", threshold, len(values),
                                               len(sample)/len(values), cancel, inspect_fit)
    for width in widths:
        sample = np.asarray([max(run[start:start+width]) for run in runs
                             for start in range(0, len(run)-width+1, width)])
        results[f"gev-{width}"] = measure(sample, "gev", None, len(sample), 1., cancel, inspect_fit)
    return results


def measure(sample, family, threshold, exposure, rate, cancel, inspect_fit):
    fitted = fit_extreme(sample, family, cancel)
    levels = return_levels(fitted, exposure, threshold=threshold, rate=rate)
    if inspect_fit:
        inspect_fit(family, sample, threshold, exposure, rate, fitted, levels)
    return {"fit_status": fitted["status"], "parameters": fitted.get("parameters"),
            "support": fitted.get("support"), "observations": len(sample), "levels": levels}


def summarize(samples, quantile=None):
    if quantile is None:
        quantile = lambda values, p: float(np.quantile(values, p))

    def interval(values):
        return {"available_draws": len(values),
                "limits": [quantile(values, p) for p in (.025, .975)] if len(values)*10 >= len(samples)*9 else None}

    summaries = {}
    for label in samples[0]:
        results = [row[label] for row in samples]
        fits = [row["parameters"] for row in results if row["parameters"] is not None]
        summaries[label] = {
            "fitted_draws": len(fits), "shape": interval([row["shape"] for row in fits]),
            "scale": interval([row["scale"] for row in fits]),
            "return_levels": {str(period): interval([level["level"] for row in results for level in row["levels"]
                                                      if level["period"] == period and level["status"] == "estimated"])
                              for period in RETURN_PERIODS},
        }
    return summaries


def evaluate(observations, config, *, cancel=None, callback=None, inspect_fit=None, quantile=None,
             draw_source=draws_by_session):
    runs = capture_runs(observations)
    thresholds, widths = settings(config)
    findings = {"session_run_lengths": list(map(len, runs)), "thresholds": thresholds, "maxima_widths": widths,
                "bootstrap_lengths": list(LENGTHS), "reference_maxima_width": config.size,
                "draws": config.draws, "seed": config.seed,
                "point_fits": tail_fits(runs, thresholds, widths, cancel, inspect_fit), "bootstrap": {}}
    for index, length in enumerate(LENGTHS):
        check_cancelled(cancel)
        if not any(len(run) > length for run in runs):
            findings["bootstrap"][str(length)] = {"status": "no_variable_session_blocks"}
        else:
            selections, receipts = sha256(), []
            for draw, (sampled, starts) in enumerate(draw_source(runs, length, config.draws, config.seed)):
                check_cancelled(cancel)
                selections.update((canonical(starts) + "\n").encode("utf-8"))
                receipts.append(tail_fits(sampled, thresholds, widths, cancel, inspect_fit))
                if callback and draw % 8 == 0:
                    callback((index + draw/config.draws)/len(LENGTHS))
            findings["bootstrap"][str(length)] = {
                "status": "sampled", "sampled_starts_sha256": selections.hexdigest(),
                "draw_fits_sha256": state_digest(receipts), "summary": summarize(receipts, quantile),
            }
    if callback:
        callback(1.)
    return {"method": METHOD, "version": VERSION, "sample_size": len(observations), "assumptions": ASSUMPTIONS,
            "findings": findings}
