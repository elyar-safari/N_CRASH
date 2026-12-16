"""Native acceptance for captured occurrence history on disposable data."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from time import monotonic

from PySide6 import QtCore, QtTest, QtWidgets as Qt

from ..feed_rounds import server_time
from ..round_comparison import Query, compare
from ..round_comparison_export import export
from ..storage import SCHEMA_VERSION, TARGET, connect, initialize
from ..tab_capture import TabCapture


START_MS = 1795514400123
DAY_MS = 86_400_000


def seed(path):
    initialize(path)
    with closing(connect(path)) as db:
        capture = TabCapture(db, lambda _: None)
        assert capture.begin(TARGET) == 204
        assert capture.batch([{"kind": "open", "connection": "fixture", "frame": "root",
                               "url": "wss://fixture.invalid"}]) == 204
        session = capture.session
        for i, (start, value) in enumerate(((START_MS, 1.94), (START_MS + DAY_MS, 4.25))):
            batch = [
                {"kind": "message", "connection": "fixture", "seq": i * 2 + n, "direction": "incoming",
                 "summary": [{"target": phase, "l": 42, "ts": stamp, **extra}]}
                for n, phase, stamp, extra in (
                    (1, "OnStart", start, {}), (2, "OnCrash", start + 2000, {"f": value}))
            ]
            assert capture.batch(batch) == 204
        capture.finish()
        # Both the events and session must be inside the established descriptive scope.
        with db:
            db.execute("UPDATE capture_sessions SET started=?,ended=? WHERE id=?",
                       (server_time(START_MS - 3000), server_time(START_MS + DAY_MS + 6000), session))
            for n, message in enumerate(db.execute("SELECT id FROM raw_messages ORDER BY id").fetchall()):
                stamp = server_time(START_MS + (n // 2) * DAY_MS + (n % 2) * 2000 + 500)
                db.execute("UPDATE raw_messages SET observed=? WHERE id=?", (stamp, message[0]))
                if n % 2:
                    db.execute("UPDATE round_occurrences SET crash_received=? WHERE session_id=? AND crash_ms=?",
                               (stamp, session, START_MS + (n // 2) * DAY_MS + 2000))


def run(window, output):
    from ..istanbul import ISTANBUL

    output.mkdir(parents=True)
    db_path = window.v4.capture
    checks = []

    def wait(name, predicate):
        deadline = monotonic() + 20
        while not predicate():
            if monotonic() > deadline:
                raise RuntimeError(name)
            QtTest.QTest.qWait(50)
        checks.append(name)

    wait("Dashboard displayed the latest score and count for both completed occurrences",
         lambda: window.stats_header.text() == "SQLite connected"
         and window.dashboard_values[0].text() == "4.25×" and window.dashboard_values[1].text() == "2")
    start = datetime.fromtimestamp(START_MS / 1000, timezone.utc).astimezone(ISTANBUL)
    end = datetime.fromtimestamp((START_MS + 2 * DAY_MS) / 1000, timezone.utc).astimezone(ISTANBUL)
    explorer = window.v4.round_explorer
    window.open_page("Round Explorer")
    for widgets, date in ((explorer.first, start), (explorer.last, end)):
        widgets[0].setDate(QtCore.QDate(date.year, date.month, date.day))
        widgets[1].setTime(QtCore.QTime(0, 0))
    explorer.apply()
    wait("Round Explorer displayed two separate occurrences for one provider ID",
         lambda: explorer.result and len(explorer.result["rows"]) == 2)
    rows = explorer.result["rows"]
    assert {row["multiplier"] for row in rows} == {1.94, 4.25}
    assert len({row["occurrence_id"] for row in rows}) == 2
    explorer.grab().save(str(output / "round-explorer.png"))
    day = start.date()
    settings = Query(day + timedelta(days=1), (day,), at=start.time(), reference_id="feed-42", tolerance=5)
    comparison = compare(db_path, settings)
    assert comparison["rows"][0]["round"]["multiplier"] == 1.94
    assert comparison["reference"]["multiplier"] == 4.25
    checks.append("Cross-date comparison kept both occurrences and scores")
    with export(db_path, settings, "csv") as stream:
        csv_bytes = stream.read()
    assert b"Round occurrence ID" in csv_bytes and b"feed-42" in csv_bytes
    (output / "comparison.csv").write_bytes(csv_bytes)
    checks.append("Historical comparison exported occurrence IDs")
    window.open_page("Round Tracker")
    from ..storage import utc
    with closing(connect(db_path, read_only=True)) as db:
        session = db.execute("SELECT id FROM capture_sessions WHERE source='live'").fetchone()[0]
    window.selection = lambda: (session, "", utc())
    window.reload_rounds()
    wait("Round Tracker displayed both completed occurrences",
         lambda: window.tables["Round Tracker"].rowCount() == 2)
    window.open_page("Prediction Research")
    Qt.QApplication.processEvents()
    assert window.history_median is not None and window.formula_forecast_view is not None
    window.grab().save(str(output / "prediction-research.png"))
    checks.append("Prediction Research widgets opened in the executable")
    with closing(connect(db_path, read_only=True)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    checks.append("SQLite schema, integrity and foreign keys passed")
    (output / "native-checks.json").write_text(json.dumps(checks, indent=2), encoding="utf-8")

