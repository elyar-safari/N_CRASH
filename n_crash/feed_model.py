import json
import math
from collections import defaultdict
from contextlib import closing
from datetime import datetime
from functools import lru_cache
from statistics import median

from .context_model import (
    CLOCK_ZONE, MIN_MATCHES_PER_TEST_DAY, PRIOR_ROUNDS, Outcomes, daily_lift, score_estimate,
)
from .feed_features import SIGNAL_NAMES
from .feed_rounds import CRASH_RECEIPT, STAGE_RECEIPT
from .statistical_estimators import shrunk_rate
from .storage import connect, utc


MODEL_NAME = "Public feed telemetry"
LEGACY_UNVERIFIED_SIGNALS = frozenset(("previous_cashout_updates", "previous_profit_updates"))
SIGNAL_FAMILIES = (
    ("stage_delay", "crash_to_stage", "round_id_gap", "previous_duration"),
    ("previous_n", "previous_bid", "previous_bid_per_n", "previous_bet_updates"),
    ("previous_cashout_updates", "previous_profit_updates"),
)


def verified_feed_inputs(db, cutoff, before_round=None, *, exclusive=False):
    from .research_data import microseconds, receipt_instant

    boundary = microseconds(cutoff) if exclusive else None
    observations = []
    seen = set()
    for row in db.execute(
        f"""SELECT f.round_id,f.created,r.started,r.crashed,f.actual,f.feed_context,
                   {CRASH_RECEIPT} AS receipt FROM round_forecasts f
           JOIN rounds r ON r.session_id=f.session_id AND r.round_id=f.round_id
           WHERE f.feed_context IS NOT NULL AND f.created<f.started
             AND f.started=r.started AND f.started<=r.crashed AND r.crashed<=? AND r.multiplier=f.actual
             AND EXISTS (SELECT 1 FROM round_stages s WHERE s.session_id=f.session_id AND s.round_id=f.round_id
                         AND s.observed<=f.created AND {STAGE_RECEIPT})
           ORDER BY f.created,f.rowid""",
        (cutoff,),
    ):
        identifier = row["round_id"].removeprefix("feed-")
        if not identifier.isascii() or not identifier.isdecimal() or len(identifier) > 16:
            continue
        identifier = int(identifier)
        if identifier in seen or (before_round is not None and identifier >= before_round):
            continue
        if row["receipt"] is None:
            continue
        if exclusive:
            times = [receipt_instant(row[key]) for key in ("created", "started", "crashed", "receipt")]
            if any(value is None for value in times) or any(value >= boundary for value in times):
                continue
        elif row["receipt"] > cutoff:
            continue
        try:
            snapshot = json.loads(row["feed_context"])
        except (TypeError, ValueError):
            continue
        if not isinstance(snapshot, dict):
            continue
        # These two archived counters do not reproduce under receipt replay.
        # Keep their original values and leave them out of fitting.
        inputs = tuple((field, snapshot[field]) for field in SIGNAL_NAMES
                       if field not in LEGACY_UNVERIFIED_SIGNALS and type(snapshot.get(field)) is int)
        if inputs:
            observations.append((row["created"], row["started"], max(row["crashed"], row["receipt"]), row["actual"], inputs))
            seen.add(identifier)
    return tuple(observations)


def average_signals(baseline, signals):
    # Treat closely related activity updates as one signal family.
    adjustments = [baseline]
    for fields in SIGNAL_FAMILIES:
        group = [signal for key, signal in signals.items() if key in fields]
        if group:
            adjustments.append(tuple(sum(column) / len(group) for column in zip(*group)))
    return tuple(sum(column) / len(adjustments) for column in zip(*adjustments))


@lru_cache(maxsize=4)
def replay_feed_model(observations):
    evaluation, completed = defaultdict(list), defaultdict(list)
    for created, _, crashed, actual, inputs in observations:
        date = datetime.fromisoformat(created).astimezone(CLOCK_ZONE).date()
        available = datetime.fromisoformat(crashed).astimezone(CLOCK_ZONE).date()
        evaluation[date].append((actual, inputs))
        completed[available].append((actual, inputs))
    history = Outcomes()
    profiles = defaultdict(Outcomes)
    validation = []
    for date in sorted(evaluation.keys() | completed.keys()):
        if history.values:
            point = round(median(history.values), 2)
            probability = shrunk_rate(history.hits, len(history.values))
            baseline = probability, point
            fitted = {}
            score = [0.0, 0.0, 0]
            for actual, inputs in evaluation.get(date, ()):
                signals = {}
                for key in inputs:
                    if key not in profiles:
                        continue
                    if key not in fitted:
                        fitted[key] = profiles[key].adjustment(probability, point)
                    if fitted[key] is not None:
                        signals[key[0]] = fitted[key]
                if signals:
                    candidate = average_signals(baseline, signals)
                    score_estimate(score, actual, int(actual > 5), baseline, (candidate[0], round(candidate[1], 2)))
            if score[2] >= MIN_MATCHES_PER_TEST_DAY:
                validation.append(score)
        for actual, inputs in completed.get(date, ()):
            history.add(actual, date)
            for key in inputs:
                profiles[key].add(actual, date)
    brier, high_valid = daily_lift(validation, 0, comparisons_tested=2)
    mae, point_valid = daily_lift(validation, 1, comparisons_tested=2)
    typical = median(history.values) if history.values else None
    return {
        "observations": len(observations), "test_dates": len(validation),
        "test_rounds": sum(row[2] for row in validation),
        "brier_lift": brier, "mae_lift": mae, "high_valid": high_valid, "point_valid": point_valid,
        "fields": tuple(field for field in SIGNAL_NAMES if any(key[0] == field for key in profiles)),
        "fitted": {
            key: (outcomes.hits, len(outcomes.values), math.sqrt(median(outcomes.values) / typical))
            for key, outcomes in profiles.items()
            if len(outcomes.values) >= 60 and len(outcomes.dates) >= 2
        },
    }


def feed_history(path):
    with closing(connect(path)) as db:
        return verified_feed_inputs(db, utc())


def apply_feed_model(forecast, features, report, *, fit=None):
    if not (report["high_valid"] or report["point_valid"]):
        return
    baseline = forecast["over_five_baseline"], forecast["estimated_multiplier"]
    signals = {}
    for name, key in features.items():
        profile = report["fitted"].get((name, key))
        if profile:
            hits, count, scale = profile
            signals[name] = shrunk_rate(hits, count, prior=baseline[0], strength=PRIOR_ROUNDS), baseline[1] * scale
    if not signals:
        return
    probability, point = average_signals(baseline, signals)
    use_probability = (report["high_valid"] and not forecast["context_probability_model"]
                       and not forecast["streak_probability_used"] and not forecast["log_chart_probability_used"])
    use_point = report["point_valid"] and forecast["multiplier_method"] == "Historical median"
    if use_probability:
        forecast["over_five_probability"] = probability
        forecast["context_probability_model"] = MODEL_NAME
    if use_point:
        forecast["estimated_multiplier"] = round(max(1.0, point), 2)
        forecast["multiplier_method"] = MODEL_NAME + " · adjusted median"
    if fit is not None and (use_probability or use_point):
        fit["public_feed"] = {"use_probability": use_probability, "use_point": use_point,
                              "strength": PRIOR_ROUNDS, "families": SIGNAL_FAMILIES,
                              "profiles": {name: report["fitted"][(name, features[name])] for name in signals},
                              "signal_order": list(signals)}
