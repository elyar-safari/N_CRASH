"""Incremental verified round observations and Istanbul-time summaries."""

from bisect import bisect_left, insort
from collections import Counter, OrderedDict, defaultdict
from contextlib import closing
from datetime import datetime, timedelta
from itertools import chain
from math import isfinite, sqrt
from statistics import median

from .feed_rounds import CRASH_RECEIPT, LIVE
from .formula_catalog import replay_comparison
from .formula_forecast import FormulaForecast
from .istanbul import ISTANBUL
from .research import ADAPTIVE_VERSION, CATALOG_VERSION, decode_run
from .research_data import Round, load_rounds, microseconds, utc_text
from .storage import connect


WINDOWS = {"Previous 15 minutes": 900, "Previous 30 minutes": 1800, "Previous hour": 3600,
           "Previous 6 hours": 21600, "Previous 24 hours": 86400, "Previous 7 days": 604800,
           "Previous 30 days": 2592000, "All available data": None}
GROUPS = ("Hour of day", "Minute of hour", "Day of week", "Date", "Time-of-day (15 min)",
          "Previous days", "Previous weeks", "Previous months")
PHASE_KEYS = """
    SELECT DISTINCT m.session_id, 'feed-' || json_extract(p.body, '$.arguments[0].l')
    FROM raw_messages m CROSS JOIN parsed_events p ON p.message_id=m.id
    WHERE m.id>? AND m.id<=? AND m.direction='incoming'
      AND p.protocol='signalr-json' AND p.target IN ('OnStart','OnCrash')
      AND CASE WHEN json_valid(p.body) THEN json_type(p.body,'$.arguments[0].l')='integer' END
"""
ROUND_RECEIPT = f"""
    SELECT r.started,r.crashed,r.multiplier,r.evidence,
           {CRASH_RECEIPT}
    FROM rounds r JOIN capture_sessions s ON s.id=r.session_id
    WHERE r.session_id=? AND r.round_id=? AND s.source='live'
"""


def keys(start):
    local = datetime.fromtimestamp(start // 1_000_000, ISTANBUL)
    day = local.date()
    monday = day - timedelta(days=day.weekday())
    quarter = (local.hour * 60 + local.minute) // 15 * 15
    return (f"{local.hour:02d}:00", f":{local.minute:02d}", local.strftime("%A"),
            day.isoformat(), f"{quarter // 60:02d}:{quarter % 60:02d}",
            day.isoformat(), monday.isoformat(), local.strftime("%Y-%m"))


def distribution(histogram):
    n = sum(histogram.values())
    if not n:
        return {"count": 0}
    ranks = [(n - 1) * q for q in (.25, .5, .75)]
    requested = {rank for x in ranks for rank in (int(x), min(n - 1, int(x) + 1))}
    values = {}
    cursor = 0
    for multiplier, count in sorted(histogram.items()):
        for rank in requested:
            if cursor <= rank < cursor + count:
                values[rank] = multiplier
        cursor += count
    quantiles = [values[int(x)] + (x % 1) * (values[min(n - 1, int(x) + 1)] - values[int(x)]) for x in ranks]
    mean = sum(x * count for x, count in histogram.items()) / n
    hits = sum(count for x, count in histogram.items() if x >= 2)
    p = hits / n
    z2 = 1.95996398454 ** 2
    center = (p + z2 / (2 * n)) / (1 + z2 / n)
    radius = sqrt(z2 * (p * (1 - p) / n + z2 / (4 * n * n))) / (1 + z2 / n)
    return {"count": n, "q25": quantiles[0], "median": quantiles[1], "q75": quantiles[2], "mean": mean,
            "variance": sum((x - mean) ** 2 * count for x, count in histogram.items()) / (n - 1) if n > 1 else None,
            "at_two": p, "ci95": (max(0., center - radius), min(1., center + radius)),
            "below_two": n - hits, "two_to_five": sum(count for x, count in histogram.items() if 2 <= x <= 5),
            "above_five": sum(count for x, count in histogram.items() if x > 5)}


class LiveRounds:
    """Owned by a single background worker. Only SQLite commits are read."""

    def __init__(self, path, *, read_only=False):
        self.path = path
        self.read_only = read_only
        self.rows = {}
        self.order = []
        self.histograms = [defaultdict(Counter) for _ in GROUPS]
        self.all_scores = Counter()
        self.pending = {}
        self.deferred = {}
        self.receipt_offsets = OrderedDict()
        self.conflicts = set()
        self.overlaps = 0
        self.watermark = None
        self.revision = 0
        self.summary_cache = None
        self.distribution_cache = None
        self.formula_forecast = None if read_only else FormulaForecast(path)
        self.adaptive_review = None
        self.adaptive_review_id = None
        self.catalog_id = None
        self.catalog_replay = None

    def remove(self, row):
        self.rows.pop(row.identifier)
        self.order.pop(bisect_left(self.order, (row.start, row.identifier)))
        for groups, key in zip(self.histograms, keys(row.start)):
            histogram = groups[key]
            histogram[row.multiplier] -= 1
            if not histogram[row.multiplier]:
                del histogram[row.multiplier]
            if not histogram:
                del groups[key]
        self.all_scores[row.multiplier] -= 1
        if not self.all_scores[row.multiplier]:
            del self.all_scores[row.multiplier]
        self.revision += 1

    def add(self, row):
        current = self.rows.get(row.identifier)
        if row.identifier in self.conflicts:
            return
        if current:
            if (current.start, current.crash, current.multiplier) != (row.start, row.crash, row.multiplier):
                self.remove(current)
                self.conflicts.add(row.identifier)
                return
            if row.available < current.available:
                self.rows[row.identifier] = row
                self.revision += 1
            return
        index = bisect_left(self.order, (row.start, row.identifier))
        if ((index and self.rows[self.order[index - 1][1]].crash >= row.start)
                or (index < len(self.order) and row.crash >= self.order[index][0])):
            self.overlaps += 1
            return
        self.rows[row.identifier] = row
        insort(self.order, (row.start, row.identifier))
        for groups, key in zip(self.histograms, keys(row.start)):
            groups[key][row.multiplier] += 1
        self.all_scores[row.multiplier] += 1
        self.revision += 1

    def note_offset(self, identifier, crash, received):
        self.receipt_offsets[identifier] = (received - crash) / 1_000_000
        self.receipt_offsets.move_to_end(identifier)
        if len(self.receipt_offsets) > 20:
            self.receipt_offsets.popitem(last=False)

    def synchronize(self, now):
        with closing(connect(self.path, read_only=self.read_only)) as db:
            db.execute("BEGIN")
            end = db.execute("SELECT COALESCE(max(id),0) FROM raw_messages").fetchone()[0]
            if db.execute("PRAGMA user_version").fetchone()[0] >= 14:
                for (identifier,) in db.execute("""SELECT DISTINCT provider_id FROM round_occurrences
                    WHERE quarantined=1"""):
                    if identifier in self.rows:
                        self.remove(self.rows[identifier])
                    self.conflicts.add(identifier)
            if self.watermark is None:
                # Establish the raw mark first. Commits during bootstrap are safely re-read and deduplicated.
                seed, exclusions = load_rounds(self.path, utc_text(now), conflicted=self.conflicts,
                                               read_only=self.read_only)
                for row in seed:
                    self.add(row)
                for row in seed[-20:]:
                    day = db.execute(ROUND_RECEIPT, (row.session, row.identifier)).fetchone()
                    if day and day[4]:
                        self.note_offset(row.identifier, row.crash, microseconds(day[4]))
                self.overlaps += exclusions.get("overlapping_rounds", 0)
                recent = db.execute("""SELECT r.round_id,r.started FROM rounds r JOIN capture_sessions s ON s.id=r.session_id
                   WHERE r.started>=? AND r.multiplier IS NULL AND s.source='live' AND r.round_id GLOB 'feed-[0-9]*'""",
                                    (utc_text(now - 600_000_000),))
                self.pending.update((row[0], microseconds(row[1])) for row in recent)
                first_future = db.execute("SELECT min(id) FROM raw_messages WHERE observed>?", (utc_text(now),)).fetchone()[0]
                self.watermark = end if first_future is None else first_future - 1
            changed = self.deferred
            self.deferred = {}
            changed.update(dict.fromkeys(tuple(row) for row in db.execute(PHASE_KEYS, (self.watermark, end))))
            for session, identifier in changed:
                projected = db.execute(ROUND_RECEIPT, (session, identifier)).fetchone()
                if projected is None or projected[3] != LIVE or not projected[0]:
                    continue
                try:
                    start = microseconds(projected[0])
                    if projected[2] is None:
                        if identifier not in self.rows:
                            self.pending.setdefault(identifier, start)
                        continue
                    crash, receipt, multiplier = microseconds(projected[1]), microseconds(projected[4]), float(projected[2])
                except (TypeError, ValueError, OverflowError):
                    continue
                self.note_offset(identifier, crash, receipt)
                if start <= crash <= now and receipt <= now and isfinite(multiplier) and multiplier >= 1:
                    self.pending.pop(identifier, None)
                    self.add(Round(identifier, start, crash, max(crash, receipt), multiplier, session))
                elif max(crash, receipt) > now:
                    # A clock correction may make this receipt eligible on the next pass.
                    self.deferred[session, identifier] = None
            self.watermark = end
            self.pending = {key: start for key, start in self.pending.items() if now - start < 86_400_000_000}

    def snapshot(self, now, window, grouping, *, known_revision=None, include_groups=False,
                 include_forecasts=False, forecast_active=False):
        self.synchronize(now)
        lower = bisect_left(self.order, (now - window * 1_000_000, "")) if window else 0
        latest = self.rows[self.order[-1][1]] if self.order else None
        group_index = GROUPS.index(grouping)
        current_key = keys(now)[group_index] if group_index >= 5 else None
        cache_key = (self.revision, lower, window, group_index, current_key, include_groups)
        if self.summary_cache is None or cache_key != self.summary_cache[0]:
            total = self.all_scores
            selected = self.histograms[group_index]
            if window:
                total = Counter()
                selected = defaultdict(Counter)
                for start, identifier in self.order[lower:]:
                    value = self.rows[identifier].multiplier
                    total[value] += 1
                    if include_groups:
                        selected[keys(start)[group_index]][value] += 1
            grouped = {}
            if include_groups:
                grouped = {name: distribution(histogram) for name, histogram in sorted(selected.items())
                           if current_key is None or name < current_key}
            self.summary_cache = cache_key, distribution(total), grouped
        last_rows = [self.rows[key] for _, key in self.order[-20:]]
        if self.distribution_cache is None or self.distribution_cache[0] != self.revision:
            recent = [self.rows[key].multiplier for _, key in self.order[-100:]]
            prior = [self.rows[key].multiplier for _, key in self.order[-600:-100]]
            shift = ({"recent_n": len(recent), "prior_n": len(prior), "recent_median": median(recent),
                      "recent_rate": sum(value >= 2. for value in recent) / len(recent),
                      "prior_rate": sum(value >= 2. for value in prior) / len(prior)} if recent and prior else None)
            self.distribution_cache = self.revision, shift
        gaps = sum(a.session == b.session and b.start - a.crash > 120_000_000 for a, b in zip(last_rows, last_rows[1:]))
        overdue = sum(now - start > 120_000_000 for start in self.pending.values())
        forecast = (self.formula_forecast.snapshot(self.rows, self.order, self.revision, now, active=forecast_active)
                    if include_forecasts and self.formula_forecast is not None else None)
        if forecast is not None:
            self.refresh_adaptive_review()
            forecast["formula_replay"] = self.refresh_catalog_replay()
        return {"revision": self.revision, "latest": latest, "total": len(self.rows), "formula_forecast": forecast,
                "adaptive_review": self.adaptive_review,
                "summary": self.summary_cache[1], "groups": self.summary_cache[2],
                "distribution_shift": self.distribution_cache[1],
                "overdue": overdue, "gaps": gaps, "overlaps": self.overlaps,
                "future_dated": len(self.deferred),
                "clock_or_latency": median(self.receipt_offsets.values()) if self.receipt_offsets else None,
                "comparison": tuple((utc_text(self.rows[key].start), utc_text(self.rows[key].crash),
                                     self.rows[key].multiplier) for _, key in self.order)
                if known_revision is not None and known_revision != self.revision else None}

    def refresh_adaptive_review(self):
        with closing(connect(self.path)) as db:
            key = db.execute("SELECT id FROM research_runs WHERE model_version=? ORDER BY rowid DESC LIMIT 1",
                             (ADAPTIVE_VERSION,)).fetchone()
            identifier = key["id"] if key else None
            if identifier == self.adaptive_review_id:
                return
            latest = decode_run(db.execute("SELECT * FROM research_runs WHERE id=?", (identifier,)).fetchone())
            self.adaptive_review = ({"message": latest["message"], "created": latest["created"]} if latest else None)
            self.adaptive_review_id = identifier

    def refresh_catalog_replay(self):
        with closing(connect(self.path)) as db:
            keys = db.execute("SELECT id FROM research_runs WHERE model_version=? ORDER BY rowid DESC",
                              (CATALOG_VERSION,))
            first = keys.fetchone()
            identifier = first["id"] if first else None
            if identifier != self.catalog_id:
                self.catalog_replay = None
                for key in chain((first,), keys) if first else ():
                    row = db.execute("SELECT * FROM research_runs WHERE id=?", (key["id"],)).fetchone()
                    try:
                        record = decode_run(row)
                    except ValueError:
                        continue
                    if record and record.get("status") == "completed":
                        self.catalog_replay = replay_comparison(record)
                        break
                self.catalog_id = identifier
        return self.catalog_replay
