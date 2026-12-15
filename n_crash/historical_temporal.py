"""Retrospective comparisons of completed rounds on a fingerprinted read snapshot."""

from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import date, time
from hashlib import sha256
import json
from statistics import fmean, median, quantiles

from .datasets import research_cutoff
from .feed_rounds import MATCHING_CRASH_RECEIPTS, STAGE_RECEIPT, server_time
from .istanbul import istanbul
from .leakage import canonical
from .research_control import check_cancelled
from .research_data import Round, microseconds, receipt_instant, select_rounds, utc_text
from .storage import connect


VERSION = "historical-temporal-1"
CLOCKS = ("announcement", "start", "completion", "receipt")
GROUPS = ("all", "clock", "second", "minute", "hour", "weekday", "day_of_month", "week", "month")


@dataclass(frozen=True, slots=True)
class Observation:
    round: Round
    announcement: int | None
    stage_message: int | None
    receipt: int
    receipt_message: int
    receipt_ordinal: int
    previous_multiplier: float | None

    @property
    def key(self):
        return self.round.session, self.round.identifier

    def clock(self, name):
        if name == "start":
            return self.round.start
        if name == "completion":
            return self.round.crash
        return getattr(self, name)


@dataclass(frozen=True, slots=True)
class Timeline:
    cutoff: str
    input_sha256: str
    observations: tuple[Observation, ...]
    missing: tuple[tuple[str, int], ...]
    rejected: tuple[tuple[str, int], ...]


def source_receipt(db, row, limit):
    # The matching receipt policy is shared with development datasets.
    identity = db.execute(f"""WITH r(session_id,round_id,multiplier) AS (VALUES (?,?,?))
        SELECT (SELECT json_array(m.id,p.ordinal,m.observed) {MATCHING_CRASH_RECEIPTS} AND receipt_instant(m.observed) < ?
                ORDER BY receipt_instant(m.observed), m.id, p.ordinal LIMIT 1) FROM r""",
                          (row.session, row.identifier, row.multiplier, limit)).fetchone()[0]
    if identity is None:
        raise RuntimeError("A qualified round has no linked completion receipt in the read snapshot.")
    return json.loads(identity)


def announcement_receipt(db, row, limit):
    stage = db.execute(f"""SELECT s.server_time,s.observed,s.message_id FROM round_stages s
        WHERE s.session_id=? AND s.round_id=? AND {STAGE_RECEIPT}""", (row.session, row.identifier)).fetchone()
    if stage is None:
        return None, None, None
    sent, seen = receipt_instant(stage[0]), receipt_instant(stage[1])
    if sent is None or seen is None or sent > row.start or sent > seen or seen >= limit:
        return None, None, None
    # A frame link alone cannot attest the projected provider timestamp.
    records = db.execute("""SELECT CASE WHEN json_valid(body) THEN json_extract(body,'$.arguments[0].ts') END
        FROM parsed_events WHERE message_id=? AND protocol='signalr-json' AND target='OnStage'
        AND CASE WHEN json_valid(body) THEN 'feed-' || json_extract(body,'$.arguments[0].l') = ? END""",
                         (stage[2], row.identifier))
    if any(receipt_instant(server_time(record[0])) == sent for record in records):
        return sent, stage[2], seen
    return None, None, None


def announcement(db, row, limit):
    sent, message, _ = announcement_receipt(db, row, limit)
    return sent, message


def load_timeline(path, cutoff=None, *, cancel=None):
    cutoff = research_cutoff(cutoff)
    limit = microseconds(cutoff)
    missing = Counter({key: 0 for key in CLOCKS})
    digest = sha256((VERSION + "\n" + cutoff + "\n").encode())
    observations = []
    with closing(connect(path, read_only=True)) as db:
        db.execute("BEGIN")
        rounds, rejected = select_rounds(db, cutoff, cutoff_exclusive=True)
        stage_table = db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='round_stages'").fetchone()
        for index, row in enumerate(rounds):
            if index % 256 == 0:
                check_cancelled(cancel)
            message, ordinal, received = source_receipt(db, row, limit)
            announced, stage_message = announcement(db, row, limit) if stage_table else (None, None)
            missing["announcement"] += announced is None
            previous = rounds[index - 1] if index and rounds[index - 1].session == row.session else None
            item = Observation(row, announced, stage_message, microseconds(received), message, ordinal,
                               previous.multiplier if previous else None)
            observations.append(item)
            digest.update((canonical(asdict(item)) + "\n").encode())
    check_cancelled(cancel)
    return Timeline(cutoff, digest.hexdigest(), tuple(observations), tuple(missing.items()), tuple(sorted(rejected.items())))


def clock_us(value):
    return ((value.hour * 60 + value.minute) * 60 + value.second) * 1_000_000 + value.microsecond


@dataclass(frozen=True, slots=True)
class Match:
    timestamp: str = "start"
    group: str = "all"
    reference_time: time = time(6)
    reference_date: date = date(2026, 11, 22)
    tolerance_seconds: int = 0
    nearest: bool = False
    start_date: date | None = None
    end_date: date | None = None
    dates: tuple[date, ...] = ()
    time_range: tuple[time, time] | None = None


def group_key(value, grouping):
    if grouping == "second":
        return value.hour, value.minute, value.second
    if grouping == "minute":
        return value.hour, value.minute
    if grouping == "hour":
        return value.hour
    if grouping == "weekday":
        return value.weekday()
    if grouping == "day_of_month":
        return value.day
    if grouping == "week":
        return value.isocalendar()[:2]
    return value.year, value.month


def match_rounds(timeline, settings, *, cancel=None):
    """Match individual local observations; nearest ties prefer earlier UTC then capture identity."""
    from datetime import datetime

    if settings.timestamp not in CLOCKS or settings.group not in GROUPS:
        raise ValueError("Choose an available timestamp and grouping.")
    if not 0 <= settings.tolerance_seconds <= 86_399 or (settings.nearest and settings.group != "clock"):
        raise ValueError("Nearest matching requires a clock reference and an in-day tolerance.")
    if settings.start_date and settings.end_date and settings.start_date > settings.end_date:
        raise ValueError("The first comparison date must precede the last date.")
    times = (settings.reference_time, *(settings.time_range or ()))
    if any(value.tzinfo is not None for value in times):
        raise ValueError("Enter Istanbul wall times without an offset.")
    reference = datetime.combine(settings.reference_date, settings.reference_time)
    selected_dates = set(settings.dates)
    results, nearest = [], {}
    for index, item in enumerate(timeline.observations):
        if index % 512 == 0:
            check_cancelled(cancel)
        measured = item.clock(settings.timestamp)
        if measured is None:
            continue
        local = istanbul(utc_text(measured))
        on_date = local.date()
        if ((settings.start_date and on_date < settings.start_date) or (settings.end_date and on_date > settings.end_date)
            or (selected_dates and on_date not in selected_dates)):
            continue
        wall = clock_us(local)
        if settings.time_range is not None:
            start, end = map(clock_us, settings.time_range)
            in_range = start <= wall <= end if start <= end else wall >= start or wall <= end
            if not in_range:
                continue
        delta = None
        if settings.group == "clock":
            delta = wall - clock_us(reference)
            if abs(delta) > settings.tolerance_seconds * 1_000_000:
                continue
        elif settings.group != "all" and group_key(local, settings.group) != group_key(reference, settings.group):
            continue
        if settings.nearest:
            priority = (abs(delta), measured, item.key)
            if on_date not in nearest or priority < nearest[on_date][0]:
                nearest[on_date] = priority, item, delta
        else:
            results.append((measured, item, delta))
    if settings.nearest:
        results = [(priority[1], item, delta) for priority, item, delta in nearest.values()]
    check_cancelled(cancel)
    return [render_row(item, settings.timestamp, measured, delta) for measured, item, delta in
            sorted(results, key=lambda row: (row[0], row[1].key))]


def render_row(item, timestamp, measured, delta=None):
    row = item.round
    utc = utc_text(measured)
    local = istanbul(utc)
    return {"date": local.date().isoformat(), "weekday": local.strftime("%A"), "istanbul_time": local.isoformat(),
            "utc_timestamp": utc, "started": utc_text(row.start), "timestamp_type": timestamp,
            "session_id": row.session, "round_id": row.identifier,
            "multiplier": row.multiplier, "previous_multiplier": item.previous_multiplier,
            "duration_seconds": (row.crash - row.start) / 1_000_000, "delta_seconds": delta / 1_000_000 if delta is not None else None,
            "bet_count": None, "total_bet_amount": None, "average_bet_amount": None, "currency": None,
            "betting_distribution": None, "data_quality": "receipt-qualified outcome",
            "complete_timestamps": item.announcement is not None, "completion_receipt_message": item.receipt_message,
            "completion_receipt_ordinal": item.receipt_ordinal, "announcement_message": item.stage_message}


def align_sequences(timeline, references, length, direction):
    if not 1 <= length <= 2000 or direction not in ("before", "after", "both"):
        raise ValueError("Choose a sequence length from 1 to 2,000 and a direction.")
    by_key = {item.key: item for item in timeline.observations}
    references = tuple(dict.fromkeys(references))
    if not 1 <= len(references) <= 8 or any(key not in by_key for key in references):
        raise ValueError("Select one to eight reference rounds from the loaded timeline.")
    start = -length if direction != "after" else 0
    stop = length if direction != "before" else 0
    aligned = []
    for session, identifier in references:
        number = int(identifier.removeprefix("feed-"))
        reference_start = by_key[session, identifier].round.start
        for pos in range(start, stop + 1):
            expected = f"feed-{number + pos}"
            item = by_key.get((session, expected))
            previous = by_key.get((session, f"feed-{number + pos - 1}"))
            if item is not None and pos and (item.round.start - reference_start) * pos <= 0:
                item = None
            data = render_row(item, "start", item.round.start) if item is not None else {}
            aligned.append({**data, "reference_session": session, "reference_round": identifier, "position": pos,
                            "expected_round_id": expected if number + pos > 0 else None,
                            "missing": item is None, "interval_seconds": (item.round.start - previous.round.start) / 1_000_000
                            if item is not None and previous is not None and item.round.start > previous.round.start else None})
    return aligned


def heatmap(rows, grouping, interval_minutes, measurement):
    if grouping not in ("date", "weekday", "week", "month") or not 1 <= interval_minutes <= 1440:
        raise ValueError("Choose a calendar grouping and a minute interval.")
    statistics = {"count": len, "single": lambda values: values[0] if len(values) == 1 else None,
                  "median": median, "mean": fmean, "p90": lambda items: quantiles(items, n=10, method="inclusive")[8]
                  if len(items) > 1 else items[0]}
    if measurement not in (*statistics, "coverage", "formula_mae"):
        raise ValueError("Choose a measurement supported by the loaded round evidence.")
    cells = defaultdict(list)
    for row in rows:
        local = istanbul(row["istanbul_time"])
        date_key = {"date": row["date"], "weekday": f"{local.isoweekday()} {row['weekday']}",
                    "week": f"{local.isocalendar().year}-W{local.isocalendar().week:02d}",
                    "month": f"{local:%Y-%m}"}[grouping]
        cells[date_key, (local.hour * 60 + local.minute) // interval_minutes].append(row)
    result = {}
    for key, underlying in cells.items():
        if measurement == "formula_mae":
            errors = [row["absolute_error"] for row in underlying if row.get("absolute_error") is not None]
            value = fmean(errors) if errors else None
            result[key] = {"value": value, "count": len(underlying), "scored": len(errors), "rows": underlying}
        else:
            value = (sum(row["complete_timestamps"] for row in underlying) / len(underlying) if measurement == "coverage"
                     else statistics[measurement]([row["multiplier"] for row in underlying]))
            result[key] = {"value": value, "count": len(underlying), "rows": underlying}
    return result
