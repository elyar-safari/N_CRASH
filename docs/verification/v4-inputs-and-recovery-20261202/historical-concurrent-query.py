from contextlib import closing
from hashlib import file_digest
import json
import multiprocessing
from pathlib import Path
import sqlite3
from statistics import quantiles
from threading import Event, Thread
from time import perf_counter, sleep

from n_crash import experiments
from n_crash.datasets import DEVELOPMENT_END
from n_crash.feed_rounds import store_cdp_rounds
from n_crash.model_provenance import software_identity, state_digest
from n_crash.storage import connect, save_message, utc
from n_crash.v4_health import resources, save_resource_profile
from n_crash.v4_store import initialize

base = Path("build/v4-closeout-acceptance-20261202/historical-queries-20261203")
source = Path("build/v4-final-release/restored-capture.sqlite3")


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def main():
    base.mkdir()
    target = base / "disposable-capture.sqlite3"
    source_before = digest(source)
    with closing(connect(source, read_only=True)) as snapshot, closing(sqlite3.connect(target)) as copy:
        snapshot.backup(copy)
    with closing(connect(target)) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        session = db.execute("INSERT INTO capture_sessions(source,started,status) VALUES (?,?,?)",
                             ("live", utc(), "observing")).lastrowid
        db.execute("INSERT INTO connections VALUES (?,?,?,?,?,NULL)", (session, "history-timing-fixture", None, "ws://127.0.0.1", utc()))
    sidecar = base / "disposable-research.sqlite3"
    profile = base / "resources.json"
    initialize(sidecar)
    save_resource_profile(profile, resources("Balanced"))
    job = experiments.create(sidecar, "Disposable historical query counterpart", "simulation",
                             config=experiments.Configuration(seed=881, draws=1999, size=1024))
    experiments.request(sidecar, job, "queued")
    ctx = multiprocessing.get_context("spawn")
    ending = ctx.Event()
    stop_writer = Event()
    worker = ctx.Process(target=experiments.worker_loop, args=(sidecar, profile, ending), daemon=True)
    calls, errors = [], []

    def write():
        try:
            with closing(connect(target)) as db:
                for seq in range(1, 2501):
                    if stop_writer.wait(.004):
                        break
                    observed = utc()
                    payload = json.dumps({"type": 1, "target": "OnCrash", "arguments": [{"l": 701000+seq, "f": 1.5+seq%23/100}]})
                    with db:
                        message = save_message(db, session, "history-timing-fixture", seq, observed, "incoming", payload,
                                               source="browser_cdp")
                        if message is not None:
                            store_cdp_rounds(db, session, message, observed)
                    calls.append(seq)
        except sqlite3.Error as error:
            errors.append(type(error).__name__)

    writer = Thread(target=write, daemon=True)
    with closing(connect(target, read_only=True)) as db:
        eligible = db.execute("SELECT count(*) FROM rounds WHERE first_seen<?", (DEVELOPMENT_END,)).fetchone()[0]
        assert eligible > 10000
        anchor = tuple(db.execute("""SELECT first_seen,session_id,round_id FROM rounds
                WHERE first_seen<? ORDER BY first_seen,session_id,round_id LIMIT 1 OFFSET 10999""",
                (DEVELOPMENT_END,)).fetchone())
        select = "SELECT first_seen,session_id,round_id,multiplier FROM rounds WHERE first_seen<? "
        order = "ORDER BY first_seen,session_id,round_id "
        queries = {
            "offset paging": (select + order + "LIMIT 100 OFFSET 11000", (DEVELOPMENT_END,)),
            "indexed paging": (select + "AND (first_seen,session_id,round_id)>(?,?,?) " + order + "LIMIT 100", (DEVELOPMENT_END, *anchor)),
            "outcome filter": (select + "AND first_seen>=? AND multiplier>=? " + order + "LIMIT 100",
                               (DEVELOPMENT_END, anchor[0], 2.)),
            "exact round search": (select + "AND round_id=? " + order, (DEVELOPMENT_END, anchor[2])),
        }

        def fetch(sql, params):
            return [tuple(row) for row in db.execute(sql, params)]

        fixed = {name: fetch(*query) for name,query in queries.items()}
        assert fixed["offset paging"] == fixed["indexed paging"] and all(fixed.values())
        samples = {name: [] for name in queries}
        plans = {name: [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + query[0], query[1])]
                 for name,query in queries.items()}
        concurrency = []
        worker.start()
        writer.start()
        try:
            limit = perf_counter()+35
            while perf_counter() < limit and len(concurrency) < 36:
                status = experiments.read(sidecar, job)["experiment"]["state"]
                before = len(calls)
                if status == "running" and before > 0:
                    for name, query in queries.items():
                        then = perf_counter()
                        got = fetch(*query)
                        duration = (perf_counter()-then)*1000
                        assert got == fixed[name]
                        samples[name].append(duration)
                    ending_state = experiments.read(sidecar, job)["experiment"]["state"]
                    concurrency.append({"committed_before": before, "committed_after": len(calls), "worker_after": ending_state})
                if status == "failed" or errors:
                    raise RuntimeError("The disposable concurrent workload failed.")
                sleep(.06)
            assert len(concurrency) == 36 and writer.is_alive()
            assert all(item["worker_after"] == "running" for item in concurrency)
            assert concurrency[-1]["committed_after"] > concurrency[0]["committed_before"]
            done = perf_counter()+45
            while perf_counter() < done and experiments.read(sidecar, job)["experiment"]["state"] == "running":
                sleep(.15)
            result = experiments.read(sidecar, job)
            assert result["experiment"]["state"] == "completed" and not errors
        finally:
            stop_writer.set()
            ending.set()
            writer.join(10)
            worker.join(15)
            if worker.is_alive():
                worker.terminate()
                worker.join(5)
        assert not writer.is_alive() and digest(source) == source_before
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    receipt = {"build": software_identity(), "scope": "Disposable Windows capture restore under concurrent verified CDP-shaped ingestion and isolated CPU jobs",
               "baseline_sha256": source_before, "baseline_unchanged": True, "exclusive_cutoff": DEVELOPMENT_END,
               "eligible_rows": eligible, "verified_writes": len(calls), "worker_result_sha256": result["result_sha256"],
               "sample_overlap": concurrency, "integrity": "ok",
               "queries": {name: {"rows": len(fixed[name]), "result_sha256": state_digest(fixed[name]), "selected_plan": plans[name],
                                  "samples_ms": values, "p95_ms": quantiles(values, n=100, method="inclusive")[94]}
                           for name,values in samples.items()}}
    (base / "receipt.json").write_text(json.dumps(receipt, indent=2)+"\n",encoding="utf-8")
    print(json.dumps({name: row["p95_ms"] for name,row in receipt["queries"].items()}))

if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
