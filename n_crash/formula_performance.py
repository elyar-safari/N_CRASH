"""Compare frozen live estimates with verified, same-round outcomes."""

from math import ceil, isclose, isfinite
from statistics import fmean
from typing import NamedTuple

PERFORMANCE_LIMIT = 200
CLOSEST_WINDOW = 25
PERFORMANCE_WINDOWS = (CLOSEST_WINDOW, 50, 100, PERFORMANCE_LIMIT)
DEFAULT_PERFORMANCE_WINDOW = 50
MIN_RANK_ROUNDS = 20
MIN_COVERAGE = .8
MIN_OVERLAP = .6


def valid_point(value):
    return type(value) in (float, int) and isfinite(value) and value >= 1


def compare_forecast_pair(clock_value, live_value, actual, *, scored):
    """Return the two errors and the verdict for a verified pre-start pair."""
    if not scored or not valid_point(actual):
        return None, None, None
    clock_error = abs(clock_value - actual) if valid_point(clock_value) else None
    live_error = abs(live_value - actual) if valid_point(live_value) else None
    winner = None
    if clock_error is not None and live_error is not None:
        if isclose(clock_error, live_error, abs_tol=1e-12, rel_tol=0.):
            winner = "ties"
        else:
            winner = "istanbul" if clock_error < live_error else "auto"
    return clock_error, live_error, winner


class RoundComparisonPoint(NamedTuple):
    round_id: str
    estimate: float | None
    actual: float
    occurrence: tuple | None = None


def chart_rounds(actual_rounds, predictions):
    """Match saved estimates to the actual timeline without filling any gaps."""
    by_round = {(point.round_id, point.occurrence): point.estimate for point in predictions}
    results = []
    for round_id, actual, *binding in actual_rounds:
        occurrence = binding[0] if binding else None
        results.append(RoundComparisonPoint(round_id, by_round.get((round_id, occurrence)), actual, occurrence))
    return results


def upcoming_formula_keys(forecasts, *, preview):
    return {key for key, formula in forecasts.items()
            if valid_point(formula.get("value")) or (preview and formula.get("ready") is True)}


def closest_order(key, wins):
    return -wins, key != "historical", key


def automatic_choice(performance, eligible):
    candidates = [row for row in performance.get("rows", ())
                  if (row.get("round_wins") or 0) > 0 and row["key"] in eligible]
    if not candidates:
        return {"key": None, "round_wins": None, "shared_rounds": performance.get("common_rounds", 0)}
    winner = min(candidates, key=lambda row: closest_order(row["key"], row["round_wins"]))
    return {"key": winner["key"], "round_wins": winner["round_wins"], "shared_rounds": performance["common_rounds"]}


def choose_automatic_formula(performance, forecasts, *, preview=False):
    """Pick the formula that came closest most often on shared, verified rounds."""
    return automatic_choice(performance, upcoming_formula_keys(forecasts, preview=preview))


def shared_round_wins(losses, round_ids, *, minimum=MIN_RANK_ROUNDS, baseline=None):
    """Count closest predictions on a shared cohort chosen using coverage alone."""
    count = len(round_ids)
    if count < minimum:
        return [], {}
    eligible = {key for key, values in losses.items() if len(values) >= ceil(MIN_COVERAGE * count)}
    overlap_min = max(minimum, ceil(MIN_OVERLAP * count))
    while len(eligible) > 1:
        common = sorted(set(round_ids).intersection(*(losses[key] for key in eligible)))
        if len(common) >= overlap_min:
            wins = dict.fromkeys(eligible, 0)
            for round_id in common:
                closest = min(losses[key][round_id] for key in eligible)
                for key in eligible:
                    if isclose(losses[key][round_id], closest, abs_tol=1e-12, rel_tol=0):
                        wins[key] += 1
            return common, wins
        eligible.remove(min(eligible - {baseline}, key=lambda key: (len(losses[key]), key)))
    return [], {}


def compare_recent_forecasts(history, names, *, limit=PERFORMANCE_LIMIT, eligible_keys=None):
    names = dict(names)
    losses = {key: {} for key in names}
    pairs = {key: [] for key in names}
    reference = {}
    for run in history:
        actual = run.get("actual")
        forecasts = run["formulas"]
        baseline = forecasts.get("historical", {}).get("value")
        if run["status"] != "Scored · pre-start" or not valid_point(actual) or not valid_point(baseline):
            continue
        identifier = run.get("occurrence_id") or run["round_id"]
        binding = (run["session_id"], run["verified_start_us"]) if run.get("occurrence_id") else None
        if identifier in reference:
            continue
        reference[identifier] = abs(actual - baseline)
        for key, formula in forecasts.items():
            if eligible_keys is not None and key not in eligible_keys:
                continue
            names.setdefault(key, formula.get("name", key))
            points = losses.setdefault(key, {})
            matches = pairs.setdefault(key, [])
            estimate = formula.get("value")
            if valid_point(estimate):
                points[identifier] = abs(actual - estimate)
                matches.append(RoundComparisonPoint(run["round_id"], estimate, actual, binding))
        if len(reference) >= limit:
            break

    count = len(reference)
    rows = []
    shared_rounds, wins = shared_round_wins(losses, reference, baseline="historical")
    common_baseline = fmean(reference[key] for key in shared_rounds) if shared_rounds else None
    for key, name in names.items():
        values = losses[key]
        n = len(values)
        shared_error = fmean(values[round_id] for round_id in shared_rounds) if key in wins else None
        rows.append({"key": key, "name": name, "n": n, "coverage": n / count if count else None,
                     "common_mae": shared_error, "common_gain": (common_baseline - shared_error
                                                                if shared_error is not None else None),
                     "paired_mae": fmean(values.values()) if n else None,
                     "paired_gain": fmean(reference[r] - error for r, error in values.items()) if n else None,
                     "round_wins": wins.get(key),
                     "rank": None})
    rows.sort(key=lambda row: (row["common_mae"] is None, row["common_mae"] or 0., -row["n"], row["name"].casefold()))
    rank, previous_error = None, None
    for position, row in enumerate(rows, 1):
        value = row["common_mae"]
        if value is None:
            break
        if previous_error is None or abs(previous_error - value) > 1e-12:
            rank, previous_error = position, value
        row["rank"] = rank
    return {"rounds": count, "common_rounds": len(shared_rounds), "rows": rows, "pairs": pairs}


def live_formula_ranking(history, forecasts, *, preview=False, allow_wider=True):
    """Return the live 25-round evidence and the window used to pick Auto."""
    eligible = upcoming_formula_keys(forecasts, preview=preview)
    windows = PERFORMANCE_WINDOWS if allow_wider else (CLOSEST_WINDOW,)
    for window in windows:
        performance = compare_recent_forecasts(history, {}, limit=window, eligible_keys=eligible)
        if window == CLOSEST_WINDOW:
            recent = {"rounds": performance["rounds"], "shared_rounds": performance["common_rounds"],
                      "wins": {row["key"]: row["round_wins"] for row in performance["rows"]
                               if row["round_wins"] is not None},
                      "eligible": eligible}
        choice = automatic_choice(performance, eligible)
        if choice["key"] is not None or performance["rounds"] < window:
            break
    return recent, choice, window if choice["key"] is not None else None


def choose_live_formula(history, forecasts, *, preview=False):
    return live_formula_ranking(history, forecasts, preview=preview)[1]
