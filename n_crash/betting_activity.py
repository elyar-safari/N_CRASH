"""Read-only research evidence for betting-related feed messages."""

from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from heapq import heappush, heapreplace
from statistics import median

from .betting_features import FEATURES, VERSION as FEATURE_VERSION
from .datasets import research_cutoff
from .feed_rounds import round_id, server_time
from .ingress import receipts_available
from .istanbul import istanbul
from .leakage import canonical
from .research_control import check_cancelled
from .research_data import microseconds, receipt_instant, utc_text
from .storage import connect


VERSION = "betting-activity-evidence-1"
TARGETS = ("OnBets", "OnProfits", "OnTops", "OnStage", "OnStart", "OnCrash", "OnRegistration")
PHASES = {"OnStage": "stage", "OnStart": "start", "OnCrash": "completion"}
FIELDS = ("l", "bid", "n", "q", "ts", "currency", "currencyCode")
UNAVAILABLE = {
    "bet_count": "The feed does not establish that n is a complete bet count.",
    "total_bet_amount": "The meaning, unit, currency and completeness of bid are unverified.",
    "average_bet_amount": "Average stake requires a verified count and total in one unit for the same snapshot.",
    "individual_amount_distribution": "No complete individual stake sample is retained in the qualified input contract.",
    "matched_round_analysis": "A verified round link and a qualified pre-start observation are required.",
}
QUALIFICATION_BLOCKERS = {
    "Bet count semantics": "Define what n counts and which bets the value includes.",
    "Total amount semantics": "Identify whether bid aggregates stakes or represents another provider quantity.",
    "Currency": "Provide the recorded currency or a documented currency rule for every eligible amount.",
    "Amount scale": "Document the scale, including minor units, before interpreting numeric amounts.",
    "Snapshot completeness": "Establish whether each event is complete, incremental, or sampled.",
    "Round association": "Verify the exact provider round link independently of adjacent phase receipts.",
    "Provider timestamps": "Verify the meaning and origin of the candidate provider timestamp.",
    "Receipt timestamps": "Require a verified local receipt strictly before the associated round starts.",
}


@dataclass(slots=True)
class Phase:
    identifier: int
    name: str
    message: int
    ordinal: int
    provider_time: str
    received: int
    pair: tuple | None = None
    pair_received: int | None = None


def events(db, limit):
    def before_cutoff(value):
        instant = receipt_instant(value)
        return instant is not None and instant < limit

    db.create_function("activity_before_cutoff", 1, before_cutoff, deterministic=True)
    has_retention = db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='capture_receipts'").fetchone()
    retention = "c.retention" if has_retention else "NULL"
    retention_join = "LEFT JOIN capture_receipts c ON c.message_id=m.id" if has_retention else ""
    has_ingress = receipts_available(db)
    source = "i.source, i.version" if has_ingress else "NULL AS source, NULL AS version"
    ingress_join = ("LEFT JOIN ingress_normalization i ON i.message_id=m.id AND i.disposition='accepted'"
                    if has_ingress else "")
    fields = ", ".join(f"json_type(body,'$.arguments[0].{field}') AS {field}_type" for field in (*FIELDS, 'f'))
    values = ", ".join(f"CASE WHEN json_type(body,'$.arguments[0].{field}') IN ('integer','real') "
                       f"THEN json_extract(body,'$.arguments[0].{field}') END AS {field}" for field in ('l', 'ts', 'n', 'bid'))
    placeholders = ",".join("?" for _ in TARGETS)
    return db.execute(f"""WITH candidates AS (
        SELECT m.id, m.session_id, m.connection, m.seq, m.observed, p.ordinal, p.target,
               json_valid(p.body) AS valid, CASE WHEN json_valid(p.body) THEN p.body END AS body,
               {retention} AS retention, {source}
        FROM parsed_events p JOIN raw_messages m ON m.id=p.message_id
        {retention_join} {ingress_join}
        WHERE p.target IN ({placeholders}) AND p.protocol='signalr-json' AND m.direction='incoming'
          AND CASE WHEN length(m.observed)=32 AND substr(m.observed,27)='+00:00' THEN m.observed < ?
                   ELSE activity_before_cutoff(m.observed) END
        ) SELECT id,session_id,connection,seq,observed,ordinal,target,valid,retention,source,version,
                 json_type(body,'$.arguments[0]') AS argument_type, {fields}, {values}
          FROM candidates ORDER BY session_id,connection,seq,ordinal""", (*TARGETS, utc_text(limit)))


def signal(value):
    return value if type(value) in (int, float) and 0 <= value <= 1e15 else None


def distribution(values):
    if not values:
        return {"count": 0, "bins": []}
    import numpy as np

    values = np.asarray(values)
    low, middle, high = np.quantile(values, [.05, .5, .95]).tolist()
    if low == high:
        bins = [{"from": low, "to": high, "count": int(np.count_nonzero(values == low))}]
    else:
        counts, bounds = np.histogram(values, bins=20, range=(low, high))
        bins = [{"from": float(start), "to": float(end), "count": int(count)}
                for start, end, count in zip(bounds[:-1], bounds[1:], counts, strict=True)]
    return {"count": len(values), "median": middle, "minimum": float(values.min()), "maximum": float(values.max()),
            "below_bins": int(np.count_nonzero(values < low)), "above_bins": int(np.count_nonzero(values > high)),
            "bins": bins}


def activity_report(path, cutoff=None, *, cancel=None):
    """Count stored events and show feed indicators without assigning stake semantics."""
    cutoff = research_cutoff(cutoff)
    limit = microseconds(cutoff)
    target_counts, checks, phases, sources, field_presence = (Counter() for _ in range(5))
    target_fields = defaultdict(Counter)
    daily = defaultdict(lambda: [[], [], 0])
    hourly = defaultdict(lambda: [[], [], 0])
    intervals, values = defaultdict(Counter), {"n": [], "bid": []}
    preview = []
    digest = sha256()
    chain, phase = None, None

    with closing(connect(path, read_only=True)) as db:
        db.execute("BEGIN")
        for index, row in enumerate(events(db, limit)):
            if index % 2048 == 0:
                check_cancelled(cancel)
            received = receipt_instant(row["observed"])
            if received is None or received >= limit:
                continue
            target = row["target"]
            target_counts[target] += 1
            current = row["session_id"], row["connection"]
            if current != chain:
                chain, phase = current, None
            identifier = round_id(row["l"])
            timing = server_time(row["ts"])
            receipt = utc_text(received)
            provider_time = timing if timing and microseconds(timing) <= received else None
            counts = target_fields[target]
            counts["argument_objects"] += row["argument_type"] == "object"
            counts["round_field"] += identifier is not None
            counts["provider_timestamp_field"] += timing is not None
            counts["numeric_f"] += row["f_type"] in ("integer", "real")
            if target in PHASES:
                if provider_time is None or identifier is None:
                    phase = None
                elif phase is None or (phase.identifier, phase.name) != (identifier, PHASES[target]):
                    phase = Phase(identifier, PHASES[target], row["id"], row["ordinal"], provider_time, received)
            if target != "OnBets":
                digest.update((canonical([VERSION, target, row["id"], row["ordinal"], receipt,
                                          identifier, timing, row["argument_type"], row["f_type"]]) + "\n").encode())
                continue

            local = istanbul(receipt)
            key = local.date().isoformat()
            n, bid = signal(row["n"]), signal(row["bid"])
            context_phase = phase if phase is not None and phase.received <= received else None
            key_phase = context_phase.name if context_phase is not None else "unknown"
            phases[key_phase] += 1
            present = tuple(field for field in FIELDS if row[f"{field}_type"] not in (None, "null"))
            field_presence.update(present)
            checks["malformed_body"] += not row["valid"]
            checks["numeric_pair"] += n is not None and bid is not None
            checks["valid_explicit_round_field"] += identifier is not None
            checks["valid_provider_time_field"] += provider_time is not None
            checks["zero_n"] += n == 0
            checks["zero_bid"] += bid == 0
            checks["fractional_n"] += n is not None and n != int(n)
            checks["recorded_transport_receipt"] += row["source"] is not None
            src, version = row["source"], row["version"]
            sources[(src or "legacy", version or "unavailable", row["retention"] or "unrecorded")] += 1

            if context_phase is not None and n is not None and bid is not None:
                pair = (n, bid)
                if phase.pair is not None and phase.pair_received <= received:
                    changes = intervals[key_phase]
                    changes["adjacent_pairs"] += 1
                    changes["equal_numeric_pairs"] += pair == phase.pair
                    changes["n_decreased"] += n < phase.pair[0]
                    changes["bid_decreased"] += bid < phase.pair[1]
                phase.pair, phase.pair_received = pair, received
            elif phase is not None:
                phase.pair, phase.pair_received = None, None

            for items in (daily[key], hourly[local.hour]):
                items[2] += 1
                if n is not None:
                    items[0].append(n)
                if bid is not None:
                    items[1].append(bid)
            for name, value in (("n", n), ("bid", bid)):
                if value is not None:
                    values[name].append(value)
            context = [context_phase.message, context_phase.ordinal] if context_phase is not None else None
            phase_input = ([context, context_phase.identifier, context_phase.name, context_phase.provider_time]
                           if context_phase is not None else None)
            digest.update((canonical([VERSION, row["id"], row["ordinal"], row["session_id"], row["seq"],
                                      receipt, n, bid, identifier, timing, row["valid"], row["argument_type"], row["f_type"],
                                      present, phase_input, src, version, row["retention"]]) + "\n").encode())
            item = {"message": row["id"], "ordinal": row["ordinal"], "session": row["session_id"],
                    "receipt": receipt, "n": n, "bid": bid, "preceding_phase": key_phase,
                    "phase_receipt": context, "candidate_round_field": identifier,
                    "candidate_provider_time": provider_time, "normalization_version": version}
            entry = (received, row["id"], row["ordinal"], item)
            if len(preview) < 80:
                heappush(preview, entry)
            elif entry[:3] > preview[0][:3]:
                heapreplace(preview, entry)

    def bins(groups, label):
        return [{label: key, "receipts": count, "n_observed": len(n), "bid_observed": len(bid),
                 "n_median": median(n) if n else None, "bid_median": median(bid) if bid else None}
                for key, (n, bid, count) in sorted(groups.items())]

    check_cancelled(cancel)
    return {"version": VERSION, "exclusive_cutoff": cutoff, "observation_clock": "Europe/Istanbul",
            "receipt_identity": "capture message ID and parsed ordinal",
            "input_sha256": digest.hexdigest(), "target_counts": {key: target_counts[key] for key in TARGETS},
            "target_field_coverage": {key: dict(target_fields[key]) for key in TARGETS},
            "on_bets_field_presence": {key: field_presence[key] for key in FIELDS}, "quality": dict(checks),
            "qualification_blockers": QUALIFICATION_BLOCKERS.copy(),
            "normalization": [{"source": key[0], "version": key[1], "retention": key[2], "receipts": value}
                              for key, value in sorted(sources.items())],
            "preceding_phase_counts": dict(phases), "within_phase_pair_changes": dict(intervals),
            "qualified_betting_feature_rows": 0, "unavailable": UNAVAILABLE.copy(),
            "qualified_feature_contract": {"version": FEATURE_VERSION, "features": FEATURES},
            "daily": bins(daily, "date"), "hourly": bins(hourly, "hour"),
            "signal_distributions": {key: distribution(items) for key, items in values.items()},
            "evidence_sample": [entry[-1] for entry in sorted(preview, reverse=True)]}
