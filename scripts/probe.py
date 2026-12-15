import argparse
from contextlib import closing
from threading import Event, Timer
from urllib.parse import urlsplit

from n_crash.browser import monitor
from n_crash.storage import DATA, connect, initialize

parser = argparse.ArgumentParser()
parser.add_argument("--seconds", type=float, default=25)
args = parser.parse_args()
path = DATA / "databases" / "live-probe.sqlite3"
initialize(path)
stop = Event()
timer = Timer(args.seconds, stop.set)
timer.start()
try:
    monitor(path, stop, print, headless=True)
finally:
    timer.cancel()
with closing(connect(path)) as db:
    session = db.execute("SELECT max(id) FROM capture_sessions").fetchone()[0]
    for table in ("frames", "connections", "raw_messages", "rounds", "application_errors"):
        print(table, db.execute(f"SELECT count(*) FROM {table} WHERE session_id=?", (session,)).fetchone()[0])
    print("Frame hosts:", sorted({urlsplit(row[0]).hostname or "(local)"
                                  for row in db.execute("SELECT url FROM frames WHERE session_id=?", (session,))}))
    print("Socket hosts:", sorted({urlsplit(row[0]).hostname or "(local)"
                                   for row in db.execute("SELECT url FROM connections WHERE session_id=?", (session,))}))
    print("Event names:", [row[0] for row in db.execute(
        "SELECT DISTINCT target FROM parsed_events JOIN raw_messages ON id=message_id WHERE session_id=? AND target IS NOT NULL",
        (session,))])
