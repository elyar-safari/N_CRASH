from contextlib import closing
from datetime import datetime, timedelta, timezone

from n_crash.analysis import completed, summarize
from n_crash.istanbul import ISTANBUL
from n_crash.mobile_data import StudioData
from n_crash.round_comparison import Query, compare
from n_crash.round_comparison_export import export
from n_crash.round_explorer import history
from n_crash.round_id_history import lookup
from n_crash.storage import connect
from n_crash.studio.v43_acceptance import START_MS, seed


def test_occurrence_history_desktop_statistics_mobile_and_export(tmp_path):
    database = tmp_path / "capture.sqlite3"
    seed(database)
    clock = datetime.fromtimestamp(START_MS / 1000, timezone.utc).astimezone(ISTANBUL)
    first = clock.date()
    last = first + timedelta(days=1)
    after = last + timedelta(days=1)
    options = {"start": f"{first}T00:00:00", "end": f"{after}T00:00:00", "identifier": "42"}
    rows = history(database, **options)["rows"]
    assert [row["multiplier"] for row in rows] == [4.25, 1.94]
    identifiers = {row["occurrence_id"] for row in rows}
    assert len(identifiers) == 2 and {row["round_id"] for row in rows} == {"feed-42"}
    assert all(".123" in row["start"] for row in rows)
    start = history(database, **options, limit=1)
    assert start["next"] == 1
    assert history(database, **options, limit=1, page=1, as_of=start["as_of"])["rows"] == rows[1:]
    exact = lookup(database, "42", first, last)["rows"]
    assert {row["occurrence_id"] for row in exact} == identifiers
    with closing(connect(database, read_only=True)) as db:
        assert db.execute("SELECT count(*) FROM rounds").fetchone()[0] == 1
        stats = summarize(completed(db, rows[0]["session_id"], occurrence_history=True), 2)
        assert stats["rounds"] == 2
    from types import SimpleNamespace
    from n_crash.gui import Window

    def select(sql):
        with closing(connect(database, read_only=True)) as db:
            return None, db.execute(sql).fetchall()

    activity, dashboard = Window.dashboard_data(SimpleNamespace(query=select))
    assert activity[2] == 2
    assert [tuple(row) for row in dashboard] == [("feed-42", 4.25), ("feed-42", 1.94)]
    query = Query(last, (first,), at=clock.time(), tolerance=1, reference_id="feed-42")
    matches = compare(database, query)
    assert matches["rows"][0]["round"]["multiplier"] == 1.94
    assert matches["reference"]["multiplier"] == 4.25
    with export(database, query, "csv") as exported:
        csv = exported.read().decode("utf-8-sig")
    assert all(identifier in csv for identifier in identifiers)
    mobile = StudioData(database, tmp_path)
    assert mobile.estimates(20, 2**63 - 1) == {"items": [], "next": None}
    recent = mobile.rounds(1, None, "")
    assert recent["items"][0]["occurrence_id"] in identifiers and recent["next"]
    earlier = mobile.rounds(1, *recent["next"])
    assert earlier["items"][0]["occurrence_id"] != recent["items"][0]["occurrence_id"]
    assert earlier["items"][0]["id"] == "feed-42"
    for day, expected in ((first, 1.94), (last, 4.25)):
        item, = mobile.daily_scores(day, 50, "newest", "", None, basis="start")["items"]
        assert item["id"] == "feed-42" and item["occurrence_id"] in identifiers
        assert item["multiplier"] == expected and ".123" in item["started_istanbul"]

