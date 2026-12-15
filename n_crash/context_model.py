import math
from bisect import bisect_left, insort
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from statistics import median

from .chart_patterns import log_chart_shapes
from .feed_features import SIGNAL_NAMES
from .istanbul import ISTANBUL as CLOCK_ZONE
from .statistical_estimators import shrunk_rate


MAX_ROUND_GAP_SECONDS = 60
STREAK_LENGTHS = tuple(range(2, 10))
FEED_FEATURES = tuple(SIGNAL_NAMES.values())
FEATURES = (
    "Time of day", "Day of week", "Weekend", "Minute within the hour",
    "Previous multiplier", "Recent multiplier level", "Recent volatility",
    "Recent rounds above 5×", "Rounds since above 5×", "Previous round duration",
    "Time of day and recent level",
    "Three-round streak", "Log-chart shape",
    "Time of day and streak", "Time of day and chart shape",
    "Weekday and time of day", "Weekday and streak", "Weekday and chart shape",
    "Overlapping chart shapes",
    *(f"{length}-round multiplier sequence" for length in STREAK_LENGTHS),
    *FEED_FEATURES,
    "Today's recent rounds", "Today's streak matches", "Today's chart-shape matches",
)
TODAY_FEATURES = (
    (FEATURES.index("Today's recent rounds"), None),
    (FEATURES.index("Today's streak matches"), FEATURES.index("Three-round streak")),
    (FEATURES.index("Today's chart-shape matches"), FEATURES.index("Log-chart shape")),
)
INTERACTION_PARENTS = {
    FEATURES.index(name): FEATURES.index(parent)
    for name, parent in (
        ("Time of day and recent level", "Recent multiplier level"),
        ("Time of day and streak", "Three-round streak"),
        ("Time of day and chart shape", "Log-chart shape"),
        ("Weekday and time of day", "Time of day"),
        ("Weekday and streak", "Three-round streak"),
        ("Weekday and chart shape", "Log-chart shape"),
        ("Today's streak matches", "Three-round streak"),
        ("Today's chart-shape matches", "Log-chart shape"),
    )
}
BLEND_FAMILIES = (
    ("Time of day", "Day of week", "Weekend", "Minute within the hour"),
    ("Previous multiplier", "Recent multiplier level", "Recent volatility",
     "Recent rounds above 5×", "Rounds since above 5×", "Previous round duration"),
    ("Three-round streak", *(f"{length}-round multiplier sequence" for length in STREAK_LENGTHS)),
    ("Log-chart shape", "Overlapping chart shapes"),
    ("Time of day and recent level", "Time of day and streak", "Time of day and chart shape",
     "Weekday and time of day", "Weekday and streak", "Weekday and chart shape"),
    ("Today's recent rounds", "Today's streak matches", "Today's chart-shape matches"),
    FEED_FEATURES,
)
BLEND_FAMILY_INDEX = {
    FEATURES.index(name): family for family, names in enumerate(BLEND_FAMILIES) for name in names
}
COMBINED_MODEL = "Combined signals"
TODAY_WINDOW = 120
MIN_TRAIN_MATCHES = 60
MIN_MATCHES_PER_TEST_DAY = 20
PRIOR_ROUNDS = 60


@dataclass
class Outcomes:
    values: list = field(default_factory=list)
    dates: set = field(default_factory=set)
    hits: int = 0

    def add(self, value, day):
        self.values.append(value)
        self.dates.add(day)
        self.hits += value > 5

    def adjustment(self, baseline, point):
        count = len(self.values)
        if count < MIN_TRAIN_MATCHES or len(self.dates) < 2:
            return None
        return estimates(self.hits, count, median(self.values), baseline, point)


@dataclass
class RecentOutcomes:
    values: deque = field(default_factory=deque)
    ordered: list = field(default_factory=list)
    hits: int = 0

    def add(self, value):
        if len(self.values) == TODAY_WINDOW:
            oldest = self.values.popleft()
            self.ordered.pop(bisect_left(self.ordered, oldest))
            self.hits -= oldest > 5
        self.values.append(value)
        insort(self.ordered, value)
        self.hits += value > 5

    def adjustment(self, baseline, point):
        count = len(self.values)
        middle = count // 2
        typical = (self.ordered[(count - 1) // 2] + self.ordered[middle]) / 2
        return estimates(self.hits, count, typical, baseline, point)


def estimates(hits, count, typical, baseline, point):
    probability = shrunk_rate(hits, count, prior=baseline, strength=PRIOR_ROUNDS)
    return probability, round(math.sqrt(point * typical), 2)


def feature_keys(crash, recent, feed):
    local = crash.astimezone(CLOCK_ZONE)
    time_bucket = local.hour // 4
    level = volatility = high_count = None
    shapes = ()
    leading = [value for value, _ in list(recent)[-STREAK_LENGTHS[-1]:]]
    values = leading[-8:]
    bands = tuple(0 if value < 2 else 1 if value <= 5 else 2 for value in leading)
    streak = tuple(value >= 2 for value in values[-3:]) if len(values) >= 3 else None
    if len(values) == 8:
        logs = [math.log2(value) for value in values]
        average = sum(logs) / len(logs)
        level = 0 if average < 1 else 1 if average < 2 else 2
        volatility = min(4, int(max(logs) - min(logs)))
        high_count = min(3, sum(value > 5 for value in values))
        shapes = log_chart_shapes(values)
    shape = shapes[0] if shapes else None
    previous, duration = recent[-1]
    since_high = next((distance for distance, (value, _) in enumerate(reversed(recent)) if value > 5), len(recent))
    weekday = local.weekday()
    return (
        time_bucket,
        weekday,
        weekday >= 5,
        local.minute // 15,
        0 if previous < 2 else 1 if previous <= 5 else 2,
        level,
        volatility,
        high_count,
        min(since_high // 2, 5) if since_high < len(recent) or len(recent) == recent.maxlen else None,
        min(int(duration // 5), 5),
        (time_bucket, level) if level is not None else None,
        streak,
        shape,
        (time_bucket, streak) if streak is not None else None,
        (time_bucket, shape) if shape is not None else None,
        (weekday, time_bucket),
        (weekday, streak) if streak is not None else None,
        (weekday, shape) if shape is not None else None,
        shapes if len(shapes) > 1 else None,
        *(bands[-length:] if len(bands) >= length else None for length in STREAK_LENGTHS),
        *(feed.get(field) for field in SIGNAL_NAMES),
    )


def context_days(rounds, feed_history, current_feed):
    days = defaultdict(list)
    recent = deque(maxlen=16)
    previous = None
    feed_by_start = {started: dict(inputs) for _, started, _, _, inputs in feed_history}
    for started, crashed, actual in rounds:
        start = datetime.fromisoformat(started)
        end = datetime.fromisoformat(crashed)
        if previous is not None and 0 < (start - previous).total_seconds() <= MAX_ROUND_GAP_SECONDS:
            date = previous.astimezone(CLOCK_ZONE).date()
            days[date].append((feature_keys(previous, recent, feed_by_start.get(started, {})), actual))
        else:
            recent.clear()
        recent.append((actual, (end - start).total_seconds()))
        previous = end
    latest = (
        (previous.astimezone(CLOCK_ZONE).date(), feature_keys(previous, recent, dict(current_feed)))
        if previous else None
    )
    return days, latest


def daily_lift(days, metric, *, comparisons_tested=2 * len(FEATURES)):
    """Compare the direction of the paired improvement across separate dates."""
    improvements = [row[metric] for row in days if abs(row[metric]) > 1e-12]
    wins = sum(value > 0 for value in improvements)
    comparisons = len(improvements)
    adjusted = min(1.0, sum(
        math.comb(comparisons, count) for count in range(wins, comparisons + 1)
    ) / (2 ** comparisons) * comparisons_tested)
    lift = sum(row[metric] for row in days) / sum(row[2] for row in days) if days else None
    return lift, bool(adjusted < 0.05 and lift is not None and lift > 0)


def score_estimate(score, actual, high, baseline, candidate):
    probability, point = baseline
    candidate_probability, candidate_point = candidate
    score[0] += (high - probability) ** 2 - (high - candidate_probability) ** 2
    score[1] += abs(actual - point) - abs(actual - candidate_point)
    score[2] += 1


def combine_estimates(baseline, candidates):
    """Average eligible estimates within each family, then blend with the historical estimate."""
    totals = [[0.0, 0.0, 0] for _ in BLEND_FAMILIES]
    for index, (probability, point) in candidates:
        group = totals[BLEND_FAMILY_INDEX[index]]
        group[0] += probability
        group[1] += point
        group[2] += 1
    populated = [group for group in totals if group[2]]
    if not populated:
        return None
    probability = (baseline[0] + sum(total / count for total, _, count in populated)) / (len(populated) + 1)
    point = (baseline[1] + sum(total / count for _, total, count in populated)) / (len(populated) + 1)
    return probability, round(point, 2)


@lru_cache(maxsize=4)
def context_report(rounds, feed_history=(), current_feed=()):
    days, latest = context_days(rounds, feed_history, current_feed)
    profiles = [defaultdict(Outcomes) for _ in FEATURES[:-len(TODAY_FEATURES)]]
    validation = [[] for _ in FEATURES]
    parent_validation = {index: [] for index in INTERACTION_PARENTS}
    combined_validation = []
    combined_vs_features = [[] for _ in FEATURES]
    history = Outcomes()
    time_by_date = defaultdict(dict)
    for date, observations in days.items():
        if history.values:
            point = round(median(history.values), 2)
            probability = shrunk_rate(history.hits, len(history.values))
            baseline = probability, point
            models = [{} for _ in profiles]
            scores = [[0.0, 0.0, 0] for _ in FEATURES]
            parent_scores = {index: [0.0, 0.0, 0] for index in INTERACTION_PARENTS}
            recent_today = [defaultdict(RecentOutcomes) for _ in TODAY_FEATURES]
            combined_score = [0.0, 0.0, 0]
            versus_scores = [[0.0, 0.0, 0] for _ in FEATURES]
            for keys, value in observations:
                actual_high = int(value > 5)
                candidates = []
                for index, key in enumerate(keys):
                    if key not in profiles[index]:
                        continue
                    if key not in models[index]:
                        models[index][key] = profiles[index][key].adjustment(probability, point)
                    adjustment = models[index][key]
                    if adjustment is None:
                        continue
                    candidates.append((index, adjustment))
                    score_estimate(scores[index], value, actual_high, baseline, adjustment)
                    parent = INTERACTION_PARENTS.get(index)
                    if parent is not None:
                        parent_estimate = models[parent].get(keys[parent])
                        if parent_estimate is not None:
                            score_estimate(parent_scores[index], value, actual_high, parent_estimate, adjustment)
                for (index, parent), groups in zip(TODAY_FEATURES, recent_today):
                    key = keys[parent] if parent is not None else None
                    if parent is not None and key is None:
                        continue
                    prior = groups[key]
                    if len(prior.values) >= MIN_TRAIN_MATCHES:
                        today = prior.adjustment(*baseline)
                        candidates.append((index, today))
                        score_estimate(scores[index], value, actual_high, baseline, today)
                        if parent is not None:
                            parent_estimate = models[parent].get(key)
                            if parent_estimate is not None:
                                score_estimate(parent_scores[index], value, actual_high, parent_estimate, today)
                    prior.add(value)
                combined = combine_estimates(baseline, candidates)
                if combined is not None:
                    score_estimate(combined_score, value, actual_high, baseline, combined)
                    for index, adjustment in candidates:
                        score_estimate(versus_scores[index], value, actual_high, adjustment, combined)
            if combined_score[2] >= MIN_MATCHES_PER_TEST_DAY:
                combined_validation.append(combined_score)
            for daily, score in zip(validation, scores):
                if score[2] >= MIN_MATCHES_PER_TEST_DAY:
                    daily.append(score)
            for daily, score in zip(combined_vs_features, versus_scores):
                if score[2] >= MIN_MATCHES_PER_TEST_DAY:
                    daily.append(score)
            for index, score in parent_scores.items():
                if score[2] >= MIN_MATCHES_PER_TEST_DAY:
                    parent_validation[index].append(score)

        blocks = defaultdict(lambda: [0, 0])
        for keys, value in observations:
            history.add(value, date)
            block = blocks[keys[0]]
            block[0] += value > 5
            block[1] += 1
            for index, key in enumerate(keys):
                if key is not None:
                    profiles[index][key].add(value, date)
        for hour, counts in blocks.items():
            time_by_date[hour][date.isoformat()] = tuple(counts)

    summaries = []
    time_buckets = {
        hour: (profile.hits, len(profile.values), len(profile.dates))
        for hour, profile in sorted(profiles[0].items())
    }
    historical_median = median(history.values) if history.values else None
    current_profiles = [None for _ in FEATURES]
    if latest:
        date, keys = latest
        for index, (key, groups) in enumerate(zip(keys, profiles)):
            profile = groups.get(key)
            if profile and len(profile.dates) >= 2 and len(profile.values) >= MIN_TRAIN_MATCHES:
                current_profiles[index] = (
                    profile.hits, len(profile.values), math.sqrt(median(profile.values) / historical_median),
                )
        for index, parent in TODAY_FEATURES:
            if parent is not None and keys[parent] is None:
                continue
            today = [
                value for earlier_keys, value in days.get(date, ())
                if parent is None or earlier_keys[parent] == keys[parent]
            ][-TODAY_WINDOW:]
            if len(today) >= MIN_TRAIN_MATCHES and len(days) >= 2:
                current_profiles[index] = sum(value > 5 for value in today), len(today), math.sqrt(
                    median(today) / historical_median,
                )
    for index, (name, scores) in enumerate(zip(FEATURES, validation)):
        brier, probability_valid = daily_lift(scores, 0)
        mae, multiplier_valid = daily_lift(scores, 1)
        _, combined_probability_better = daily_lift(combined_vs_features[index], 0)
        _, combined_multiplier_better = daily_lift(combined_vs_features[index], 1)
        parent_brier = parent_mae = None
        if index in parent_validation:
            parent_brier, probability_adds_value = daily_lift(parent_validation[index], 0)
            parent_mae, multiplier_adds_value = daily_lift(parent_validation[index], 1)
            probability_valid = probability_valid and probability_adds_value
            multiplier_valid = multiplier_valid and multiplier_adds_value
        summaries.append({
            "name": name, "test_days": len(scores), "test_rounds": sum(row[2] for row in scores),
            "brier_lift": brier, "mae_lift": mae,
            "parent_brier_lift": parent_brier, "parent_mae_lift": parent_mae,
            "probability_valid": probability_valid, "multiplier_valid": multiplier_valid,
            "combined_probability_better": combined_probability_better,
            "combined_multiplier_better": combined_multiplier_better,
            "current": current_profiles[index],
        })
    weekdays = profiles[FEATURES.index("Day of week")]
    brier, probability_valid = daily_lift(combined_validation, 0, comparisons_tested=2)
    mae, multiplier_valid = daily_lift(combined_validation, 1, comparisons_tested=2)
    return {
        "days": len(days), "rounds": len(history.values), "time_buckets": time_buckets,
        "time_by_date": dict(time_by_date), "features": summaries,
        "repeated_weekdays": sum(len(profile.dates) >= 2 for profile in weekdays.values()),
        "combined": {
            "test_days": len(combined_validation), "test_rounds": sum(row[2] for row in combined_validation),
            "brier_lift": brier, "mae_lift": mae,
            "probability_valid": probability_valid, "multiplier_valid": multiplier_valid,
            "current_profiles": tuple(current_profiles),
        },
    }


def apply_context_forecast(forecast, report, *, fit=None):
    available = [row for row in report["features"] if row["current"]]
    combined = report["combined"]
    baseline = forecast["over_five_baseline"], forecast["estimated_multiplier"]
    candidates = []
    for index, profile in enumerate(combined["current_profiles"]):
        if profile is None:
            continue
        hits, count, scale = profile
        high_probability = (hits + PRIOR_ROUNDS * baseline[0]) / (count + PRIOR_ROUNDS)
        candidates.append((index, (high_probability, round(baseline[1] * scale, 2))))
    blended = combine_estimates(baseline, candidates)
    if not forecast["streak_probability_used"] and not forecast["log_chart_probability_used"]:
        specialist = max(
            (row for row in available if row["probability_valid"]),
            key=lambda row: row["brier_lift"], default=None,
        )
        if blended is not None and combined["probability_valid"] and (
            specialist is None or specialist["combined_probability_better"]
        ):
            forecast["over_five_probability"] = blended[0]
            forecast["context_probability_model"] = COMBINED_MODEL
            if fit is not None:
                fit["context_probability"] = {"method": "family_mean"}
        elif specialist:
            hits, count, _ = specialist["current"]
            forecast["over_five_probability"] = (
                (hits + PRIOR_ROUNDS * forecast["over_five_baseline"]) / (count + PRIOR_ROUNDS)
            )
            forecast["context_probability_model"] = specialist["name"]
            if fit is not None:
                fit["context_probability"] = {"method": "specialist", "name": specialist["name"],
                                               "hits": hits, "count": count}
    if forecast["multiplier_method"] == "Historical median":
        specialist = max(
            (row for row in available if row["multiplier_valid"]),
            key=lambda row: row["mae_lift"], default=None,
        )
        if blended is not None and combined["multiplier_valid"] and (
            specialist is None or specialist["combined_multiplier_better"]
        ):
            forecast["estimated_multiplier"] = blended[1]
            forecast["multiplier_method"] = f"{COMBINED_MODEL} · adjusted median"
            if fit is not None:
                fit["context_point"] = {"method": "family_mean"}
        elif specialist:
            _, _, scale = specialist["current"]
            forecast["estimated_multiplier"] = round(max(1.0, forecast["estimated_multiplier"] * scale), 2)
            forecast["multiplier_method"] = f'{specialist["name"]} · adjusted median'
            if fit is not None:
                fit["context_point"] = {"method": "specialist", "name": specialist["name"], "scale": scale}
    if fit is not None:
        used = (fit[name]["method"] for name in ("context_probability", "context_point") if name in fit)
        if "family_mean" in used:
            fit["context_family_profiles"] = [
                {"feature": FEATURES[index], "family": BLEND_FAMILY_INDEX[index],
                 "hits": profile[0], "count": profile[1], "scale": profile[2]}
                for index, profile in enumerate(combined["current_profiles"]) if profile is not None
            ]
        fit["context_prior_strength"] = PRIOR_ROUNDS
