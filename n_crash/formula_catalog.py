"""Chronological replay and display data for the full point-formula catalog."""

from datetime import datetime

from .formula_forecast import HISTORY, METHODS, ClockHistory, calculate
from .formula_performance import valid_point
from .istanbul import ISTANBUL
from .point_tolerance import replay_points

SHORTLIST_SIZE = 8
REPLAY_ROUNDS = 200
QUICK_KEYS = tuple(METHODS)


def replay_quick_formulas(rounds, check, *, indices=None):
    """Evaluate the desktop previews at each round's historical pre-start cutoff."""
    import numpy as np

    indices = range(len(rounds)) if indices is None else indices
    output = np.full((len(indices), len(QUICK_KEYS)), np.nan)
    rows = {row.identifier: row for row in rounds}
    order = [(row.start, row.identifier) for row in rounds]
    clock = ClockHistory()
    # ClockHistory indexes previous dates, so that index needs one rebuild per date.
    for position, i in enumerate(indices):
        if position % 256 == 0:
            check()
        row = rounds[i]
        cutoff = row.start - 1
        # Live previews are bounded by the most recent starts, then filtered by receipt.
        history = [prior for prior in rounds[max(0, i - HISTORY):i] if prior.available <= cutoff]
        local = datetime.fromtimestamp(cutoff // 1_000_000, ISTANBUL)
        values = calculate(history, local.hour)
        values["clock"] = clock.match(rows, order, 0, cutoff, local)[0]
        output[position] = [values[key]["value"] for key in QUICK_KEYS]
    return output


def replay_comparison(run):
    """Expose all available holdout predictions for each displayed replay round."""
    if not run or run.get("status") != "completed":
        return None
    from .formula_expression import notation

    observations = run["holdout_observations"]
    formulas, traces = {}, {}
    for row in run["candidates"]:
        key = row.get("live_key")
        trace = replay_points(row, len(observations))
        if not key or not trace:
            continue
        name = row["method"]
        if key.startswith("symbol:"):
            name += f' · {notation(row["parameters"]["tree"]).replace("_", " ")}'
        formulas[key] = {"name": name, "expression": row["expression"]}
        traces[key] = trace
    replay = []
    for i in range(len(observations) - 1, max(-1, len(observations) - REPLAY_ROUNDS - 1), -1):
        if valid_point(observations[i]["actual"]):
            predictions = {key: trace[i] for key, trace in traces.items() if trace[i] is not None}
            replay.append(dict(observations[i], predictions=predictions))
    return {"id": run["id"], "formulas": formulas, "replay": replay}
