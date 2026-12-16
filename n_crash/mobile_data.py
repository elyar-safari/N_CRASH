"""Bounded mobile projections of the Windows Studio data and calculations."""

from bisect import bisect_left
from collections import OrderedDict
from contextlib import closing
from datetime import datetime, time as clock_time, timedelta, timezone
from functools import lru_cache
from hashlib import sha256
from math import isfinite
import json
import re
from sys import float_info
from threading import RLock
from time import monotonic, time

from .chart_rounds import EVIDENCE as CHART_RESULT
from .database_intelligence import HIGH_VERSION, TOLERANCE_VERSIONS, inventory
from .datasets import DEVELOPMENT_END
from .feed_rounds import LIVE, MATCHING_CRASH_RECEIPTS
from .forecast_records import RESEARCH_VERSIONS, classify_candidate, read_forecast_records
from .formula_forecast import VERSION, annotate
from .formula_registry import candidate_metadata, definitions
from .ingress import receipts_available
from .istanbul import ISTANBUL, istanbul
from .live_times import LiveRounds
from .model_provenance import state_digest
from .point_tolerance import EPSILON, point_metrics, tolerance_distance, tolerance_review
from .research import decode_run
from .research_data import microseconds, receipt_instant, utc_text
from .storage import connect, utc
from .studio.archive import load_archive
from .time_validation import VERSION as TIME_VERSION
from .temporal_research import METHOD as TEMPORAL_RESEARCH, VERSION as TEMPORAL_RESEARCH_VERSION
from .v4_store import APPLICATION_ID, research_path

FORECAST_FIELDS = ("value", "point", "estimate", "name", "method", "key", "rounds", "status",
                   "multiplier", "probability", "threshold", "estimate_status", "support",
                   "expression", "window", "holdout_mae", "baseline_mae", "label", "n", "calculation_status")
SCORE_FIELDS = ("rounds", "mae", "rmse", "brier", "log_loss", "mean_relative_error_pct",
                "within_selected_pct", "baseline_mae", "mae_gain", "tolerance_gain_pp")
CAPTURE_STATES = ("idle", "live", "waiting", "error")
MOBILE_VERIFIED_STUDIES = {
    "parametric-copula": "parametric_copula_references",
    "temporal-recurrence": "temporal_recurrence_references",
    "historical-interval-coverage": "historical_coverage_references",
    TEMPORAL_RESEARCH: "temporal_research_references",
}


def fields(mapping, keys):
    return {key: mapping[key] for key in keys if key in mapping and
            (mapping[key] is None or type(mapping[key]) in (str, int, bool)
             or type(mapping[key]) is float and isfinite(mapping[key]))}


def marker(path):
    """Provide identical state to both views without forwarding capture messages."""
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if state["state"] in CAPTURE_STATES and 0 <= time() - state["time"] < 24:
            return {"state": state["state"], "observed_utc": utc_text(int(state["time"] * 1_000_000))}
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return {"state": "unreported"}


def round_row(row):
    return {"id": row.identifier, "started_utc": utc_text(row.start), "completed_utc": utc_text(row.crash),
            "received_utc": utc_text(row.available), "multiplier": row.multiplier}


def daily_timestamp(value, *, provider=False, normalized=False):
    """Convert a stored timestamp without implying precision lost during normalization."""
    result = istanbul(value).isoformat(timespec="microseconds")
    fraction = re.match(r"[.,]([0-9]+)", value[19:])
    digits = min(len(fraction[1]), 6) if fraction else 0
    if provider and digits >= 3 and result[23:26] == "000":
        # Feed start and crash timestamps are integer milliseconds at capture.
        digits = 3
    elif normalized and digits == 6:
        # Normalization can pad to six places even when the original used fewer.
        digits = len(result[20:26].rstrip("0"))
    return result[:19] + (result[19:20 + digits] if digits else "") + result[26:]


def daily_start_instant(started, source, evidence):
    if source == "recorded" or source == "live" and evidence == LIVE:
        return receipt_instant(started)
    return None


def daily_round_times(db, ties, *, verified_start=False):
    if not ties:
        return {}
    keys = ",".join("?" for _ in ties)
    normalization = ("(SELECT timestamp_status FROM ingress_normalization WHERE disposition='accepted' AND message_id=m.id)"
                     if receipts_available(db) else "NULL")
    evidence = db.execute(f"""
        SELECT r.rowid AS tie, completion_instant(r.crashed) AS completed,
               r.started, r.crashed, r.evidence, s.source,
               CASE WHEN r.canonical=1 AND r.crash_received IS NOT NULL THEN json_array(r.crash_received,NULL)
                    ELSE (SELECT json_array(m.observed, {normalization}) {MATCHING_CRASH_RECEIPTS}
                AND s.source='live' AND completion_instant(r.crashed) % 1000=0
                AND CASE WHEN json_valid(p.body) THEN json_type(p.body,'$.arguments[0].ts')='integer'
                    AND json_extract(p.body,'$.arguments[0].ts')=completion_instant(r.crashed) / 1000 END
                AND completion_instant(m.observed) IS NOT NULL
                ORDER BY completion_instant(m.observed),m.id LIMIT 1) END AS received
        FROM capture_rounds r JOIN capture_sessions s ON s.id=r.session_id
        WHERE r.rowid IN ({keys}) AND s.source IN ('live','recorded')
        """, tuple(ties))
    observations = {}
    for row in evidence:
        observations.setdefault(row["tie"], []).append(row)
    times = {}
    for tie, rows in observations.items():
        first = rows[0]
        started, receipts = {}, {}
        for row in rows:
            stamp = (daily_start_instant(row["started"], row["source"], row["evidence"])
                     if verified_start else receipt_instant(row["started"]))
            if stamp is not None and stamp <= row["completed"]:
                started.setdefault(stamp, daily_timestamp(row["started"],
                    provider=row["source"] == "live" and row["evidence"] == LIVE, normalized=row["source"] == "recorded"))
            if row["received"] is not None:
                observed, status = json.loads(row["received"])
                receipts.setdefault(microseconds(observed), daily_timestamp(observed, normalized=status == "normalized"))
        times[tie] = {
            "completed_istanbul": daily_timestamp(first["crashed"],
                provider=first["source"] == "live" and first["evidence"] == LIVE, normalized=first["source"] == "recorded"),
            "started_istanbul": next(iter(started.values())) if len(started) == 1 else None,
            "received_istanbul": receipts[min(receipts)] if receipts else None,
            "timing_approximate": first["evidence"] == CHART_RESULT,
        }
    return times


class StudioData:
    def __init__(self, path, state):
        self.path = path
        self.collector_path = state / "collector.json"
        self.index = LiveRounds(path, read_only=True)
        self.lock = RLock()
        self.archive_key = None
        self.archive = None, ((), {})
        self.round_pages = OrderedDict()
        self.review = lru_cache(maxsize=12)(self.review)
        self.inventory_at = -float("inf")
        self.inventory_value = {}

    def verified_studies(self, limit):
        archive = research_path(self.path)
        if not archive.is_file():
            return []
        with closing(connect(archive, read_only=True)) as db:
            if db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID or (
                    db.execute("PRAGMA user_version").fetchone()[0] < 4):
                return []
            marks = ",".join("?" for _ in MOBILE_VERIFIED_STUDIES)
            rows = db.execute(f"""
                SELECT e.method, e.dataset, r.created, r.payload, r.digest,
                       v.created AS verified, v.payload AS verification, v.digest AS verification_digest
                FROM v4_experiments e JOIN v4_experiment_results r ON e.id=r.experiment
                JOIN v4_verifications v ON r.experiment=v.experiment
                WHERE e.dataset IS NOT NULL AND e.state IN ('verified','archived')
                    AND e.method IN ({marks}) ORDER BY v.created DESC,e.id LIMIT ?
                """, (*MOBILE_VERIFIED_STUDIES, limit)).fetchall()
        summaries = []
        for row in rows:
            result, proof = json.loads(row["payload"]), json.loads(row["verification"])
            dataset, calculation = result["dataset"], result["calculation"]
            checks = proof["checks"]
            required = ("dataset_identity", "configuration_identity", "exclusive_observation_cutoff",
                        MOBILE_VERIFIED_STUDIES[row["method"]])
            if (not proof["passed"] or not all(checks.get(key) is True for key in required)
                    or proof["result_sha256"] != row["digest"]
                    or row["digest"] != state_digest([row["created"], result])
                    or row["verification_digest"] != state_digest([row["verified"], proof])
                    or proof["development_cutoff"] != DEVELOPMENT_END
                    or microseconds(dataset["research_cutoff"]) > microseconds(DEVELOPMENT_END)
                    or calculation["method"] != row["method"]):
                continue
            item = {"method": row["method"], "version": calculation["version"],
                    "sample_size": calculation["sample_size"], "created": row["verified"],
                    "result_sha256": row["digest"], "verification_sha256": row["verification_digest"]}
            if row["method"] == TEMPORAL_RESEARCH and calculation["version"] == TEMPORAL_RESEARCH_VERSION:
                findings = calculation["findings"]
                clock = findings["calendar"]
                item["temporal"] = {"threshold": clock["threshold"], "zone": result["configuration"]["temporal_study"]["zone"],
                                    "conclusion": findings["conclusion"],
                                    "days": [{key: day[key] for key in ("date", "stage", "n", "hits")} |
                                             {"hours": [{key: hour[key] for key in ("hour", "n", "hits", "occupied_minutes")}
                                                        for hour in day["hours"][:24]]} for day in clock["days"][-31:]],
                                    "patterns": [{"window": pattern["window"], "status": pattern["status"],
                                                  "weekday": pattern["definition"]["weekday"],
                                                  "threshold": pattern["definition"]["threshold"],
                                                  "endpoint": pattern["definition"]["endpoint"],
                                                  "holdout_n": pattern["holdout"]["n"]} for pattern in findings["patterns"][:16]]}
            summaries.append(item)
        return summaries

    def rounds(self, limit, before, identifier, known=None):
        with self.lock:
            now = microseconds(utc())
            self.index.synchronize(now)
            reused = self.reused_occurrences(now)
            if reused:
                repeated = {entry[1] for entry in reused}
                order = sorted([entry for entry in self.index.order if entry[1] not in repeated] + list(reused))
            else:
                order = self.index.order
            end = bisect_left(order, (before, identifier)) if before is not None else len(order)
            entries = order[max(0, end - limit):end][::-1]
            rows = {entry: reused[entry] if entry in reused else round_row(self.index.rows[entry[1]])
                    for entry in entries}
            response = {"items": list(rows.values()), "next": list(entries[-1]) if end > limit else None,
                        "total": len(order)}
            if before is not None:
                return response
            prior = self.round_pages.get(known)
            snapshot = sha256(json.dumps(response, separators=(",", ":")).encode()).hexdigest()[:24]
            self.round_pages[snapshot] = rows
            self.round_pages.move_to_end(snapshot)
            if len(self.round_pages) > 64:
                self.round_pages.popitem(last=False)
            if prior is not None and not reused:
                response.update(items=[row for key, row in rows.items() if row != prior.get(key)],
                                order=[key[1] for key in rows])
            return {**response, "snapshot": snapshot}

    def reused_occurrences(self, now):
        """Supplement the legacy live series only where explicit provider anchors establish reuse."""
        with closing(connect(self.path, read_only=True)) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] < 14:
                return {}
            rows = db.execute("""
                WITH repeated AS (
                    SELECT provider_id FROM round_occurrences WHERE start_ms IS NOT NULL AND crash_ms IS NOT NULL
                    AND score IS NOT NULL AND quarantined=0 AND duplicate_of IS NULL
                    GROUP BY provider_id HAVING count(DISTINCT start_ms)>1
                )
                SELECT o.id,o.provider_id,o.start_ms,o.crash_ms,o.crash_received,m.observed AS start_received,o.score
                FROM repeated JOIN round_occurrences o USING(provider_id)
                JOIN raw_messages m ON m.id=o.start_message
                JOIN capture_sessions s ON s.id=o.session_id
                WHERE s.source='live' AND o.quarantined=0 AND o.duplicate_of IS NULL
                    AND o.crash_ms IS NOT NULL AND o.score IS NOT NULL
            """).fetchall()
        result = {}
        for row in rows:
            start, crash = row["start_ms"] * 1000, row["crash_ms"] * 1000
            receipt = receipt_instant(row["crash_received"])
            start_receipt = receipt_instant(row["start_received"])
            if (receipt is not None and start_receipt is not None and
                    start <= crash <= receipt <= now and start_receipt <= now):
                result[(start, row["provider_id"])] = {
                    "id": row["provider_id"], "occurrence_id": row["id"], "started_utc": utc_text(start),
                    "completed_utc": utc_text(crash), "received_utc": utc_text(max(start_receipt, receipt)),
                    "multiplier": row["score"]}
        return result

    def daily_scores(self, day, limit, order, query, cursor, *, start_time=None, end_time=None, hours=None,
                     basis="completion"):
        now = utc()
        if hours:
            end = istanbul(now)
            start = (end.astimezone(timezone.utc) - timedelta(hours=hours)).astimezone(ISTANBUL)
            day = end.date()
        else:
            start = datetime.combine(day, start_time or clock_time.min, ISTANBUL)
            # The picker selects whole minutes. Include the final minute by
            # querying up to, and excluding, the beginning of the next minute.
            end = datetime.combine(day, end_time or clock_time(23, 59), ISTANBUL) + timedelta(minutes=1)
        lower = microseconds(start.isoformat())
        upper = microseconds(end.isoformat())
        wall_bounds = ()
        if not hours:
            folded_start = microseconds(start.replace(fold=1).isoformat())
            folded_end = microseconds(end.replace(fold=1).isoformat())
            if (folded_start, folded_end) != (lower, upper):
                # Older Istanbul dates can repeat or skip a wall minute. Cover both
                # offsets and filter on the actual local minute for these edges.
                lower, upper = min(lower, folded_start), max(upper, folded_end)
                wall_bounds = (start.isoformat()[:16], end.isoformat()[:16])
        # Writers store ISO calendar prefixes. Widen this filter to cover every legal
        # stored offset, then apply the precise half-open interval in UTC microseconds.
        min_prefix = (start.astimezone(timezone.utc) - timedelta(days=1)).date().isoformat()
        max_prefix = (end.astimezone(timezone.utc) + timedelta(days=2)).date().isoformat()
        direction, comparison = ("DESC", "<") if order == "newest" else ("ASC", ">")
        by_start = basis == "start"
        stamp = "started" if by_start else "completed"
        stored_stamp = "r.started" if by_start else "r.crashed"
        start_instant = "daily_start_instant(r.started, s.source, r.evidence)"
        candidate_instant = start_instant if by_start else "completion_instant(r.crashed)"
        start_instant = start_instant if by_start else "completion_instant(r.started)"
        after = f"AND (score_time, tie) {comparison} (?, ?)" if cursor is not None else ""
        wall_filter = f"AND istanbul_minute({stamp})>=? AND istanbul_minute({stamp})<?" if wall_bounds else ""
        with closing(connect(self.path, read_only=True)) as db:
            db.execute("BEGIN")
            db.create_function("completion_instant", 1, receipt_instant, deterministic=True)
            if by_start:
                db.create_function("daily_start_instant", 3, daily_start_instant, deterministic=True)
            if wall_bounds:
                db.create_function("istanbul_minute", 1, lambda value: istanbul(utc_text(value)).isoformat()[:16],
                                   deterministic=True)
            result = db.execute(f"""
                WITH candidates AS MATERIALIZED (
                    SELECT r.round_id, r.occurrence_id, r.rowid AS tie, r.multiplier,
                           {start_instant} AS started, completion_instant(r.crashed) AS completed
                    FROM capture_rounds r JOIN capture_sessions s ON s.id=r.session_id
                    WHERE s.source IN ('live','recorded') AND r.round_id<>''
                      AND {stored_stamp}>=? AND {stored_stamp}<?
                      AND {candidate_instant}>=? AND {candidate_instant}<?
                      AND r.multiplier BETWEEN 1 AND ? AND r.crashed IS NOT NULL
                      AND r.quarantined=0 AND r.duplicate_of IS NULL
                ), ranked AS (
                    SELECT *,row_number() OVER (
                        PARTITION BY round_id,completed,multiplier ORDER BY started IS NOT NULL DESC,tie
                    ) AS preference FROM candidates WHERE completed<=?
                ), scores AS MATERIALIZED (
                    SELECT a.*, EXISTS(SELECT 1 FROM candidates b
                        WHERE b.round_id=a.round_id AND b.completed=a.completed AND b.multiplier=a.multiplier
                        AND b.started IS NOT NULL AND a.started IS NOT NULL AND b.started<>a.started
                    ) AS start_conflict
                    FROM ranked a WHERE a.preference=1
                    AND (a.started IS NULL OR a.started<=a.completed OR {int(not by_start)})
                    AND NOT EXISTS (SELECT 1 FROM candidates b
                        WHERE b.round_id=a.round_id AND
                            (b.started=a.started OR b.completed=a.completed)
                            AND (({int(by_start)} AND b.started IS NOT a.started
                                  AND b.started IS NOT NULL AND a.started IS NOT NULL)
                                 OR b.completed<>a.completed OR b.multiplier<>a.multiplier))
                    AND NOT EXISTS (SELECT 1 FROM capture_rounds peer JOIN capture_sessions ps ON ps.id=peer.session_id
                        WHERE peer.round_id=a.round_id AND ps.source IN ('live','recorded')
                         AND completion_instant(peer.started)=a.started AND peer.multiplier IS NOT NULL
                         AND completion_instant(peer.crashed)<=?
                         AND (completion_instant(peer.crashed)<>a.completed OR peer.multiplier<>a.multiplier))
                ), interval_scores AS MATERIALIZED (
                    SELECT *, {stamp} AS score_time FROM scores WHERE {stamp}>=? AND {stamp}<? {wall_filter}
                ), matching AS MATERIALIZED (
                    SELECT * FROM interval_scores WHERE instr(round_id, ?) > 0
                ), totals AS (
                    SELECT (SELECT count(*) FROM interval_scores) AS total, count(*) AS matches,
                           (SELECT tie FROM matching ORDER BY score_time,tie LIMIT 1) AS first_tie,
                           (SELECT tie FROM matching ORDER BY score_time DESC,tie DESC LIMIT 1) AS last_tie
                    FROM matching
                ), page AS (
                    SELECT * FROM matching WHERE 1 {after}
                    ORDER BY score_time {direction}, tie {direction} LIMIT ?
                )
                SELECT * FROM totals LEFT JOIN page ON 1 ORDER BY score_time {direction}, tie {direction}
                """, (min_prefix, max_prefix, lower, upper, float_info.max, microseconds(now),
                      microseconds(now), lower, upper, *wall_bounds, query, *(cursor or ()), limit + 1)).fetchall()
            page = [row for row in result[:limit] if row["round_id"] is not None]
            totals = result[0]
            bounds = (totals["first_tie"], totals["last_tie"])
            times = daily_round_times(db, {key for key in (*bounds, *(row["tie"] for row in page)) if key is not None},
                                      verified_start=by_start)
        items = [{"id": row["round_id"], "occurrence_id": row["occurrence_id"],
                  "multiplier": row["multiplier"], **times[row["tie"]],
                  **({"started_istanbul": None} if row["start_conflict"] else {})} for row in page]
        return {"date": day.isoformat(), "timezone": ISTANBUL.key, "as_of_utc": now, "basis": basis,
                "range_start": start.isoformat(), "range_end_exclusive": end.isoformat(),
                "items": items, "total": totals["total"], "matches": totals["matches"],
                f"first_{stamp}_istanbul": times.get(bounds[0], {}).get(f"{stamp}_istanbul"),
                f"last_{stamp}_istanbul": times.get(bounds[1], {}).get(f"{stamp}_istanbul"),
                "next": [page[-1]["score_time"], page[-1]["tie"]] if len(result) > limit else None}

    def overview(self, window, grouping, include_groups=False):
        with self.lock:
            now = microseconds(utc())
            # Studio selects its distribution, intervals and temporal cohorts here.
            result = self.index.snapshot(now, window, grouping, include_groups=include_groups)
            return {"latest": round_row(result["latest"]) if result["latest"] else None,
                    "total": result["total"], "summary": result["summary"],
                    "groups": [{"group": key, **value} for key, value in list(result["groups"].items())[-90:]],
                    "quality": fields(result, ("overdue", "gaps", "overlaps", "future_dated", "clock_or_latency")),
                    "collector": marker(self.collector_path), "as_of_utc": utc_text(now)}

    def database(self):
        with self.lock:
            if monotonic() - self.inventory_at >= 30:
                result = inventory(self.path)
                self.inventory_value = {key: result[key] for key in
                                        ("rounds", "duplicate_observations", "conflicting_ids", "sources", "evidence",
                                         "stages", "messages", "bytes", "schema_version", "journal_mode", "latest_message")}
                self.inventory_value["as_of_utc"] = utc()
                self.inventory_at = monotonic()
            return self.inventory_value

    def research(self, limit, before):
        versions = (*RESEARCH_VERSIONS, *TOLERANCE_VERSIONS, "offline-research-2", HIGH_VERSION, TIME_VERSION)
        values = ",".join("?" * len(versions))
        with closing(connect(self.path, read_only=True)) as db:
            query = f"""SELECT rowid AS cursor,* FROM research_runs
                WHERE model_version IN ({values}) AND rowid<? ORDER BY rowid DESC LIMIT ?"""
            rows = list(db.execute(query, (*versions, before, limit + 1)))
        items = []
        for row in rows[:limit]:
            try:
                run = decode_run(row)
            except ValueError:
                items.append({"status": "Integrity check failed", "version": row["model_version"]})
                continue
            dataset = fields(run["dataset"], ("rounds", "cutoff"))
            items.append({**fields(run, ("id", "created", "version", "status", "unit", "limit", "shared_rounds",
                                         "reason", "threshold", "selected_on_validation", "single_holdout_improvement",
                                         "eligible_for_live")), "dataset": dataset, "scores": self.validation_scores(run)})
        return {"items": items, "next": rows[limit - 1]["cursor"] if len(rows) > limit else None}

    @staticmethod
    def validation_scores(run):
        version = run["version"]
        if version in TOLERANCE_VERSIONS:
            return [{**fields(item, ("key", "method", "original_status")), **fields(item, SCORE_FIELDS)}
                    for item in run.get("formulas", ())[:60]]
        if version == HIGH_VERSION:
            return [{"method": name.title(), **fields(run[name], (
                "rounds", "positives", "model_brier", "baseline_brier", "corrected_p"))}
                    for name in ("validation", "holdout") if name in run]
        if version == TIME_VERSION:
            return [{"method": name, **fields(values, ("reference", "p", "holm_p", "brier_improvement"))}
                    for name, values in run.get("holdout", {}).get("time_tests", {}).items()]
        if version == "offline-research-2":
            return [{"method": name, **fields(values.get("holdout", {}), ("brier", "log_loss", "auc", "accuracy"))}
                    for name, values in run.get("models", {}).items()]
        return [{"method": candidate.get("method", candidate["id"]), "validation": candidate.get("status"),
                 **fields(candidate.get("holdout", {}).get("metrics", {}), SCORE_FIELDS)}
                for candidate in run.get("candidates", ())[:60]]

    def estimates(self, limit, before):
        with self.lock:
            now = microseconds(utc())
            with closing(connect(self.path, read_only=True)) as db:
                rows = list(db.execute("""SELECT rowid AS cursor,* FROM research_runs WHERE model_version=?
                    AND rowid<? ORDER BY rowid DESC LIMIT ?""", (VERSION, before, limit + 1)))
                records = []
                for row in rows[:limit]:
                    try:
                        records.append(decode_run(row))
                    except ValueError:
                        continue
                items = []
                for record in records:
                    run = annotate(db, record, now)
                    items.append({**fields(run, ("id", "round_id", "occurrence_id", "created", "actual",
                                                 "version", "status", "lead_seconds")),
                                  "cutoff": run["dataset"]["cutoff"],
                                  "formulas": {name: fields(value, FORECAST_FIELDS)
                                               for name, value in run.get("formulas", {}).items() if isinstance(value, dict)},
                                  "automatic": fields(run.get("automatic_formula") or {}, FORECAST_FIELDS)})
            return {"items": items, "next": rows[limit - 1]["cursor"] if len(rows) > limit else None}

    def legacy(self, limit, offset):
        records = list(read_forecast_records(self.path, versions=(), include_legacy=True,
                                             legacy_limit=limit + 1, legacy_offset=offset))
        items = [{**fields(entry["record"], ("round_id", "created", "started", "actual", "estimated_multiplier",
                                              "baseline_multiplier", "multiplier_method", "trained_rounds")),
                  "kind": entry["kind"], "formula_key": entry["formula_key"], "provenance": entry["provenance"]}
                 for entry in records[:limit]]
        return {"items": items, "next": offset + limit if len(records) > limit else None}

    def replay(self):
        with closing(connect(self.path, read_only=True)) as db:
            keys = ",".join("?" * len(RESEARCH_VERSIONS))
            current = tuple(db.execute(f"""SELECT count(*),max(rowid) FROM research_runs
                 WHERE model_version IN ({keys})""", RESEARCH_VERSIONS).fetchone())
        if current != self.archive_key:
            self.archive = load_archive(self.path)
            self.archive_key = current
            self.review.cache_clear()
        return self.archive

    def review(self, unit, limit):
        record, matched = self.archive
        if record is None:
            return {"archive": None, "items": [], "shared_rounds": 0}
        scores = tolerance_review(record, matched=matched, unit=unit, limit=limit, by_range=False, by_date=False)
        metrics = {row["key"]: row for row in scores["formulas"]}
        candidates = []
        registry = definitions()
        for item in record.get("candidates", ()):
            key = item["id"]
            family, version = candidate_metadata(item, record, registry)
            candidates.append({**fields(item, ("id", "method", "expression", "status", "failure_code")),
                               "family": family, "version": version, "has_trace": key in matched[1],
                               "type": classify_candidate(dict(item, formula_family=family)),
                               "archived_metrics": fields(item.get("holdout", {}).get("metrics", {}), SCORE_FIELDS),
                               "metrics": fields(metrics[key], SCORE_FIELDS)})
        return {"archive": fields(record, ("id", "version", "created", "historical_training_provenance")),
                "shared_rounds": scores["shared_rounds"], "baseline": fields(scores["baseline"], SCORE_FIELDS),
                "items": candidates}

    def comparison(self, unit, limit, formula, offset, size, day_from, day_to):
        with self.lock:
            record, (indices, traces) = self.replay()
            review = self.review(unit, limit)
            if formula is None or formula not in traces:
                return {**review, "rows": [], "next": None}
            observed = record["holdout_observations"]
            from .istanbul import istanbul

            def included(index):
                day = istanbul(observed[index]["started"]).date()
                return (day_from is None or day >= day_from) and (day_to is None or day <= day_to)

            if day_from or day_to:
                indices = tuple(index for index in indices if included(index))
            trace = traces[formula]
            rows = []
            for index in indices[offset:offset + size]:
                item = observed[index]
                actual, predicted = item["actual"], trace[index]
                tolerance = tolerance_distance(actual, unit, limit)
                error = abs(actual - predicted)
                rows.append({"id": item["round_id"], "started_utc": item["started"], "actual": actual,
                             "predicted": predicted, "error": error, "relative_error": 100 * error / actual,
                             "within": error <= tolerance + (EPSILON if tolerance else 0)})
            selected = None
            if day_from or day_to:
                baseline = record.get("baseline", {}).get("holdout", {}).get("point")
                selected = fields(point_metrics([observed[index]["actual"] for index in indices],
                                                [trace[index] for index in indices], baseline,
                                                unit=unit, limit=limit), SCORE_FIELDS)
            return {**review, "rows": rows, "selected_metrics": selected,
                    "next": offset + size if offset + size < len(indices) else None}
