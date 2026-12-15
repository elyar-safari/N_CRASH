"""Independent scalar reconstruction for the retrospective recurrence study."""

from collections import Counter
from math import fsum, log, pi
from statistics import median

from .model_provenance import state_digest
from .numerical_references import check
from .recurrence_study import METHOD, Q, R, SCALES, VERSION
from .research_control import check_cancelled


def recurrence_reference(values, tolerance, cancel):
    lengths = Counter()
    count = 0
    for lag in range(2, len(values)):
        if lag % 32 == 0:
            check_cancelled(cancel)
        run = 0
        for index in range(len(values)-lag):
            if abs(values[index]-values[index+lag]) <= tolerance:
                count += 1
                run += 1
            elif run:
                lengths[run] += 1
                run = 0
        if run:
            lengths[run] += 1
    eligible = sum(range(1, len(values)-1))
    total = sum(lengths.values())
    return {"eligible_pairs": eligible, "recurrent_pairs": count,
            "recurrence_rate": count/eligible if eligible else None,
            "determinism": sum(length*repeats for length, repeats in lengths.items() if length >= 2)/count if count else None,
            "line_length_counts": {str(length): repeats for length, repeats in lengths.items()},
            "line_entropy_nats": -fsum(times/total*log(times/total) for times in lengths.values()) if total else None}


def verify(calculation, cases, config, cancel=None):
    checks = []

    def equal(name, valid):
        checks.append(check(METHOD, name, int(bool(valid)), 1))

    def close(name, actual, expected):
        checks.append(check(METHOD, name, actual, expected, absolute=2e-11, relative=2e-10))

    try:
        equal("Recurrence version and frozen cases",
              calculation["version"] == VERSION and calculation["findings"].keys() == cases.keys())
        for name, (sample, stamps) in cases.items():
            row = calculation["findings"][name]
            equal(f"{name} immutable inputs and UTC range",
                  row["input_sha256"] == state_digest([sample.tolist(), stamps]) and row["period_rounds"] == config.size
                  and row["rounds"] == len(sample) and row["pair_exclusion"] == 1
                  and row["first_utc"] == (stamps[0] if stamps else None)
                  and row["last_utc"] == (stamps[-1] if stamps else None))
            values = [log(float(value)) for value in sample]
            center = median(values)
            mad = median([abs(value-center) for value in values])
            close(f"{name} log-scale MAD", row["log_mad"], mad)
            equal(f"{name} threshold grid", [item["scale"] for item in row["recurrence"]] == list(SCALES))
            for item, scale in zip(row["recurrence"], SCALES, strict=True):
                # The alternating signs or a zero MAD can put exact binary64
                # distances on an inclusive boundary. Check its archived value,
                # then use the production input representation at equality.
                from numpy import log as log_vector

                reference = recurrence_reference(log_vector(sample).tolist(), item["threshold"], cancel)
                close(f"{name} tolerance {scale:g}", item["threshold"], scale*mad)
                for key, expected in reference.items():
                    if expected is None or isinstance(expected, dict):
                        equal(f"{name} {scale:g} {key}", item[key] == expected)
                    else:
                        close(f"{name} {scale:g} {key}", item[key], expected)
            seasonal = row["seasonal"]
            n = len(values)//config.size
            equal(f"{name} complete seasonal cycles", seasonal["complete_cycles"] == n)
            if n >= 3:
                observed = values[-n*config.size:]
                period = config.size
                means = [fsum(observed[cycle*period:(cycle+1)*period])/period for cycle in range(n)]
                pairs = [(b-a, (means[b]-means[a])) for a in range(n) for b in range(a+1, n)]
                slope = fsum(delta*diff for delta, diff in pairs)/(period*fsum(delta*delta for delta, _ in pairs))
                inter = fsum(value-i*slope for i, value in enumerate(observed))/len(observed)
                phases = [fsum(observed[i]-inter-i*slope for i in range(ph, len(observed), period))/n for ph in range(period)]
                equal(f"{name} seasonal support", seasonal["status"] == "estimated" and len(seasonal["phase_log_effects"]) == period
                      and seasonal["retained_rounds"] == len(observed))
                close(f"{name} pair-difference drift", seasonal["log_slope"], slope)
                close(f"{name} seasonal intercept", seasonal["log_intercept"], inter)
                close(f"{name} checked phase vector", max(abs(a-b) for a,b in zip(phases, seasonal["phase_log_effects"], strict=True)), 0.)
                close(f"{name} seasonal energy", seasonal["phase_energy"], fsum(phase*phase for phase in phases)/period)
                close(f"{name} residual energy", seasonal["residual_energy"],
                      fsum((value-inter-i*slope-phases[i%period])**2 for i,value in enumerate(observed))/len(observed))
            else:
                equal(f"{name} insufficient seasonal support", seasonal["status"] == "requires_three_complete_cycles")
            diagnostic = row["state_space"]
            level, spread = values[0], R
            history = []
            for observed in values[1:]:
                delta = observed-level
                predicted = spread+Q
                total = R+predicted
                history.append((delta, total))
                spread = 1/(1/R+1/predicted)
                level = spread*(observed/R+level/predicted)
            equal(f"{name} fixed causal state-space settings", (diagnostic["q"], diagnostic["r"], diagnostic["updates"]) == (Q,R,len(history)))
            close(f"{name} scalar final level", diagnostic["fitted_log_level"], level)
            close(f"{name} scalar variance", diagnostic["posterior_variance"], spread)
            close(f"{name} scalar conditional log likelihood", diagnostic["conditional_log_likelihood"],
                  -.5*fsum(log(2*pi*total)+delta*delta/total for delta,total in history))
            for field, expected in (("first_innovations", history[:8]), ("last_innovations", history[-8:])):
                error = max((abs(a-b) for left,right in zip(diagnostic[field], expected, strict=True)
                             for a,b in zip(left,right, strict=True)), default=0.)
                close(f"{name} {field}", error, 0.)
    except (IndexError, KeyError, TypeError, ValueError, ArithmeticError):
        equal("Temporal recurrence archive schema", False)
    return checks


def historical_reference(observations):
    from numpy import asarray

    from .recurrence_study import RETAINED
    from .research_data import utc_text

    recent = [observations[-1]]
    for row in reversed(observations[-RETAINED:-1]):
        if (row.session != recent[-1].session or recent[-1].start-row.start > 120_000_000):
            break
        recent.append(row)
    recent.reverse()
    return {"latest capture run": (asarray([row.multiplier for row in recent]), tuple(utc_text(row.start) for row in recent))}
