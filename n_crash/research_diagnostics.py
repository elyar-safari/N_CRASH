from contextlib import closing
from datetime import datetime
import json
from statistics import median
import subprocess
import sys

from .feed_rounds import recent_lifecycle, round_id, server_time
from .storage import connect


def event_timing(db, limit=5000):
    samples = db.execute("""SELECT m.session_id,m.observed,e.target,e.body FROM parsed_events e
        JOIN raw_messages m ON m.id=e.message_id
        WHERE e.target IN ('OnStart','OnCrash') AND m.direction='incoming' AND e.protocol='signalr-json'
          AND json_type(CASE WHEN json_valid(e.body) THEN e.body END)='object'
        ORDER BY m.id DESC,e.ordinal DESC LIMIT ?""", (limit,)).fetchall()
    seen, delays = {}, []
    order_reversals = 0
    for row in reversed(samples):
        args = json.loads(row["body"]).get("arguments") if row["body"] else None
        if not args or not isinstance(args, list) or not isinstance(args[0], dict):
            continue
        key, timestamp = round_id(args[0].get("l")), server_time(args[0].get("ts"))
        if key is None or timestamp is None:
            continue
        reported = datetime.fromisoformat(timestamp)
        try:
            lag = (datetime.fromisoformat(row["observed"]) - reported).total_seconds()
        except (ValueError, TypeError):
            continue
        identity = (row["session_id"], key)
        delays.append(lag)
        if row["target"] == "OnCrash":
            seen.setdefault(identity, "crash")
        else:
            order_reversals += seen.pop(identity, None) == "crash"
    return {"measured": len(delays), "receipt_minus_server_median_seconds": median(delays) if delays else None,
            "receipt_more_than_30_seconds_after_server": sum(delay > 30 for delay in delays),
            "receipt_more_than_2_seconds_before_server": sum(delay < -2 for delay in delays),
            "starts_after_received_crash": order_reversals,
            "note": "Server and local clocks may differ. Receipt lag is not a network RTT."}


def capture_loss(db):
    row = db.execute("""WITH delivered AS (
        SELECT session_id,connection,min(seq) first_seq,max(seq) last_seq,count(*) count
        FROM raw_messages GROUP BY session_id,connection
        )
        SELECT coalesce(sum(d.last_seq-d.first_seq+1-d.count),0) AS interior,
               coalesce(sum(CASE WHEN w.final_sequence IS NOT NULL AND d.count IS NOT NULL THEN d.first_seq-1 END),0) AS leading,
               coalesce(sum(CASE WHEN w.final_sequence IS NOT NULL AND d.count IS NOT NULL
                                 THEN max(0,w.final_sequence-d.last_seq) END),0) AS trailing,
               coalesce(sum(CASE WHEN d.count IS NULL THEN w.final_sequence END),0) AS wholly_dropped,
               count(w.final_sequence) AS closed_with_watermark
        FROM connections c LEFT JOIN delivered d ON c.session_id=d.session_id AND c.id=d.connection
        LEFT JOIN capture_watermarks w ON c.session_id=w.session_id AND c.id=w.connection""").fetchone()
    return dict(row)


def system_diagnostics(path):
    with closing(connect(path)) as db:
        rounds = db.execute("""SELECT count(*) AS stored,
            count(CASE WHEN started IS NOT NULL AND multiplier IS NULL THEN 1 END) AS incomplete,
            count(CASE WHEN multiplier IS NOT NULL AND (started IS NULL OR crashed IS NULL) THEN 1 END) AS without_full_timing,
            count(CASE WHEN started>crashed THEN 1 END) AS reversed_timestamps
            FROM rounds""").fetchone()
        sockets = db.execute("SELECT count(*),count(closed) FROM connections").fetchone()
        delivery = capture_loss(db)
        receipts = {row["retention"]: row["count"] for row in db.execute(
            "SELECT retention,count(*) AS count FROM capture_receipts GROUP BY retention"
        )}
        lifecycle = recent_lifecycle(db)
        timings = db.execute("""SELECT relay_delay_ms FROM message_arrival
            WHERE relay_delay_ms IS NOT NULL ORDER BY message_id DESC LIMIT 5000""").fetchall()
        delay = [row[0] for row in timings]
        schemas = [dict(row) for row in db.execute("""SELECT target,count(*) AS variants,
             max(last_seen) AS last_seen FROM protocol_schemas GROUP BY target
             HAVING count(*)>1 ORDER BY variants DESC LIMIT 20""")]
        errors = db.execute("SELECT count(*) FROM application_errors").fetchone()[0]
        latest = db.execute("SELECT max(observed) FROM raw_messages").fetchone()[0]
        phase_timing = event_timing(db)
    resources = {"database_bytes": path.stat().st_size}
    try:
        import psutil
        memory = psutil.virtual_memory()
        resources.update(cpu_percent=psutil.cpu_percent(interval=.1), ram_bytes=memory.total,
                         ram_available_bytes=memory.available, process_ram_bytes=psutil.Process().memory_info().rss)
    except ImportError:
        resources["cpu_ram"] = "Install optional psutil diagnostics."
    try:
        gpu = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,memory.used,utilization.gpu", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=2, check=True,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        resources["nvidia_gpu"] = gpu.stdout.splitlines()
    except (OSError, subprocess.SubprocessError):
        resources["nvidia_gpu"] = "NVIDIA diagnostics unavailable."
    return {
        "resources": resources, "round_integrity": dict(rounds), "connections": sockets[0],
        "closed_connections": sockets[1], "delivered_sequence_gaps": delivery["interior"],
        "capture_loss": delivery, "payload_retention": receipts, "recent_round_lifecycle": lifecycle,
        "application_errors": errors, "last_event_utc": latest,
        "relay_delay_ms": {"samples": len(delay), "median": median(delay) if delay else None,
                           "maximum": max(delay) if delay else None},
        "phase_timing": phase_timing,
        "protocol_variants": schemas,
    }
