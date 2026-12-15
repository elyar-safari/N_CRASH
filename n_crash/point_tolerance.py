"""Matched-round point forecast evaluation for immutable historical replays."""

from bisect import bisect_right
from collections import defaultdict
from contextlib import closing
from hashlib import sha256
from math import isfinite
from statistics import fmean, median

from .formula_performance import valid_point
from .istanbul import istanbul
from .leakage import canonical
from .research import decode_run, insert_run, read_run
from .research_data import microseconds
from .storage import connect, utc

LEGACY_VERSION = "point-tolerance-1"
VERSION = "point-tolerance-2"
ABSOLUTE = (.05, .10, .20, .50, 1.)
RELATIVE = (1., 2., 5., 10., 15., 20.)
RANGES = ((1., 2.), (2., 5.), (5., 7.), (7., 10.), (10., float("inf")))
MIN_PERIOD_ROUNDS = 200
EPSILON = 1e-12


def replay_points(candidate, rounds):
    if candidate.get("status") in ("Invalid", "Unavailable", "Cancelled"):
        return ()
    holdout = candidate.get("holdout", {})
    if "point_estimates" in holdout:
        points = holdout["point_estimates"] or ()
        return tuple(value if valid_point(value) else None for value in points) if len(points) == rounds else ()
    raw = holdout.get("raw_outputs") or ()
    if len(raw) != rounds:
        return ()
    # Earlier archives retained raw outputs and used this fixed floor before scoring.
    return tuple(max(1., value) if type(value) in (int, float) and isfinite(value) else None for value in raw)


def matched_replay(result):
    observations = result.get("holdout_observations", ())
    ids = [row["round_id"] for row in observations]
    if observations and (len(set(ids)) != len(ids) or ids != list(result.get("holdout_round_ids", ids))):
        raise ValueError("Replay round identifiers must be unique and in saved holdout order.")
    eligible = tuple(i for i, row in enumerate(observations) if valid_point(row.get("actual")))
    candidates = result.get("candidates", ())
    if len({row["id"] for row in candidates}) != len(candidates):
        raise ValueError("Replay formula identifiers must be unique.")
    forecasts = {}
    for row in candidates:
        trace = replay_points(row, len(observations))
        if trace and any(trace[i] is not None for i in eligible):
            forecasts[row["id"]] = trace
    indices = tuple(i for i in eligible if all(trace[i] is not None for trace in forecasts.values())) if forecasts else ()
    return indices, forecasts


def tolerance_distance(actual, unit, limit):
    return limit if unit == "absolute" else actual * limit / 100.


def tolerance_settings(unit, limit):
    if unit not in ("absolute", "relative") or type(limit) not in (float, int) or not isfinite(limit) or limit < 0:
        raise ValueError("Choose a finite nonnegative absolute or relative tolerance.")
    return {"unit": unit, "limit": float(limit)}


def sensitivity(actual, forecasts, *, unit="absolute", limit=.20):
    """Compute coverage intervals and residual diagnostics on one matched cohort."""
    from .temporal_diagnostics import wilson

    tolerance_settings(unit, limit)
    levels = sorted({0., float(limit), *(ABSOLUTE if unit == "absolute" else RELATIVE)})
    charts = {}
    for identifier, estimates in forecasts.items():
        residuals = [estimate - outcome for outcome, estimate in zip(actual, estimates, strict=True)]
        errors = (sorted(map(abs, residuals)) if unit == "absolute" else
                  sorted(abs(error) * 100. / value for error, value in zip(residuals, actual, strict=True)))
        coverage = []
        for tolerance in levels:
            hits = bisect_right(errors, tolerance + EPSILON if tolerance else 0.)
            n = len(errors)
            coverage.append({"tolerance": tolerance, "n": n, "within": hits,
                             "coverage": hits / n if n else None, "wilson_95": wilson(hits, n)})
        charts[identifier] = {"residuals": residuals, "coverage": coverage,
                              "profile": error_profile(actual, estimates, unit, limit)}
    return {"unit": unit, "rounds": len(actual), "formulas": charts,
            "assumption": "Pointwise Wilson intervals assume independent observations. This is a historical description."}


def error_profile(actual, predicted, unit, limit):
    if not actual:
        return {"rounds": 0}
    signed = [estimate - outcome for outcome, estimate in zip(actual, predicted, strict=True)]
    errors = [abs(error) for error in signed]
    percent = [100. * error / outcome for error, outcome in zip(errors, actual, strict=True)]
    n = len(errors)
    ordered_abs, ordered_pct = sorted(errors), sorted(percent)

    def count(ordered, cutoff):
        return bisect_right(ordered, cutoff + EPSILON if cutoff else 0.)

    exact = count(ordered_abs, 0.)
    near = count(ordered_abs, ABSOLUTE[0])
    return {
        "rounds": n, "exact": exact, "exact_pct": 100. * exact / n,
        "near_exact": near, "near_exact_pct": 100. * near / n, "mae": fmean(errors),
        "rmse": fmean(error * error for error in errors) ** .5, "median_ae": median(ordered_abs),
        "mean_relative_error_pct": fmean(percent), "max_abs_error": max(errors),
        "overestimate_pct": 100. * sum(error > 0. for error in signed) / n,
        "underestimate_pct": 100. * sum(error < 0. for error in signed) / n,
        "within_selected_pct": 100. * count(ordered_abs if unit == "absolute" else ordered_pct, limit) / n,
        "absolute_pct": {str(level): 100. * count(ordered_abs, level) / n for level in ABSOLUTE},
        "relative_pct": {str(level): 100. * count(ordered_pct, level) / n for level in RELATIVE},
    }


def with_baseline(scores, reference):
    if not scores["rounds"]:
        return scores
    ref_mae = reference.get("mae")
    ref_hit = reference.get("within_selected_pct")
    gain = ref_mae - scores["mae"] if ref_mae is not None else None
    return dict(scores, baseline_mae=ref_mae, mae_gain=gain,
                relative_mae_gain_pct=100. * gain / ref_mae if ref_mae else None,
                baseline_within_selected_pct=ref_hit,
                tolerance_gain_pp=scores["within_selected_pct"] - ref_hit if ref_hit is not None else None)


def point_metrics(actual, predicted, baseline=None, *, unit="absolute", limit=.20):
    reference = error_profile(actual, [baseline] * len(actual), unit, limit) if valid_point(baseline) else {}
    return with_baseline(error_profile(actual, predicted, unit, limit), reference)


def tolerance_review(result, *, unit="absolute", limit=.20, matched=None, by_range=True, by_date=True,
                     formula_id=None, infer_periods=False):
    settings = tolerance_settings(unit, limit)
    indices, forecasts = matched if matched is not None else matched_replay(result)
    observations = result.get("holdout_observations", ())
    actual = [observations[i]["actual"] for i in indices]
    baseline = result.get("baseline", {}).get("holdout", {}).get("point")
    groups = {f"{low:g}–{high:g}": [i for i, outcome in enumerate(actual) if low <= outcome < high]
              for low, high in RANGES} if by_range else {}
    dates = defaultdict(list)
    if by_date:
        for position, index in enumerate(indices):
            if started := observations[index].get("started"):
                dates[istanbul(started).date().isoformat()].append(position)

    def subset(values, positions):
        return [values[i] for i in positions]

    reference = error_profile(actual, [baseline] * len(actual), **settings) if valid_point(baseline) else {}

    def references(buckets):
        if not valid_point(baseline):
            return {name: {"rounds": len(positions)} for name, positions in buckets.items()}
        return {name: error_profile(subset(actual, positions), [baseline] * len(positions), **settings)
                for name, positions in buckets.items()}

    range_reference, date_reference = references(groups), references(dates)
    rows = []
    for candidate in result.get("candidates", ()):
        key = candidate["id"]
        if formula_id is not None and key != formula_id:
            continue
        row = {"key": key, "method": candidate.get("method", key),
               "original_status": candidate.get("status"), "rounds": 0, "ranges": {}, "dates": {}}
        rows.append(row)
        trace = forecasts.get(key)
        if trace is None or not indices:
            row["unavailable_reason"] = ("No scored holdout trace." if trace is None
                                         else "No rounds shared by the available formulas.")
            continue
        predicted = [trace[i] for i in indices]
        row.update(with_baseline(error_profile(actual, predicted, **settings), reference))
        for field, buckets, baselines in (("ranges", groups, range_reference), ("dates", dates, date_reference)):
            row[field] = {name: with_baseline(error_profile(subset(actual, positions),
                                                            subset(predicted, positions), **settings), baselines[name])
                          for name, positions in buckets.items()}
    output = {**settings, "shared_rounds": len(indices), "source_rounds": len(observations),
              "formulas": rows, "baseline": dict(reference, ranges=range_reference, dates=date_reference)}
    if infer_periods:
        output["period_validation"] = validate_periods(result, observations, indices, forecasts, rows, dates, baseline)
    return output


def validate_periods(result, observations, indices, forecasts, rows, dates, baseline):
    """Test MAE gains on disjoint Istanbul dates within the saved outer holdout."""
    eligible = {date: positions for date, positions in dates.items() if len(positions) >= MIN_PERIOD_ROUNDS}
    details = {"minimum_rounds_per_date": MIN_PERIOD_ROUNDS, "eligible_dates": list(eligible), "status": "Unavailable"}
    splits = result.get("partitions", {})
    development_end = [splits.get(name, {}).get("last") for name in ("train", "validation", "calibration")]
    if not all(development_end) or not valid_point(baseline) or len(eligible) < 2:
        return dict(details, reason="Requires a saved development boundary, baseline and two eligible holdout dates.")
    starts = [microseconds(observations[i]["started"]) if observations[i].get("started") else None for i in indices]
    if (any(value is None for value in starts) or starts[0] <= max(map(microseconds, development_end))
            or any(left >= right for left, right in zip(starts, starts[1:]))):
        return dict(details, reason="Holdout timestamps could not be verified after the development boundary.")

    try:
        from threadpoolctl import threadpool_limits

        from .formula_lab import ALPHA, compare_losses
        from .research_statistics import adjusted_pvalues
    except ImportError:
        return dict(details, reason="Date-level inference requires the research dependencies.")

    evidence = {}
    with threadpool_limits(limits=1):
        for row in rows:
            if not row["rounds"]:
                continue
            trace = forecasts[row["key"]]
            for number, (date, positions) in enumerate(eligible.items()):
                losses = []
                for position in positions:
                    index = indices[position]
                    outcome = observations[index]["actual"]
                    losses.append(abs(outcome-baseline) - abs(outcome-trace[index]))
                evidence[row["key"], date] = compare_losses(losses, 723 + number)
    corrected = adjusted_pvalues({key: item["p"] for key, item in evidence.items()})
    for row in rows:
        for date, scores in row["dates"].items():
            key = row["key"], date
            if key in evidence:
                scores["mae_test"] = dict(evidence[key], p_holm=corrected[key])
        tests = [scores["mae_test"] for scores in row["dates"].values() if "mae_test" in scores]
        row["repeated_mae_gain"] = bool(tests) and all(test["p_holm"] <= ALPHA and test["ci95"][0] > 0 for test in tests)
    return dict(details, status="Evaluated", tests=len(evidence), alpha=ALPHA,
                scope="Disjoint Istanbul dates in the original outer holdout, with Holm correction across formula-date tests.")


def save_tolerance_review(path, source_id, unit, limit):
    settings = dict(tolerance_settings(unit, limit), source_run=source_id)
    identifier = f"{VERSION}:{sha256(canonical(settings).encode()).hexdigest()}"
    if existing := read_run(path, identifier):
        return existing
    source = read_run(path, source_id)
    if not source or source.get("status") != "completed":
        raise ValueError("A completed replay with stored outputs is required.")
    if "holdout_observations" not in source:
        from .formula_lab import with_comparison_observations

        source = with_comparison_observations(path, source)
    result = tolerance_review(source, unit=unit, limit=limit, infer_periods=True)
    if not result["shared_rounds"]:
        raise ValueError("There are no shared scored rounds to archive.")
    output = dict(result, source_run=source_id, dataset=source["dataset"])
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT * FROM research_runs WHERE id=?", (identifier,)).fetchone()
        return decode_run(existing) if existing else insert_run(db, identifier, utc(), output, settings, VERSION)
