from collections import Counter, deque
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from heapq import heappop, heappush
import hashlib
import math
from statistics import mean, median, pstdev

from .feed_rounds import CRASH_RECEIPT, LIVE, MATCHING_CRASH_RECEIPTS
from .istanbul import ISTANBUL
from .leakage import canonical
from .research_control import check_cancelled
from .storage import connect, utc


EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
FEATURES = {
    "lag_1": "Most recent available multiplier on the log scale",
    "lag_2": "Second-most-recent available log multiplier",
    "lag_3": "Third-most-recent available log multiplier",
    "mean_8": "Mean of up to eight preceding log multipliers",
    "median_8": "Median of up to eight preceding log multipliers",
    "std_8": "Standard deviation of up to eight preceding log multipliers",
    "quantile_75": "75th percentile of up to eight preceding log multipliers",
    "rate_5x": "Share of up to 32 completed rounds strictly above 5×",
    "entropy_8": "Binary threshold entropy of up to eight preceding rounds",
    "gap_seconds": "Seconds since the last available round result, capped at 60",
    "recent_count": "Number of available recent observations, capped at 32",
    "hour_sin": "Sine of Istanbul time of day at the cutoff",
    "hour_cos": "Cosine of Istanbul time of day at the cutoff",
    "weekday_sin": "Sine of Istanbul weekday at the cutoff",
    "weekday_cos": "Cosine of Istanbul weekday at the cutoff",
}


@dataclass(frozen=True, slots=True)
class Round:
    identifier: str
    start: int
    crash: int
    available: int
    multiplier: float
    session: int = 0


def microseconds(timestamp):
    parsed = datetime.fromisoformat(timestamp)
    if parsed.tzinfo is None:
        raise ValueError("Missing UTC offset")
    delta = parsed - EPOCH
    return (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds


def utc_text(value):
    return (EPOCH + timedelta(microseconds=value)).isoformat(timespec="microseconds")


def receipt_instant(value):
    try:
        return microseconds(value)
    except (ValueError, TypeError, OverflowError):
        return None


def load_rounds(path, cutoff=None, *, recorded_session=None, since=None, conflicted=None, read_only=True,
                cutoff_exclusive=False):
    with closing(connect(path, read_only=read_only)) as db:
        return select_rounds(db, cutoff, recorded_session=recorded_session, since=since, conflicted=conflicted,
                             cutoff_exclusive=cutoff_exclusive)


def select_rounds(db, cutoff=None, *, recorded_session=None, since=None, conflicted=None, cutoff_exclusive=False,
                  on_receipt=None, cancel=None):
    cutoff = cutoff or utc()
    cutoff_us = microseconds(cutoff)
    last_eligible_us = cutoff_us - int(cutoff_exclusive)
    # Historical receipt timestamps can have offsets and different fractional widths.
    # Use a conservative SQL boundary for V4 and check the exact instant below.
    day = 86_400_000_000 if cutoff_exclusive else 0
    upper_bound = utc_text(cutoff_us + day)
    since_us = microseconds(since) if since else None
    lower_bound = utc_text(since_us - since_us % 1_000_000 - day)[:19] if since else ""
    if recorded_session is None:
        receipt = CRASH_RECEIPT
        if cutoff_exclusive:
            db.create_function("receipt_instant", 1, receipt_instant, deterministic=True)
            receipt = f"(SELECT min(receipt_instant(m.observed)) {MATCHING_CRASH_RECEIPTS})"
        # The Time Research snapshot only reads start/crash values in its approved development scope.
        protected = ("AND receipt_instant(r.started)<? AND receipt_instant(r.crashed)<?"
                     if on_receipt is not None and cutoff_exclusive else "")
        limits = (cutoff_us, cutoff_us) if protected else ()
        rows = db.execute(
            f"""SELECT r.round_id,r.session_id,r.started,r.crashed,r.multiplier,
                       {receipt} AS received
               FROM rounds r JOIN capture_sessions s ON s.id=r.session_id
               WHERE s.source='live' AND r.evidence=? AND r.round_id GLOB 'feed-[0-9]*'
                 AND r.started>=? AND r.started<=? AND r.multiplier IS NOT NULL {protected}
               ORDER BY r.started,r.session_id""",
            (LIVE, lower_bound, upper_bound, *limits),
        )
    else:
        rows = db.execute(
            """SELECT r.round_id,r.session_id,r.started,r.crashed,r.multiplier,r.crashed AS received
               FROM rounds r JOIN capture_sessions s ON s.id=r.session_id
               WHERE s.source='recorded' AND s.id=? AND r.started>=? AND r.started<=?
               ORDER BY r.started,r.session_id""", (recorded_session, lower_bound, upper_bound),
        )
    selected, conflicts = {}, set()
    rounds = []
    rejected = Counter()
    for index, (identifier, session, started, crashed, multiplier, received) in enumerate(rows):
        if index % 256 == 0:
            check_cancelled(cancel)
        try:
            start, crash = microseconds(started), microseconds(crashed)
            receipt_us = received if cutoff_exclusive and recorded_session is None else microseconds(received)
            available = max(crash, receipt_us)
            multiplier = float(multiplier)
        except (ValueError, TypeError, OverflowError):
            rejected["missing_or_invalid_observation"] += 1
            continue
        if since_us is not None and start < since_us:
            continue
        if not start <= crash <= available <= last_eligible_us or multiplier < 1 or not math.isfinite(multiplier):
            rejected["invalid_or_after_cutoff"] += 1
            continue
        row = Round(identifier, start, crash, available, multiplier, session)
        if on_receipt is not None:
            on_receipt(row, receipt_us)
        if recorded_session is not None:
            if rounds and rounds[-1].crash >= row.start:
                rejected["overlapping_rounds"] += 1
            else:
                rounds.append(row)
            continue
        if previous := selected.get(identifier):
            if (previous.start, previous.crash, previous.multiplier) != (start, crash, multiplier):
                conflicts.add(identifier)
            else:
                rejected["duplicate_observations"] += 1
                if available < previous.available:
                    selected[identifier] = row
        else:
            selected[identifier] = row
    rejected["conflicting_round_ids"] = len(conflicts)
    if conflicted is not None:
        conflicted.update(conflicts)
    for row in sorted(selected.values(), key=lambda item: item.start):
        if row.identifier in conflicts:
            continue
        if rounds and rounds[-1].crash >= row.start:
            rejected["overlapping_rounds"] += 1
            continue
        rounds.append(row)
    return rounds, dict(rejected)


def fingerprint(rounds):
    digest = hashlib.sha256()
    for row in rounds:
        digest.update(canonical([row.identifier, row.start, row.crash, row.available, row.multiplier, row.session]).encode())
        digest.update(b"\n")
    return digest.hexdigest()


def fit_partition(rounds, training, scoring):
    """Identify the exact fitting and scoring rows and their chronological limits."""
    return {
        "training_sha256": fingerprint(rounds[index] for index in training),
        "training_count": len(training),
        "latest_training_receipt_us": max(rounds[index].available for index in training),
        "scoring_sha256": fingerprint(rounds[index] for index in scoring),
        "scoring_count": len(scoring),
        "first_scoring_cutoff_us": min(rounds[index].start for index in scoring),
    }


def write_features(target, start, available, threshold):
    local = datetime.fromtimestamp(start // 1_000_000, ISTANBUL)
    hour_angle = 2 * math.pi * (local.hour * 3600 + local.minute * 60 + local.second) / 86400
    weekday_angle = 2 * math.pi * local.weekday() / 7
    target[10:] = [len(available), math.sin(hour_angle), math.cos(hour_angle),
                   math.sin(weekday_angle), math.cos(weekday_angle)]
    if available:
        values = [math.log(prior.multiplier) for prior in available[-8:]]
        lags = values[-3:][::-1]
        target[:len(lags)] = lags
        ordered = sorted(values)
        position = (len(values) - 1) * .75
        low, high = ordered[math.floor(position)], ordered[math.ceil(position)]
        quantile = low + (high - low) * (position % 1)
        positive = sum(prior.multiplier >= threshold for prior in available[-8:]) / len(values)
        entropy = -sum(p * math.log2(p) for p in (positive, 1 - positive) if p)
        target[3:10] = [
            mean(values), median(values), pstdev(values), quantile,
            sum(prior.multiplier > 5 for prior in available) / len(available),
            entropy, (start - available[-1].available) / 1_000_000,
        ]


def released_history(rounds):
    """Yield each round and the eligible same-session observations at its start."""
    latest = deque(maxlen=32)
    cursor = 0
    pending = []

    for index, row in enumerate(rounds):
        while cursor < index:
            heappush(pending, (rounds[cursor].available, cursor))
            cursor += 1
        while pending and pending[0][0] < row.start:
            _, prior = heappop(pending)
            latest.append(rounds[prior])
        yield row, [prior for prior in latest if prior.session == row.session and row.start - prior.available <= 60_000_000]


def make_features(rounds, threshold):
    import numpy as np

    matrix = np.full((len(rounds), len(FEATURES)), np.nan, dtype=np.float32)
    feature_times = [None] * len(rounds)
    for index, (row, available) in enumerate(released_history(rounds)):
        write_features(matrix[index], row.start, available, threshold)
        if available:
            feature_times[index] = available[-1].available
    return matrix, feature_times


def split_indices(rounds):
    count = len(rounds)
    edges = (0, int(.55 * count), int(.70 * count), int(.82 * count), count)
    splits = {}
    purged = {}
    for name, start, stop in zip(("train", "validation", "calibration", "holdout"), edges, edges[1:]):
        boundary = rounds[stop].start if stop < count else None
        indices = [index for index in range(start, stop) if boundary is None or rounds[index].available < boundary]
        splits[name] = indices
        purged[name] = stop - start - len(indices)
    return splits, purged
