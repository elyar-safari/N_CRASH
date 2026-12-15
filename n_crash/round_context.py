"""Learn from the Istanbul clock and round ID actually seen before a start."""

from contextlib import closing
from datetime import datetime
from hashlib import sha256
from importlib.metadata import version
import math
import re

import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor

from .feed_rounds import STAGE_RECEIPT, STAGE_WINDOW_US, round_id
from .formula_library import Fitted, linear_formula
from .istanbul import ISTANBUL
from .optimizer_evidence import fitted_optimizer, observe_convergence_warnings
from .research_data import microseconds, utc_text
from .storage import connect


MIN_CONTEXT_ROUNDS = 120
BOOSTING_SETTINGS = dict(loss="quantile", quantile=.5, max_iter=64, max_leaf_nodes=7, min_samples_leaf=80,
                         l2_regularization=10., early_stopping=False, random_state=42)
CALENDAR_FEATURES = ("Istanbul date ordinal", "Istanbul day of month", "Istanbul clock sine",
                     "Istanbul clock cosine", "Istanbul weekday sine", "Istanbul weekday cosine")
ID_FEATURES = ("round ID", "round ID mod 10", "round ID mod 32", "round ID mod 100")
CONTEXT_FEATURES = CALENDAR_FEATURES + ID_FEATURES
CALENDAR = slice(0, len(CALENDAR_FEATURES))
ROUND_ID = slice(len(CALENDAR_FEATURES), None)
ALL_FEATURES = slice(None)
METHODS = (
    ("Time, date and round ID regression", ALL_FEATURES, "median regression"),
    ("Time, date and round ID AI", ALL_FEATURES, "boosted trees"),
    ("Istanbul calendar AI", CALENDAR, "boosted trees"),
    ("Round ID AI", ROUND_ID, "boosted trees"),
)


def announcement_features(identifier, received):
    if received is None or not re.fullmatch(r"feed-[0-9]{1,19}", identifier or ""):
        return None
    number = int(identifier[5:])
    if round_id(number) is None:
        return None
    local = datetime.fromtimestamp(received // 1_000_000, ISTANBUL)
    second = local.hour * 3600 + local.minute * 60 + local.second
    clock = math.tau * second / 86400
    weekday = math.tau * local.weekday() / 7
    return (local.date().toordinal(), local.day, math.sin(clock), math.cos(clock),
            math.sin(weekday), math.cos(weekday), number, number % 10, number % 32, number % 100)


def staged_rounds(path, rounds):
    if not rounds:
        return []
    start = utc_text(rounds[0].start - STAGE_WINDOW_US)
    stop = utc_text(rounds[-1].start)
    with closing(connect(path, read_only=True)) as db:
        stages = {(row["session_id"], row["round_id"]): microseconds(row["observed"])
                  for row in db.execute(
                      f"""SELECT s.session_id,s.round_id,s.observed FROM round_stages s
                         JOIN capture_sessions c ON c.id=s.session_id
                         WHERE c.source='live' AND s.observed BETWEEN ? AND ? AND {STAGE_RECEIPT}""",
                      (start, stop))}
    samples = []
    for row in rounds:
        received = stages.get((row.session, row.identifier))
        if received is None or not 0 < row.start - received <= STAGE_WINDOW_US:
            continue
        values = announcement_features(row.identifier, received)
        if values is not None:
            samples.append((received, row, values))
    return sorted(samples, key=lambda sample: (sample[0], sample[1].identifier))


def stage_fingerprint(samples):
    digest = sha256()
    for received, row, features in samples:
        digest.update(f"{received},{row.identifier},{row.session},{row.start},{row.available},{row.multiplier!r},{features!r}\n".encode())
    return digest.hexdigest()


def stage_targets(samples):
    return np.asarray([values for _, _, values in samples]), np.asarray([row.multiplier for _, row, _ in samples])


def fit_context_method(method, x, y):
    _, columns, kind = method
    values, names = x[:, columns], CONTEXT_FEATURES[columns]
    if kind == "median regression":
        model = linear_formula(values, y, names, "quantile")
        return Fitted(model.expression, model.parameters, model.complexity,
                      lambda matrix, past: model.predict(matrix[:, columns], past), convergence=model.convergence)

    settings = BOOSTING_SETTINGS
    model = HistGradientBoostingRegressor(**settings)
    with observe_convergence_warnings() as observed:
        model.fit(values, np.log(y))
    trees = [{name: tree.nodes[name].tolist() for name in tree.nodes.dtype.names}
             for step in model._predictors for tree in step]
    expression = f"exp(gradient-boosted median log forecast using {', '.join(names)})"
    parameters = {"features": names, "intercept": float(model._baseline_prediction.item()), "trees": trees, **settings}
    solver = {"effective": model.get_params(deep=False), "training_rows": len(y), "precision": values.dtype.name,
              "features": list(names), "backend_version": version("scikit-learn"),
              "objective": "median pinball loss on log outcomes", "initial_intercept": parameters["intercept"]}
    stopping = {"status": "fixed_round_budget" if model.n_iter_ == settings["max_iter"] else "backend_stopped_early",
                "rounds_completed": int(model.n_iter_), "convergence_warnings": observed}
    evidence = fitted_optimizer("context_histogram_boosting", solver, stopping, parameters)
    return Fitted(expression, parameters, 64,
                  lambda matrix, _: (np.exp(model.predict(matrix[:, columns])), np.zeros(len(matrix), dtype=bool)),
                  convergence={"optimization": evidence})


def context_boosting_points(values, state, evidence):
    """Reconstruct point estimates from the archived numeric histogram-tree nodes."""
    values = np.asarray(values, dtype=float)
    if (values.ndim != 2 or values.shape[1] != len(state["features"]) or np.isinf(values).any()
            or not math.isfinite(state["intercept"])):
        raise ValueError("Context boosting inputs do not match the frozen design.")
    if evidence is not None:
        settings, stopping = evidence["settings"], evidence["stopping"]
        if (settings["features"] != list(state["features"]) or settings["initial_intercept"] != state["intercept"]
                or stopping["rounds_completed"] != len(state["trees"])
                or stopping["status"] != "fixed_round_budget"
                or settings["effective"]["max_iter"] != state["max_iter"] or state["max_iter"] < 1
                or len(state["trees"]) != state["max_iter"]
                or evidence != fitted_optimizer("context_histogram_boosting", settings, stopping, state)):
            raise ValueError("Context boosting receipt conflicts with the frozen trees.")
    result = np.full(len(values), state["intercept"], dtype=float)
    for tree in state["trees"]:
        size = len(tree["value"])
        for index, row in enumerate(values):
            node = 0
            for _ in range(size):
                if tree["is_leaf"][node]:
                    result[index] += tree["value"][node]
                    break
                feature = tree["feature_idx"][node]
                if tree["is_categorical"][node] or not 0 <= feature < len(row):
                    raise ValueError("Context boosting state has an unsupported split.")
                value = row[feature]
                left = tree["missing_go_to_left"][node] if np.isnan(value) else value <= tree["num_threshold"][node]
                child = tree["left"][node] if left else tree["right"][node]
                if not node < child < size:
                    raise ValueError("Context boosting archive contains an invalid child node.")
                node = child
            else:
                raise ValueError("Context boosting tree has no terminal node for the input.")
    return np.exp(result)
