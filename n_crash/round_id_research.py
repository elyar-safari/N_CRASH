"""Read-only Round ID study on the frozen development archive."""

from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from math import cos, log, log1p, pi, sin
from pathlib import Path
import re

import numpy as np

from .datasets import DEVELOPMENT_END, load_dataset
from .feed_rounds import STAGE_WINDOW_US, round_id, server_time
from .historical_temporal import announcement_receipt
from .istanbul import ISTANBUL
from .model_provenance import state_digest
from .research_control import check_cancelled
from .research_data import fingerprint, microseconds, receipt_instant, utc_text
from .storage import connect

DATASET = "a6e3a617c1e885f262196c0ad938c328fa6a14d46a3a4b06517d0b19505fc3b0"
PROTOCOL = "e485ad99ffc13dc31b35e3865cb0e8b2cdb21c9a42505a0c5200952f44c121a5"
METHOD = "round-id-development-study-v1"
LIMIT = microseconds(DEVELOPMENT_END)
VALIDATION = microseconds("2026-11-24T00:00:00+03:00")
TEST = microseconds("2026-11-26T00:00:00+03:00")
EDGES = (1.2, 1.5, 2.0, 5.0, 10.0)
BANDS = ("<1.20×", "1.20–<1.50×", "1.50–<2×", "2–<5×", "5–<10×", "≥10×")
MODEL_NAMES = ("fixed", "context", "id_only", "combined")
STARTS = """
    SELECT m.observed, m.id, p.ordinal,
           CASE WHEN json_valid(p.body) THEN json_extract(p.body,'$.arguments[0].ts') END
    FROM round_events e
    CROSS JOIN raw_messages m ON m.id=e.message_id
    CROSS JOIN parsed_events p ON p.message_id=m.id
    WHERE e.session_id=? AND e.round_id=? AND m.session_id=e.session_id AND m.direction='incoming'
      AND p.protocol='signalr-json' AND p.target='OnStart'
      AND CASE WHEN json_valid(p.body) THEN json_type(p.body,'$.arguments[0].l')='integer'
               AND 'feed-'||json_extract(p.body,'$.arguments[0].l')=e.round_id END
"""


@dataclass(frozen=True)
class Timing:
    stage: int | None = None
    onset: int | None = None
    stage_message: int | None = None
    start_message: int | None = None

    def cutoff(self, cohort):
        return self.stage if cohort == "pre_start" or self.stage is not None else self.onset


def parse_id(value):
    if not isinstance(value, str) or not value:
        return "missing", None
    if re.fullmatch(r"feed-[1-9][0-9]{0,15}", value):
        number = round_id(int(value[5:]))
        return ("numeric", number) if number is not None else ("malformed", None)
    if re.fullmatch(r"(?:feed-)?[a-zA-Z0-9]+", value) and (
            any(char.isalpha() for char in value.removeprefix("feed-"))):
        return "unsupported alphanumeric", None
    return "malformed", None


def local(instant):
    return datetime.fromisoformat(utc_text(instant)).astimezone(ISTANBUL)


def measure_timing(db, row, has_stage):
    sent, message, seen = announcement_receipt(db, row, LIMIT) if has_stage else (None, None, None)
    stage = seen if sent is not None and 0 < row.start - seen <= STAGE_WINDOW_US else None
    starts = []
    if stage is None and row.crash > row.start:
        for timestamp, source, ordinal, wire in db.execute(STARTS, (row.session, row.identifier)):
            arrived = receipt_instant(timestamp)
            if (arrived is not None and row.start <= arrived < min(row.crash, row.available)
                    and receipt_instant(server_time(wire)) == row.start):
                starts.append((arrived, source, ordinal))
    onset = min(starts) if starts else (None, None, None)
    return Timing(stage, onset[0], message if stage is not None else None, onset[1])


def raw_structure(db, cancel):
    counts = Counter()
    sessions = defaultdict(set)
    dates = defaultdict(set)
    db.create_function("receipt_instant", 1, receipt_instant, deterministic=True)
    for index, row in enumerate(db.execute("""
            SELECT r.session_id, r.round_id, receipt_instant(r.started) AS started
            FROM rounds r JOIN capture_sessions s ON s.id=r.session_id
            WHERE s.source='live' AND receipt_instant(r.first_seen)<? AND receipt_instant(s.started)<?
              AND (r.started IS NULL OR receipt_instant(r.started)<?)
              AND (r.crashed IS NULL OR receipt_instant(r.crashed)<?)""", (LIMIT, LIMIT, LIMIT, LIMIT))):
        if index % 256 == 0:
            check_cancelled(cancel)
        key = row["round_id"]
        counts[parse_id(key)[0]] += 1
        if key:
            sessions[key].add(row["session_id"])
            if row["started"] is not None:
                dates[key].add(local(row["started"]).date().isoformat())
    return {"rows": sum(counts.values()), "formats": dict(counts),
            "multiple_capture_sessions": sum(len(items) > 1 for items in sessions.values()),
            "multiple_recorded_start_dates": sum(len(items) > 1 for items in dates.values())}


def open_inputs(capture, archive, cancel=None):
    manifest, observations = load_dataset(archive, DATASET)
    if (manifest["research_cutoff"] != DEVELOPMENT_END or not observations
            or any(not row.start <= row.crash <= row.available < LIMIT for row in observations)):
        raise ValueError("The frozen inputs are outside the exclusive development boundary.")
    path = Path(capture)
    with closing(connect(path, read_only=True)) as db:
        db.execute("BEGIN")
        db.set_progress_handler(lambda: int(cancel is not None and cancel.is_set()), 10000)
        structure = raw_structure(db, cancel)
        has_stage = db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='round_stages'").fetchone()
        timings = []
        for index, row in enumerate(observations):
            if index % 256 == 0:
                check_cancelled(cancel)
            timings.append(measure_timing(db, row, has_stage))
        return manifest, observations, timings, structure


def partitions(rows, cutoffs):
    training, validation, test = [], [], []
    for index, (row, at) in enumerate(zip(rows, cutoffs, strict=True)):
        if at is None:
            continue
        if row.start < VALIDATION:
            if row.available < VALIDATION and at < VALIDATION:
                training.append(index)
        elif row.start < TEST:
            if row.available < TEST and VALIDATION <= at < TEST:
                validation.append(index)
        elif TEST <= at:
            test.append(index)
    return tuple(np.array(part, dtype=int) for part in (training, validation, test))


def identifier_features(number, gap, hour):
    digits = str(number)
    positions = tuple(digits[i] if i < len(digits) else "missing" for i in range(16))
    magnitude = log1p(abs(gap)) if gap is not None else np.nan
    direction = int(gap > 0) - int(gap < 0) if gap is not None else 0
    numeric = [number / 10_000_000, len(digits), magnitude, direction]
    categories = [digits[:2], digits[-2:], str(number // 1_000_000), *positions]
    return numeric, categories, f"{digits[-1]}/{hour // 6}"


def history_features(rows, cutoffs, numbers):
    sessions = defaultdict(list)
    for index, row in enumerate(rows):
        sessions[row.session].append((row.available, index))
    sessions = {key: sorted(values) for key, values in sessions.items()}
    receipt_times = {key: np.array([instant for instant, _ in values], dtype=np.int64)
                     for key, values in sessions.items()}
    previous = {}
    contextual, id_numeric, id_categories, interaction = [], [], [], []
    sources = []
    for index, (row, cutoff, number) in enumerate(zip(rows, cutoffs, numbers, strict=True)):
        prior = previous.get(row.session)
        previous[row.session] = index
        at = cutoff if cutoff is not None else row.start
        known = cutoff is not None
        gap = None
        if known and prior is not None and cutoffs[prior] is not None and cutoffs[prior] < at:
            gap = number - numbers[prior]
        timestamps = receipt_times[row.session]
        low = int(np.searchsorted(timestamps, at - 60_000_000))
        high = int(np.searchsorted(timestamps, at))
        history = [prior_index for _, prior_index in sessions[row.session][low:high] if prior_index < index] if known else []
        releases = [rows[i].available for i in history[-8:]]
        logs = [log(rows[i].multiplier) for i in history[-8:]]
        clock = local(at)
        angle = (clock.hour * 3600 + clock.minute * 60 + clock.second) * pi / 43200
        weekday = clock.weekday() * 2 * pi / 7
        contextual.append([sin(angle), cos(angle), sin(weekday), cos(weekday), len(history),
                           (at - releases[-1]) / 1_000_000 if releases else np.nan,
                           logs[-1] if logs else np.nan, float(np.mean(logs)) if logs else np.nan,
                           float(np.median(logs)) if logs else np.nan])
        numeric, categories, group = identifier_features(number, gap, clock.hour)
        id_numeric.append(numeric)
        id_categories.append(categories)
        interaction.append([group])
        sources.append({"latest_result": max(releases, default=None),
                        "previous_id": cutoffs[prior] if gap is not None else None})
    return (np.asarray(contextual), np.asarray(id_numeric), np.asarray(id_categories, dtype=object),
            np.asarray(interaction, dtype=object), sources)


def descriptive(rows, numbers, labels):
    days, hours = defaultdict(list), defaultdict(list)
    differences = []
    day_boundaries, session_boundaries = [], []
    previous = None
    for index, (row, number) in enumerate(zip(rows, numbers, strict=True)):
        clock = local(row.start)
        day = clock.date().isoformat()
        days[day].append(index)
        hours[clock.hour].append(index)
        if previous is not None:
            last, before, prior_day = previous
            gap = int(number - before)
            if last.session != row.session:
                session_boundaries.append(gap)
            if day != prior_day:
                day_boundaries.append(gap)
            if last.session == row.session and day == prior_day:
                differences.append((gap, row.start - last.start))
        previous = row, number, day
    x = np.array(differences, dtype=np.float64)
    gaps = x[:, 0] if x.size else np.array([])
    positive = gaps > 0
    rank = None
    if np.count_nonzero(positive) >= 2:
        from scipy.stats import spearmanr
        if np.ptp(gaps[positive]) and np.ptp(x[:, 1][positive]):
            rank = float(spearmanr(gaps[positive], x[:, 1][positive]).statistic)
    return {
        "rows": len(rows), "id_min": min(numbers), "id_max": max(numbers),
        "lengths": dict(Counter(str(len(str(n))) for n in numbers)),
        "prefixes": dict(Counter(str(n)[:2] for n in numbers)),
        "suffix_1": dict(Counter(str(n)[-1] for n in numbers)),
        "suffix_2": dict(Counter(str(n)[-2:] for n in numbers)),
        "digit_frequency": dict(Counter("".join(map(str, numbers)))),
        "position_frequency": {str(index + 1): dict(Counter(str(n)[index] for n in numbers if index < len(str(n))))
                               for index in range(max(len(str(n)) for n in numbers))},
        "same_day_session_pairs": len(gaps), "unit_steps": int(np.count_nonzero(gaps == 1)),
        "larger_steps": int(np.count_nonzero(gaps > 1)), "decreases": int(np.count_nonzero(gaps < 0)),
        "median_positive_gap": float(np.median(gaps[positive])) if np.any(positive) else None,
        "time_gap_spearman": rank,
        "day_boundaries": len(day_boundaries), "day_boundary_decreases": sum(gap < 0 for gap in day_boundaries),
        "session_boundaries": len(session_boundaries),
        "session_boundary_decreases": sum(gap < 0 for gap in session_boundaries),
        "bands": np.bincount(labels, minlength=6).tolist(),
        "days": {day: {"count": len(indices), "first_id": rows[indices[0]].identifier,
                       "last_id": rows[indices[-1]].identifier,
                       "bands": np.bincount(labels[indices], minlength=6).tolist()} for day, indices in days.items()},
        "hours": {str(hour): len(indices) for hour, indices in sorted(hours.items())},
    }



def segments(rows, indices):
    """Group consecutive selected positions by capture session and Istanbul date."""
    groups = []
    prior = None
    for position, index in enumerate(indices):
        row = rows[index]
        key = row.session, local(row.start).date()
        if key != prior:
            groups.append([])
            prior = key
        groups[-1].append(position)
    return [np.asarray(group, dtype=int) for group in groups]


def association_tests(rows, numbers, labels, indices, cancel, *, draws=999, seed=737):
    selected = np.asarray(numbers)[indices]
    targets = labels[indices]
    log_scores = np.log([rows[index].multiplier for index in indices])
    groups = segments(rows, indices)
    positions = max(map(len, map(str, numbers)))
    digits = [str(number) for number in selected]
    predictors = {f"digit_{column + 1}": [text[column] if column < len(text) else "_" for text in digits]
                  for column in range(positions)}
    predictors.update({"suffix_1": [text[-1] for text in digits],
                       "suffix_2": [text[-2:] for text in digits],
                       "prefix_2": [text[:2] for text in digits],
                       "million_range": selected // 1_000_000,
                       "consecutive_group_32": indices // 32,
                       "suffix_hour_group": [(number % 10) * 4 + local(rows[index].start).hour // 6
                                             for index, number in zip(indices, selected, strict=True)]})
    gaps = np.zeros(len(indices), dtype=np.int64)
    pairs = np.concatenate([group[1:] for group in groups])
    gaps[pairs] = selected[pairs] - selected[pairs - 1]
    gap_category = np.digitize(gaps, (-1, 1, 10, 30, 60, 120, 300, 1000))
    gap_category[np.setdiff1d(np.arange(len(indices)), pairs)] = -1
    predictors["adjacent_id_gap"] = gap_category
    encoded = {name: np.unique(values, return_inverse=True)[1] for name, values in predictors.items()}
    targets_count = np.bincount(targets, minlength=len(BANDS))
    condition = np.sign(gaps[pairs]) * np.log1p(np.abs(gaps[pairs]))
    condition -= np.mean(condition) if len(condition) else 0

    def statistic(group, outcome):
        size = group.max() + 1
        observed = np.bincount(group * len(BANDS) + outcome, minlength=size * len(BANDS)).reshape(size, -1)
        expected = observed.sum(axis=1, keepdims=True) * targets_count / len(outcome)
        return float(np.divide((observed - expected) ** 2, expected, out=np.zeros_like(expected),
                               where=expected > 0).sum())

    def gap_statistic(values):
        delta = values[pairs] - values[pairs - 1]
        delta -= np.mean(delta) if len(delta) else 0
        norm = np.linalg.norm(condition) * np.linalg.norm(delta)
        return abs(float(np.dot(condition, delta) / norm)) if norm else 0.0

    measured = {name: statistic(group, targets) for name, group in encoded.items()}
    measured["gap_vs_log_score_change"] = gap_statistic(log_scores)
    exceed = Counter()
    rng = np.random.default_rng(seed)
    for draw in range(draws):
        if draw % 16 == 0:
            check_cancelled(cancel)
        order = np.arange(len(indices))
        for group in groups:
            if len(group) > 1:
                order[group] = np.roll(group, rng.integers(len(group)))
        shuffled = targets[order]
        for name, group in encoded.items():
            exceed[name] += statistic(group, shuffled) >= measured[name] - 1e-10
        exceed["gap_vs_log_score_change"] += gap_statistic(log_scores[order]) >= measured["gap_vs_log_score_change"] - 1e-10
    return {name: {"statistic": value, "p": (1 + exceed[name]) / (draws + 1), "n": len(pairs)
                   if name == "gap_vs_log_score_change" else len(indices)} for name, value in measured.items()}


def fit_design(numeric, categories, training):
    from scipy.sparse import csr_matrix, hstack
    from sklearn.preprocessing import OneHotEncoder, StandardScaler

    train = numeric[training]
    medians = np.array([np.median(column[np.isfinite(column)]) if np.isfinite(column).any() else 0
                        for column in train.T])
    fill = np.where(np.isfinite(numeric), numeric, medians)
    scaled = StandardScaler().fit(fill[training]).transform(fill)
    matrix = csr_matrix(np.column_stack((scaled, ~np.isfinite(numeric))))
    if categories is not None:
        encoder = OneHotEncoder(handle_unknown="ignore").fit(categories[training])
        matrix = hstack((matrix, encoder.transform(categories)), format="csr")
    return matrix


def row_log_loss(labels, probabilities):
    indexes = np.arange(len(labels))
    return -np.log(np.clip(probabilities[indexes, labels], 1e-15, 1))


def calibration(target, probabilities):
    observed = []
    bins = np.minimum(9, (probabilities * 10).astype(int))
    for bucket in np.unique(bins):
        mask = bins == bucket
        p, frequency = float(probabilities[mask].mean()), float(target[mask].mean())
        observed.append({"bin": int(bucket), "n": int(mask.sum()), "mean_probability": p, "frequency": frequency})
    return observed


def metrics(probabilities, point, labels, values):
    target = np.eye(len(BANDS))[labels]
    brier = np.square(probabilities - target).sum(axis=1)
    result = {"log_loss": float(row_log_loss(labels, probabilities).mean()), "multiclass_brier": float(brier.mean()),
              "mae": float(np.abs(np.exp(point) - values).mean()),
              "log_mae": float(np.abs(point - np.log(values)).mean()), "thresholds": []}
    for index, threshold in enumerate(EDGES, 1):
        observed = labels >= index
        forecast = probabilities[:, index:].sum(axis=1)
        clipped = np.clip(forecast, 1e-15, 1 - 1e-15)
        bins = calibration(observed, forecast)
        result["thresholds"].append({"threshold": threshold, "events": int(observed.sum()), "n": len(labels),
                                     "brier": float(np.square(forecast - observed).mean()),
                                     "log_loss": float(-np.where(observed, np.log(clipped), np.log1p(-clipped)).mean()),
                                     "calibration": bins})
    return result


def paired_uncertainty(delta, groups, cancel, *, draws=999, seed=812):
    blocks = [part[i:i + 32] for part in groups for i in range(0, len(part), 32)]
    if len(blocks) < 4:
        return {"difference": float(np.mean(delta)), "ci": None, "p": None, "blocks": len(blocks)}
    lengths = np.array([len(block) for block in blocks])
    totals = np.array([np.sum(delta[block]) for block in blocks])
    observed = float(np.mean(delta))
    rng = np.random.default_rng(seed)
    samples = []
    exceed = 0
    for i in range(draws):
        if i % 32 == 0:
            check_cancelled(cancel)
        chosen = rng.integers(len(blocks), size=len(blocks))
        samples.append(float(totals[chosen].sum() / lengths[chosen].sum()))
        randomized = (rng.choice((-1, 1), size=len(blocks)) * totals).sum() / lengths.sum()
        exceed += abs(randomized) >= abs(observed) - 1e-15
    return {"difference": observed, "ci": np.quantile(samples, (.025, .975)).tolist(),
            "p": float((exceed + 1) / (draws + 1)), "blocks": len(blocks)}


def model_comparison(rows, labels, scores, timings, numbers, cohort, cancel):
    from sklearn.linear_model import LogisticRegression, Ridge

    cutoffs = [item.cutoff(cohort) for item in timings]
    train, validation, test = partitions(rows, cutoffs)
    groups = segments(rows, test)
    report = {"coverage": sum(at is not None for at in cutoffs), "total": len(rows),
              "partition": {name: {"n": len(index), "sha256": fingerprint(rows[i] for i in index),
                                  "clock_sha256": state_digest([cutoffs[i] for i in index])}
                            for name, index in (("train", train), ("validation", validation), ("test", test))}}
    if (len(train) < 200 or len(validation) < 100 or len(test) < 200
            or np.any(np.bincount(labels[train], minlength=6) < 3)
            or sum((len(group) + 31) // 32 for group in groups) < 4):
        return dict(report, status="insufficient data")
    assert max(rows[i].available for i in train) < min(cutoffs[i] for i in validation)
    assert max(rows[i].available for i in validation) < min(cutoffs[i] for i in test)
    context, id_numbers, id_categories, joint, sources = history_features(rows, cutoffs, numbers)
    for index in (*train, *validation, *test):
        if any(value is not None and value >= cutoffs[index] for value in sources[index].values()):
            raise ValueError("A feature was not available before the prediction cutoff.")
    log_scores = np.log(scores)
    predictions = {
        "fixed": (np.tile(np.bincount(labels[train], minlength=6) / len(train), (len(test), 1)),
                  np.full(len(test), np.median(log_scores[train]))),
    }
    settings = {}
    designs = {"context": (context, None), "id_only": (id_numbers, id_categories),
               "combined": (np.column_stack((context, id_numbers)), np.column_stack((id_categories, joint)))}
    for name, (numeric, categories) in designs.items():
        check_cancelled(cancel)
        matrix = fit_design(numeric, categories, train)
        classifiers, regressions = [], []
        for c, alpha in zip((.01, .1, 1.), (1, 10, 100), strict=True):
            check_cancelled(cancel)
            classifier = LogisticRegression(C=c, max_iter=400, solver="lbfgs", tol=1e-5)
            classifier.fit(matrix[train], labels[train])
            classifiers.append((row_log_loss(labels[validation], classifier.predict_proba(matrix[validation])).mean(),
                                c, classifier))
            regression = Ridge(alpha=alpha, solver="lsqr").fit(matrix[train], log_scores[train])
            regressions.append((np.abs(regression.predict(matrix[validation]) - log_scores[validation]).mean(),
                                alpha, regression))
        validation_loss, c, classifier = min(classifiers, key=lambda item: item[:2])
        validation_error, alpha, regression = min(regressions, key=lambda item: item[:2])
        predictions[name] = (classifier.predict_proba(matrix[test]),
                             np.clip(regression.predict(matrix[test]), 0, log(1e7)))
        settings[name] = {"C": c, "ridge_alpha": alpha, "iterations": int(max(classifier.n_iter_)),
                          "max_iterations": 400, "validation_log_loss": float(validation_loss),
                          "validation_log_mae": float(validation_error)}
    report["status"] = "estimated"
    report["settings"] = settings
    report["metrics"] = {name: metrics(*prediction, labels[test], scores[test])
                         for name, prediction in predictions.items()}
    report["improvements"] = {}
    days = np.asarray([local(rows[i].start).date().isoformat() for i in test])
    for candidate, baseline in (("id_only", "fixed"), ("combined", "context")):
        left, right = (row_log_loss(labels[test], predictions[name][0]) for name in (baseline, candidate))
        delta = left - right
        analysis = paired_uncertainty(delta, groups, cancel)
        analysis["daily"] = {str(day): float(delta[days == day].mean()) for day in sorted(set(days))}
        report["improvements"][candidate] = analysis
    check_cancelled(cancel)
    return report


def classify(models, associations):
    primary = models["pre_start"]
    if primary["status"] != "estimated":
        return "INSUFFICIENT DATA"
    for candidate, comparison in primary["improvements"].items():
        if (comparison["adjusted_p"] is not None and comparison["adjusted_p"] < .05 and comparison["ci"][0] > 0
                and len(comparison["daily"]) >= 2 and all(item > 0 for item in comparison["daily"].values())
                and primary["settings"][candidate]["iterations"] < primary["settings"][candidate]["max_iterations"]):
            return "OUT-OF-SAMPLE PREDICTIVE SIGNAL"
    if any(item["adjusted_p"] < .05 for item in associations["test"].values()):
        return "STATISTICALLY SIGNIFICANT BUT NOT PREDICTIVE"
    if any(item["adjusted_p"] < .05 for item in associations["discovery"].values()):
        return "HISTORICAL CORRELATION ONLY"
    return "NO DETECTABLE RELATIONSHIP"


def run(capture, archive, cancel=None):
    from .research_statistics import adjusted_pvalues

    protocol = Path(__file__).resolve().parents[1] / "reports/time-research/ROUND_ID_RESEARCH_PROTOCOL.md"
    if sha256(protocol.read_bytes()).hexdigest() != PROTOCOL:
        raise ValueError("The frozen Round ID protocol has changed.")
    manifest, rows, timings, raw = open_inputs(capture, archive, cancel)
    numbers = [parse_id(row.identifier)[1] for row in rows]
    if any(value is None for value in numbers):
        raise ValueError("The immutable dataset contains unsupported IDs for this protocol.")
    scores = np.asarray([row.multiplier for row in rows])
    labels = np.digitize(scores, EDGES)
    structure = descriptive(rows, numbers, labels)
    stage = sum(item.stage is not None for item in timings)
    onset = sum(item.onset is not None for item in timings)
    structure["timing"] = {"verified_pre_start": stage, "verified_start_arrival_only": onset,
                           "no_verified_pre_outcome_id": len(rows) - stage - onset}
    cohorts = {"discovery": np.asarray([i for i,row in enumerate(rows) if row.start < VALIDATION and row.available < VALIDATION]),
               "test": np.asarray([i for i,row in enumerate(rows) if row.start >= TEST])}
    if any(len(indices) < 200 for indices in cohorts.values()):
        raise ValueError("The frozen sample is too small for the recorded association partitions.")
    associations = {name: association_tests(rows, numbers, labels, indices, cancel, seed=737 + index)
                    for index, (name, indices) in enumerate(cohorts.items())}
    adjusted = adjusted_pvalues({(name,key): item["p"] for name, group in associations.items()
                                 for key, item in group.items()})
    for name, group in associations.items():
        for key, item in group.items():
            item["adjusted_p"] = adjusted[name,key]
    models = {cohort: model_comparison(rows, labels, scores, timings, numbers, cohort, cancel)
              for cohort in ("pre_start","start_arrival")}
    comparisons = {(name,candidate): item for name, result in models.items()
                   for candidate, item in result.get("improvements", {}).items()}
    adjusted = adjusted_pvalues({key:item["p"] for key, item in comparisons.items()})
    for key, item in comparisons.items():
        item["adjusted_p"] = adjusted.get(key)
    outcome = {
        "method": METHOD, "protocol_sha256": PROTOCOL, "development_cutoff": DEVELOPMENT_END,
        "dataset": DATASET, "dataset_sha256": manifest["fingerprint"],
        "receipt_sha256": state_digest([[r.identifier, t.stage, t.onset, t.stage_message, t.start_message]
                                       for r, t in zip(rows, timings, strict=True)]),
        "excluded": manifest.get("excluded", {}), "structure": structure, "raw": raw,
        "associations": associations, "models": models, "classification": classify(models, associations),
        "formula_lab": "Independent validation required before ID features are eligible for Formula Laboratory.",
    }
    return outcome, rows



def aggregate(report):
    """Allowlisted summary for explicit Codex approval. No observations, IDs, paths or prompts."""
    from .research_tools import validate_result

    if (report.get("method") != METHOD or report.get("protocol_sha256") != PROTOCOL
            or report.get("development_cutoff") != DEVELOPMENT_END or report.get("dataset") != DATASET):
        raise ValueError("Choose a completed Round ID study from the fixed development protocol.")
    material = {
        "method": METHOD, "scope": "retrospective development aggregates",
        "development_cutoff": DEVELOPMENT_END, "protocol_sha256": PROTOCOL,
        "dataset_sha256": report["dataset_sha256"], "report_sha256": state_digest(report),
        "classification": report["classification"], "verified_timing_counts": report["structure"]["timing"],
        "models": {cohort: {"status": result["status"], "coverage": result["coverage"],
                            "partition_counts": {key: value["n"] for key, value in result["partition"].items()},
                            "metrics": {name: {key: value[key] for key in ("log_loss", "multiclass_brier", "mae", "log_mae")}
                                        for name, value in result.get("metrics", {}).items()},
                            "improvements": result.get("improvements", {})} for cohort, result in report["models"].items()},
        "multiplicity": {group: {name: item["adjusted_p"] for name, item in items.items()}
                         for group, items in report["associations"].items()},
        "limitations": ["Test dates are held out within previously archived development data.",
                        "The start-arrival cohort conditions on an ID arriving before the crash.",
                        "Independent validation is required. No live inference or provider mechanism is established."],
    }
    validate_result(material)
    return material


def review_path(archive, digest):
    if archive is None or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("Choose a valid local Round ID review digest.")
    return Path(archive).with_suffix(".round-id-reviews") / (digest + ".json")


def archive_review(archive, report):
    from .export_io import open_export
    import json

    summary = aggregate(report)
    digest = state_digest(summary)
    path = review_path(archive, digest)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open_export(path, "w", encoding="utf-8") as stream:
            json.dump(summary, stream, ensure_ascii=False, allow_nan=False)
    except FileExistsError:
        read_review(archive, digest)
    return digest


def read_review(archive, digest):
    import json

    from .research_tools import validate_result

    path = review_path(archive, digest)
    if not path.is_file() or path.stat().st_size > 24_576:
        raise ValueError("The frozen aggregate is missing or outside the approval size limit.")
    summary = json.loads(path.read_text(encoding="utf-8"))
    validate_result(summary)
    if (not isinstance(summary, dict) or summary.get("method") != METHOD or summary.get("protocol_sha256") != PROTOCOL
            or summary.get("development_cutoff") != DEVELOPMENT_END or state_digest(summary) != digest):
        raise ValueError("Round ID review evidence changed. Prepare a new aggregate.")
    return summary

