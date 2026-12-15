"""Retrospective recurrence, seasonal decomposition and fixed state-space diagnostics."""

from collections import Counter
from math import log, pi

import numpy as np

from .model_provenance import state_digest
from .research_control import check_cancelled
from .research_data import utc_text


METHOD = "temporal-recurrence"
VERSION = "round-index-recurrence-1"
RETAINED = 512
SCALES = (.25, .5, 1.)
Q, R = .01, .1
ASSUMPTIONS = ("The declared period uses retained round order. A chronological suffix from one capture run supplies "
               "the historical inputs. Recurrence, phase effects and fixed-parameter state-space innovations are "
               "retrospective diagnostics.")


def instruments(seed, count, period):
    n = min(count, RETAINED)
    rng = np.random.default_rng(seed)
    index = np.arange(n)
    examples = {"known period and drift": .5+.0008*index+.21*np.sin(2*pi*index/period),
                "known level break": .4+.35*(index >= n//2),
                "independent random": rng.normal(.7, .1, n)}
    cases = {name: (np.exp(log_values), ()) for name, log_values in examples.items()}
    digest = {name: state_digest(values.tolist()) for name, (values, _) in cases.items()}
    return {"kind": "registered temporal controls", "version": VERSION, "seed": seed,
            "count": n, "period": period, "fingerprint": state_digest(digest)}, cases


def historical_case(observations):
    start = len(observations)-1
    while start > max(0, len(observations)-RETAINED):
        previous, current = observations[start-1:start+1]
        if previous.session != current.session or current.start-previous.start > 120_000_000:
            break
        start -= 1
    rows = observations[start:]
    return {"latest capture run": (np.asarray([row.multiplier for row in rows]), tuple(utc_text(row.start) for row in rows))}


def seasonal(values, period):
    cycles = len(values)//period
    if cycles < 3:
        return {"status": "requires_three_complete_cycles", "complete_cycles": cycles}
    used = cycles*period
    data = values[-used:]
    positions = np.arange(used, dtype=float)
    centers = positions.reshape(cycles, period).mean(axis=1)
    means = data.reshape(cycles, period).mean(axis=1)
    offset = centers-centers.mean()
    slope = float(offset @ (means-means.mean()) / (offset @ offset))
    intercept = float(np.mean(data-slope*positions))
    detrended = data-(intercept+slope*positions)
    phase = detrended.reshape(cycles, period).mean(axis=0)
    residual = detrended-np.resize(phase, used)
    energies = [float(np.mean(np.square(v))) for v in (phase, residual)]
    return {"status": "estimated", "complete_cycles": cycles, "retained_rounds": used, "log_intercept": intercept,
            "log_slope": slope, "phase_log_effects": phase.tolist(),
            "phase_energy": energies[0], "residual_energy": energies[1]}


def state_space(values, cancel):
    mean, variance = float(values[0]), R
    innovations = []
    for index, observation in enumerate(values[1:]):
        if index % 64 == 0:
            check_cancelled(cancel)
        predicted_variance = variance+Q
        innovation = float(observation)-mean
        residual_variance = predicted_variance+R
        gain = predicted_variance/residual_variance
        mean += gain*innovation
        variance = (1-gain)*predicted_variance
        innovations.append([innovation, residual_variance])
    log_likelihood = -.5*sum(log(2*pi*spread)+innovation*innovation/spread for innovation, spread in innovations)
    return {"q": Q, "r": R, "updates": len(innovations), "fitted_log_level": mean, "posterior_variance": variance,
            "conditional_log_likelihood": log_likelihood, "first_innovations": innovations[:8],
            "last_innovations": innovations[-8:]}


def line_summary(matrix, lengths):
    points = int(matrix.sum())
    recurrent_lines = sum(length*count for length, count in lengths.items() if length >= 2)
    denominator = matrix.shape[0]
    eligible = (denominator-1)*(denominator-2)//2
    total = sum(lengths.values())
    return {"eligible_pairs": eligible, "recurrent_pairs": points, "recurrence_rate": points/eligible if eligible else None,
            "determinism": recurrent_lines/points if points else None,
            "line_length_counts": {str(length): count for length, count in sorted(lengths.items())},
            "line_entropy_nats": -sum((n/total)*log(n/total) for n in lengths.values()) if total else None}


def recurrence(values, tolerance, cancel):
    matrix = np.triu(np.abs(values[:, None]-values[None, :]) <= tolerance, k=2)
    counts = Counter()
    for offset in range(2, len(values)):
        if offset % 32 == 0:
            check_cancelled(cancel)
        positions = np.flatnonzero(np.diff(np.r_[False, np.diagonal(matrix, offset=offset), False]))
        counts.update((positions[1::2]-positions[::2]).tolist())
    return line_summary(matrix, counts)


def evaluate(cases, config, *, callback=None, cancel=None):
    output = {}
    for index, (name, (sample, timestamps)) in enumerate(cases.items()):
        check_cancelled(cancel)
        values = np.log(sample)
        center = float(np.median(values))
        mad = float(np.median(np.abs(values-center)))
        output[name] = {"rounds": len(values), "pair_exclusion": 1, "input_sha256": state_digest([sample.tolist(), timestamps]),
                        "first_utc": timestamps[0] if timestamps else None, "last_utc": timestamps[-1] if timestamps else None,
                        "period_rounds": config.size, "log_mad": mad,
                        "seasonal": seasonal(values, config.size), "state_space": state_space(values, cancel),
                        "recurrence": [{"scale": scale, "threshold": scale*mad,
                                        **recurrence(values, scale*mad, cancel)} for scale in SCALES]}
        if callback:
            callback((index+1)/len(cases))
    return {"method": METHOD, "version": VERSION, "assumptions": ASSUMPTIONS,
            "sample_size": sum(row["rounds"] for row in output.values()), "findings": output}
