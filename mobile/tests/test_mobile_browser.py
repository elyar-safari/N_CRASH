from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
import os
from pathlib import Path
import socket
from threading import Event, Thread
from time import monotonic, sleep
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Error, expect, sync_playwright
import pytest
import uvicorn

from n_crash.mobile_api import create_app
from n_crash.mobile_auth import Devices
from n_crash.mobile_reports import receipt, unpublish
from n_crash.mobile_tls import issue
from n_crash.storage import connect

from conftest import WEB, append_round, research_export


@pytest.fixture
def browser_service(dataset, tmp_path):
    with serve_companion(dataset[0], tmp_path) as service:
        yield service


@contextmanager
def serve_companion(database, tmp_path, *, https=False):
    if not (WEB / "index.html").is_file():
        pytest.skip("Build the PWA before running browser tests.")
    state = tmp_path / "mobile"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        ssl = {}
        if https:
            issue(state, ip_address("127.0.0.1"))
            ssl = {"ssl_certfile": str(state / "lan.pem"), "ssl_keyfile": str(state / "lan.key")}
        origin = f"https://127.0.0.1:{port}" if https else f"http://localhost:{port}"
        app = create_app(database, state, WEB, (origin,), port)
        server = uvicorn.Server(uvicorn.Config(app, log_level="critical", ws="websockets-sansio", **ssl))
        worker = Thread(target=lambda: server.run(sockets=[listener]), daemon=True)
        worker.start()
        until = monotonic() + 10
        while not server.started and worker.is_alive() and monotonic() < until:
            sleep(.05)
        assert server.started
        try:
            yield origin, Devices(state / "devices.sqlite3")
        finally:
            server.should_exit = True
            worker.join(timeout=10)


def screenshot(page, name):
    target = os.environ.get("N_CRASH_MOBILE_SCREENSHOTS")
    if target:
        folder = Path(target)
        folder.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=folder / f"{name}.png", animations="disabled")


def launch(playwright, engine):
    try:
        return getattr(playwright, engine).launch()
    except Error as error:
        if "Executable doesn't exist" in str(error) or "Host system is missing dependencies" in str(error):
            pytest.skip(f"{engine} is unavailable on this Windows host")
        raise


def iphone_options(playwright):
    iphone = dict(playwright.devices["iPhone 14 Pro Max"])
    iphone.pop("default_browser_type")
    iphone["viewport"] = {"width": 430, "height": 932}
    return iphone


def wait_for_worker(page):
    until = monotonic() + 10
    while monotonic() < until:
        if page.evaluate("Boolean(navigator.serviceWorker.controller)"):
            return
        sleep(.1)
    pytest.fail("The app shell service worker did not take control.")


def verify_cache_eviction(page, entry_bytes, expected_entries):
    page.evaluate("""async entryBytes => {
      const request = indexedDB.open('n-crash-view-cache', 1);
      const database = await new Promise(resolve => request.onsuccess = () => resolve(request.result));
      try {
        const tx = database.transaction('views', 'readwrite');
        const store = tx.objectStore('views');
        const owner = JSON.parse(localStorage.getItem('ncrash-device')).id;
        const saved = Date.now() - 10000;
        const json = JSON.stringify('x'.repeat(entryBytes - 2));
        store.clear();
        for (let index = 0; index < 26; index++) {
          store.put({key: `test:${index}`, owner, saved: saved - index, json, bytes: entryBytes, schema: 1});
        }
        for (const row of [
          {key: 'test:expired', saved: saved - 86400001},
          {key: 'test:future', saved: saved + 86400001},
          {key: 'test:owner', owner: 'another-device'},
          {key: 'test:oversized', bytes: 192001, json: JSON.stringify('x'.repeat(191999))},
        ]) {
          store.put({owner, saved, json, bytes: entryBytes, schema: 1, ...row});
        }
        await new Promise(resolve => tx.oncomplete = resolve);
      } finally { database.close(); }
    }""", entry_bytes)
    page.reload(wait_until="domcontentloaded")
    expect(page.get_by_role("heading", name="Dashboard")).to_be_visible()
    page.wait_for_function("""async expectedEntries => {
      const request = indexedDB.open('n-crash-view-cache', 1);
      const database = await new Promise(resolve => request.onsuccess = () => resolve(request.result));
      try {
        const read = database.transaction('views').objectStore('views').getAll();
        const rows = await new Promise(resolve => read.onsuccess = () => resolve(read.result));
        return rows.length <= 20 && rows.some(row => row.key === 'overview')
          && rows.filter(row => /^test:[0-9]+$/.test(row.key)).length === expectedEntries
          && rows.every(row => !row.key.startsWith('test:') || /^test:[0-9]+$/.test(row.key))
          && rows.reduce((sum, row) => sum + row.bytes, 0) <= 1000000;
      } finally { database.close(); }
    }""", arg=expected_entries)


def test_pair_layout_touch_charts_and_offline_recovery(browser_service, dataset):
    origin, devices = browser_service
    engine = "chromium"
    with sync_playwright() as playwright:
        with launch(playwright, engine) as browser:
            context = browser.new_context(**iphone_options(playwright))
            page = context.new_page()
            page.goto(origin + "/#pair=" + devices.ticket(origin))
            expect(page.get_by_role("heading", name="Pair your iPhone")).to_be_visible()
            assert "#" not in page.url
            screenshot(page, engine + "-pairing")
            page.get_by_role("button", name="Pair device").tap()
            expect(page.get_by_role("heading", name="Dashboard")).to_be_visible(timeout=15000)
            expect(page.get_by_text("Live", exact=True)).to_be_visible()
            assert page.evaluate("isSecureContext")
            manifest = page.evaluate("fetch('/manifest.webmanifest').then(response => response.json())")
            assert manifest["display"] == "standalone" and manifest["orientation"] == "any"
            wait_for_worker(page)
            expect(page.get_by_role("img", name="Completed round history")).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            screenshot(page, engine + "-dashboard")
            page.get_by_role("img", name="Completed round history").tap(position={"x": 230, "y": 70})
            slider = page.get_by_role("slider")
            assert int(slider.input_value()) > 0
            page.get_by_role("button", name="Linear scale").tap()
            expect(page.get_by_role("button", name="Log scale")).to_be_visible()
            page.get_by_role("button", name="Formula Comparison").tap()
            expect(page.get_by_role("img", name="Actual and estimated multipliers")).to_be_visible()
            screenshot(page, engine + "-comparison")
            page.get_by_role("img", name="Actual and estimated multipliers").scroll_into_view_if_needed()
            screenshot(page, engine + "-comparison-chart")
            page.get_by_role("button", name="Next", exact=True).tap()
            expect(page.get_by_text("Page 2")).to_be_visible()
            expect(page.get_by_text("feed-56", exact=True)).to_be_visible()
            page.get_by_role("button", name="Leaderboard").tap()
            expect(page.get_by_role("heading", name="Matched holdout leaderboard")).to_be_visible()
            page.get_by_role("button", name="More").tap()
            screenshot(page, engine + "-more")
            page.get_by_role("button", name="Temporal Analysis").tap()
            page.get_by_label("Time window").select_option("900")
            expect(page.get_by_role("img", name="Median by Istanbul time cohort")).to_be_visible()
            page.set_viewport_size({"width": 932, "height": 430})
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            screenshot(page, engine + "-landscape")
            for name in ("Browser", "Formula Laboratory", "Database", "Settings"):
                page.get_by_role("button", name="More").tap()
                page.get_by_role("button", name=name, exact=True).tap()
                expect(page.get_by_role("heading", name=name, level=1)).to_be_visible()
                if name == "Formula Laboratory":
                    expect(page.get_by_role("heading", name="Registered formulas")).to_be_visible()
                    page.get_by_role("button", name="Verified studies").tap()
                    expect(page.get_by_text("No verified development studies are available from Windows.")).to_be_visible()
                    screenshot(page, engine + "-verified-studies")
                    page.get_by_role("button", name="Formula registry").tap()
                    expect(page.get_by_role("heading", name="Registered formulas")).to_be_visible()
            page.set_viewport_size({"width": 430, "height": 932})
            page.get_by_role("button", name="Dashboard").tap()
            expect(page.get_by_text("feed-56", exact=True)).to_be_visible()
            page.wait_for_function("""async () => {
              const req = indexedDB.open('n-crash-view-cache', 1);
              const db = await new Promise(resolve => req.onsuccess = () => resolve(req.result));
              try {
                const store = db.transaction('views').objectStore('views');
                const overview = store.get('overview');
                const registry = store.get('registry?view=compact');
                return await new Promise(resolve => registry.onsuccess = () => resolve(
                  overview.result?.schema === 1 && registry.result?.schema === 1
                  && JSON.parse(registry.result.json).items.length === 180
                  && registry.result.bytes < 192000
                ));
              } finally { db.close(); }
            }""")
            context.set_offline(True)
            page.reload(wait_until="domcontentloaded")
            expect(page.get_by_text("Cached · saved", exact=False).first).to_be_visible(timeout=20000)
            screenshot(page, engine + "-offline")
            page.get_by_role("button", name="More").tap()
            page.get_by_role("button", name="Formula Laboratory").tap()
            expect(page.get_by_role("heading", name="Registered formulas")).to_be_visible()
            expect(page.get_by_text("Cached · saved", exact=False)).to_be_visible()
            page.get_by_role("button", name="Dashboard").tap()
            page.evaluate("""async () => {
              const req = indexedDB.open('n-crash-view-cache', 1);
              const db = await new Promise(resolve => req.onsuccess = () => resolve(req.result));
              try {
                const tx = db.transaction('views', 'readwrite');
                const store = tx.objectStore('views');
                const row = store.get('registry?view=compact');
                row.onsuccess = () => store.put({...row.result, schema: 99});
                await new Promise(resolve => tx.oncomplete = resolve);
              } finally { db.close(); }
            }""")
            page.get_by_role("button", name="More").tap()
            page.get_by_role("button", name="Formula Laboratory").tap()
            expect(page.get_by_text("Windows is unreachable. No saved copy for this view.")).to_be_visible()
            expect(page.get_by_role("heading", name="Registered formulas")).not_to_be_visible()
            page.get_by_role("button", name="Dashboard").tap()
            append_round(dataset[0], 101, 16.9, datetime.now(timezone.utc) - timedelta(seconds=10))
            context.set_offline(False)
            expect(page.get_by_text("16.9×", exact=True).first).to_be_visible(timeout=25000)
            expect(page.get_by_text("Live", exact=True)).to_be_visible()
            verify_cache_eviction(page, entry_bytes=128, expected_entries=18)
            verify_cache_eviction(page, entry_bytes=180000, expected_entries=5)
            device = devices.list()[0]
            assert devices.revoke(device["id"])
            expect(page.get_by_role("heading", name="Pair your iPhone")).to_be_visible(timeout=12000)
            expect(page.get_by_text("This device was revoked or its pairing expired.", exact=False)).to_be_visible()


def test_mobile_ai_reports_never_cache_and_refresh_after_unpublish(browser_service, tmp_path):
    origin, devices = browser_service
    state = devices.path.parent
    export = research_export(tmp_path / "research-export.json")
    published = receipt(state, export, receipt(state, export)["approval_sha256"])["published"]
    with sync_playwright() as playwright, launch(playwright, "chromium") as browser:
        context = browser.new_context(**iphone_options(playwright))
        page = context.new_page()
        page.goto(origin + "/#pair=" + devices.ticket(origin))
        page.get_by_role("button", name="Pair device").tap()
        expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=15000)
        page.get_by_role("button", name="More").tap()
        page.get_by_role("button", name="Formula Laboratory").tap()
        page.get_by_role("button", name="Approved AI reports").tap()
        page.get_by_text("Synthetic linear expression").tap()
        expect(page.get_by_text("1. OpenAI Codex", exact=True)).to_be_visible()
        expect(page.get_by_text("2. Anthropic Claude", exact=True)).to_be_visible()
        expect(page.get_by_text("Resolved by the reference.", exact=False)).to_be_visible()
        expect(page.get_by_text("Private prose", exact=False)).not_to_be_visible()
        screenshot(page, "chromium-approved-ai-report")
        assert page.evaluate("""new Promise(resolve => {
          const request = indexedDB.open('n-crash-view-cache', 1);
          request.onsuccess = () => {
            const db = request.result;
            const read = db.transaction('views').objectStore('views').getAllKeys();
            read.onsuccess = () => { resolve(!read.result.some(key => key.startsWith('ai-reports'))); db.close(); };
          };
        })""")
        context.set_offline(True)
        expect(page.get_by_text("Reconnect to Windows to read approved reports.")).to_be_visible()
        expect(page.get_by_text("Synthetic linear expression")).not_to_be_visible()
        context.set_offline(False)
        expect(page.get_by_text("Synthetic linear expression")).to_be_visible(timeout=25000)
        assert unpublish(state, published)
        expect(page.get_by_text("No approved reports on this page.", exact=False)).to_be_visible(timeout=12000)
        expect(page.get_by_text("Synthetic linear expression")).not_to_be_visible()


def test_webkit_mobile_install_shell_and_pairing_form(browser_service):
    # Windows WebKit rejects Secure cookies on HTTP loopback. Real HTTPS and WSS
    # authorization have a separate test using a verified private certificate.
    origin, devices = browser_service
    code = devices.ticket(origin)
    with sync_playwright() as playwright, launch(playwright, "webkit") as browser:
        context = browser.new_context(**iphone_options(playwright))
        page = context.new_page()
        page.goto(origin + "/#pair=" + code)
        expect(page.get_by_role("heading", name="Pair your iPhone")).to_be_visible()
        expect(page.get_by_label("Pairing code")).to_have_value(code)
        assert "#" not in page.url and page.evaluate("isSecureContext")
        assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
        assert page.evaluate("fetch('/manifest.webmanifest').then(r => r.json()).then(m => m.display)") == "standalone"
        wait_for_worker(page)
        screenshot(page, "webkit-pairing")
        page.set_viewport_size({"width": 932, "height": 430})
        assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
        screenshot(page, "webkit-landscape-pairing")
        page.get_by_role("button", name="Pair device").tap()
        expect(page.get_by_label("Pairing code")).to_have_value("")
        assert len(devices.list()) == 1
        context.set_offline(True)
        page.reload(wait_until="domcontentloaded")
        expect(page.get_by_role("heading", name="Pair your iPhone")).to_be_visible()


@pytest.mark.parametrize("engine", ("chromium", "webkit"))
def test_daily_scores_phone_midnight_live_and_offline(dataset, tmp_path, monkeypatch, engine):
    from n_crash import mobile_data

    now = datetime(2026, 10, 18, 20, 59, 25, tzinfo=timezone.utc)
    monkeypatch.setattr(mobile_data, "utc", lambda: now.isoformat())
    path, _ = dataset
    append_round(path, 6101, 1.25, datetime(2026, 10, 17, 20, 59, 57, tzinfo=timezone.utc))
    with closing(connect(path)) as db, db:
        session = db.execute("INSERT INTO capture_sessions (source,started,status) VALUES ('recorded',?,'closed')",
                             ("2026-10-18T08:00:00Z",)).lastrowid
        db.executemany("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                             VALUES (?,?,'2026-10-18T08:00:00Z',?, '2026-10-18T10:01:00Z',?,'fixture')""",
                       ((session, f"daily-{i:03}", f"2026-10-18T10:00:{i:02}.123456+00:00", i + 1.25)
                        for i in range(33)))
    with (serve_companion(path, tmp_path, https=engine == "webkit") as (origin, devices),
          sync_playwright() as playwright, launch(playwright, engine) as browser):
        context = browser.new_context(**iphone_options(playwright), timezone_id="America/Los_Angeles",
                                      ignore_https_errors=True)
        page = context.new_page()
        page.clock.set_fixed_time(now)
        page.goto(origin + "/#pair=" + devices.ticket(origin))
        page.get_by_role("button", name="Pair device").tap()
        expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=15000)
        wait_for_worker(page)
        page.get_by_role("button", name="More").tap()
        page.get_by_role("region", name="More workspaces").get_by_role("button", name="Daily Scores").tap()
        expect(page.get_by_role("heading", name="Daily Scores")).to_be_visible()
        expect(page.get_by_text("33 completed rounds", exact=True)).to_be_visible()
        expect(page.get_by_text("Last synced", exact=False)).to_be_visible()
        table = page.get_by_role("table", name="Daily Scores results")
        expect(table.get_by_role("columnheader")).to_have_text(["Round start time", "Crash multiplier"])
        expect(table.get_by_role("row").nth(1)).to_contain_text("33.25×")
        expect(table.get_by_role("cell", name="18 Oct 2026 · 13:00:32.123456", exact=True)).to_be_visible()
        expect(table.get_by_role("row")).to_have_count(31)
        main = page.get_by_role("main")
        expect(main.get_by_role("searchbox")).to_have_count(0)
        expect(main.get_by_text("Round ID", exact=False)).to_have_count(0)
        assert "daily-032" not in main.inner_text()
        for shortcut in ("Yesterday", "Today", "Last hour", "Last 3 hours"):
            expect(main.get_by_role("button", name=shortcut, exact=True)).to_have_count(0)
        assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
        screenshot(page, f"{engine}-daily-scores")

        page.get_by_role("button", name="Next", exact=True).tap()
        expect(table.get_by_role("row")).to_have_count(4)
        expect(table.get_by_role("row").nth(1)).to_contain_text("3.25×")
        page.get_by_label("Order").select_option("oldest")
        expect(table.get_by_role("row").nth(1)).to_contain_text("13:00:00.123456")
        expect(table.get_by_role("row").nth(1)).to_contain_text("1.25×")
        expect(page.get_by_text("33 completed rounds", exact=True)).to_be_visible()
        page.get_by_label("Order").select_option("newest")

        date = page.get_by_label("Istanbul date", exact=True)
        all_day = page.get_by_role("button", name="All day", exact=True)
        clear = page.get_by_role("button", name="Clear filters", exact=True)
        date.fill("2026-10-17")
        all_day.tap()
        expect(table.get_by_role("cell", name="17 Oct 2026 · 23:59:57.000", exact=True)).to_be_visible()
        clear.tap()
        expect(page.get_by_text("33 completed rounds", exact=True)).to_be_visible()
        with page.expect_response(lambda res: "/api/daily-scores" in res.url and res.ok):
            page.get_by_role("button", name="Refresh", exact=True).tap()
        append_round(path, 6102, 42.27, now - timedelta(seconds=1))
        expect(table.get_by_role("row").nth(1)).to_contain_text("42.27×", timeout=15000)
        expect(page.get_by_text("34 completed rounds", exact=True)).to_be_visible()

        context.set_offline(True)
        expect(page.get_by_text("Offline", exact=True)).to_be_visible()
        expect(page.get_by_text("Cached · Last synced", exact=False)).to_be_visible()
        expect(table.get_by_role("cell", name="42.27×", exact=True)).to_have_count(1)
        date.fill("2026-10-16")
        all_day.tap()
        expect(page.get_by_text("Windows is unreachable. No saved copy for this view.")).to_be_visible()
        clear.tap()
        expect(table.get_by_role("cell", name="42.27×", exact=True)).to_have_count(1)
        append_round(path, 6103, 47.65, now)
        now += timedelta(seconds=2)
        context.set_offline(False)
        expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=20000)
        expect(table.get_by_role("cell", name="47.65×", exact=True)).to_have_count(1, timeout=15000)
        expect(table.get_by_role("cell", name="42.27×", exact=True)).to_have_count(1)
        expect(page.get_by_text("35 completed rounds", exact=True)).to_be_visible()

        now = datetime(2026, 10, 18, 21, 0, 1, tzinfo=timezone.utc)
        page.clock.set_fixed_time(now)
        expect(page.get_by_text("No completed rounds on this date.")).to_be_visible(timeout=12000)
        expect(page.get_by_role("heading", name="2026-10-19")).to_be_visible()
        date.fill("2026-10-18")
        all_day.tap()
        expect(page.get_by_text("35 completed rounds", exact=True)).to_be_visible()
        expect(table.get_by_role("cell", name="47.65×", exact=True)).to_have_count(1)
        page.set_viewport_size({"width": 320, "height": 667})
        assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
        screenshot(page, f"{engine}-daily-scores-compact")
        append_round(path, 6104, 2.68, now - timedelta(seconds=5))
        expect(page.get_by_text("36 completed rounds", exact=True)).to_be_visible(timeout=15000)
        expect(table.get_by_role("cell", name="2.68×", exact=True)).to_have_count(1)


@pytest.mark.parametrize("engine", ("chromium", "webkit"))
def test_daily_scores_custom_filters_are_applied_and_restored(dataset, tmp_path, monkeypatch, engine):
    from n_crash import mobile_data

    now = datetime(2026, 10, 19, 21, 5, 5, tzinfo=timezone.utc)
    monkeypatch.setattr(mobile_data, "utc", lambda: now.isoformat())
    path, _ = dataset
    for number, instant in enumerate(("2026-10-14T05:40:00Z", "2026-10-14T06:00:00Z", "2026-10-14T09:00:59.785Z",
                                      "2026-10-19T19:05:02Z", "2026-10-19T20:55:00Z", "2026-10-19T21:02:00Z"), 8100):
        append_round(path, number, 3.46 if number == 8102 else 2.25, datetime.fromisoformat(instant))
    append_round(path, 8106, 5.31, datetime.fromisoformat("2026-10-14T05:59:59.400Z"))
    requested, release = Event(), Event()
    daily_scores = mobile_data.StudioData.daily_scores

    def delayed_daily_scores(self, day, *args, **kwargs):
        if (day is not None and day.isoformat() == "2026-10-14" and kwargs.get("basis") == "start"
                and kwargs.get("start_time") and kwargs["start_time"].isoformat() == "09:00:00"):
            requested.set()
            release.wait(12)
        return daily_scores(self, day, *args, **kwargs)

    monkeypatch.setattr(mobile_data.StudioData, "daily_scores", delayed_daily_scores)

    with (serve_companion(path, tmp_path, https=engine == "webkit") as (origin, devices),
          sync_playwright() as playwright, launch(playwright, engine) as browser):
        context = browser.new_context(**iphone_options(playwright), timezone_id="America/Los_Angeles",
                                      locale="en-GB", ignore_https_errors=True)
        page = context.new_page()
        page.clock.set_fixed_time(now)
        page.goto(origin + "/#pair=" + devices.ticket(origin))
        page.get_by_role("button", name="Pair device").tap()
        expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=15000)

        def open_scores():
            page.get_by_role("button", name="More").tap()
            page.get_by_role("region", name="More workspaces").get_by_role("button", name="Daily Scores").tap()

        open_scores()
        calendar = page.get_by_label("Istanbul date", exact=True)
        start, end = page.get_by_label("Start time"), page.get_by_label("End time")
        apply = page.get_by_role("button", name="Apply", exact=True)
        table = page.get_by_role("table", name="Daily Scores results")
        assert calendar.get_attribute("type") == "date"
        assert start.get_attribute("type") == end.get_attribute("type") == "time"
        expect(page.get_by_role("heading", name="2026-10-20")).to_be_visible()
        calendar.fill("2026-10-14")
        start.fill("09:00")
        end.fill("12:00")
        expect(page.get_by_role("heading", name="2026-10-20")).to_be_visible()
        page.set_viewport_size({"width": 320, "height": 667})
        apply.scroll_into_view_if_needed()
        assert apply.evaluate("""button => {
            const panel = button.closest('section').getBoundingClientRect();
            const bounds = [...button.parentElement.querySelectorAll('button')].map(item => item.getBoundingClientRect());
            const {left, top, width, height} = bounds[0];
            return bounds.length === 3 && bounds.every(item => item.top === top && item.left >= panel.left
                && item.right <= panel.right && item.bottom <= panel.bottom && item.height >= 44)
                && button.contains(document.elementFromPoint(left + width/2, top + height/2));
        }""")
        def matches_apply(request):
            query = parse_qs(urlsplit(request.url).query)
            return urlsplit(request.url).path == "/api/daily-scores" and all(query.get(key) == [value] for key, value in
                {"day": "2026-10-14", "start": "09:00", "end": "12:00", "basis": "start"}.items())

        try:
            with page.expect_request(matches_apply):
                apply.tap()
            assert requested.wait(4)
            expect(apply).to_be_visible()
            expect(apply).to_have_attribute("aria-busy", "true")
            expect(page.get_by_text("Applying filters…", exact=True)).to_be_visible()
            screenshot(page, f"{engine}-daily-start-apply-loading")
        finally:
            release.set()
        expect(apply).to_have_attribute("aria-busy", "false")
        expect(page.get_by_text("Applying filters…", exact=True)).to_have_count(0)
        expect(page.get_by_role("heading", name="2026-10-14")).to_be_visible()
        expect(page.get_by_label("Applied Istanbul range")).to_have_text("09:00–12:00")
        expect(table.get_by_role("row").filter(has_text="12:00:59.785")).to_contain_text("3.46×")
        expect(table.get_by_role("cell", name="5.31×", exact=True)).to_have_count(0)
        extents = page.locator(".daily-extents")
        expect(extents.get_by_text("14 Oct 2026 · 09:00:00.000", exact=True)).to_be_visible()
        expect(extents.get_by_text("14 Oct 2026 · 12:00:59.785", exact=True)).to_be_visible()
        page.set_viewport_size({"width": 430, "height": 932})
        page.evaluate("window.scrollTo(0, 0)")
        screenshot(page, f"{engine}-daily-scores-round-start")
        page.get_by_label("Order").select_option("oldest")
        expect(table.get_by_role("row").nth(1)).to_contain_text("09:00:00.000")
        page.get_by_role("button", name="Dashboard", exact=True).tap()
        expect(page.get_by_role("timer", name="Live Istanbul clock")).to_have_count(0)
        open_scores()
        expect(calendar).to_have_value("2026-10-14")
        expect(start).to_have_value("09:00")
        expect(end).to_have_value("12:00")
        expect(page.get_by_label("Order")).to_have_value("oldest")
        with page.expect_response(lambda res: "/api/daily-scores" in res.url and res.ok):
            page.get_by_role("button", name="Refresh", exact=True).tap()
        expect(table.get_by_role("cell", name="14 Oct 2026 · 12:00:59.785", exact=True)).to_be_visible()

        end.fill("08:55")
        apply.tap()
        expect(page.get_by_role("alert")).to_contain_text("End time must be at or after start time")
        expect(page.get_by_label("Applied Istanbul range")).to_have_text("09:00–12:00")
        page.get_by_role("button", name="All day", exact=True).tap()
        expect(table.get_by_role("cell", name="14 Oct 2026 · 08:40:00.000", exact=True)).to_be_visible()
        page.set_viewport_size({"width": 320, "height": 667})
        assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
        page.evaluate("window.scrollTo(0, 0)")
        screenshot(page, f"{engine}-daily-filters-compact")

        calendar.fill("2026-10-19")
        apply.tap()
        expect(page.get_by_role("heading", name="2026-10-19")).to_be_visible()
        expect(page.get_by_text("2 completed rounds", exact=True)).to_be_visible()
        expect(table.get_by_role("cell", name="19 Oct 2026 · 23:55:00.000", exact=True)).to_be_visible()
        page.get_by_role("button", name="Clear filters", exact=True).tap()
        expect(page.get_by_role("heading", name="2026-10-20")).to_be_visible()
        start.fill("02:00")
        end.fill("02:10")
        apply.tap()
        expect(page.get_by_text("No completed rounds in this time range.")).to_be_visible()
        page.get_by_role("button", name="Clear filters", exact=True).tap()
        expect(page.get_by_label("Applied Istanbul range")).to_have_text("All day · 00:00–23:59")
        expect(page.get_by_label("Order")).to_have_value("newest")
        expect(table.get_by_role("cell", name="20 Oct 2026 · 00:02:00.000", exact=True)).to_be_visible()


@pytest.mark.parametrize("engine", ("chromium", "webkit"))
def test_daily_scores_exact_local_times_and_live_clock(dataset, tmp_path, monkeypatch, engine):
    from n_crash import mobile_data

    monkeypatch.setattr(mobile_data, "utc", lambda: "2026-12-11T10:00:00+00:00")
    path, _ = dataset
    append_round(path, 6119, 3.46, datetime(2026, 12, 10, 20, 59, 59, 785000, tzinfo=timezone.utc),
                 received="2026-12-10T21:00:02.135700+00:00")
    with closing(connect(path)) as db, db:
        session = db.execute("INSERT INTO capture_sessions (source,started,status) VALUES ('recorded',?,'closed')",
                             ("2026-12-10T21:00:00Z",)).lastrowid
        db.execute("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                      VALUES (?,'seconds-only','2026-12-10T21:00:00Z','2026-12-10T21:00:03Z','2026-12-10T21:00:04Z',2,'fixture'),
                             (?,'missing-start','2026-12-10T21:00:00Z',NULL,'2026-12-10T21:00:05Z',9.25,'fixture')""",
                   (session, session))

    with (serve_companion(path, tmp_path, https=engine == "webkit") as (origin, devices),
          sync_playwright() as playwright, launch(playwright, engine) as browser):
        phone = {**iphone_options(playwright), "viewport": {"width": 320, "height": 667}}
        context = browser.new_context(**phone,
                                      timezone_id="America/Los_Angeles", ignore_https_errors=True)
        page = context.new_page()
        page.clock.install(time=datetime(2026, 12, 10, 20, 50, tzinfo=timezone.utc))
        page.goto(origin + "/#pair=" + devices.ticket(origin))
        page.get_by_role("button", name="Pair device").tap()
        expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=15000)
        page.get_by_role("button", name="More").tap()
        page.get_by_role("region", name="More workspaces").get_by_role("button", name="Daily Scores").tap()
        header = page.locator("header.app-header")
        clock = header.get_by_role("timer", name="Live Istanbul clock")
        expect(header.get_by_text("Live", exact=True)).to_have_css("color", "rgb(104, 223, 152)")
        expect(page.get_by_role("main").get_by_role("timer")).to_have_count(0)
        assert header.evaluate("header => header.querySelector('.connection').nextElementSibling.matches('time')")
        page.clock.pause_at(datetime(2026, 12, 10, 20, 59, 58, 500000, tzinfo=timezone.utc))
        expect(clock).to_have_text("23:59:58")
        page.clock.run_for(1000)
        expect(clock).to_have_text("23:59:59")
        page.clock.run_for(1000)
        expect(clock).to_have_text("00:00:00")
        assert header.evaluate("header => header.scrollWidth <= header.clientWidth")
        screenshot(header, f"{engine}-daily-istanbul-header")
        expect(page.get_by_role("heading", name="2026-12-11")).to_be_visible()
        page.get_by_label("Start time").fill("00:00")
        page.get_by_label("End time").fill("00:00")
        page.get_by_role("button", name="Apply", exact=True).tap()
        table = page.get_by_role("table", name="Daily Scores results")
        expect(table.get_by_role("cell", name="11 Dec 2026 · 00:00:03", exact=True)).to_be_visible()
        expect(table.get_by_role("cell", name="3.46×", exact=True)).to_have_count(0)
        expect(table.get_by_role("cell", name="9.25×", exact=True)).to_have_count(0)
        expect(page.get_by_text("Rounds with unavailable start times are excluded", exact=False)).to_be_visible()
        page.get_by_label("Istanbul date", exact=True).fill("2026-12-10")
        page.get_by_label("Start time").fill("23:59")
        page.get_by_label("End time").fill("23:59")
        page.get_by_role("button", name="Apply", exact=True).tap()
        start_cell = table.get_by_role("cell", name="10 Dec 2026 · 23:59:59.785", exact=True)
        expect(start_cell).to_be_visible()
        start_cell.get_by_role("button", name="10 Dec 2026 · 23:59:59.785", exact=True).tap()
        details = table.locator(".daily-expanded")
        expect(details).to_contain_text("Round started at")
        expect(details.get_by_text("10 Dec 2026 · 23:59:59.785", exact=True)).to_be_visible()
        expect(details).to_contain_text("Crash occurred at")
        expect(details.get_by_text("11 Dec 2026 · 00:00:00.485", exact=True)).to_be_visible()
        expect(details).to_contain_text("Result received by collector at")
        expect(details.get_by_text("11 Dec 2026 · 00:00:02.135700", exact=True)).to_be_visible()
        assert "feed-6119" not in page.get_by_role("main").inner_text()
        page.clock.run_for(1000)
        expect(clock).to_have_text("00:00:01")
        expect(start_cell.locator("time")).to_have_attribute("datetime", "2026-12-10T23:59:59.785+03:00")
        assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
        screenshot(details, f"{engine}-daily-round-timestamps")
        page.get_by_role("button", name="Clear filters", exact=True).tap()
        table.get_by_role("button", name="11 Dec 2026 · 00:00:03", exact=True).tap()
        expect(details.get_by_text("Unavailable", exact=True)).to_have_count(1)


def test_verified_temporal_summary_at_iphone_width(tmp_path):
    from dataclasses import asdict

    from n_crash import experiments
    from n_crash.datasets import load_dataset
    from n_crash.istanbul import istanbul
    from n_crash.research_data import utc_text
    from n_crash.temporal_research import METHOD, Study
    from n_crash.v4_store import research_path
    from n_crash.v4_verification import verify
    from tests.test_registry_calendar import calendar_fixture

    capture, original, cohort = calendar_fixture(tmp_path)
    archive = research_path(capture)
    with closing(connect(original, read_only=True)) as source, closing(connect(archive)) as copy:
        source.backup(copy)
    spec = asdict(Study("2025-06-01", "2025-06-06", "2025-06-10", "2025-06-15",
                        widths=(15,), minimum=8, weekly=False))
    job = experiments.create(archive, "Private temporal browser control", METHOD, dataset=cohort["id"],
                             config=experiments.Configuration(temporal_study=spec, numerical_threads=1))
    experiments.request(archive, job, "queued")
    assert experiments.run_one(archive) == job
    assert verify(archive, job)["passed"]
    _, frozen = load_dataset(archive, cohort["id"])
    observed = sum(stamp.date().isoformat() == "2025-06-01" and stamp.hour == 9
                   for stamp in (istanbul(utc_text(row.start)) for row in frozen))
    assert observed > 0
    with serve_companion(capture, tmp_path) as (origin, devices), sync_playwright() as playwright:
        with launch(playwright, "chromium") as browser:
            page = browser.new_context(**iphone_options(playwright)).new_page()
            page.goto(origin + "/#pair=" + devices.ticket(origin))
            page.get_by_role("button", name="Pair device").tap()
            expect(page.get_by_role("heading", name="Dashboard")).to_be_visible()
            page.get_by_role("button", name="More").tap()
            page.get_by_role("button", name="Formula Laboratory").tap()
            page.get_by_role("button", name="Verified studies").tap()
            page.locator("summary", has_text="Temporal Research").tap()
            page.get_by_label("Comparison date").select_option("2025-06-04")
            clock = page.locator('[aria-label="Observed hourly threshold rates"]')
            expect(clock.locator("button")).to_have_count(24)
            hour = clock.locator("button").nth(9)
            assert hour.get_attribute("aria-label") == f"09:00, {observed} observed rounds"
            hour.tap()
            expect(hour).to_have_attribute("aria-pressed", "true")
            expect(page.get_by_text("Archived pattern evidence")).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")


# Recorded-data assertions use an optional, private JSON file alongside the local capture.
def _load_expected():
    import json
    from pathlib import Path

    location = os.environ.get("N_CRASH_TEST_EXPECTATIONS")
    if not location or not os.environ.get("N_CRASH_TIME_TEST_DATABASE"):
        return {}
    return json.loads(Path(location).read_text(encoding="utf-8"))


expected = _load_expected()


@pytest.mark.parametrize("width", [320, 430])
def test_recorded_round_comparison_on_iphone_viewport(tmp_path, width):
    if not expected:
        pytest.skip("Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings.")
    capture = os.environ.get("N_CRASH_TIME_TEST_DATABASE")
    if not capture:
        pytest.skip("Set N_CRASH_TIME_TEST_DATABASE for recorded-data acceptance.")
    with serve_companion(Path(capture), tmp_path) as (origin, devices), sync_playwright() as playwright:
        with launch(playwright, "chromium") as browser:
            options = {**iphone_options(playwright), "viewport": {"width": width, "height": 932}}
            page = browser.new_context(**options, timezone_id="America/Los_Angeles").new_page()
            page.goto(origin + "/#pair=" + devices.ticket(origin))
            page.get_by_role("button", name="Pair device").tap()
            expect(page.get_by_role("heading", name="Dashboard")).to_be_visible()
            page.get_by_role("button", name="More").tap()
            page.get_by_role("button", name="Round Comparison", exact=True).tap()
            expect(page.get_by_role("button", name="Same start time", exact=True)).to_have_attribute("aria-pressed", "true")
            page.get_by_label("Reference date").fill("2026-12-11")
            page.get_by_label("Reference time (Istanbul)").fill("13:00:30")
            page.get_by_label("Comparison dates").select_option("dates")
            page.get_by_label("Add a comparison date").fill("2026-12-10")
            add = page.get_by_role("button", name="Add date", exact=True)
            if add.is_enabled():
                add.tap()
            for button in page.get_by_role("button", name="Remove ", exact=False).all():
                if "2026-12-10" not in button.get_attribute("aria-label"):
                    button.tap()
            page.get_by_role("button", name="Choose reference round").tap()
            page.get_by_role("button", name=expected["mobile_browser_09"], exact=False).tap(timeout=15000)
            page.get_by_role("button", name="Compare rounds", exact=True).tap()
            expect(page.get_by_role("heading", name="Results", exact=True)).to_be_visible(timeout=15000)
            expect(page.get_by_text("Comparison dates · 2026-12-10", exact=True)).to_be_visible()
            comparison = page.get_by_role("table", name="Round scores by Istanbul start time")
            rows = comparison.locator(".score-row")
            expect(rows).to_have_count(4)
            assert [row.locator("td").nth(0).inner_text().splitlines()[-1] for row in rows.all()] == [
                expected["mobile_browser_09"], expected["mobile_browser_08"], expected["mobile_browser_34"], expected["mobile_browser_33"]]
            for row, score, delta in zip(rows.all(), (expected["mobile_browser_32"], expected["mobile_browser_15"], expected["mobile_browser_31"], expected["mobile_browser_30"]),
                                         ("0 s", expected["mobile_browser_29"], expected["mobile_browser_28"], expected["mobile_browser_27"]), strict=True):
                expect(row.locator("td").nth(3)).to_contain_text(score)
                expect(row.locator("td").nth(4)).to_contain_text(delta)
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            delta_cell = rows.first.locator("td").last
            assert delta_cell.evaluate("(cell) => cell.offsetWidth > cell.parentElement.clientWidth * 0.8")
            if width == 430 and os.environ.get("N_CRASH_MOBILE_SCREENSHOTS"):
                comparison.scroll_into_view_if_needed()
                top = comparison.bounding_box()
                page.evaluate("(delta) => window.scrollBy(0, delta)", top["y"] - 85)
                bounds = comparison.bounding_box()
                assert bounds["y"] >= 75 and bounds["y"] + bounds["height"] < 850, bounds
                page.screenshot(path=Path(os.environ["N_CRASH_MOBILE_SCREENSHOTS"]) /
                                "22-exact-round-scores-iphone.png", clip=bounds, animations="disabled")
            page.get_by_role("button", name=expected["mobile_browser_24"]).tap()
            details = comparison.locator(".score-expanded")
            expect(details).to_contain_text(expected["mobile_browser_26"])
            expect(details).to_contain_text(expected["mobile_browser_16"])
            expect(details).to_contain_text(expected["mobile_browser_25"])
            page.get_by_label("Reference time (Istanbul)").fill("13:00:30")
            page.get_by_label("Start tolerance").select_option("5")
            page.get_by_role("button", name="Compare rounds", exact=True).tap()
            expect(comparison.get_by_text("No Match")).to_be_visible(timeout=15000)
            page.get_by_label("Start tolerance").select_option("10")
            page.get_by_role("button", name="Compare rounds", exact=True).tap()
            expect(comparison.get_by_role("button", name=expected["mobile_browser_24"])).to_be_visible(timeout=15000)
            expect(comparison.get_by_role("button", name=expected["mobile_browser_23"])).to_have_count(0)
            expect(comparison.get_by_text(expected["mobile_browser_22"])).to_be_visible()
            with page.expect_download(timeout=15000) as download:
                page.get_by_role("button", name="Export CSV").tap()
            assert download.value.suggested_filename == "round-comparison.csv"


@pytest.mark.parametrize("width", [320, 430])
def test_original_round_ids_on_iphone_viewport(tmp_path, width):
    if not expected:
        pytest.skip("Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings.")
    capture = os.environ.get("N_CRASH_TIME_TEST_DATABASE")
    if not capture:
        pytest.skip("Set N_CRASH_TIME_TEST_DATABASE for recorded-data acceptance.")
    with serve_companion(Path(capture), tmp_path) as (origin, devices), sync_playwright() as playwright:
        with launch(playwright, "chromium") as browser:
            options = {**iphone_options(playwright), "viewport": {"width": width, "height": 932}}
            page = browser.new_context(**options, timezone_id="America/Los_Angeles").new_page()
            assert page.request.get(origin + expected["mobile_browser_21"]).status == 401
            page.goto(origin + "/#pair=" + devices.ticket(origin))
            page.get_by_role("button", name="Pair device").tap()
            expect(page.get_by_role("heading", name="Dashboard")).to_be_visible()
            page.get_by_role("button", name="More").tap()
            page.get_by_role("button", name="Round Comparison", exact=True).tap()
            page.get_by_role("button", name="Exact Round IDs", exact=True).tap()
            query = page.get_by_label("Exact Round IDs")
            query.fill(expected["mobile_browser_20"])
            page.get_by_role("button", name="Search Round IDs").tap()
            records = page.get_by_role("table", name="Original round records")
            expect(records.locator(".score-row")).to_have_count(4, timeout=15000)
            expect(page.get_by_text("feed-1 · No permitted record")).to_be_attached()
            expect(page.get_by_text(expected["mobile_browser_19"])).to_be_attached()
            expect(page.get_by_text(expected["mobile_browser_18"])).to_be_attached()
            first = records.locator(".score-row", has_text=expected["mobile_browser_08"])
            expect(first).to_contain_text(expected["mobile_browser_17"])
            expect(first).to_contain_text(expected["mobile_browser_16"])
            expect(first).to_contain_text(expected["mobile_browser_15"])
            first.get_by_role("button").tap()
            expect(records.locator(".score-expanded")).to_contain_text(expected["mobile_browser_14"])
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            page.get_by_label("Filter by Istanbul date range").check()
            page.get_by_label("First date").fill("2026-12-10")
            page.get_by_label("Last date").fill("2026-12-11")
            page.get_by_label("Sort records").select_option("newest")
            page.get_by_role("button", name="Search Round IDs").tap()
            expect(records.locator(".score-row")).to_have_count(2, timeout=15000)
            expect(records.locator(".score-row").first).to_contain_text(expected["mobile_browser_09"])
            if width == 430 and (folder := os.environ.get("N_CRASH_MOBILE_SCREENSHOTS")):
                records.scroll_into_view_if_needed()
                bounds = records.bounding_box()
                page.evaluate("(delta) => window.scrollBy(0, delta)", bounds["y"] - 85)
                page.screenshot(path=Path(folder) / "27-exact-round-ids-iphone.png", clip=records.bounding_box(),
                                animations="disabled")
            page.get_by_role("button", name="Chronological comparison").tap()
            expect(page.get_by_text("List different Round IDs in chronological order", exact=False)).to_be_visible()


def test_same_start_time_default_compares_multiple_dates(tmp_path):
    if not expected:
        pytest.skip("Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings.")
    capture = os.environ.get("N_CRASH_TIME_TEST_DATABASE")
    if not capture:
        pytest.skip("Set N_CRASH_TIME_TEST_DATABASE for recorded-data acceptance.")
    with serve_companion(Path(capture), tmp_path) as (origin, devices), sync_playwright() as playwright:
        with launch(playwright, "chromium") as browser:
            page = browser.new_context(**iphone_options(playwright)).new_page()
            page.goto(origin + "/#pair=" + devices.ticket(origin))
            page.get_by_role("button", name="Pair device").tap()
            expect(page.get_by_role("heading", name="Dashboard")).to_be_visible()
            page.get_by_role("button", name="More").tap()
            page.get_by_role("button", name="Round Comparison", exact=True).tap()
            expect(page.get_by_role("button", name="Same start time", exact=True)).to_have_attribute("aria-pressed", "true")
            expect(page.get_by_label("Comparison dates")).to_have_value("7")
            expect(page.get_by_label("Start tolerance")).to_have_value("30")
            page.get_by_label("Reference date").fill("2026-12-14")
            page.get_by_label("Reference time (Istanbul)").fill("13:00:25")
            page.get_by_role("button", name="Choose reference round").tap()
            page.get_by_role("button", name=expected["mobile_browser_12"], exact=False).tap(timeout=15000)
            expect(page.get_by_label("Reference time (Istanbul)")).to_have_value(expected["mobile_browser_13"])
            page.get_by_label("Comparison dates").select_option("range")
            page.get_by_label("Range start").fill("2026-12-09")
            page.get_by_label("Range end").fill("2026-12-13")
            results = page.get_by_role("table", name="Round scores by Istanbul start time")
            page.get_by_role("button", name="Compare rounds", exact=True).tap()
            expect(results.locator(".score-row")).to_have_count(15, timeout=15000)
            page.get_by_label("Start tolerance").select_option("5")
            page.get_by_role("button", name="Compare rounds", exact=True).tap()
            rows = results.locator(".score-row")
            expect(rows).to_have_count(5, timeout=15000)
            assert [row.locator("td").nth(0).inner_text().splitlines()[-1] for row in rows.all()] == [
                expected["mobile_browser_12"], expected["mobile_browser_11"], expected["mobile_browser_10"], expected["mobile_browser_09"], expected["mobile_browser_08"]]
            expect(results.locator(".score-no-match")).to_contain_text("2026-12-09")
            expect(results.locator(".score-no-match")).to_contain_text("No Match")
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            if folder := os.environ.get("N_CRASH_MOBILE_SCREENSHOTS"):
                clip = results.locator(".score-row").first
                results.scroll_into_view_if_needed()
                bounds = results.bounding_box()
                page.evaluate("(delta) => window.scrollBy(0, delta)", clip.bounding_box()["y"] - 85)
                bounds = results.bounding_box()
                end = rows.nth(2).bounding_box()
                bounds["height"] = end["y"] + end["height"] - bounds["y"]
                page.screenshot(path=Path(folder) / "30-same-start-time-iphone.png", clip=bounds,
                                animations="disabled")


@pytest.mark.parametrize("width", [320, 430])
def test_round_explorer_midnight_and_same_time_reference(tmp_path, width):
    if not expected:
        pytest.skip("Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings.")
    path = os.environ.get("N_CRASH_TIME_TEST_DATABASE")
    if not path:
        pytest.skip("Set N_CRASH_TIME_TEST_DATABASE for recorded-data acceptance.")
    with serve_companion(Path(path), tmp_path) as (origin, devices), sync_playwright() as playwright:
        with launch(playwright, "chromium") as browser:
            options = {**iphone_options(playwright), "viewport": {"width": width, "height": 932}}
            page = browser.new_context(**options, timezone_id="America/Los_Angeles").new_page()
            assert page.request.get(origin + "/api/round-explorer?quick=24h").status == 401
            page.goto(origin + "/#pair=" + devices.ticket(origin))
            page.get_by_role("button", name="Pair device").tap()
            expect(page.get_by_role("heading", name="Dashboard")).to_be_visible()
            page.get_by_role("button", name="More").tap()
            page.get_by_role("button", name="Round Explorer", exact=True).tap()
            apply = page.get_by_role("button", name="Apply", exact=True)
            expect(page.get_by_text("Istanbul · end excluded", exact=False)).to_be_visible(timeout=15000)
            expect(apply).to_be_enabled(timeout=15000)
            expect(apply).to_be_in_viewport()
            page.get_by_label("Start date", exact=True).fill("2026-12-13")
            page.get_by_label("Start time", exact=True).fill(expected["mobile_browser_01"])
            page.get_by_label("End date", exact=True).fill("2026-12-14")
            page.get_by_label("End time (exclusive)", exact=True).fill(expected["mobile_browser_07"])
            apply.tap()
            records = page.get_by_role("table", name="Captured round starts")
            rows = records.locator(".score-row")
            expect(rows).to_have_count(2, timeout=15000)
            expect(rows.first).to_contain_text(expected["mobile_browser_06"])
            expect(rows.last).to_contain_text(expected["mobile_browser_05"])
            expect(rows.last).to_contain_text(expected["mobile_browser_01"])
            expect(rows.last).to_contain_text(expected["mobile_browser_04"])
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            if folder := os.environ.get("N_CRASH_MOBILE_SCREENSHOTS"):
                page.evaluate("window.scrollTo(0, 0)")
                page.screenshot(path=Path(folder) / f"37-round-explorer-iphone-{width}.png", animations="disabled")
            if width == 430 and folder:
                records.scroll_into_view_if_needed()
                rect = records.bounding_box()
                page.evaluate("(delta) => window.scrollBy(0, delta)", rect["y"] - 85)
                page.screenshot(path=Path(folder) / "35-round-explorer-iphone.png", clip=records.bounding_box(),
                                animations="disabled")
            rows.last.get_by_role("button", name=expected["mobile_browser_03"], exact=True).tap()
            expect(records.locator(".score-expanded")).to_contain_text(expected["mobile_browser_02"])
            records.get_by_role("button", name="Use as reference round").tap()
            expect(page.get_by_role("heading", name="Historical Round Comparison")).to_be_visible()
            expect(page.get_by_label("Reference date")).to_have_value("2026-12-13")
            expect(page.get_by_label("Reference time (Istanbul)")).to_have_value(expected["mobile_browser_01"])
            page.get_by_role("button", name="Compare rounds", exact=True).tap()
            expect(page.get_by_role("table", name="Round scores by Istanbul start time")).to_be_visible(timeout=15000)
