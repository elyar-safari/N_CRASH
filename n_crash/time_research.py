"""Read-only time research on completed rounds inside the development boundary."""

from collections import Counter, defaultdict, OrderedDict
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from itertools import combinations
from math import isfinite, log
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

import numpy as np

from .datasets import DEVELOPMENT_END
from .feed_rounds import LIVE
from .historical_regimes import MIN_COVERAGE, MIN_PAIRS, collection, ks_distance, matched_blocks, permutation
from .research_control import check_cancelled
from .research_data import EPOCH, fingerprint, microseconds, receipt_instant, select_rounds, utc_text
from .research_statistics import adjusted_pvalues, autocorrelations
from .storage import connect
from .temporal_diagnostics import structural_breaks, wilson


INTERVALS = (1, 5, 10, 15, 30, 60)
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
THRESHOLDS = (1.5, 2, 3, 5, 10, 20)
RATE_KEYS = tuple(f">{limit:g}×" for limit in THRESHOLDS) + ("<1.2×",)
PERIODS = (("00:00–05:59", 0, 359), ("06:00–11:59", 360, 719),
           ("12:00–17:59", 720, 1079), ("18:00–23:59", 1080, 1439))
DIMENSIONS = {
    "hour": "Hour of day", "minute": "Minute of hour", "date": "Selected dates", "period": "Time periods",
    "weekday": "Day of week", "weekend": "Weekdays and weekends",
    "weekday_hour": "Weekday × hour", "week_weekday": "Week × weekday",
    "week": "Week", "month": "Month", "date_hour": "Date × hour",
    "clock": "Clock interval", "date_clock": "Date × clock interval", "timeline": "Chronological intervals",
}
DESC_LIMITS = ("Rates describe observed rounds. Capture completeness and the number of independent observations are "
               "unknown. Wilson intervals use an independent-round reference and can understate uncertainty. "
               "Zero occupied minutes give no evidence about the number of missing rounds. "
               "Retrospective results do not establish next-round predictability.")
STOP = microseconds(DEVELOPMENT_END)
MINUTE = 60_000_000
BLOCK_SIZE = 8
DRAWS = 199
SEED = 42157


def local_time(instant, zone):
    return (EPOCH + timedelta(microseconds=instant)).astimezone(zone)


def clock(minute):
    return f"{minute // 60:02d}:{minute % 60:02d}"


def minute_of(local):
    return local.hour * 60 + local.minute


def clock_contains(minute, start, end):
    return start <= minute <= end if start <= end else minute >= start or minute <= end

def rate_keys(thresholds):
    return tuple(f">{limit:.12g}×" for limit in thresholds) + ("<1.2×",)


def validate_thresholds(thresholds):
    if (not 1 <= len(thresholds) <= 16 or any(not isinstance(v, (int, float)) or not isfinite(v) or not 1 < v <= 10_000_000
                                           for v in thresholds)
            or len(set(rate_keys(thresholds))) != len(thresholds) + 1):
        raise ValueError("Enter 1–16 distinct, finite multiplier thresholds above 1×.")


@dataclass(frozen=True)
class Filters:
    first: date
    last: date
    start: int = 0
    end: int = 1439
    zone: str = "Europe/Istanbul"
    interval: int = 60
    weekday: int = -1
    hour: int = -1
    minimum: int = 30
    dates: tuple = ()
    periods: tuple = PERIODS
    hours: tuple = ()
    minute_marks: tuple = ()
    thresholds: tuple = THRESHOLDS

    def __post_init__(self):
        if self.first > self.last:
            raise ValueError("Choose an end date on or after the start date.")
        if self.interval not in INTERVALS or self.weekday not in range(-1, 7) or self.hour not in range(-1, 24):
            raise ValueError("Choose a supported interval, weekday and hour.")
        if self.minimum < 1 or not (0 <= self.start < 1440 and 0 <= self.end < 1440):
            raise ValueError("Use valid clock times and a positive observation minimum.")
        if len({name for name, _, _ in self.periods}) != len(self.periods):
            raise ValueError("Time period names must be unique.")
        if any(not name or not 0 <= start <= 1439 or not 0 <= end <= 1439 for name, start, end in self.periods):
            raise ValueError("Each time period needs a name and valid start and end times.")
        if any(type(value) is not int or not 0 <= value < 24 for value in self.hours):
            raise ValueError("Choose hours from 0 to 23.")
        if any(type(value) is not int or not 0 <= value < 60 for value in self.minute_marks):
            raise ValueError("Choose minute marks from 0 to 59.")
        validate_thresholds(self.thresholds)
        ZoneInfo(self.zone)

    def includes(self, local):
        day = local.date()
        return (self.first <= day <= self.last and (not self.dates or day in self.dates)
                and self.weekday in (-1, local.weekday()) and self.hour in (-1, local.hour)
                and (not self.hours or local.hour in self.hours)
                and (not self.minute_marks or local.minute in self.minute_marks)
                and clock_contains(minute_of(local), self.start, self.end))

    def keys(self, local, instant, *, timeline=True):
        day = local.date()
        weekday = local.weekday()
        week = (day - timedelta(days=weekday)).isoformat()
        minute = minute_of(local)
        slot = clock(minute // self.interval * self.interval)
        keys = [("hour", clock(local.hour * 60)), ("minute", f"{local.minute:02d}"),
                ("date", day.isoformat()),
                ("weekday", WEEKDAYS[weekday]), ("weekend", "Weekend" if weekday >= 5 else "Weekdays"),
                ("weekday_hour", f"{WEEKDAYS[weekday]} {clock(local.hour * 60)}"),
                ("week_weekday", f"{week} · {WEEKDAYS[weekday]}"),
                ("week", week), ("month", day.strftime("%Y-%m")),
                ("date_hour", f"{day} {clock(local.hour * 60)}"),
                ("clock", slot), ("date_clock", f"{day} {slot}")]
        keys.extend(("period", name) for name, start, end in self.periods if clock_contains(minute, start, end))
        if timeline:
            # Include an offset so repeated civil times at a fall-back transition stay distinct.
            floor = instant // MINUTE - minute % self.interval
            keys.append(("timeline", local_time(floor * MINUTE, local.tzinfo).isoformat(timespec="minutes")))
        return keys


def statistics(values, minimum, *, uncertainty=True, thresholds=THRESHOLDS):
    n = len(values)
    result = {"valid": n, "below_minimum": n < minimum, "rates": {}, "distribution": []}
    if not n:
        return result
    array = np.asarray(values, dtype=float)
    unique, frequencies = np.unique(array, return_counts=True)
    result.update(low=float(unique[0]), high=float(unique[-1]), median=float(np.median(array)),
                  quantiles=np.quantile(array, [.1, .25, .5, .75, .9, .99]).tolist(),
                  distribution=[[float(value), int(count)] for value, count in zip(unique, frequencies)])
    counts = [int(np.count_nonzero(array > limit)) for limit in thresholds]
    counts.append(int(np.count_nonzero(array < 1.2)))
    for key, hits in zip(rate_keys(thresholds), counts, strict=True):
        result["rates"][key] = {"count": hits, "rate": hits / n}
        if uncertainty:
            result["rates"][key]["wilson_95_iid_reference"] = wilson(hits, n)
    return result


def candidates(db, cancel):
    """Count date-assignable completed records before canonical observation qualification."""
    lower, ceiling = "", utc_text(STOP + 86_400_000_000)
    cursor = db.execute(
        """SELECT r.started, r.crashed FROM rounds r JOIN capture_sessions s ON s.id=r.session_id
           WHERE s.source='live' AND r.evidence=? AND r.round_id GLOB 'feed-[0-9]*'
           AND r.started>=? AND r.started<? AND r.multiplier IS NOT NULL AND r.crashed IS NOT NULL
           AND receipt_instant(r.started)<? AND receipt_instant(r.crashed)<? ORDER BY r.started""",
        (LIVE, lower, ceiling, STOP, STOP))
    counts = Counter()
    for index, (started, _) in enumerate(cursor):
        if index % 256 == 0:
            check_cancelled(cancel)
        counts[microseconds(started)] += 1
    return counts


def no_capture_ranges(minutes, observed, zone):
    ranges = []
    first = None
    for minute in minutes:
        if first is not None and (minute != last + 1 or minute in observed):
            ranges.append((first, last + 1))
            first = None
        if minute not in observed:
            if first is None:
                first = minute
            last = minute
    if first is not None:
        ranges.append((first, last + 1))
    return [{"start": local_time(a * MINUTE, zone).isoformat(timespec="minutes"),
             "end_exclusive": local_time(b * MINUTE, zone).isoformat(timespec="minutes"),
             "minutes": b - a} for a, b in ranges]


def compare(groups, summaries, minimum, cancel):
    references = []
    for dimension in ("date", "period", "weekday", "weekend", "weekday_hour", "week_weekday", "clock"):
        by_family = defaultdict(list)
        for key, rows in groups.items():
            if key[0] != dimension or not rows:
                continue
            name = key[1]
            family = (name.rsplit(" ", 1)[-1] if dimension == "weekday_hour"
                      else name.split(" · ")[-1] if dimension == "week_weekday" else dimension)
            by_family[family].append((name, rows))
        for windows in by_family.values():
            pairs_to_compare = (combinations(windows, 2) if dimension == "period"
                                else ((windows[0], other) for other in windows[1:]))
            for (left_name, left), (right_name, right) in pairs_to_compare:
                left_values = np.asarray([row.multiplier for row in left])
                left_segments, _ = collection(left)
                left_ids = {row.identifier for row in left}
                check_cancelled(cancel)
                right_values = np.asarray([row.multiplier for row in right])
                overlap = sum(row.identifier in left_ids for row in right)
                result = {"dimension": dimension, "reference": left_name, "comparison": right_name,
                          "n_reference": len(left), "n_comparison": len(right), "overlap": overlap,
                          "ks_distance": ks_distance(left_values, right_values),
                          "rate_differences": {key: summaries[dimension][right_name]["rates"][key]["rate"]
                                               - summaries[dimension][left_name]["rates"][key]["rate"]
                                               for key in summaries[dimension][right_name]["rates"]}}
                result["rate_differences"].setdefault(">2×", float(np.mean(right_values > 2) - np.mean(left_values > 2)))
                if overlap:
                    result["unavailable"] = "Windows share observations."
                elif min(len(left), len(right)) < minimum:
                    result["unavailable"] = "Observation count is below the selected minimum."
                else:
                    right_segments, _ = collection(right)
                    pairs = matched_blocks(left_segments, right_segments, BLOCK_SIZE)
                    coverage = min(len(pairs) * BLOCK_SIZE / len(left), len(pairs) * BLOCK_SIZE / len(right))
                    result.update(matched_blocks=len(pairs), matched_fraction=coverage)
                    if len(pairs) < MIN_PAIRS or coverage < MIN_COVERAGE:
                        result["unavailable"] = "Insufficient continuous matched blocks within shared capture sessions."
                    else:
                        a, b = (np.asarray([[row.multiplier for row in pair[side]] for pair in pairs]) for side in (0, 1))
                        result["conditional_inference"] = permutation(a, b, 2, DRAWS, SEED,
                                                                     lambda: check_cancelled(cancel))
                references.append(result)
    raw = {(index, key): value["p"] for index, result in enumerate(references)
           for key, value in result.get("conditional_inference", {}).items()}
    for (index, key), adjusted in adjusted_pvalues(raw).items():
        references[index]["conditional_inference"][key]["holm_p"] = adjusted
    return references


def weekday_hour_interactions(groups):
    """Describe four-cell rate contrasts on observed support."""
    eligible = {tuple(name.split()): item for name, item in groups.items() if not item["below_minimum"] and ">2×" in item["rates"]}
    result = {}
    hours = sorted({hour for _, hour in eligible})
    for (weekday, hour), target in eligible.items():
        reference = next(
            ((day, clock_time) for day in WEEKDAYS if day != weekday for clock_time in hours
             if clock_time != hour and all(key in eligible for key in
                                            ((day, hour), (weekday, clock_time), (day, clock_time)))),
            None)
        if reference is None:
            continue
        day, clock_time = reference
        cells = (target, eligible[day, hour], eligible[weekday, clock_time], eligible[reference])
        a, b, c, d = (cell["rates"][">2×"]["rate"] for cell in cells)
        result[f"{weekday} {hour}"] = {"reference_weekday": day, "reference_hour": clock_time,
                                        "counts": [cell["valid"] for cell in cells],
                                        "difference_in_differences": (a - b) - (c - d)}
    return result


def patterns(bins, segment_keys, interval, zone, cancel):
    rolling = []
    timeline_groups = {instant: rows for instant, rows in bins.items()}
    for index, (instant, rows) in enumerate(sorted(timeline_groups.items())):
        if index % 64 == 0:
            check_cancelled(cancel)
        width = max(1, 60 // interval)
        end = instant + interval
        sample = [row for slot in range(end - width * interval, end, interval)
                  for row in timeline_groups.get(slot, ()) if end - width * interval <= row.start // MINUTE < end]
        rolling.append({"start": local_time(instant * MINUTE, zone).isoformat(timespec="minutes"),
                        "window_end_exclusive": local_time(end * MINUTE, zone).isoformat(timespec="minutes"),
                        "rows": len(sample), "median": float(np.median([row.multiplier for row in sample])),
                        "rate": sum(row.multiplier > 2 for row in sample) / len(sample)})
    # Time-series inference needs actual continuity inside a single qualified collection segment.
    best = {}
    for keys in segment_keys:
        run = {}
        for instant, row in keys:
            if run and instant not in run and instant != next(reversed(run)) + interval:
                if len(run) > len(best):
                    best = run
                run = {}
            run.setdefault(instant, []).append(row)
        if len(run) > len(best):
            best = run
    result = {"rolling": rolling, "diagnostic_bins": len(best),
              "clustering": "Unavailable. A defensible event model and independent cluster calibration have not been established."}
    values = np.asarray([np.median([log(row.multiplier) for row in rows]) for rows in best.values()])
    if len(values) < 48 or np.ptp(values) <= 1e-12:
        result["unavailable"] = "Autocorrelation, stationarity and change points need at least 48 varying consecutive bins in one qualified capture segment."
        return result
    from statsmodels.tsa.stattools import adfuller, kpss
    import warnings

    result["autocorrelation"] = autocorrelations(values, min(24, len(values) - 1))
    with warnings.catch_warnings(record=True) as messages:
        warnings.simplefilter("always")
        try:
            adf = adfuller(values, autolag="AIC")
            stationarity = kpss(values, regression="c", nlags="auto")
            pvalues = {"ADF": float(adf[1]), "KPSS": float(stationarity[1])}
            result["stationarity"] = {"ADF": {"statistic": float(adf[0]), "p": pvalues["ADF"], "lags": int(adf[2])},
                                      "KPSS": {"statistic": float(stationarity[0]), "p": pvalues["KPSS"],
                                               "lags": int(stationarity[2])},
                                      "holm": adjusted_pvalues(pvalues), "warnings": [str(item.message) for item in messages]}
        except (ValueError, np.linalg.LinAlgError, OverflowError) as error:
            result["stationarity_unavailable"] = str(error)
    check_cancelled(cancel)
    if len(values) >= 96:
        try:
            result["exploratory_change_points"] = [int(index) for index in structural_breaks(values, float(np.var(values)))]
        except ImportError:
            result["exploratory_change_points"] = "Unavailable. The existing PELT dependency is missing."
    else:
        result["exploratory_change_points"] = "Unavailable. PELT requires at least 96 qualified bins."
    result["series_start"] = local_time(next(iter(best)) * MINUTE, zone).isoformat()
    return result


@dataclass(frozen=True)
class Snapshot:
    rows: tuple
    receipts: dict
    completed_candidates: dict
    rejected: dict
    digest: str


class TimeResearchEngine:
    def __init__(self, path):
        self.path = Path(path)
        self.snapshot = None
        self.cache = OrderedDict()
        self.active = None

    def load(self, cancel=None, force=False):
        check_cancelled(cancel)
        # Keep filters on one transaction snapshot until the user requests a refresh.
        if self.snapshot and not force:
            return self.snapshot
        receipts = {}

        def capture(row, received):
            if row.available == max(row.crash, received):
                key = row.session, row.identifier, row.available
                receipts[key] = min(received, receipts.get(key, received))

        try:
            with closing(connect(self.path, read_only=True)) as db:
                db.set_progress_handler(lambda: int(cancel is not None and cancel.is_set()), 10000)
                db.execute("BEGIN")
                rows, rejected = select_rounds(db, DEVELOPMENT_END, cutoff_exclusive=True,
                                              on_receipt=capture, cancel=cancel)
                db.create_function("receipt_instant", 1, receipt_instant, deterministic=True)
                raw = candidates(db, cancel)
        except sqlite3.OperationalError:
            check_cancelled(cancel)
            raise
        check_cancelled(cancel)
        self.snapshot = Snapshot(tuple(rows), receipts, raw, rejected, fingerprint(rows))
        self.cache.clear()
        return self.snapshot

    def run(self, query, cancel=None, *, force=False):
        snapshot = self.load(cancel, force)
        rows, raw = snapshot.rows, snapshot.completed_candidates
        if query in self.cache:
            self.active = self.cache[query]
            self.cache.move_to_end(query)
            return self.active[0]
        zone = ZoneInfo(query.zone)
        grouped = defaultdict(list)
        completed = Counter()
        occupied = defaultdict(set)
        minutes = Counter()
        bins = defaultdict(list)
        all_minutes = []
        for hour in range(24):
            grouped["hour", clock(hour * 60)]
        for minute in range(60):
            grouped["minute", f"{minute:02d}"]
        for weekday in WEEKDAYS:
            grouped["weekday", weekday]
        for name in ("Weekdays", "Weekend"):
            grouped["weekend", name]
        for name, _, _ in query.periods:
            grouped["period", name]
        scoped = []
        for index, row in enumerate(rows):
            if index % 256 == 0:
                check_cancelled(cancel)
            local = local_time(row.start, zone)
            if query.includes(local):
                minute = row.start // MINUTE
                for key in query.keys(local, row.start):
                    grouped[key].append(row)
                    occupied[key].add(minute)
                scoped.append(row)
                bins[minute - minute_of(local) % query.interval].append(row)
        for start, count in raw.items():
            local = local_time(start, zone)
            if query.includes(local):
                for key in query.keys(local, start):
                    completed[key] += count
        first = max(query.first, local_time(min(raw) if raw else STOP - 1, zone).date())
        last = min(query.last, local_time(STOP - 1, zone).date())
        if first <= last:
            lower = microseconds(datetime.combine(first, datetime.min.time(), zone).isoformat()) // MINUTE
            upper = min(STOP // MINUTE, microseconds(datetime.combine(last + timedelta(days=1), datetime.min.time(), zone)
                                                    .isoformat()) // MINUTE)
            for current in range(lower, upper):
                if current % 256 == 0:
                    check_cancelled(cancel)
                local = local_time(current * MINUTE, zone)
                if query.includes(local):
                    all_minutes.append(current)
                    minutes.update(query.keys(local, current * MINUTE))
        summaries = {dimension: {} for dimension in DIMENSIONS}
        for index, (dimension, name) in enumerate(dict.fromkeys([*grouped, *minutes, *completed])):
            if index % 128 == 0:
                check_cancelled(cancel)
            key = dimension, name
            sample = grouped.get(key, [])
            item = statistics([row.multiplier for row in sample], query.minimum, thresholds=query.thresholds)
            item.update(completed=completed[key], excluded=completed[key] - len(sample),
                        observed_minutes=len(occupied[key]), selected_minutes=minutes[key])
            summaries[dimension][name] = item
        for dimension in ("date", "week", "month", "date_hour", "clock", "date_clock", "timeline"):
            summaries[dimension] = dict(sorted(summaries[dimension].items()))
        comparisons = compare(grouped, summaries, query.minimum, cancel)
        segments, quality = collection(scoped)
        segment_keys = [[(row.start // MINUTE - minute_of(local_time(row.start, zone)) % query.interval, row)
                         for row in segment] for segments_in_session in segments.values() for segment in segments_in_session]
        result = {
            "method": "time-research-1", "exclusive_development_cutoff": DEVELOPMENT_END,
            "source_sha256": snapshot.digest, "scope_sha256": fingerprint(scoped), "source_records": len(rows),
            "filters": {**asdict(query), "first": query.first.isoformat(), "last": query.last.isoformat(),
                        "dates": [day.isoformat() for day in query.dates]},
            "first_record_date": local_time(rows[0].start, zone).date().isoformat() if rows else None,
            "first_record_utc": utc_text(rows[0].start) if rows else None,
            "last_permitted_date": local_time(STOP - 1, zone).date().isoformat(),
            "observation_count": len(scoped), "groups": summaries, "rate_keys": rate_keys(query.thresholds), "comparisons": comparisons,
            "collection": quality, "scope_rejections": snapshot.rejected,
            "weekday_hour_interactions": weekday_hour_interactions(summaries["weekday_hour"]),
            "coverage_gaps": no_capture_ranges(all_minutes, {row.start // MINUTE for row in scoped}, zone),
            "patterns": patterns(bins, segment_keys, query.interval, zone, cancel),
            "limitations": DESC_LIMITS,
            "inference_protocol": {"block_rounds": BLOCK_SIZE, "permutation_and_bootstrap_draws": DRAWS,
                                   "seed": SEED, "threshold": ">2×", "holm_family": "All tested comparisons and endpoints",
                                   "assumptions": "Matched blocks are exchangeable within each capture session. "
                                                  "Selective capture and dependence can invalidate the reference."},
            "conclusion": ("Conditional differences are available for review." if any(
                outcome["holm_p"] < .05 for result in comparisons
                for outcome in result.get("conditional_inference", {}).values())
                           else "No supported temporal relationship was found under these checks."),
        }
        self.active = result, grouped, scoped, snapshot.receipts, zone
        self.cache[query] = self.active
        if len(self.cache) > 2:
            self.cache.popitem(last=False)
        return result

    def page(self, key, offset, size=100):
        _, grouped, scoped, receipts, zone = self.active
        if key and key[0] == "rolling":
            end = microseconds(key[1])
            rows = [row for row in scoped if end - 60 * MINUTE <= row.start < end]
        else:
            rows = scoped if key is None else grouped.get(key, [])
        page = rows[offset:offset + size]
        return len(rows), [
            (row.identifier, local_time(row.start, zone).isoformat(), row.multiplier, utc_text(row.start),
             utc_text(row.crash), utc_text(receipts[row.session, row.identifier, row.available]), row.session)
            for row in page
        ]

