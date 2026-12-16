from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from ipaddress import ip_address
import json
import socket
import ssl
from threading import Thread
from time import monotonic, perf_counter, sleep
from types import SimpleNamespace
from urllib.error import URLError

from fastapi.testclient import TestClient
import httpx
import pytest
from starlette.websockets import WebSocketDisconnect
import uvicorn
from websockets.sync.client import connect as websocket_connect

from n_crash.database_intelligence import inventory
from n_crash.formula_forecast import VERSION as FORECAST_VERSION, forecast_key
from n_crash.mobile_api import create_app
from n_crash.mobile_auth import COOKIE, Devices
from n_crash.mobile_reports import PUBLICATIONS, receipt, unpublish
from n_crash import mobile_runtime
from n_crash.mobile_runtime import check_serve_route
from n_crash.mobile_tls import issue, private_ipv4
from n_crash.point_tolerance import tolerance_review
from n_crash.research import insert_run
from n_crash.research_data import load_rounds, utc_text
from n_crash.storage import connect
from n_crash.studio.archive import load_archive

from conftest import append_round, research_export

ORIGIN = "https://studio.example.ts.net"
SECOND = "https://192.168.2.5:8766"


@pytest.fixture
def client(dataset, tmp_path):
    database, _ = dataset
    state = tmp_path / "mobile"
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("fixture", encoding="utf-8")
    with TestClient(create_app(database, state, web, (ORIGIN, SECOND)), base_url=ORIGIN) as browser:
        yield browser, Devices(state / "devices.sqlite3")


def pair(browser, devices):
    code = devices.ticket(ORIGIN)
    response = browser.post("/api/pair", headers={"origin": ORIGIN}, json={"code": code, "label": "Test iPhone"})
    assert response.status_code == 200
    return response, code


def test_pairing_authorization_and_scope(client):
    browser, devices = client
    assert browser.get("/api/rounds").status_code == 401
    response, code = pair(browser, devices)
    cookie = response.headers["set-cookie"]
    assert all(part in cookie for part in ("Secure", "HttpOnly", "SameSite=strict", "Path=/", COOKIE))
    assert "Domain=" not in cookie
    assert browser.post("/api/pair", headers={"origin": ORIGIN}, json={"code": code, "label": "Reuse"}).status_code == 401
    assert browser.get(SECOND + "/api/session", headers={"cookie": f"{COOKIE}={browser.cookies[COOKIE]}"}).status_code == 401
    assert browser.get("/api/session").json()["device"]["label"] == "Test iPhone"
    assert browser.post("/api/logout", headers={"origin": ORIGIN}).status_code == 200
    assert browser.get("/api/session").status_code == 401


def test_daily_scores_uses_exact_istanbul_completion_day(client, dataset, monkeypatch):
    from n_crash import mobile_data

    monkeypatch.setattr(mobile_data, "utc", lambda: "2026-12-11T20:59:59.999999+00:00")
    browser, devices = client
    daily = "/api/daily-scores"
    assert browser.get(daily + "?day=2026-12-11").status_code == 401
    pair(browser, devices)
    path, _ = dataset
    with closing(connect(path)) as db, db:
        session = {}
        for key, source in ((1, "live"), (2, "recorded"), (3, "synthetic")):
            session[key] = db.execute("INSERT INTO capture_sessions (source,started,status) VALUES (?,?,?)",
                                      (source, "2026-12-10T00:00:00+00:00", "closed")).lastrowid
        values = [
            (1, "boundary-before", "2026-12-10T20:59:59.999999+00:00", 1.19),
            (1, "boundary-at", "2026-12-10T21:00:00+00:00", 2.2654321),
            (2, "boundary-at", "2026-12-10T13:00:00-08:00", 2.2654321),
            (1, "other-offset", "2026-12-11T07:00:00.123456+09:00", 4.21),
            (1, "boundary-last", "2026-12-11T20:59:59.999999Z", 3.42),
            (1, "boundary-after", "2026-12-11T21:00:00+00:00", 6.27),
            (1, "incomplete", "2026-12-10T21:00:00+00:00", None),
            (1, "no-completion", None, 1.14),
            (1, "naive-timestamp", "2026-12-11T07:00:00.1", 1.12),
            (1, "invalid-multiplier", "2026-12-11T10:00:00+00:00", float("inf")),
            (1, "ambiguous-id", "2026-12-10T20:12:00+00:00", 5.3),
            (2, "ambiguous-id", "2026-12-10T22:12:00+00:00", 5.3),
            (3, "synthetic-only", "2026-12-10T21:00:01+00:00", 5.3),
        ]
        db.executemany("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                             VALUES (?,?,'2026-12-10T00:00:00Z','2026-12-10T00:00:00Z',?,?,'fixture')""",
                       [(session[key], f"daily-{identifier}", crash, score) for key, identifier, crash, score in values])
    today = browser.get(daily, params={"day": "2026-12-11", "q": "daily-"})
    assert today.headers["cache-control"] == "no-store"
    payload = today.json()
    assert payload["timezone"] == "Europe/Istanbul" and payload["date"] == "2026-12-11"
    assert payload["matches"] == 3
    assert [(row["id"], row["completed_istanbul"], row["multiplier"]) for row in payload["items"]] == [
        ("daily-boundary-last", "2026-12-11T23:59:59.999999+03:00", 3.42),
        ("daily-other-offset", "2026-12-11T01:00:00.123456+03:00", 4.21),
        ("daily-boundary-at", "2026-12-11T00:00:00+03:00", 2.2654321),
    ]
    yesterday = browser.get(daily, params={"day": "2026-12-10", "q": "daily-"}).json()
    assert yesterday["matches"] == 1
    assert [(row["id"], row["completed_istanbul"], row["multiplier"]) for row in yesterday["items"]] == [
        ("daily-boundary-before", "2026-12-10T23:59:59.999999+03:00", 1.19)]
    empty = browser.get(daily + "?day=2026-12-09").json()
    assert (empty["total"], empty["items"], empty["next"]) == (0, [], None)
    assert browser.get(daily + "?day=2026-12-11&after=0").status_code == 422
    assert browser.get(daily + "?day=2026-12-11&limit=101").status_code == 422
    assert browser.get(daily + "?day=0001-01-01").status_code == 422
    assert browser.get(daily + "?day=2026-12-11", headers={"sec-fetch-site": "cross-site"}).status_code == 403


def test_daily_scores_keyset_pagination_keeps_scores_unique_after_new_rounds(client, dataset, monkeypatch):
    from n_crash import mobile_data

    monkeypatch.setattr(mobile_data, "utc", lambda: "2026-10-18T15:00:00+00:00")
    browser, devices = client
    pair(browser, devices)
    path, _ = dataset
    with closing(connect(path)) as db, db:
        session = db.execute("INSERT INTO capture_sessions (source,started,status) VALUES ('live',?,'closed')",
                             ("2026-10-18T08:00:00Z",)).lastrowid
        db.executemany("""INSERT INTO rounds(session_id,round_id,first_seen,crashed,multiplier,evidence)
                             VALUES (?,?,'2026-10-18T08:00:00Z',?,?,'fixture')""",
                       ((session, f"daily-{i:05d}", f"2026-10-18T10:00:{i // 100:02}+00:00", 2 + i / 1000)
                        for i in range(2200)))

    def scores(cursor=None, order="newest", query="", **time_range):
        params = {"day": "2026-10-18", "limit": 100, "order": order, "q": query}
        params.update(time_range)
        if cursor:
            params.update(after=cursor[0], tie=cursor[1])
        response = browser.get("/api/daily-scores", params=params)
        assert response.status_code == 200
        return response.json()

    first = scores()
    assert first["total"] == 2200 and len(first["items"]) == 100
    append_round(path, 401, 4.23, datetime(2026, 10, 18, 11, tzinfo=timezone.utc))
    assert scores()["items"][0]["id"] == "feed-401"
    received = first["items"][:]
    cursor = first["next"]
    while cursor:
        page = scores(cursor)
        assert page["total"] == 2201
        received.extend(page["items"])
        cursor = page["next"]
    assert [row["id"] for row in received] == [f"daily-{i:05d}" for i in range(2199, -1, -1)]
    assert [row["id"] for row in scores(order="oldest")["items"]] == [f"daily-{i:05d}" for i in range(100)]
    subset = scores(query="daily-000")
    assert subset["matches"] == 100 and subset["total"] == 2201 and subset["next"] is None
    assert scores(query="%")["items"] == []
    filtered = scores(start="13:00", end="13:00")
    second = scores(filtered["next"], start="13:00", end="13:00")
    assert filtered["total"] == second["total"] == 2200
    assert second["items"][0]["id"] == "daily-02099"
    assert (filtered["first_completed_istanbul"], filtered["last_completed_istanbul"]) == (
        second["first_completed_istanbul"], second["last_completed_istanbul"])


def test_daily_scores_time_ranges_keep_exact_boundaries_and_matching_extents(client, dataset, monkeypatch):
    from n_crash import mobile_data

    now = "2026-11-02T21:05:10.123456+00:00"
    monkeypatch.setattr(mobile_data, "utc", lambda: now)
    browser, devices = client
    pair(browser, devices)
    path, _ = dataset
    with closing(connect(path)) as db, db:
        session = db.execute("INSERT INTO capture_sessions (source,started,status) VALUES ('recorded',?,'closed')",
                             ("2026-10-17T00:00:00Z",)).lastrowid
        values = [
            ("old-before", "2026-10-18T05:59:59.999999Z"),
            ("old-match-first", "2026-10-18T09:00:00+03:00"),
            ("old-middle", "2026-10-18T15:00:00+08:00"),
            ("old-match-last", "2026-10-18T09:00:59.999999+00:00"),
            ("old-after", "2026-10-18T09:01:00Z"),
            ("rolling-before-three", "2026-11-02T18:05:10.123455Z"),
            ("rolling-first-three", "2026-11-02T18:05:10.123456Z"),
            ("rolling-before-hour", "2026-11-02T20:05:10.123455Z"),
            ("rolling-first-hour", "2026-11-02T20:05:10.123456Z"),
            ("rolling-midnight", "2026-11-02T21:00:00Z"),
            ("rolling-last", "2026-11-02T21:05:10.123455Z"),
            ("rolling-end", now),
        ]
        db.executemany("""INSERT INTO rounds(session_id,round_id,first_seen,crashed,multiplier,evidence)
                             VALUES (?,?,'2026-10-17T00:00:00Z',?,2.25,'fixture')""",
                       ((session, identifier, stamp) for identifier, stamp in values))

    def get(**params):
        response = browser.get("/api/daily-scores", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    interval = {"day": "2026-10-18", "start": "09:00", "end": "12:00"}
    result = get(**interval, q="old-match", limit=1, order="oldest")
    assert (result["total"], result["matches"]) == (3, 2)
    assert result["range_start"] == "2026-10-18T09:00:00+03:00"
    assert result["range_end_exclusive"] == "2026-10-18T12:01:00+03:00"
    assert result["first_completed_istanbul"] == "2026-10-18T09:00:00+03:00"
    assert result["last_completed_istanbul"] == "2026-10-18T12:00:59.999999+03:00"
    assert result["items"][0]["id"] == "old-match-first"
    assert get(**interval, q="old-match", limit=1, order="oldest", after=result["next"][0],
               tie=result["next"][1])["items"][0]["id"] == "old-match-last"
    assert [item["id"] for item in get(day="2026-10-18", start="12:00", end="12:00")["items"]] == ["old-match-last"]
    empty = get(day="2026-10-18", start="13:15", end="14:00")
    assert (empty["total"], empty["items"], empty["first_completed_istanbul"], empty["last_completed_istanbul"]) == (
        0, [], None, None)
    for invalid in ({"day": "2026-10-18", "start": "12:00"},
                    {"day": "2026-10-18", "start": "12:00", "end": "09:00"},
                    {"day": "2026-10-18", "start": "24:00", "end": "24:00"},
                    {"day": "2026-10-18", "window": "last_hour"}, {}):
        assert browser.get("/api/daily-scores", params=invalid).status_code == 422

    hour = get(window="last_hour", order="oldest")
    assert hour["date"] == "2026-11-03"
    assert hour["range_start"] == "2026-11-02T23:05:10.123456+03:00"
    assert hour["range_end_exclusive"] == "2026-11-03T00:05:10.123456+03:00"
    assert [item["id"] for item in hour["items"]] == ["rolling-first-hour", "rolling-midnight", "rolling-last"]
    three = get(window="last_3_hours", order="oldest")
    assert three["range_start"] == "2026-11-02T21:05:10.123456+03:00"
    assert [item["id"] for item in three["items"]] == [
        "rolling-first-three", "rolling-before-hour", "rolling-first-hour", "rolling-midnight", "rolling-last"]


def test_daily_scores_respects_historical_istanbul_clock_changes(client, dataset):
    browser, devices = client
    pair(browser, devices)
    path, _ = dataset
    with closing(connect(path)) as db, db:
        session = db.execute("INSERT INTO capture_sessions (source,started,status) VALUES ('recorded',?,'closed')",
                             ("2015-01-01T00:00:00Z",)).lastrowid
        values = [("skipped-before", "2015-03-29T00:59:59.999999Z"), ("skipped-first", "2015-03-29T01:00:00Z"),
                  ("skipped-last", "2015-03-29T01:15:59.999999Z"), ("skipped-after", "2015-03-29T01:16:00Z"),
                  ("repeated-first", "2015-11-08T00:35:00Z"), ("repeated-between", "2015-11-08T01:00:00Z"),
                  ("repeated-last", "2015-11-08T01:35:00Z")]
        db.executemany("""INSERT INTO rounds(session_id,round_id,first_seen,crashed,multiplier,evidence)
                             VALUES (?,?,'2015-01-01T00:00:00Z',?,1.87,'fixture')""",
                       ((session, identifier, stamp) for identifier, stamp in values))

    skipped = browser.get("/api/daily-scores", params={"day": "2015-03-29", "start": "03:30", "end": "04:15"}).json()
    assert [row["id"] for row in skipped["items"]] == ["skipped-last", "skipped-first"]
    repeated = browser.get("/api/daily-scores", params={"day": "2015-11-08", "start": "03:35", "end": "03:35"}).json()
    assert [row["completed_istanbul"] for row in repeated["items"]] == [
        "2015-11-08T03:35:00+02:00", "2015-11-08T03:35:00+03:00"]


def test_daily_scores_preserves_distinct_start_crash_and_matching_receipt(client, dataset, tmp_path, monkeypatch):
    from n_crash import mobile_data
    from n_crash.analysis import import_rounds
    from n_crash.chart_rounds import EVIDENCE
    from n_crash.feed_rounds import link
    from n_crash.storage import save_message

    monkeypatch.setattr(mobile_data, "utc", lambda: "2026-12-11T12:00:00+00:00")
    browser, devices = client
    pair(browser, devices)
    path, _ = dataset
    started = datetime(2026, 12, 10, 20, 59, 59, 785000, tzinfo=timezone.utc)
    received = "2026-12-10T21:00:02.135700+00:00"
    append_round(path, 6109, 2.47, started, received=received)
    append_round(path, 6110, 2.1, datetime(2026, 12, 10, 21, 0, 3, 300000, tzinfo=timezone.utc),
                 received="2026-12-10T21:00:05+00:00")
    with closing(connect(path)) as db, db:
        session, before = db.execute("SELECT session_id,first_seen FROM rounds WHERE round_id='feed-6109'").fetchone()
        original = tuple(db.execute("SELECT started,crashed FROM rounds WHERE round_id='feed-6109'").fetchone())
        assert before != received
        # An earlier linked event with the same ID and score refers to a different instant.
        previous_event = {"type": 1, "target": "OnCrash", "arguments": [
            {"l": 6109, "f": 2.47, "ts": int(started.timestamp() * 1000)}]}
        message = save_message(db, session, "fixture", 3, "2026-12-10T21:00:01.120000+00:00", "incoming",
                               json.dumps(previous_event) + "\x1e")
        assert db.execute("SELECT target FROM parsed_events WHERE message_id=?", (message,)).fetchone()[0] == "OnCrash"
        link(db, session, "feed-6109", message)
        db.execute("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                      VALUES (?,'screen-exact-fixture','2026-12-10T21:00:10Z',NULL,'2026-12-10T21:00:11.495821Z',2,?)""",
                   (session, EVIDENCE))
    archive = tmp_path / "recorded.csv"
    archive.write_text("round_id,started,crashed,multiplier,evidence\n"
                       "recorded-seconds,2026-12-10T23:45:08+02:00,2026-12-10T23:45:10+02:00,1.75,recorded\n", encoding="utf-8")
    import_rounds(path, archive, "recorded")
    response = browser.get("/api/daily-scores", params={"day": "2026-12-11", "start": "00:00", "end": "00:59"})
    assert response.status_code == 200
    rows = {row["id"]: row for row in response.json()["items"]}
    assert rows["feed-6109"]["occurrence_id"]
    assert {k: v for k, v in rows["feed-6109"].items() if k != "occurrence_id"} == {"id": "feed-6109", "multiplier": 2.47,
        "started_istanbul": "2026-12-10T23:59:59.785+03:00", "completed_istanbul": "2026-12-11T00:00:00.485+03:00",
        "received_istanbul": "2026-12-11T00:00:02.135700+03:00", "timing_approximate": False}
    assert rows["recorded-seconds"]["completed_istanbul"] == "2026-12-11T00:45:10+03:00"
    assert rows["recorded-seconds"]["started_istanbul"] == "2026-12-11T00:45:08+03:00"
    assert rows["recorded-seconds"]["received_istanbul"] is None
    assert rows["feed-6110"]["completed_istanbul"] == "2026-12-11T00:00:04.000+03:00"
    assert rows["feed-6110"]["received_istanbul"] == "2026-12-11T00:00:05+03:00"
    assert rows["screen-exact-fixture"]["completed_istanbul"] == "2026-12-11T00:00:11.495821+03:00"
    assert rows["screen-exact-fixture"]["timing_approximate"]
    assert rows["screen-exact-fixture"]["received_istanbul"] is None
    assert response.json()["first_completed_istanbul"] == rows["feed-6109"]["completed_istanbul"]
    with closing(connect(path, read_only=True)) as db:
        assert tuple(db.execute("SELECT started,crashed FROM rounds WHERE round_id='feed-6109'").fetchone()) == original
        assert db.execute("SELECT observed FROM raw_messages WHERE session_id=? AND seq=2", (session,)).fetchone()[0] == received


def test_daily_scores_start_basis_filters_and_paginates_verified_starts(client, dataset, monkeypatch):
    from n_crash import mobile_data
    from n_crash.chart_rounds import EVIDENCE

    monkeypatch.setattr(mobile_data, "utc", lambda: "2026-12-11T02:00:00+00:00")
    browser, devices = client
    assert browser.get("/api/daily-scores?day=2026-12-10&basis=start").status_code == 401
    pair(browser, devices)
    path, _ = dataset
    with closing(connect(path)) as db, db:
        sessions = [db.execute("INSERT INTO capture_sessions (source,started,status) VALUES (?,?,?)",
                               (source, "2026-12-10T00:00:00Z", "closed")).lastrowid
                    for source in ("recorded", "recorded", "live")]
        rows = [
            (0, "basis-first-start", "2026-12-10T20:58:00.123456Z", "2026-12-10T21:01:17Z", 8.25, "recorded"),
            (0, "basis-last-start", "2026-12-10T22:59:00.485+02:00", "2026-12-10T20:59:56Z", 2.47, "recorded"),
            (0, "basis-before-start", "2026-12-10T20:57:59.999999Z", "2026-12-10T20:58:15Z", 3.25, "recorded"),
            (0, "basis-next-day", "2026-12-10T21:00:00Z", "2026-12-10T21:00:30Z", 1.57, "recorded"),
            (0, "basis-missing-start", None, "2026-12-10T20:58:10Z", 1.48, "recorded"),
            (0, "basis-invalid-start", "2026-12-10T20:59:45Z", "2026-12-10T20:59:42Z", 5.21, "recorded"),
            (0, "basis-conflicting-start", "2026-12-10T20:58:40Z", "2026-12-10T20:59:10Z", 1.31, "recorded"),
            (1, "basis-conflicting-start", "2026-12-10T20:58:42Z", "2026-12-10T20:59:10Z", 1.31, "recorded"),
            (0, "basis-recovered-start", None, "2026-12-10T20:59:54Z", 1.35, "recorded"),
            (1, "basis-recovered-start", "2026-12-10T20:58:59Z", "2026-12-10T20:59:54Z", 1.35, "recorded"),
            (2, "basis-chart-estimate", "2026-12-10T20:58:54Z", "2026-12-10T20:59:01Z", 1.98, EVIDENCE),
        ]
        db.executemany("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                             VALUES (?,?,'2026-12-10T20:00:00Z',?,?,?,?)""",
                       [(sessions[index], identifier, start, crash, multiplier, evidence)
                        for index, identifier, start, crash, multiplier, evidence in rows])

    def get(**arguments):
        response = browser.get("/api/daily-scores", params={"day": "2026-12-10", "start": "23:58", "end": "23:59",
                                                            "q": "basis-", **arguments})
        assert response.status_code == 200
        return response.json()

    first = get(basis="start", limit=1)
    assert (first["basis"], first["matches"]) == ("start", 3)
    assert (first["first_started_istanbul"], first["last_started_istanbul"]) == (
        "2026-12-10T23:58:00.123456+03:00", "2026-12-10T23:59:00.485+03:00")
    assert first["items"][0]["id"] == "basis-last-start" and first["items"][0]["multiplier"] == 2.47
    assert first["items"][0]["started_istanbul"] == first["last_started_istanbul"]
    next_page = get(basis="start", after=first["next"][0], tie=first["next"][1])
    assert [(row["id"], row["multiplier"]) for row in next_page["items"]] == [
        ("basis-recovered-start", 1.35), ("basis-first-start", 8.25)]
    assert next_page["items"][1]["completed_istanbul"] == "2026-12-11T00:01:17+03:00"
    assert [row["id"] for row in get(basis="start", order="oldest")["items"]] == [
        "basis-first-start", "basis-recovered-start", "basis-last-start"]
    prior = {row["id"]: row for row in get()["items"]}
    assert "basis-first-start" not in prior and prior["basis-missing-start"]["started_istanbul"] is None
    assert prior["basis-conflicting-start"]["started_istanbul"] is None
    day_after = browser.get("/api/daily-scores?day=2026-12-11&basis=start&q=basis-").json()
    assert [row["id"] for row in day_after["items"]] == ["basis-next-day"]


def test_remote_mode_requires_private_proxy_identity_and_device_pairing(dataset, tmp_path):
    database, _ = dataset
    state, web = tmp_path / "private-mobile", tmp_path / "private-web"
    web.mkdir()
    (web / "index.html").write_text("fixture", encoding="utf-8")
    headers = {"tailscale-user-login": "fixture@tailnet.test", "origin": ORIGIN}
    with TestClient(create_app(database, state, web, (ORIGIN,), require_tailnet=True), base_url=ORIGIN) as browser:
        assert browser.get("/api/verified-studies").status_code == 403
        assert browser.get("/api/verified-studies", headers=headers).status_code == 401
        devices = Devices(state / "devices.sqlite3")
        code = devices.ticket(ORIGIN)
        response = browser.post("/api/pair", headers=headers, json={"code": code, "label": "Fixture iPhone"})
        assert response.status_code == 200
        assert browser.get("/api/verified-studies", headers=headers).json() == {"items": []}
        with pytest.raises(WebSocketDisconnect):
            with browser.websocket_connect(ORIGIN.replace("https:", "wss:") + "/api/sync", headers={"origin": ORIGIN}):
                pass
        with browser.websocket_connect(ORIGIN.replace("https:", "wss:") + "/api/sync", headers=headers) as socket:
            assert socket.receive_json()["type"] == "revision"
            socket.send_json({"type": "unsupported_client_message"})
            with pytest.raises(WebSocketDisconnect) as closed:
                socket.receive_json()
            assert closed.value.code == 1008


def test_private_serve_diagnostics_reject_public_and_wrong_targets():
    endpoint = "studio.example.ts.net:443"
    route = {"TCP": {"443": {"HTTPS": True}},
             "Web": {endpoint: {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8765"}}}}}
    assert check_serve_route(ORIGIN, route)["status"] == "ready"
    assert check_serve_route(ORIGIN, {**route, "AllowFunnel": {endpoint: True}})["status"] == "public_route"
    route["Web"][endpoint]["Handlers"]["/"]["Proxy"] = "http://127.0.0.1:8766"
    assert check_serve_route(ORIGIN, route)["status"] == "missing_route"


def test_remote_connection_diagnostics_identify_the_first_actionable_failure(dataset, tmp_path, monkeypatch):
    mobile_runtime.write_json(tmp_path / "config.json", {"remote": ORIGIN, "database": str(dataset[0])})
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.setattr(mobile_runtime, "which", lambda _: None)
    assert mobile_runtime.diagnose_remote(tmp_path)["status"] == "tailscale_unavailable"
    monkeypatch.setattr(mobile_runtime, "which", lambda _: "fixture-tailscale")
    endpoint = "studio.example.ts.net:443"
    route = {"TCP": {"443": {"HTTPS": True}},
             "Web": {endpoint: {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8765"}}}}}
    network = {"BackendState": "Stopped"}

    def run(arguments, **_options):
        assert arguments[-1] == "--json" and arguments[1] in {"status", "serve"}
        return SimpleNamespace(stdout=json.dumps(network if arguments[1] == "status" else route).encode())

    monkeypatch.setattr(mobile_runtime.subprocess, "run", run)
    assert mobile_runtime.diagnose_remote(tmp_path)["status"] == "tailscale_disconnected"
    network.update(BackendState="Running", Self={"Online": True})
    monkeypatch.setattr(mobile_runtime, "is_up", lambda: False)
    assert mobile_runtime.diagnose_remote(tmp_path)["status"] == "service_stopped"
    assert mobile_runtime.diagnose_remote(tmp_path, probe_https=False)["status"] == "ready"
    monkeypatch.setattr(mobile_runtime, "is_up", lambda: True)

    def failed_https(_origin):
        raise URLError("fixture TLS error")

    monkeypatch.setattr(mobile_runtime, "remote_health", failed_https)
    assert mobile_runtime.diagnose_remote(tmp_path)["status"] == "https_unavailable"
    monkeypatch.setattr(mobile_runtime, "remote_health", lambda origin: origin == ORIGIN)
    assert mobile_runtime.diagnose_remote(tmp_path)["status"] == "ready"
    route["TCP"]["443"]["HTTPS"] = False
    missing_route = mobile_runtime.diagnose_remote(tmp_path)
    assert missing_route["status"] == "missing_route" and "tailscale serve --bg --https=443" in missing_route["detail"]
    route["TCP"]["443"]["HTTPS"] = True
    lost_db = tmp_path / "not-a-capture.sqlite3"
    mobile_runtime.write_json(tmp_path / "config.json", {"remote": ORIGIN, "database": str(lost_db)})
    assert mobile_runtime.diagnose_remote(tmp_path)["status"] == "database_unavailable"
    assert not lost_db.exists()


def test_compact_registry_is_complete_and_fits_the_existing_offline_cache(client):
    browser, devices = client
    pair(browser, devices)
    full = browser.get("/api/registry").json()["items"]
    compact = browser.get("/api/registry?view=compact")
    assert compact.status_code == 200 and len(compact.content) < 192_000
    assert [row["key"] for row in full] == [row["key"] for row in compact.json()["items"]]


def test_ai_report_publication_is_sanitized_read_only_and_requires_exact_approval(client, tmp_path):
    browser, devices = client
    state = tmp_path / "mobile"
    export = research_export(tmp_path / "windows-export.json")
    fingerprint = sha256(export.read_bytes()).hexdigest()
    assert browser.get("/api/ai-reports").status_code == 401
    pair(browser, devices)
    assert browser.get("/api/ai-reports").json() == {"items": [], "next": None}
    assert not (state / PUBLICATIONS).exists()
    preview = receipt(state, export)
    assert not (state / PUBLICATIONS).exists()
    with pytest.raises(ValueError, match="exact SHA-256"):
        receipt(state, export, "0" * 64)
    approved = receipt(state, export, preview["approval_sha256"])["published"]
    assert receipt(state, export, preview["approval_sha256"]) == {"published": approved}

    second = research_export(tmp_path / "second.json", "b" * 32)
    receipt(state, second, receipt(state, second)["approval_sha256"])
    first_page = browser.get("/api/ai-reports?limit=1")
    assert first_page.headers["cache-control"] == "no-store"
    assert first_page.json()["items"][0]["id"] != approved
    archived = browser.get(f"/api/ai-reports?limit=1&before={first_page.json()['next']}")
    assert archived.json() == {"items": [preview["report"]], "next": None}
    assert not any(value in archived.text for value in ("Private prose", "Local-only fixture title", "a" * 32))
    report = archived.json()["items"][0]
    assert report["disagreements"] == [{"left": 1, "right": 2, "resolved": True}]
    assert [row["verification"] for row in report["findings"]] == ["verified", "rejected"]
    assert report["findings"][0]["usage"] == {"input_tokens": 12, "output_tokens": 8}
    assert browser.post("/api/ai-reports", json={}).status_code == 405

    edited = json.loads(export.read_text(encoding="utf-8"))
    edited["reports"][0]["report"]["expression"] = "1+1"
    second.write_text(json.dumps(edited), encoding="utf-8")
    with pytest.raises(ValueError, match="intact, closed Research Center export"):
        receipt(state, second)
    assert sha256(export.read_bytes()).hexdigest() == fingerprint
    assert unpublish(state, approved) and not unpublish(state, approved)
    assert all(row["id"] != approved for row in browser.get("/api/ai-reports").json()["items"])
    assert devices.revoke(devices.list()[0]["id"])
    unauthorized = browser.get("/api/ai-reports")
    assert unauthorized.status_code == 401 and "Generate a new pairing QR" in unauthorized.text


def test_v4_verified_study_projection_matches_immutable_windows_archive(tmp_path):
    from n_crash import experiments, v4_verification
    from n_crash.v4_store import research_path
    from tests.test_registry_calendar import calendar_fixture

    capture, old, cohort = calendar_fixture(tmp_path)
    archive = research_path(capture)
    # SQLite's online backup copies the committed dataset including any WAL frames.
    with closing(connect(old, read_only=True)) as source, closing(connect(archive)) as copy:
        source.backup(copy)
    identifier = experiments.create(archive, "Hidden Windows fixture name", "parametric-copula", dataset=cohort["id"],
                                    config=experiments.Configuration(size=16, draws=20))
    experiments.request(archive, identifier, "queued")
    assert experiments.run_one(archive) == identifier
    receipt = v4_verification.verify(archive, identifier)
    assert receipt["passed"]
    state, web = tmp_path / "mobile", tmp_path / "mobile-web"
    web.mkdir()
    web.joinpath("index.html").write_text("fixture", encoding="utf-8")
    inputs = {p: sha256(p.read_bytes()).hexdigest() for p in (capture, archive)}
    with TestClient(create_app(capture, state, web, (ORIGIN,)), base_url=ORIGIN) as browser:
        pair(browser, Devices(state / "devices.sqlite3"))
        response = browser.get("/api/verified-studies")
        study, = response.json()["items"]
        assert study["result_sha256"] == receipt["result_sha256"]
        assert study["verification_sha256"] == v4_verification.receipt(archive, identifier)["verification_sha256"]
        assert set(study) == {"method", "version", "sample_size", "created", "result_sha256", "verification_sha256"}
        assert identifier not in response.text and cohort["id"] not in response.text
        assert "Hidden Windows fixture name" not in response.text
    assert all(sha256(p.read_bytes()).hexdigest() == digest for p, digest in inputs.items())


def test_ticket_is_single_use_even_with_concurrent_claims(tmp_path):
    store = Devices(tmp_path / "devices.sqlite3")
    code = store.ticket(ORIGIN)
    with ThreadPoolExecutor(8) as workers:
        outcomes = list(workers.map(lambda _: store.claim(code, "iPhone", ORIGIN), range(8)))
    assert sum(outcome is not None for outcome in outcomes) == 1
    code = store.ticket(ORIGIN)
    with closing(store.connect()) as db, db:
        db.execute("UPDATE pairing SET expires=0")
    assert store.claim(code, "Expired", ORIGIN) is None


def test_origin_headers_request_limits_and_raw_data_exclusion(client):
    browser, devices = client
    code = devices.ticket(ORIGIN)
    values = {"code": code, "label": "Test"}
    assert browser.post("/api/pair", json=values).status_code == 403
    assert browser.post("/api/pair", headers={"origin": "https://other.example"}, json=values).status_code == 403
    assert browser.post("/api/pair", headers={"origin": SECOND}, json=values).status_code == 403
    assert browser.post("/api/pair", headers={"origin": ORIGIN, "content-type": "application/json"},
                        content=" " * 1025).status_code == 413
    pair(browser, devices)
    assert browser.get("/api/rounds?limit=101").status_code == 422
    assert browser.get("/api/session", headers={"host": "external.example"}).status_code == 421
    assert browser.get("/api/rounds", headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert browser.get("/api/raw_messages").status_code == 404
    assert browser.get("/api/../devices.sqlite3").status_code == 404
    assert browser.get("/docs").status_code == 404
    response = browser.get("/api/rounds")
    assert response.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert set(response.json()["items"][0]) == {"id", "started_utc", "completed_utc", "received_utc", "multiplier"}
    assert "fixture.example" not in browser.get("/api/database").text


def test_round_pagination_and_authoritative_results(client, dataset):
    browser, devices = client
    path, saved = dataset
    pair(browser, devices)
    expected, _ = load_rounds(path, read_only=True)
    response = browser.get("/api/rounds?limit=30").json()
    first = response["items"]
    cursor = response["next"]
    second = browser.get("/api/rounds", params={"limit": 30, "before": cursor[0], "identifier": cursor[1]}).json()
    observed = [(item["id"], item["multiplier"]) for item in first + second["items"]]
    assert observed == [(item.identifier, item.multiplier) for item in reversed(expected)]
    assert second["next"] is None
    assert browser.get("/api/research").json()["items"][0]["id"] == saved["id"]
    assert browser.get("/api/database").json()["rounds"] == inventory(path)["rounds"]
    replay, matched = load_archive(path)
    truth = tolerance_review(replay, unit="relative", limit=10, matched=matched)
    result = browser.get("/api/comparison?unit=relative&tolerance=10&formula=rolling-fixture&size=20").json()
    page_two = browser.get("/api/comparison?unit=relative&tolerance=10&formula=rolling-fixture&size=20&offset=20").json()
    assert result["shared_rounds"] == truth["shared_rounds"]
    assert result["items"][0]["metrics"]["mae"] == truth["formulas"][0]["mae"]
    assert result["items"][0]["metrics"]["within_selected_pct"] == truth["formulas"][0]["within_selected_pct"]
    assert result["rows"][0]["predicted"] == 2.3 and result["next"] == 20
    assert page_two["rows"][0]["id"] != result["rows"][0]["id"]


def test_socket_revision_recovery_and_revocation(client, dataset):
    browser, devices = client
    endpoint = ORIGIN.replace("https:", "wss:") + "/api/sync"
    with pytest.raises(WebSocketDisconnect):
        with browser.websocket_connect(endpoint, headers={"origin": ORIGIN}):
            pytest.fail("Unauthenticated upgrade succeeded")
    pair(browser, devices)
    with pytest.raises(WebSocketDisconnect):
        with browser.websocket_connect(endpoint, headers={"origin": SECOND}):
            pytest.fail("Cross-origin upgrade succeeded")
    with browser.websocket_connect(endpoint, headers={"origin": ORIGIN}) as socket:
        before = socket.receive_json()
        append_round(dataset[0], 57, 8.7, datetime.now(timezone.utc) - timedelta(seconds=15))
        for _ in range(3):
            current = socket.receive_json()
            if current["revision"] != before["revision"]:
                break
        assert current["type"] == "revision"
        latest = browser.get("/api/rounds").json()
        assert latest["items"][0]["multiplier"] == 8.7
        # Wait for the ASGI handler to close before TestClient cancels its task.
        socket.send_json({"type": "unsupported_client_message"})
        with pytest.raises(WebSocketDisconnect) as disconnected:
            socket.receive_json()
        assert disconnected.value.code == 1008
    append_round(dataset[0], 58, 7.0, datetime.now(timezone.utc) - timedelta(seconds=4))
    with browser.websocket_connect(endpoint, headers={"origin": ORIGIN}) as socket:
        assert socket.receive_json()["type"] == "revision"
        delta = browser.get("/api/rounds", params={"known": latest["snapshot"]}).json()
        assert [row["multiplier"] for row in delta["items"]] == [7.0]
        assert delta["order"][:2] == ["feed-58", "feed-57"]
        assert devices.revoke(devices.list()[0]["id"])
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_json()
        assert closed.value.code == 4001
    assert browser.get("/api/rounds").status_code == 401


def test_frozen_estimate_keeps_cutoff_and_score_and_omits_extra_fields(client, dataset):
    browser, devices = client
    path, _ = dataset
    pair(browser, devices)
    rounds, _ = load_rounds(path)
    latest = rounds[-1]
    created = utc_text(latest.start - 1_000_000)
    cutoff = utc_text(latest.start - 2_000_000)
    identifier = forecast_key(latest.identifier)
    with closing(connect(path)) as db, db:
        insert_run(db, identifier, created, {
            "dataset": {"cutoff": cutoff, "sha256": "fixture-input"},
            "round_id": latest.identifier, "formulas": {"rolling": {"value": 2.41, "n": 28, "unknown": "excluded"}},
            "stage_received": utc_text(latest.start - 3_000_000),
        }, {}, FORECAST_VERSION)
    response = browser.get("/api/estimates")
    assert response.status_code == 200
    item = response.json()["items"][0]
    assert (item["id"], item["cutoff"], item["actual"]) == (identifier, cutoff, None)
    assert item["status"] == "Archived · occurrence unverified"
    assert "lead_seconds" not in item
    assert item["formulas"]["rolling"] == {"value": 2.41, "n": 28}

    from n_crash.occurrences import save_prediction, score_pending
    from n_crash.feed_rounds import store_round_event
    from n_crash.storage import save_message, utc

    with closing(connect(path)) as db, db:
        target = db.execute("SELECT * FROM round_occurrences WHERE session_id=? AND provider_id=?",
                            (latest.session, latest.identifier)).fetchone()
        stage_time = utc_text(latest.start - 3_000_000)
        fields = {"l": target["provider_round_id"], "ts": (latest.start - 3_000_000) // 1000}
        message = save_message(db, latest.session, target["connection"], 3, stage_time, "incoming",
                               json.dumps({"type": 1, "target": "OnStage", "arguments": [fields]}) + "\x1e")
        store_round_event(db, latest.session, message, stage_time, "OnStage", fields)
        canonical = forecast_key(target["id"])
        save_prediction(db, canonical, target["id"], created, cutoff, "formula", "Rolling", FORECAST_VERSION,
                        "rolling", "a" * 64, {"rolling": 2.41})
        score_pending(db, target["id"], utc())
        insert_run(db, canonical, created, {"dataset": {"cutoff": cutoff, "sha256": "fixture-input"},
                   "round_id": latest.identifier, "occurrence_id": target["id"],
                   "formulas": {"rolling": {"value": 2.41}}}, {}, FORECAST_VERSION)
    scored = browser.get("/api/estimates").json()["items"][0]
    assert (scored["id"], scored["actual"], scored["status"], scored["lead_seconds"]) == (
        canonical, latest.multiplier, "Scored · pre-start", 1.0)


def test_loopback_scope_and_private_certificate(tmp_path):
    with pytest.raises(ValueError):
        private_ipv4("8.8.8.8")
    address = private_ipv4("192.168.10.59")
    fingerprint = issue(tmp_path, address)
    certificate = (tmp_path / "N_CRASH_LAN_Root.cer").read_bytes()
    assert sha256(certificate).hexdigest() == fingerprint
    ctx = ssl.create_default_context(cadata=ssl.DER_cert_to_PEM_cert(certificate))
    assert ctx.check_hostname
    assert ctx.verify_mode == ssl.CERT_REQUIRED


def test_https_and_wss_require_trust(dataset, tmp_path):
    state = tmp_path / "tls"
    issue(state, ip_address("127.0.0.1"))
    root = (state / "N_CRASH_LAN_Root.cer").read_bytes()
    context = ssl.create_default_context(cadata=ssl.DER_cert_to_PEM_cert(root))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        origin = f"https://127.0.0.1:{port}"
        app = create_app(dataset[0], state, tmp_path, (origin,), port)
        config = uvicorn.Config(app, log_level="critical", ws="websockets-sansio",
                                ssl_certfile=str(state / "lan.pem"), ssl_keyfile=str(state / "lan.key"))
        server = uvicorn.Server(config)
        worker = Thread(target=lambda: server.run(sockets=[listener]), daemon=True)
        worker.start()
        try:
            deadline = monotonic() + 10
            while not server.started and worker.is_alive() and monotonic() < deadline:
                sleep(.05)
            assert server.started
            with pytest.raises(httpx.ConnectError, match="CERTIFICATE_VERIFY_FAILED"):
                httpx.get(origin + "/healthz", trust_env=False)
            with httpx.Client(base_url=origin, verify=context, trust_env=False) as phone:
                assert phone.get("/healthz").status_code == 200
                code = Devices(state / "devices.sqlite3").ticket(origin)
                assert phone.post("/api/pair", headers={"origin": origin},
                                  json={"code": code, "label": "TLS fixture"}).status_code == 200
                cookie = phone.cookies[COOKIE]
                with websocket_connect(origin.replace("https:", "wss:") + "/api/sync", ssl=context,
                                       origin=origin, additional_headers={"Cookie": f"{COOKIE}={cookie}"},
                                       proxy=None) as channel:
                    assert '"type":"revision"' in channel.recv(timeout=5)
        finally:
            server.should_exit = True
            worker.join(timeout=10)


def test_bounded_hot_page_under_concurrent_reads(client, dataset):
    browser, devices = client
    pair(browser, devices)
    assert browser.get("/api/rounds").status_code == 200
    before = perf_counter()
    with ThreadPoolExecutor(4) as workers:
        responses = list(workers.map(lambda _: browser.get("/api/rounds?limit=25"), range(24)))
    duration = perf_counter() - before
    assert all(response.status_code == 200 and len(response.content) < 10_000 for response in responses)
    assert duration < 10
    with closing(connect(dataset[0], read_only=True)) as db:
        assert db.execute("SELECT count(*) FROM rounds").fetchone()[0] == 56


def test_temporal_verified_studies_uses_existing_private_readonly_route(tmp_path):
    from dataclasses import asdict

    from n_crash import experiments
    from n_crash.temporal_research import METHOD, Study
    from n_crash.v4_store import research_path
    from n_crash.v4_verification import verify
    from tests.test_registry_calendar import calendar_fixture

    capture, original, cohort = calendar_fixture(tmp_path)
    archive = research_path(capture)
    with closing(connect(original, read_only=True)) as source, closing(connect(archive)) as target:
        source.backup(target)
    config = experiments.Configuration(temporal_study=asdict(Study(
        "2025-06-01", "2025-06-06", "2025-06-10", "2025-06-15", widths=(15,), weekly=False, minimum=8)))
    job = experiments.create(archive, "Private temporal fixture", METHOD, dataset=cohort["id"], config=config)
    experiments.request(archive, job, "queued")
    assert experiments.run_one(archive) == job
    state, web = tmp_path / "mobile", tmp_path / "mobile-web"
    web.mkdir()
    web.joinpath("index.html").write_text("mobile fixture", encoding="utf-8")
    with TestClient(create_app(capture, state, web, (ORIGIN,)), base_url=ORIGIN) as browser:
        assert browser.get("/api/verified-studies").status_code == 401
        pair(browser, Devices(state / "devices.sqlite3"))
        assert browser.get("/api/verified-studies").json() == {"items": []}
        proof = verify(archive, job)
        assert proof["passed"], proof.get("failure")
        response = browser.get("/api/verified-studies")
        row, = response.json()["items"]
        assert row["method"] == METHOD and row["result_sha256"] == proof["result_sha256"]
        assert len(row["temporal"]["days"]) == 14
        assert sum(day["n"] for day in row["temporal"]["days"]) == cohort["count"]
        assert job not in response.text and cohort["id"] not in response.text and "Private temporal fixture" not in response.text
        assert "feed-" not in response.text and "observations" not in row["temporal"]
        assert browser.post("/api/verified-studies", json={}).status_code == 405


def test_private_round_comparison_matches_desktop_and_supports_export(tmp_path):
    from datetime import date, time
    from n_crash import tab_capture
    from n_crash.round_comparison import Query, compare
    from n_crash.storage import initialize

    path = tmp_path / "round-comparison.sqlite3"
    state = tmp_path / "private"
    web = tmp_path / "web-comparison"
    web.mkdir()
    initialize(path)
    dates = [date(2026, 11, 23), date(2026, 11, 24)]
    for identifier, day, delay, score in ((802, dates[0], 28, 3.15), (803, dates[0], 33, 2.22), (900, dates[1], 30, 1.3)):
        started = datetime.combine(day, time(10, 0, delay), timezone.utc)
        with pytest.MonkeyPatch.context() as timing:
            timing.setattr(tab_capture, "utc", lambda: started.isoformat())
            append_round(path, identifier, score, started, received=(started + timedelta(seconds=1)).isoformat())
    body = {"reference_date": dates[1].isoformat(), "dates": [dates[0].isoformat()], "at": "13:00:30", "tolerance": 5}
    with TestClient(create_app(path, state, web, (ORIGIN,), require_tailnet=True), base_url=ORIGIN) as browser:
        trusted = {"origin": ORIGIN, "tailscale-user-login": "fixture"}
        assert browser.post("/api/round-comparison", json=body).status_code == 403
        assert browser.post("/api/round-comparison", json=body, headers=trusted).status_code == 401
        devices = Devices(state / "devices.sqlite3")
        token = devices.ticket(ORIGIN)
        assert browser.post("/api/pair", headers=trusted, json={"code": token, "label": "Comparison test"}).status_code == 200
        assert browser.post("/api/round-comparison", json=body, headers={**trusted, "origin": SECOND}).status_code == 403
        reference = browser.get("/api/round-comparison/reference", params={"day": str(dates[1]), "at": "13:00:30"},
                                headers=trusted).json()
        assert reference["items"][0]["round_id"] == "feed-900"
        response = browser.post("/api/round-comparison", json=body, headers=trusted)
        assert response.status_code == 200, response.text
        mobile = response.json()
        desktop = compare(path, Query(dates[1], (dates[0],), at=time(13, 0, 30), tolerance=5),
                          as_of=mobile["selection"]["as_of"])
        assert mobile == desktop
        assert [r["round"]["round_id"] for r in mobile["rows"]] == ["feed-802", "feed-803"]
        for fmt in ("csv", "xlsx"):
            response = browser.post("/api/round-comparison/export/" + fmt, json=body, headers=trusted)
            assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
            assert response.headers["content-disposition"].endswith("round-comparison." + fmt + '"')
        assert browser.post("/api/round-comparison", json={**body, "tolerance": -1}, headers=trusted).status_code == 422
