"""Historical formulas and immutable estimates for observed round identifiers."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
import json
from math import exp, fsum, log
from statistics import median

from .feed_rounds import STAGE_RECEIPT, STAGE_WINDOW_US
from .high_threshold import VERSION as HIGH_VERSION, is_high, live_probability
from .istanbul import ISTANBUL, istanbul
from .formula_performance import (DEFAULT_PERFORMANCE_WINDOW, PERFORMANCE_LIMIT, PERFORMANCE_WINDOWS,
                                  compare_forecast_pair, compare_recent_forecasts, live_formula_ranking, valid_point)
from .live_formula_models import LiveModels
from .research import decode_run, insert_run
from .research_data import fingerprint, microseconds, utc_text
from .storage import connect, utc

VERSION = "round-formula-forecast-1"
HISTORY = 2_000
RECENT = 32
MINIMUM = 8
CLOCK_DAYS = 30
CLOCK_MIN_DATES = 2
CLOCK_WINDOWS = (30, 60, 120, 300, 900)
DAY_SECONDS = 86_400
CONSENSUS = "library-consensus"
MINUTE_FORMULA = "clock-minute-mode"
MINUTE_BANDWIDTH = .25
METHODS = {
    "historical": ("Historical median", "Median of up to 2,000 verified completed rounds"),
    "rolling": ("Rolling median", "Median of the last 32 verified rounds"),
    "geometric": ("Geometric mean", "exp(mean(log(multiplier))) over the last 32 verified rounds"),
    "weighted": ("Weighted average", "Average of the last 32 verified rounds with weights 1, 2, …, n"),
    "istanbul": ("Istanbul same-hour median", "Median of historical rounds that started during this Istanbul hour"),
    "clock": ("Istanbul same-clock median",
              "Median of prior-date rounds near the Istanbul time of calculation, using the narrowest supported window"),
}

LATEST_STAGE = f"""
    SELECT s.round_id,s.observed,s.session_id FROM round_stages s
    JOIN capture_sessions c ON c.id=s.session_id
    WHERE c.source='live' AND c.ended IS NULL AND s.observed BETWEEN ? AND ? AND {STAGE_RECEIPT}
    ORDER BY s.observed DESC,s.message_id DESC LIMIT 1
"""
ROUND_KNOWN = """
    SELECT 1 FROM rounds r JOIN capture_sessions c ON c.id=r.session_id
    WHERE c.source='live' AND r.round_id=? AND
          (r.started IS NOT NULL OR r.crashed IS NOT NULL OR r.multiplier IS NOT NULL)
"""
PHASE_KNOWN = """
    SELECT 1 FROM raw_messages m CROSS JOIN parsed_events p ON p.message_id=m.id
    WHERE m.observed>=? AND m.direction='incoming' AND p.protocol='signalr-json'
      AND p.target IN ('OnStart','OnCrash') AND CASE WHEN json_valid(p.body)
      THEN json_extract(p.body,'$.arguments[0].l')=? END
    LIMIT 1
"""


def calculate(history, hour):
    scores = [row.multiplier for row in history]
    recent = scores[-RECENT:]
    same_hour = [row.multiplier for row in history
                 if datetime.fromtimestamp(row.start // 1_000_000, ISTANBUL).hour == hour]
    estimates = {
        "historical": {"value": median(scores) if len(scores) >= MINIMUM else None, "n": len(scores)},
        "rolling": {"value": median(recent) if len(recent) >= MINIMUM else None, "n": len(recent)},
        "geometric": {"value": exp(fsum(map(log, recent)) / len(recent)) if len(recent) >= MINIMUM else None,
                      "n": len(recent)},
        "weighted": {"value": (fsum(i * score for i, score in enumerate(recent, 1)) * 2 / (len(recent) * (len(recent) + 1))
                               if len(recent) >= MINIMUM else None), "n": len(recent)},
        "istanbul": {"value": median(same_hour) if len(same_hour) >= MINIMUM else None, "n": len(same_hour)},
    }
    for cell in estimates.values():
        cell["calculation_status"] = "successful" if cell["value"] is not None else "insufficient-data"
    return estimates


class ClockHistory:
    """Index earlier rounds by their Istanbul clock second."""

    def __init__(self):
        self.key = None

    def match(self, rows, order, revision, now, local):
        if self.key != (revision, local.date()):
            midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
            start = microseconds((midnight - timedelta(days=CLOCK_DAYS)).isoformat())
            stop = microseconds(midnight.isoformat())
            entries = []
            for _, identifier in order[bisect_left(order, (start, "")):bisect_left(order, (stop, ""))]:
                row = rows[identifier]
                started = datetime.fromtimestamp(row.start // 1_000_000, ISTANBUL)
                entries.append((clock_second(started), started.date(), row))
            self.entries = sorted(entries, key=lambda entry: entry[0])
            self.seconds = [entry[0] for entry in self.entries]
            self.key = revision, local.date()

        second = clock_second(local)
        for radius in CLOCK_WINDOWS:
            entries = self.within(second, radius, now)
            matches = [row for _, row in entries]
            dates = {day for day, _ in entries}
            if len(matches) >= MINIMUM and len(dates) >= CLOCK_MIN_DATES:
                break
        enough = len(matches) >= MINIMUM and len(dates) >= CLOCK_MIN_DATES
        context = {"time": local.strftime("%H:%M:%S"), "radius_seconds": radius, "dates": len(dates)}
        estimate = {"value": median(row.multiplier for row in matches) if enough else None, "n": len(matches),
                    "calculation_status": "successful" if enough else "insufficient-data"}
        return estimate, context, matches

    def within(self, second, radius, now):
        matches = []
        for center in (second - DAY_SECONDS, second, second + DAY_SECONDS):
            low = bisect_left(self.seconds, center - radius)
            high = bisect_right(self.seconds, center + radius)
            matches.extend((day, row) for _, day, row in self.entries[low:high] if row.available <= now)
        return matches

    def same_minute(self, local, now):
        start = clock_second(local) - local.second
        first = bisect_left(self.seconds, start)
        stop = bisect_left(self.seconds, start + 60)
        return [row for _, _, row in self.entries[first:stop] if row.available <= now]


def clock_second(local):
    return local.hour * 3600 + local.minute * 60 + local.second


def forecast_key(round_id):
    return sha256(f"{VERSION}/{round_id}".encode()).hexdigest()


def clock_observations(matches):
    return [{"round_id": row.identifier, "started": utc_text(row.start), "actual": row.multiplier}
            for row in sorted(matches, key=lambda row: (row.start, row.identifier), reverse=True)]


def same_minute_forecast(rounds):
    """Choose the observed multiplier with the highest kernel density on a log scale."""
    scores = sorted(row.multiplier for row in rounds)
    logs = [log(value) for value in scores]

    def density(index):
        return fsum(exp(-.5 * ((logs[index] - sample) / MINUTE_BANDWIDTH)**2) for sample in logs)

    value = scores[max(range(len(scores)), key=density)] if scores else None
    return {"name": "Istanbul same-minute density mode", "value": value, "n": len(scores),
            "expression": "Highest Gaussian kernel density among observed log multipliers · bandwidth 0.25",
            "calculation_status": "successful" if scores else "insufficient-data",
            "reason": "" if scores else "No verified scores from this Istanbul minute on earlier dates."}


def freeze(db, stage, history, forecast, cutoff, hour, clock_context, clock_matches, clock, *,
           model_context=None, automatic_formula=None, automatic_window=None, clock_formula=None,
           high_forecast=None):
    """Lock one estimate per feed round while the result and start are unknown."""
    round_id = stage["round_id"]
    identifier = forecast_key(round_id)
    if db.execute("SELECT 1 FROM research_runs WHERE id=?", (identifier,)).fetchone():
        return
    with db:
        db.execute("BEGIN IMMEDIATE")
        created = clock()
        now = microseconds(created)
        if not cutoff < now or not 0 <= now - microseconds(stage["observed"]) <= STAGE_WINDOW_US:
            return
        if (db.execute(ROUND_KNOWN, (round_id,)).fetchone() or db.execute(
                PHASE_KNOWN, (utc_text(now - 120_000_000), int(round_id.removeprefix("feed-")))).fetchone() or
                db.execute("SELECT 1 FROM research_runs WHERE id=?", (identifier,)).fetchone()):
            return
        current = db.execute(LATEST_STAGE, (utc_text(now - STAGE_WINDOW_US), created)).fetchone()
        if current != stage:
            return
        result = {
            "dataset": {"sha256": fingerprint(history), "cutoff": utc_text(cutoff), "rounds": len(history)},
            "round_id": round_id, "stage_received": stage["observed"], "istanbul_hour": hour,
            "formulas": forecast,
            "clock_context": dict(clock_context, sha256=fingerprint(sorted(clock_matches, key=lambda row: row.start))),
            "clock_matches": clock_observations(clock_matches),
        }
        if model_context:
            result["model_context"] = model_context
        if automatic_formula:
            result["automatic_formula"] = automatic_formula
        if automatic_window is not None:
            result["automatic_window"] = automatic_window
        if clock_formula:
            result["clock_formula"] = clock_formula
        if high_forecast is not None:
            result["high_forecast"] = high_forecast
        # Capture can block behind the write transaction. Use the time the saved
        # estimate is ready, and prove its timing against the provider timestamp.
        published = clock()
        if not cutoff < microseconds(published) <= now + STAGE_WINDOW_US:
            return
        if not 0 <= microseconds(published) - microseconds(stage["observed"]) <= STAGE_WINDOW_US:
            return
        settings = {"history": HISTORY, "recent": RECENT, "minimum": MINIMUM, "methods": METHODS,
                    "clock_days": CLOCK_DAYS, "clock_min_dates": CLOCK_MIN_DATES, "clock_windows": CLOCK_WINDOWS}
        insert_run(db, identifier, published, result, settings, VERSION)
        return True


def live_round_states(db, round_ids):
    by_round = defaultdict(list)
    for row in db.execute("""SELECT r.round_id,r.started,r.multiplier
                            FROM json_each(?) ids
                            JOIN rounds r ON r.round_id=ids.value
                            JOIN capture_sessions s ON s.id=r.session_id WHERE s.source='live'""",
                          (json.dumps(list(round_ids)),)):
        by_round[row["round_id"]].append(row)
    return by_round


def known_starts(states):
    return {microseconds(row["started"]) for row in states if row["started"]}


def annotate(record, actual, states, now):
    created = microseconds(record["created"])
    starts = known_starts(states)
    reported = any(row["multiplier"] is not None for row in states)
    record["actual"] = actual.multiplier if actual else None
    if len(starts) == 1:
        started = next(iter(starts))
        if started > now:
            record["status"] = "Timing or result unverified"
            return record
        record["lead_seconds"] = (started - created) / 1_000_000
        if created >= started:
            record["status"] = "Late · excluded"
            return record
        if actual and actual.start == started and actual.available <= now:
            record["status"] = "Scored · pre-start"
            return record
        if not reported and now - started <= 120_000_000:
            record["status"] = "Awaiting result · pre-start"
            return record
    elif not starts and not reported and now - created <= STAGE_WINDOW_US:
        record["status"] = "Awaiting verified start"
        return record
    record["status"] = "Timing or result unverified"
    return record


class FormulaForecast:
    def __init__(self, path):
        self.path = path
        self.key = None
        self.history = ()
        self.preview = None
        self.latest_available = 0
        self.filtered = False
        self.clock_history = ClockHistory()
        self.clock_archive_date = None
        self.clock_archive = {}
        self.clock_predictions = {}
        self.models = LiveModels(path)
        self.last_record = None
        self.records = ()
        self.invalid_records = 0
        self.performance_key = None
        self.performance = {}
        self.pair_watermark = 0
        self.saved_pairs = {}
        self.high_trial_id = None
        self.high_trial = None

    def close(self):
        self.models.close()

    def clock_scores(self, db, rounds):
        scores = []
        for match in clock_observations(rounds):
            identifier = match["round_id"]
            if identifier not in self.clock_archive:
                scores.append(dict(match, predictions={}))
                continue
            key = identifier, match["started"]
            if key not in self.clock_predictions:
                row = db.execute("SELECT * FROM research_runs WHERE id=? AND created<?",
                                 (forecast_key(identifier), match["started"])).fetchone()
                try:
                    saved = decode_run(row) if row is not None else None
                except ValueError:
                    saved = None
                valid = (saved and saved.get("round_id") == identifier
                         and microseconds(saved["created"]) < microseconds(match["started"]))
                self.clock_predictions[key] = {
                    name: formula["value"] for name, formula in saved["formulas"].items()
                    if valid_point(formula.get("value"))
                } if valid else {}
            scores.append(dict(match, predictions=self.clock_predictions[key]))
        return tuple(scores)

    def refresh_clock_archive(self, db, local):
        if self.clock_archive_date != local.date():
            midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
            earliest = midnight - timedelta(days=CLOCK_DAYS, microseconds=STAGE_WINDOW_US)
            self.clock_archive = {row["round_id"] for row in db.execute(
                """SELECT json_extract(output, '$.round_id') AS round_id FROM research_runs
                   WHERE model_version=? AND created>=? AND created<? AND json_valid(output)""",
                (VERSION, utc_text(microseconds(earliest.isoformat())), utc_text(microseconds(midnight.isoformat()))))}
            self.clock_predictions.clear()
            self.clock_archive_date = local.date()

    def observed_forecasts(self, db, rows, now):
        last = db.execute("SELECT id,digest FROM research_runs WHERE model_version=? ORDER BY rowid DESC LIMIT 1",
                          (VERSION,)).fetchone()
        if last != self.last_record:
            records = []
            invalid = 0
            for row in db.execute("SELECT * FROM research_runs WHERE model_version=? ORDER BY rowid DESC", (VERSION,)):
                try:
                    run = decode_run(row)
                except ValueError:
                    invalid += 1
                    continue
                records.append(run)
                if len(records) == PERFORMANCE_LIMIT:
                    break
            self.records = tuple(records)
            self.invalid_records = invalid
            self.last_record = last
        if not self.records:
            return []
        by_round = live_round_states(db, (run["round_id"] for run in self.records))
        return [annotate(dict(run), rows.get(run["round_id"]), by_round[run["round_id"]], now) for run in self.records]

    def comparison_totals(self, db, rows, now):
        end = db.execute("SELECT COALESCE(MAX(rowid),0) FROM research_runs").fetchone()[0]
        if end > self.pair_watermark:
            for row in db.execute("""SELECT * FROM research_runs
                WHERE rowid>? AND rowid<=? AND model_version=? AND json_valid(output)
                  AND json_type(output,'$.clock_formula.key')='text'
                  AND json_type(output,'$.automatic_formula.key')='text'""",
                                  (self.pair_watermark, end, VERSION)):
                try:
                    run = decode_run(row)
                except ValueError:
                    continue
                identifier = run["round_id"]
                formulas = run["formulas"]
                clock_value = formulas.get(run["clock_formula"]["key"], {}).get("value")
                live_value = formulas.get(run["automatic_formula"]["key"], {}).get("value")
                if run["id"] == forecast_key(identifier) and valid_point(clock_value) and valid_point(live_value):
                    self.saved_pairs[identifier] = (microseconds(run["created"]), clock_value, live_value)
            self.pair_watermark = end
        complete = {identifier: actual for identifier in self.saved_pairs if (actual := rows.get(identifier))
                    and self.saved_pairs[identifier][0] < actual.start <= actual.available <= now}
        totals = {"istanbul": 0, "auto": 0, "ties": 0}
        if complete:
            states = live_round_states(db, complete)
            for identifier, actual in complete.items():
                if known_starts(states[identifier]) == {actual.start}:
                    _, clock_value, live_value = self.saved_pairs[identifier]
                    _, _, winner = compare_forecast_pair(clock_value, live_value, actual.multiplier, scored=True)
                    if winner is not None:
                        totals[winner] += 1
        return totals

    def refresh_high_trial(self, db):
        latest = db.execute("SELECT id,digest FROM research_runs WHERE model_version=? ORDER BY rowid DESC LIMIT 1",
                            (HIGH_VERSION,)).fetchone()
        identity = (latest["id"], latest["digest"]) if latest else None
        if identity != self.high_trial_id:
            saved = db.execute("SELECT * FROM research_runs WHERE id=?", (latest["id"],)).fetchone() if latest else None
            try:
                trial = decode_run(saved)
            except ValueError:
                trial = None
            self.high_trial = trial
            self.high_trial_id = identity

    def snapshot(self, rows, order, revision, now, *, active, clock=utc):
        local = istanbul(utc_text(now))
        hour = local.hour
        if self.key != (revision, hour) or self.filtered or self.latest_available > now:
            sample = tuple(rows[key] for _, key in order[-HISTORY:])
            self.history = tuple(row for row in sample if row.available <= now)
            self.filtered = len(self.history) != len(sample)
            self.latest_available = max((row.available for row in self.history), default=0)
            self.preview = calculate(self.history, hour)
            self.key = revision, hour
        timed, clock_context, clock_matches = self.clock_history.match(rows, order, revision, now, local)
        preview = dict(self.preview, clock=timed)
        minute_matches = self.clock_history.same_minute(local, now)
        minute_model = same_minute_forecast(minute_matches)
        preview[MINUTE_FORMULA] = minute_model
        clock_choice = {"key": MINUTE_FORMULA if minute_model["value"] is not None else None,
                        "minute": local.strftime("%H:%M"), "rounds": len(minute_matches),
                        "sha256": fingerprint(sorted(minute_matches, key=lambda row: row.start))}
        with closing(connect(self.path)) as db:
            self.refresh_high_trial(db)
            self.models.refresh(db, rows, order, revision, now)
            waiting = self.models.waiting()
            if waiting:
                waiting[CONSENSUS] = {"name": "Library median consensus", "value": None, "n": None,
                                      "ready": any(model.get("ready", True) for model in waiting.values()),
                                      "reason": "Waiting for the next announced round."}
            runs = self.observed_forecasts(db, rows, now)
            names = {key: description[0] for key, description in METHODS.items()}
            names.update({key: row["name"] for key, row in waiting.items()})
            performance_key = (VERSION, self.last_record,
                               tuple((row["id"], row["status"], row["actual"]) for row in runs), tuple(names.items()))
            if performance_key != self.performance_key:
                self.performance = {size: compare_recent_forecasts(runs, names, limit=size) for size in PERFORMANCE_WINDOWS}
                self.performance_key = performance_key
            stage = None
            if active:
                stage = db.execute(LATEST_STAGE, (utc_text(now - STAGE_WINDOW_US), utc_text(now))).fetchone()
                if stage and (len(self.history) >= MINIMUM or valid_point(minute_model["value"])):
                    target = stage["round_id"]
                    exists = db.execute("SELECT 1 FROM research_runs WHERE id=?", (forecast_key(target),)).fetchone()
                    if not exists and not db.execute(ROUND_KNOWN, (target,)).fetchone():
                        announcement = (target, microseconds(stage["observed"]))
                        estimates, context = self.models.estimate(rows, order, now, stage["session_id"], announcement)
                        forecasts = {**preview, **estimates}
                        if context and any(row["value"] is not None for row in estimates.values()):
                            contributing = [row["value"] for row in forecasts.values() if row["value"] is not None]
                            forecasts[CONSENSUS] = {
                                "name": "Library median consensus", "value": median(contributing),
                                "n": context["training_rounds"], "contributors": len(contributing),
                                "calculation_status": "successful",
                                "expression": f"Unweighted median of {len(contributing)} available estimates for this round.",
                            }
                        _, automatic, automatic_window = live_formula_ranking(runs, forecasts)
                        approved = self.high_trial
                        if approved and (approved["status"] != "Qualified" or
                                         microseconds(approved["created"]) >= announcement[1]):
                            approved = None
                        high_forecast = live_probability(self.history, announcement[1], stage["session_id"], approved)
                        if freeze(db, stage, self.history, forecasts, now, hour, clock_context,
                                  clock_matches, clock, model_context=context, automatic_formula=automatic,
                                  automatic_window=automatic_window, clock_formula=clock_choice,
                                  high_forecast=high_forecast):
                            runs = self.observed_forecasts(db, rows, now)
            current = runs[0] if active and runs and runs[0]["id"] == self.last_record["id"] and runs[0]["status"] in (
                "Awaiting verified start", "Awaiting result · pre-start") else None
            if current and stage and current["round_id"] != stage["round_id"]:
                current = None
            if current and self.history and self.history[-1].start > microseconds(current["created"]):
                current = None
            preview.update(waiting)
            self.refresh_clock_archive(db, local)
            earlier_scores = self.clock_scores(db, minute_matches)
            totals = self.comparison_totals(db, rows, now)
        if current:
            ranking, _, _ = live_formula_ranking(runs, current["formulas"], allow_wider=False)
            automatic, automatic_window = current.get("automatic_formula"), current.get("automatic_window")
        else:
            ranking, automatic, automatic_window = live_formula_ranking(runs, preview, preview=True)
        high_latest = next(({"round_id": run["round_id"], "actual": run["actual"], **run["high_forecast"]}
                            for run in runs if run.get("high_forecast") and run["status"] == "Scored · pre-start"), None)
        if high_latest:
            hit = is_high(high_latest["actual"])
            high_latest.update(hit=hit, brier=(high_latest["probability"] - hit) ** 2)
        high_review = ({key: self.high_trial[key] for key in ("id", "created", "status", "reason")}
                       if self.high_trial else None)
        model_status = self.models.status(active, len(order))
        if self.invalid_records:
            model_status += (f" Skipped {self.invalid_records:,} invalid forecast "
                             f"{'record' if self.invalid_records == 1 else 'records'} in recent history.")
        return {"preview": preview, "automatic_formula": automatic, "automatic_window": automatic_window,
                "automatic_ranking": ranking,
                "high_latest": high_latest, "high_review": high_review,
                "clock_context": clock_context, "current": current, "history": runs[:30], "hour": hour, "active": active,
                "comparison_totals": totals,
                "earlier_clock_scores": earlier_scores,
                "round_forecasts": {run["round_id"]: run["formulas"] for run in runs
                                    if run["status"] == "Scored · pre-start"},
                "actual_rounds": self.history[-PERFORMANCE_LIMIT:],
                "model_status": model_status,
                "performance": self.performance[DEFAULT_PERFORMANCE_WINDOW], "performance_windows": self.performance}
