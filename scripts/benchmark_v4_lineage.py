"""Measure original ingress lookup and independent feature replay on one synthetic cohort."""

import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from n_crash.datasets import DEVELOPMENT_END, analyze, original_ingress, QualityRules
from n_crash.feature_store import materialize, reference_rows
from n_crash.feed_rounds import LIVE, MATCHING_CRASH_RECEIPTS
from n_crash.model_provenance import state_digest
from n_crash.research_data import select_rounds
from n_crash.storage import connect, initialize


def seed(path, count):
    start = datetime(2025, 1, 1, 12, tzinfo=timezone.utc)

    def timestamp(offset):
        return (start + timedelta(seconds=offset)).isoformat(timespec="microseconds")

    initialize(path)
    with closing(connect(path)) as db, db:
        db.execute("INSERT INTO capture_sessions VALUES (1,'live',?,?,'synthetic performance fixture')",
                   (timestamp(0), timestamp(count * 5 + 3)))
        db.execute("INSERT INTO connections VALUES (1,'fixture',NULL,'fixture',?,NULL)", (timestamp(0),))
        for index in range(1, count + 1):
            key, offset, score = f"feed-{index}", index * 5, 1. + (index % 91) * .08
            db.execute("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                VALUES (1,?,?,?,?,?,?)""", (key, timestamp(offset), timestamp(offset), timestamp(offset + 1), score, LIVE))
            receipt = db.execute("""INSERT INTO raw_messages(session_id,connection,seq,observed,direction,format)
                VALUES (1,'fixture',?,?,'incoming','json')""", (index, timestamp(offset + 2))).lastrowid
            db.execute("INSERT INTO parsed_events VALUES (?,0,'signalr-json','OnCrash',?)",
                       (receipt, json.dumps({"arguments": [{"l": index, "f": score}]})))
            db.execute("INSERT INTO round_events VALUES (1,?,?)", (key, receipt))


def trials(function, repeats=3):
    samples = []
    for _ in range(repeats):
        start = perf_counter()
        result = function()
        samples.append((perf_counter() - start) * 1000)
    return result, {"median_ms": median(samples), "samples_ms": samples}


def benchmark(folder, count):
    with TemporaryDirectory(dir=folder) as directory:
        fixture = Path(directory) / "capture.sqlite3"
        seed(fixture, count)
        profile = materialize(fixture, cutoff=DEVELOPMENT_END)["profile"]
        with closing(connect(fixture, read_only=True)) as db:
            db.execute("BEGIN")
            observations, _, _ = analyze(db, DEVELOPMENT_END, QualityRules())
            lookup = """SELECT (SELECT json_array(m.id,p.ordinal,m.observed,p.body)
                {} ORDER BY m.observed,m.id,p.ordinal LIMIT 1) FROM rounds r WHERE r.session_id=? AND r.round_id=?"""
            plans = {}
            timing = {}
            results = {}
            for strategy, join in (("unordered_join", "JOIN"), ("round_index_first", "CROSS JOIN")):
                sql = lookup.format(MATCHING_CRASH_RECEIPTS.replace("CROSS JOIN", join))
                plans[strategy] = [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + sql, (1, "feed-1"))]
                results[strategy], timing[strategy] = trials(lambda: [db.execute(sql, (item.session, item.identifier))
                                                                      .fetchone()[0] for item in observations])
            if results["unordered_join"] != results["round_index_first"]:
                raise ValueError("Receipt lookup results differ on the matched cohort.")
            provenance, timing["validated_lineage"] = trials(lambda: original_ingress(db, observations))
            if [row["message_id"] for row in provenance] != list(range(1, count + 1)):
                raise ValueError("The matched receipt identities differ from the fixture IDs.")

            select = """SELECT session_id,round_id,name,available,value,evidence,cutoff,input_digest,validation_status
                        FROM candidate_features WHERE profile=?"""
            stored, load = trials(lambda: {tuple(row[:3]): tuple(row) for row in db.execute(select, (profile,))})
            rounds, _ = select_rounds(db, DEVELOPMENT_END)
            replayed, replay = trials(lambda: {row[:3]: row for row in reference_rows(rounds, 5.)})
            if not stored or stored != replayed:
                raise ValueError("Stored features differ from independent replay on the matched cohort.")
            return {"fixture": "deterministic synthetic rounds and parsed receipts", "cutoff": DEVELOPMENT_END,
                    "observations": len(observations), "lineage_sha256": state_digest(provenance),
                    "receipt_query_plans": plans, "receipt_lookup": timing, "exact_receipt_match": True,
                    "features": {"profile": profile, "rows": len(stored), "loading": load,
                                 "independent_replay": replay, "exact_match": True}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--rounds", type=int, default=4096)
    args = parser.parse_args()
    if args.rounds < 40:
        parser.error("Use at least 40 fixture rounds.")
    result = benchmark(args.output.parent, args.rounds)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)


if __name__ == "__main__":
    main()
