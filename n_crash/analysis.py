import csv
import json
import math
import random
import statistics as stats
from bisect import insort
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from .chart_patterns import LOG_CHART_PATTERNS, LOG_CHART_WINDOW, log_chart_shapes
from .chart_rounds import EVIDENCE, HISTORY_EVIDENCE
from .context_model import CLOCK_ZONE, MAX_ROUND_GAP_SECONDS, apply_context_forecast, context_report
from .feed_model import apply_feed_model, replay_feed_model, verified_feed_inputs
from .feed_rounds import CRASH_RECEIPT, HISTORY as FEED_HISTORY, LIVE as FEED_LIVE, multiplier, round_id, server_time
from .statistical_estimators import shrunk_rate
from .storage import connect, utc


def timestamp(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError("Round timestamps must include a UTC offset")
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")


def import_rounds(path, file, source):
    if source not in {"recorded", "synthetic"}:
        raise ValueError("Choose recorded or synthetic")
    with Path(file).open(encoding="utf-8-sig", newline="") as stream, closing(connect(path)) as db, db:
        session = db.execute(
            "INSERT INTO capture_sessions(source,started,status) VALUES (?,?,?)",
            (source, utc(), "imported"),
        ).lastrowid
        reader = csv.DictReader(stream)
        required = {"round_id", "started", "crashed", "multiplier", "evidence"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError("CSV requires " + ", ".join(sorted(required)))
        count = 0
        for row in reader:
            identifier, evidence = row["round_id"].strip(), row["evidence"].strip()
            start, crash = timestamp(row["started"]), timestamp(row["crashed"])
            multiplier = float(row["multiplier"])
            if not identifier or not evidence or crash < start or not math.isfinite(multiplier) or multiplier < 1:
                raise ValueError(f"Invalid round on CSV line {reader.line_num}")
            db.execute(
                """INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                   VALUES (?,?,?,?,?,?,?)""",
                (session, identifier, start, start, crash, multiplier, evidence),
            )
            count += 1
        if count == 0:
            raise ValueError("CSV contains no completed rounds")
        db.execute("UPDATE capture_sessions SET ended=? WHERE id=?", (utc(), session))
    return session, count


def summarize(rounds, threshold):
    values = [row["multiplier"] for row in rounds]
    if not values:
        return {"rounds": 0}
    n = len(values)
    streaks = {}
    length = 0
    for value in [*values, -math.inf]:
        if value >= threshold:
            length += 1
        elif length:
            streaks[length] = streaks.get(length, 0) + 1
            length = 0
    mean = stats.mean(values)
    variance_sum = sum((v - mean) ** 2 for v in values)
    pairs = list(zip(rounds, rounds[1:]))
    timed_pairs = [(a, b) for a, b in pairs if a["crashed"] and b["started"]]
    valid_pairs = [(a, b) for a, b in timed_pairs if a["crashed"] < b["started"]]
    gaps = [(datetime.fromisoformat(b["started"]) -
             datetime.fromisoformat(a["crashed"])).total_seconds() for a, b in valid_pairs]
    return {
        "rounds": n,
        "minimum": min(values), "maximum": max(values), "mean": mean,
        "median": stats.median(values),
        "deciles": stats.quantiles(values, n=10, method="inclusive") if n > 1 else [values[0]] * 9,
        "at_or_above": {str(t): sum(v >= t for v in values) / n
                        for t in sorted({1.5, 2, 5, 10, threshold})},
        "histogram": {f"[{low}, {high})": sum(low <= v < high for v in values)
                      for low, high in [(1, 1.5), (1.5, 2), (2, 5), (5, 10), (10, math.inf)]},
        "above_threshold_streaks": streaks,
        "lag_1_autocorrelation": sum((a - mean) * (b - mean) for a, b in zip(values, values[1:]))
        / variance_sum if variance_sum else None,
        "last_20_mean": stats.mean(values[-20:]),
        "max_observed_inter_round_gap_seconds": max(gaps, default=None),
        "overlapping_or_tied_round_pairs": len(timed_pairs) - len(valid_pairs),
        "round_pairs_without_timing": len(pairs) - len(timed_pairs),
    }


def metrics(records, column):
    n = len(records)
    positives = sum(row[0] for row in records)
    predicted = sum(row[column] >= 0.5 for row in records)
    hits = sum(row[0] and row[column] >= 0.5 for row in records)
    calibration = []
    for bucket in range(5):
        group = [row for row in records if min(4, int(row[column] * 5)) == bucket]
        if group:
            calibration.append({
                "count": len(group), "mean_probability": stats.mean(row[column] for row in group),
                "observed_rate": stats.mean(row[0] for row in group),
            })
    return {
        "accuracy": sum((row[column] >= 0.5) == row[0] for row in records) / n,
        "precision": hits / predicted if predicted else None,
        "recall": hits / positives if positives else None,
        "brier": stats.mean((row[0] - row[column]) ** 2 for row in records),
        "log_loss": -stats.mean(math.log(row[column] if row[0] else 1 - row[column])
                               for row in records),
        "calibration": calibration,
    }


def paired_interval(records, seed=42, draws=800):
    """Exploratory circular block bootstrap over paired out-of-sample errors."""
    differences = [(actual - baseline) ** 2 - (actual - model) ** 2
                   for actual, model, baseline in records]
    return bootstrap_interval(differences, seed, draws)


def bootstrap_interval(differences, seed=42, draws=800, *, tail=0.025):
    n = len(differences)
    if n < 40:
        return None
    block = max(2, round(n ** (1 / 3)))
    doubled = differences + differences
    block_sums = []
    running = sum(doubled[:block])
    for i in range(n):
        block_sums.append(running)
        running += doubled[i + block] - doubled[i]
    rng = random.Random(seed)
    full_blocks, remainder = divmod(n, block)
    sample_means = []
    for _ in range(draws):
        total = sum(block_sums[rng.randrange(n)] for _ in range(full_blocks))
        start = rng.randrange(n)
        total += sum(doubled[start:start + remainder])
        sample_means.append(total / n)
    sample_means.sort()

    def percentile(fraction):
        position = fraction * (len(sample_means) - 1)
        index = math.floor(position)
        weight = position - index
        return sample_means[index] * (1 - weight) + sample_means[math.ceil(position)] * weight

    return {"lower": percentile(tail), "upper": percentile(1 - tail),
            "block_length": block, "draws": draws, "seed": seed}


def walk_forward(rounds, threshold, minimum=20, *, check_timing=True):
    """Predict from the previous completed round's threshold indicator."""
    records = []
    previous = None
    counts = [[0, 0], [0, 0]]
    for row in rounds:
        actual = int(row["multiplier"] >= threshold)
        if previous:
            previous_crash, feature = previous
            if check_timing and previous_crash >= row["started"]:
                raise ValueError("Walk-forward requires nonoverlapping, strictly ordered rounds")
            total = sum(sum(group) for group in counts)
            if total >= minimum:
                baseline = (sum(group[1] for group in counts) + 1) / (total + 2)
                probability = (counts[feature][1] + 1) / (sum(counts[feature]) + 2)
                records.append((actual, probability, baseline))
            counts[feature][actual] += 1
        previous = (row["crashed"] if check_timing else None), actual
    if not records:
        raise ValueError(f"At least {minimum + 2} ordered completed rounds are required")
    model, baseline = metrics(records, 1), metrics(records, 2)
    return {
        "evaluated_rounds": len(records), "candidate": model, "baseline": baseline,
        "conditional_counts": counts,
        "next_probability_by_previous_outcome": [
            (group[1] + 1) / (sum(group) + 2) for group in counts
        ],
        "brier_improvement": baseline["brier"] - model["brier"],
        "exploratory_95_percent_brier_improvement_interval": paired_interval(records),
        "conclusion": "Exploratory. Require independent replication before treating improvement as reliable.",
    }, records


def completed(db, session, start="", end="", *, include_screen=True, occurrence_history=False):
    source = "capture_rounds" if occurrence_history else "rounds"
    qualification = "AND quarantined=0 AND duplicate_of IS NULL" if occurrence_history else ""
    return list(db.execute(
        f"""SELECT * FROM {source} WHERE session_id=? AND multiplier IS NOT NULL {qualification}
           AND (?='' OR COALESCE(started,first_seen)>=?) AND (?='' OR COALESCE(started,first_seen)<?)
           AND (? OR (started IS NOT NULL AND crashed IS NOT NULL AND evidence NOT IN (?,?)))
           ORDER BY COALESCE(started,first_seen),rowid""",
        (session, start, start, end, end, include_screen, EVIDENCE, HISTORY_EVIDENCE),
    ))


def experiment(path, session, threshold, start="", end="", *, archive=None):
    with closing(connect(path)) as db, db:
        if session is None:
            rounds, sources = timed_feed_experiment_rounds(db, archive)
        else:
            rounds = completed(db, session, start, end, include_screen=False)
            sources = {"selected_session_rounds": len(rounds)}
        if len(rounds) < 22:
            raise ValueError(
                f"Found {len(rounds)} completed rounds with verified timing. "
                "The experiment needs at least 22. Choose the archive and live feed, "
                "or collect more rounds with start and crash timestamps."
            )
        results, predictions = walk_forward(rounds, threshold)
        results["input_rounds"] = sources
        configuration = dict(session=session, threshold=threshold,
                             from_utc=start, until_utc=end, minimum=20,
                             feature="previous completed round at or above threshold",
                             archive=str(archive) if session is None and archive else None,
                             version=2)
        run = db.execute("INSERT INTO experiments VALUES (NULL,?,?,?)",
                         (utc(), json.dumps(configuration), json.dumps(results))).lastrowid
        db.executemany("INSERT INTO experiment_predictions VALUES (?,?,?,?,?)",
                       ((run, i, *row) for i, row in enumerate(predictions)))
    return {"experiment": run, **results}


def timed_feed_experiment_rounds(db, archive, *, cutoff=None, before_round=None, require_receipt=False,
                                exclusive=False):
    cutoff = cutoff or utc()
    rounds = {}
    if archive and archive.is_file():
        rounds = {
            row["round_id"]: row for row in archive_rounds(archive.read_bytes())
            if row["crashed"] <= cutoff and (before_round is None or row["round_id"] < before_round)
        }
    archive_count = len(rounds)
    feed = {}
    conflicts = set()
    proof = "AND received <= ?" if require_receipt else ""
    receipt = f", {CRASH_RECEIPT} AS received" if require_receipt else ""
    operator = "<" if exclusive else "<="
    if exclusive and require_receipt:
        proof = "AND received < ?"
    quarantine = """AND NOT EXISTS(SELECT 1 FROM round_occurrences o WHERE o.provider_id=r.round_id
                    AND o.session_id=r.session_id AND o.quarantined=1)""" if exclusive else ""
    params = (FEED_LIVE, cutoff, cutoff, cutoff) if require_receipt else (FEED_LIVE, cutoff, cutoff)
    for row in db.execute(
        f"""SELECT r.round_id,r.started,r.crashed,r.multiplier{receipt} FROM rounds r
           JOIN capture_sessions s ON s.id=r.session_id
           WHERE s.source='live' AND r.evidence=? AND r.multiplier IS NOT NULL
             AND r.started<=r.crashed AND r.crashed{operator}? AND r.first_seen{operator}? {proof} {quarantine} ORDER BY r.rowid""", params,
    ):
        identifier = row["round_id"].removeprefix("feed-")
        if identifier.isascii() and identifier.isdecimal() and len(identifier) <= 16:
            identifier = int(identifier)
            if before_round is None or identifier < before_round:
                previous = feed.get(identifier)
                if exclusive and previous and any(previous[key] != row[key]
                                                   for key in ("started", "crashed", "multiplier")):
                    conflicts.add(identifier)
                feed[identifier] = row
    for identifier in conflicts:
        feed.pop(identifier, None)
        rounds.pop(identifier, None)
    overlap = len(rounds.keys() & feed.keys())
    rounds.update(feed)
    return sorted(rounds.values(), key=lambda row: row["started"]), {
        "archive": archive_count, "live_feed": len(feed), "duplicate_round_ids": overlap,
    }


@lru_cache(maxsize=4)
def archive_rounds(content):
    rounds = {}
    for line in content.decode("utf-8-sig").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        identifier = round_id(row.get("round_id"))
        value = multiplier(row.get("f"))
        started = server_time(row.get("start_ts"))
        crashed = server_time(row.get("crash_ts"))
        if identifier and value is not None and started and crashed and started <= crashed:
            rounds[identifier] = dict(round_id=identifier, multiplier=value, started=started, crashed=crashed)
    return sorted(rounds.values(), key=lambda row: row["crashed"])


@lru_cache(maxsize=12)
def feed_validation(ordered_values, threshold):
    """Replay completed provider rounds in order, scoring before each update."""
    if len(ordered_values) < 22:
        return None
    validation, predictions = walk_forward(
        ({"multiplier": value} for value in ordered_values), threshold, check_timing=False,
    )
    recent = predictions[-100:]
    validation["recent"] = {
        "rounds": len(recent),
        "learned_brier": metrics(recent, 1)["brier"],
        "baseline_brier": metrics(recent, 2)["brier"],
    }
    return validation


def multiplier_model(ordered_values):
    return _multiplier_fit(ordered_values)[:4]


@lru_cache(maxsize=12)
def _multiplier_fit(ordered_values):
    """Compare conditional medians and the unconditional median before each update."""
    history = []
    groups = ([], [])
    differences = []
    model_errors = []
    baseline_errors = []
    previous = None

    def median(values):
        middle = len(values) // 2
        return (values[middle] if len(values) % 2
                else (values[middle - 1] + values[middle]) / 2)

    for actual in ordered_values:
        if previous is not None:
            group = groups[previous >= 2]
            if len(history) >= 20 and len(group) >= 10:
                model_error = abs(round(median(group), 2) - actual)
                baseline_error = abs(round(median(history), 2) - actual)
                differences.append(baseline_error - model_error)
                model_errors.append(model_error)
                baseline_errors.append(baseline_error)
            insort(group, actual)
        insort(history, actual)
        previous = actual

    baseline = round(median(history), 2)
    prediction = baseline
    method = "Historical median"
    validation = None
    if differences:
        interval = bootstrap_interval(differences)
        validation = {
            "rounds": len(differences),
            "learned_mae": stats.mean(model_errors),
            "baseline_mae": stats.mean(baseline_errors),
        }
        if interval and interval["lower"] > 0 and stats.mean(differences[-100:]) > 0:
            group = groups[previous >= 2]
            if len(group) >= 10:
                prediction = round(median(group), 2)
                method = "Previous-round median model"
    fitted = {"median": baseline, "conditional_medians": tuple(round(median(group), 2) if group else None
                                                             for group in groups),
              "conditional_counts": tuple(map(len, groups))}
    return prediction, baseline, method, validation, fitted


def next_round_forecast(path, threshold, archive=None):
    """Estimate the next result's threshold probability using completed feed records."""
    with closing(connect(path)) as db:
        return forecast_for_db(db, threshold, archive)


def forecast_for_db(db, threshold, archive=None, *, before_round=None, feed_features=None, fit_receipt=None,
                    cutoff=None):
    strict = cutoff is not None
    cutoff = cutoff or utc()
    archived = []
    live_rows = db.execute(
            """SELECT round_id,multiplier,session_id,first_seen,started,crashed,evidence FROM rounds
               WHERE session_id IN (SELECT id FROM capture_sessions WHERE source='live')
                 AND round_id GLOB 'feed-[0-9]*' AND multiplier IS NOT NULL
               AND evidence IN (?,?) AND first_seen<? AND (crashed IS NULL OR crashed<?)
               AND (started IS NULL OR started<?)
               AND (?=0 OR EXISTS (
                   SELECT 1 FROM round_events e JOIN raw_messages m ON m.id=e.message_id
                   JOIN parsed_events p ON p.message_id=m.id
                   WHERE e.session_id=rounds.session_id AND e.round_id=rounds.round_id
                   AND m.observed<? AND m.direction='incoming' AND p.protocol='signalr-json'
                   AND CASE WHEN json_valid(p.body) THEN (
                       p.target='OnCrash' AND matches_crash(p.body,rounds.round_id,rounds.multiplier)
                       OR p.target='OnRegistration' AND rounds.evidence=? AND EXISTS (
                           SELECT 1 FROM json_each(p.body,'$.arguments[0].fs') h
                           WHERE rounds.round_id='feed-' || json_extract(h.value,'$.l')
                           AND rounds.multiplier=json_extract(h.value,'$.f'))) END))
               AND NOT EXISTS (SELECT 1 FROM round_occurrences o
                   WHERE o.session_id=rounds.session_id AND o.provider_id=rounds.round_id AND o.quarantined=1)
               ORDER BY evidence=? ASC, rowid""",
        (FEED_HISTORY, FEED_LIVE, cutoff, cutoff, cutoff, strict, cutoff, FEED_HISTORY, FEED_LIVE),
    ).fetchall()
    if archive and archive.is_file():
        stored = archive_rounds(archive.read_bytes())
        archived = [row for row in stored if row["crashed"] < cutoff
                    and (before_round is None or row["round_id"] < before_round)]

    values = {row["round_id"]: row["multiplier"] for row in archived}
    live = {}
    sources = {row["round_id"]: ("archive", row) for row in archived}
    linked = {}
    ambiguous = set()
    for row in live_rows:
        identifier = row["round_id"].removeprefix("feed-")
        if identifier.isascii() and identifier.isdecimal() and len(identifier) <= 16:
            key = int(identifier)
            if before_round is None or key < before_round:
                if strict and row["started"] and row["crashed"]:
                    timed = (row["started"], row["crashed"], row["multiplier"])
                    if key in linked and linked[key] != timed:
                        ambiguous.add(key)
                    linked[key] = timed
                live[key] = row["multiplier"]
                sources[key] = ("capture", dict(row))
    values.update(live)
    for key in ambiguous:
        values.pop(key, None)
    if not values:
        return {"status": "Waiting for completed game feed rounds", "threshold": threshold,
                "calculation_status": "insufficient-data"}
    latest = max(values)
    ordered_ids = sorted(values)
    ordered_values = tuple(values[identifier] for identifier in ordered_ids)
    validation = feed_validation(ordered_values, threshold)
    point, point_baseline, point_method, point_validation, point_fit = _multiplier_fit(ordered_values)
    at_threshold = sum(value >= threshold for value in values.values())
    baseline = shrunk_rate(at_threshold, len(values))
    high_hits = sum(value > 5 for value in values.values())
    high_baseline = shrunk_rate(high_hits, len(values))
    interval = validation["exploratory_95_percent_brier_improvement_interval"] if validation else None
    result = {
        "threshold": threshold,
        "calculation_status": "successful",
        "probability": baseline,
        "estimated_multiplier": point,
        "baseline_multiplier": point_baseline,
        "multiplier_method": point_method,
        "multiplier_validation": point_validation,
        "chance_of_reaching_threshold_percent": round(baseline * 100, 2),
        "method": "Historical baseline",
        "unique_completed_rounds": len(values),
        "live_feed_rounds": len(live),
        "archive_rounds_available": len(archived),
        "latest_completed_round_id": latest,
        "latest_completed_multiplier": values[latest],
        "over_five_probability": high_baseline,
        "over_five_baseline": high_baseline,
        "streak_pattern": None,
        "streak_probability_used": False,
        "log_chart_pattern": None,
        "log_chart_probability_used": False,
        "context_probability_model": None,
        "has_fresh_timed_context": False,
    }
    if fit_receipt is not None:
        from .feed_features import SIGNAL_NAMES
        from .model_provenance import state_digest

        training_hash = state_digest(list(zip(ordered_ids, ordered_values)))
        fit_receipt.update(
            dataset={"cutoff": cutoff, "sha256": training_hash, "rounds": len(values)},
            fitted_inputs={"training_sha256": training_hash,
                           "full_row_sha256": state_digest([sources[key] for key in ordered_ids])},
            feature_definitions={"completed_multipliers": "Prior provider round outcomes in round ID order",
                                 "previous_point_group": "Previous multiplier at least 2×",
                                 "previous_threshold_group": "Previous multiplier at or above configured threshold",
                                 "timed_context": "Verified, nonoverlapping outcomes received before the cutoff",
                                 "public_feed": SIGNAL_NAMES},
            preprocessing={"order": "Ascending provider round ID", "imputation": "None",
                           "duplicate_precedence": "Live records override history and archive",
                           "timezone": "Europe/Istanbul"},
            fit={"count": len(values), "threshold_hits": at_threshold, "over_five_hits": high_hits,
                 "frequency_prior": .5, "frequency_strength": 2, "point": point_fit,
                 "previous_point_group": int(values[latest] >= 2),
                 "previous_threshold_group": int(values[latest] >= threshold),
                 "conditional_threshold_counts": validation["conditional_counts"] if validation else None,
                 "use_conditional_point": point_method == "Previous-round median model",
                 "use_conditional_threshold": False},
        )
    fit = fit_receipt["fit"] if fit_receipt is not None else None
    if validation:
        recent = validation["recent"]
        result["walk_forward_check"] = {
            "rounds": validation["evaluated_rounds"],
            "learned_brier": round(validation["candidate"]["brier"], 6),
            "baseline_brier": round(validation["baseline"]["brier"], 6),
            "lower_95_percent_improvement_bound": round(interval["lower"], 6) if interval else None,
            "recent_rounds": recent["rounds"],
            "recent_learned_brier": round(recent["learned_brier"], 6),
            "recent_baseline_brier": round(recent["baseline_brier"], 6),
        }
        if interval and interval["lower"] > 0 and recent["learned_brier"] < recent["baseline_brier"]:
            result["method"] = "Previous-round model (exploratory)"
            previous_outcome = int(values[latest] >= threshold)
            probability = validation["next_probability_by_previous_outcome"][previous_outcome]
            result["probability"] = probability
            result["chance_of_reaching_threshold_percent"] = round(probability * 100, 2)
            if fit is not None:
                fit["use_conditional_threshold"] = True
    phase_history = (verified_feed_inputs(db, cutoff, before_round, exclusive=strict)
                     if feed_features and before_round is not None else ())
    timed = nonoverlapping_feed_rows(db, cutoff=cutoff, before_round=before_round,
                                    require_receipt=True, exclusive=strict)
    if timed:
        previous = timed[-1]
        if int(previous["round_id"].removeprefix("feed-")) == latest and consecutive_rounds(previous["crashed"], cutoff):
            result["has_fresh_timed_context"] = True
            rounds = timed_round_values(timed)
            if fit_receipt is not None:
                fit_receipt["fitted_inputs"]["timed_training_sha256"] = state_digest(rounds)
            apply_streak_forecast(result, rounds, fit=fit)
            apply_log_chart_forecast(result, log_chart_report(rounds), fit=fit)
            live_inputs = tuple(sorted((feed_features or {}).items()))
            apply_context_forecast(result, context_report(rounds, phase_history, live_inputs), fit=fit)
    if phase_history:
        if fit_receipt is not None:
            fit_receipt["fitted_inputs"]["feed_training_sha256"] = state_digest(phase_history)
        feed_report = replay_feed_model(phase_history)
        apply_feed_model(result, feed_features, feed_report, fit=fit)
    return result


HIGH_THRESHOLDS = (5, 10, 20)
STREAK_MAX_LENGTH = 9
STREAK_DISCOVERY_MINIMUM = 60
STREAK_VALIDATION_MINIMUM = 25
STREAK_CANDIDATE_LIMIT = 3
STREAK_BINARY = str.maketrans({"M": "A", "H": "A"})


def consecutive_rounds(previous_crash, next_start):
    gap = (datetime.fromisoformat(next_start) - datetime.fromisoformat(previous_crash)).total_seconds()
    return 0 < gap <= MAX_ROUND_GAP_SECONDS


@lru_cache(maxsize=4)
def high_round_analysis(rounds):
    """Score high-multiplier models on the final 30% of ordered, timed feed rounds."""
    boundary = max(100, math.ceil(len(rounds) * 0.7))
    results = []
    for threshold in HIGH_THRESHOLDS:
        hits = 0
        drought = 0
        previous = None
        groups = [[0, 0] for _ in range(4)]
        scored = []
        for index, (started, crashed, value) in enumerate(rounds):
            if previous is not None and not consecutive_rounds(previous, started):
                drought = 0
            baseline = (hits + 1) / (index + 2)
            bucket = 0 if drought == 0 else 1 if drought < 5 else 2 if drought < 15 else 3
            observations, successes = groups[bucket]
            estimate = (successes + 40 * baseline) / (observations + 40)
            actual = int(value >= threshold)
            if index >= boundary:
                scored.append((actual, estimate, baseline))
            groups[bucket][0] += 1
            groups[bucket][1] += actual
            hits += actual
            drought = 0 if actual else drought + 1
            previous = crashed
        interval = paired_interval(scored) if len(scored) >= 100 else None
        result = {
            "threshold": threshold, "rounds": len(rounds), "hits": hits,
            "probability": (hits + 1) / (len(rounds) + 2) if rounds else None,
            "scored": len(scored),
            "brier_improvement_interval": interval,
        }
        if scored:
            result["learned_brier"] = metrics(scored, 1)["brier"]
            result["baseline_brier"] = metrics(scored, 2)["brier"]
        results.append(result)
    return results


def timed_feed_sequence(path):
    with closing(connect(path)) as db:
        return timed_round_values(nonoverlapping_feed_rows(db))


def nonoverlapping_feed_rows(db, **limits):
    rows, _ = timed_feed_experiment_rounds(db, None, **limits)
    sequence = []
    boundary = ""
    for row in rows:
        if row["started"] > boundary:
            sequence.append(row)
            boundary = max(row["crashed"], row["received"]) if limits.get("require_receipt") else row["crashed"]
    return sequence


def timed_round_values(rows):
    return tuple((row["started"], row["crashed"], row["multiplier"]) for row in rows)


@lru_cache(maxsize=4)
def round_times_by_date(rounds, start_minute, end_minute, *, start_second=0, end_second=0):
    """Group the same Istanbul time window on each captured date."""
    seconds_per_day = 24 * 60 * 60
    start = start_minute * 60 + start_second
    end = end_minute * 60 + end_second
    duration = (end - start) % seconds_per_day or seconds_per_day
    by_date = defaultdict(list)
    for started, _, multiplier in rounds:
        local = datetime.fromisoformat(started).astimezone(CLOCK_ZONE)
        second = local.hour * 3600 + local.minute * 60 + local.second
        inside = (second - start) % seconds_per_day < duration
        date = local.date()
        if inside and second < start:
            date -= timedelta(days=1)
        values = by_date[date]
        if inside:
            values.append((local, multiplier))
    return {date.isoformat(): tuple(rows) for date, rows in sorted(by_date.items(), reverse=True)}


@lru_cache(maxsize=4)
def compare_rounds_by_time(rounds, start_minute, end_minute, *, start_second=0, end_second=0):
    grouped = round_times_by_date(rounds, start_minute, end_minute,
                                  start_second=start_second, end_second=end_second)
    return tuple(
        (date, len(rows), stats.median(value for _, value in rows) if rows else None,
         sum(value >= 2 for _, value in rows), sum(value > 5 for _, value in rows))
        for date, rows in grouped.items()
    )


def streak_segments(rounds):
    segment = []
    previous = None
    for started, crashed, value in rounds:
        if previous is not None and not consecutive_rounds(previous, started):
            yield "".join(segment)
            segment.clear()
        segment.append("L" if value < 2 else "M" if value <= 5 else "H")
        previous = crashed
    if segment:
        yield "".join(segment)


def streak_discovery_score(count, hits):
    """Rank by the Wilson lower bound so small samples need a larger apparent lift."""
    probability = hits / count
    z = 1.96
    adjustment = z * z / count
    return (
        probability + adjustment / 2
        - z * math.sqrt((probability * (1 - probability) + adjustment / 4) / count)
    ) / (1 + adjustment)


def streak_test_counts(segments, patterns, randomizer=None):
    eligible = baseline_hits = 0
    matches = [[0, 0] for _ in patterns]
    for prefix, outcomes in segments:
        if randomizer is not None:
            shuffled = list(outcomes)
            randomizer.shuffle(shuffled)
            outcomes = "".join(shuffled)
        values = prefix + outcomes
        first = max(len(prefix), STREAK_MAX_LENGTH)
        eligible_values = values[first:]
        eligible += len(eligible_values)
        baseline_hits += eligible_values.count("H")
        binary = values.translate(STREAK_BINARY)
        for index, pattern in enumerate(patterns):
            history = binary if "A" in pattern else values
            for target in streak_targets(history, pattern, first):
                matches[index][0] += 1
                matches[index][1] += values[target] == "H"
    return eligible, baseline_hits, matches


def streak_targets(history, pattern, first):
    length = len(pattern)
    start = history.find(pattern, first - length, len(history) - 1)
    while start != -1:
        yield start + length
        start = history.find(pattern, start + 1, len(history) - 1)


def streak_permutation_probabilities(segments, patterns, eligible, baseline_hits, counts):
    """Shuffle later outcomes within each capture segment to account for overlapping windows."""
    baseline = baseline_hits / eligible if eligible else 0
    observed = [
        (hits - count * baseline) / math.sqrt(count)
        if count >= STREAK_VALIDATION_MINIMUM and hits > count * baseline else None
        for count, hits in counts
    ]
    if all(score is None for score in observed):
        return [None] * len(patterns)
    randomizer = random.Random(42)
    trials = 499
    exceedances = [1] * len(patterns)
    for _ in range(trials):
        total, hits, shuffled = streak_test_counts(segments, patterns, randomizer)
        shuffled_baseline = hits / total
        for index, ((count, matches), score) in enumerate(zip(shuffled, observed)):
            if score is not None and count:
                shuffled_score = (matches - count * shuffled_baseline) / math.sqrt(count)
                exceedances[index] += shuffled_score >= score
    return [
        min(1.0, len(patterns) * count / (trials + 1)) if score is not None else None
        for count, score in zip(exceedances, observed)
    ]


@lru_cache(maxsize=4)
def discover_streak_patterns(rounds):
    """Search earlier rounds and evaluate frozen candidates on the newest 30%."""
    boundary = math.ceil(len(rounds) * 0.7)
    discovery = defaultdict(lambda: [0, 0])
    validation_segments = []
    offset = 0
    recent = ""
    for segment in streak_segments(rounds):
        discovery_end = max(0, min(len(segment), boundary - offset))
        binary = segment.translate(STREAK_BINARY)
        for index in range(STREAK_MAX_LENGTH, discovery_end):
            actual = segment[index] == "H"
            for length in range(2, STREAK_MAX_LENGTH + 1):
                start = index - length
                for pattern in {segment[start:index], binary[start:index]}:
                    counts = discovery[pattern]
                    counts[0] += 1
                    counts[1] += actual
        if discovery_end < len(segment):
            prefix = segment[max(0, discovery_end - STREAK_MAX_LENGTH):discovery_end]
            validation_segments.append((prefix, segment[discovery_end:]))
        offset += len(segment)
        recent = segment[-STREAK_MAX_LENGTH:]

    supported = [pattern for pattern, (count, _) in discovery.items() if count >= STREAK_DISCOVERY_MINIMUM]
    patterns = sorted(
        supported, key=lambda pattern: (-streak_discovery_score(*discovery[pattern]), len(pattern), pattern),
    )[:STREAK_CANDIDATE_LIMIT]
    eligible, baseline_hits, counts = streak_test_counts(validation_segments, patterns)
    probabilities = streak_permutation_probabilities(validation_segments, patterns, eligible, baseline_hits, counts)
    binary = recent.translate(STREAK_BINARY)
    candidates = []
    for pattern, (test_count, test_hits), probability in zip(patterns, counts, probabilities):
        discovery_count, discovery_hits = discovery[pattern]
        candidates.append({
            "pattern": pattern,
            "discovery_count": discovery_count,
            "discovery_hits": discovery_hits,
            "test_count": test_count,
            "test_hits": test_hits,
            "adjusted_p": probability,
            "latest_matches": (
                len(recent) == STREAK_MAX_LENGTH
                and (binary if "A" in pattern else recent).endswith(pattern)
            ),
        })
    return {
        "searched": len(supported),
        "test_rounds": eligible,
        "test_baseline_hits": baseline_hits,
        "candidates": candidates,
    }


def apply_streak_forecast(result, rounds, *, fit=None):
    matched = [row for row in discover_streak_patterns(rounds)["candidates"] if row["latest_matches"]]
    if not matched:
        return
    validated = next((row for row in matched if row["adjusted_p"] is not None and row["adjusted_p"] < 0.05), None)
    candidate = validated or matched[0]
    pattern = candidate["pattern"]
    result["streak_pattern"] = pattern
    if validated is None:
        return

    boundary = math.ceil(len(rounds) * 0.7)
    values = [row[2] for row in rounds]
    earlier_baseline = (sum(value > 5 for value in values[:boundary]) + 1) / (boundary + 2)
    earlier_hits = candidate["discovery_hits"]
    earlier_count = candidate["discovery_count"]
    test_hits = candidate["test_hits"]
    test_count = candidate["test_count"]
    prior_weight = 40
    earlier_probability = (earlier_hits + prior_weight * earlier_baseline) / (earlier_count + prior_weight)
    later_rate = test_hits / test_count
    if abs(earlier_probability - later_rate) < abs(earlier_baseline - later_rate):
        baseline = result["over_five_baseline"]
        result["over_five_probability"] = (
            (earlier_hits + test_hits + prior_weight * baseline) / (earlier_count + test_count + prior_weight)
        )
        result["streak_probability_used"] = True
        if fit is not None:
            fit["streak_probability"] = {"pattern": pattern, "hits": earlier_hits + test_hits,
                                         "count": earlier_count + test_count, "strength": prior_weight}

    if result["multiplier_method"] != "Historical median" or test_count < 40:
        return
    before, after = [], []
    offset = 0
    for segment in streak_segments(rounds):
        history = segment.translate(STREAK_BINARY) if "A" in pattern else segment
        for target in streak_targets(history, pattern, STREAK_MAX_LENGTH):
            index = offset + target
            (before if index < boundary else after).append(values[index])
        offset += len(segment)
    earlier_median = round(stats.median(values[:boundary]), 2)
    shift = (stats.median(before) - earlier_median) / 2
    blended = round(earlier_median + shift, 2)
    improvement = bootstrap_interval([abs(value - earlier_median) - abs(value - blended) for value in after])
    if improvement and improvement["lower"] > 0:
        result["estimated_multiplier"] = round(max(1.0, result["estimated_multiplier"] + shift), 2)
        result["multiplier_method"] = "Streak-adjusted median"
        if fit is not None:
            fit["streak_point"] = {"pattern": pattern, "shift": shift}


LOG_CHART_MIN_MATCHES = 40


def log_chart_lift(differences, training_count):
    if not differences:
        return None, False
    mean = stats.mean(differences)
    if mean <= 0 or min(len(differences), training_count) < LOG_CHART_MIN_MATCHES:
        return mean, False
    # The same later sample checks eight shapes at two endpoints.
    interval = bootstrap_interval(differences, draws=1600, tail=0.05 / (2 * len(LOG_CHART_PATTERNS)))
    return mean, bool(interval and interval["lower"] > 0)


@lru_cache(maxsize=4)
def log_chart_report(rounds):
    boundary = math.ceil(len(rounds) * 0.7)
    earlier = {name: [] for name in LOG_CHART_PATTERNS}
    later = {name: [] for name in LOG_CHART_PATTERNS}
    earlier_values, later_values = [], []
    window = []
    previous = None
    for index, (started, crashed, value) in enumerate(rounds):
        if previous is not None and not consecutive_rounds(previous, started):
            window.clear()
        if len(window) == LOG_CHART_WINDOW:
            groups, outcomes = (earlier, earlier_values) if index < boundary else (later, later_values)
            outcomes.append(value)
            for name in log_chart_shapes(window):
                groups[name].append(value)
        window = (window + [value])[-LOG_CHART_WINDOW:]
        previous = crashed

    results = {}
    if earlier_values:
        base_median = stats.median(earlier_values)
        base_probability = (1 + sum(value > 5 for value in earlier_values)) / (len(earlier_values) + 2)
        prior = 40
        for name in LOG_CHART_PATTERNS:
            train, test = earlier[name], later[name]
            train_hits = sum(value > 5 for value in train)
            test_hits = sum(value > 5 for value in test)
            chance = (train_hits + prior * base_probability) / (len(train) + prior)
            scale = math.sqrt(stats.median(train) / base_median) if train else 1.0
            point = round(base_median * scale, 2)
            brier, probability_valid = log_chart_lift(
                [(int(value > 5) - base_probability) ** 2 - (int(value > 5) - chance) ** 2 for value in test],
                len(train),
            )
            mae, multiplier_valid = log_chart_lift(
                [abs(value - base_median) - abs(value - point) for value in test],
                len(train),
            )
            results[name] = {
                "test_matches": len(test), "test_hits": test_hits,
                "brier_lift": brier, "mae_lift": mae,
                "probability_valid": probability_valid, "multiplier_valid": multiplier_valid,
                "hits": train_hits + test_hits, "matches": len(train) + len(test),
                "prior": prior, "scale": scale,
            }
    return {
        "test_rounds": len(later_values),
        "test_hits": sum(value > 5 for value in later_values),
        "shapes": results,
        "latest": log_chart_shapes(window) if len(window) == LOG_CHART_WINDOW else (),
    }


def apply_log_chart_forecast(forecast, report, *, fit=None):
    can_adjust_probability = not forecast["streak_probability_used"]
    can_adjust_multiplier = forecast["multiplier_method"] == "Historical median"
    matches = [(name, report["shapes"].get(name)) for name in report["latest"]]
    if not matches:
        return
    actionable = next(
        ((name, row) for name, row in matches if row and (
            (can_adjust_probability and row["probability_valid"])
            or (can_adjust_multiplier and row["multiplier_valid"])
        )),
        None,
    )
    forecast["log_chart_pattern"] = (actionable or matches[0])[0]
    if actionable is None:
        return
    _, row = actionable
    if can_adjust_probability and row["probability_valid"]:
        forecast["over_five_probability"] = (
            (row["hits"] + row["prior"] * forecast["over_five_baseline"]) / (row["matches"] + row["prior"])
        )
        forecast["log_chart_probability_used"] = True
        if fit is not None:
            fit["chart_probability"] = {"pattern": actionable[0], "hits": row["hits"],
                                         "count": row["matches"], "strength": row["prior"]}
    if can_adjust_multiplier and row["multiplier_valid"]:
        forecast["estimated_multiplier"] = round(max(1.0, forecast["estimated_multiplier"] * row["scale"]), 2)
        forecast["multiplier_method"] = "Log-chart adjusted median"
        if fit is not None:
            fit["chart_point"] = {"pattern": actionable[0], "scale": row["scale"]}
