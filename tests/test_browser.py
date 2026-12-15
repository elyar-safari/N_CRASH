from contextlib import nullcontext
from threading import Event

from playwright.sync_api import Error

from n_crash import browser
from n_crash.storage import connect, initialize


def test_monitor_reopens_context_after_browser_error(tmp_path, monkeypatch):
    database = tmp_path / "capture.sqlite3"
    initialize(database)
    attempts = []

    class Stop(Event):
        def wait(self, timeout=None):
            assert timeout == 5
            return self.is_set()

    stop = Stop()

    class Player:
        @property
        def chromium(self):
            return self

        def launch_persistent_context(self, profile, *, channel, **kwargs):
            assert channel == "chrome"
            assert kwargs["chromium_sandbox"] is True
            assert profile.endswith("chrome-profile")
            return nullcontext(object())

    def capture(context, db, session, signal, status, allowed, *, browser_name, rounds_changed):
        assert browser_name == "Google Chrome"
        attempts.append(context)
        if len(attempts) == 1:
            raise Error("net::ERR_CONNECTION_RESET https://private.example/?token=fixture-secret")
        signal.set()

    monkeypatch.setattr(browser, "capture_page", capture)
    statuses = []
    browser.monitor(database, stop, statuses.append, headless=True, transport=lambda: nullcontext(Player()))
    assert len(attempts) == 2 and attempts[0] is not attempts[1]
    assert statuses == ["net::ERR_CONNECTION_RESET. Retrying in 5 seconds."]
    from contextlib import closing
    with closing(connect(database)) as db:
        assert db.execute("SELECT status FROM capture_sessions").fetchone()[0] == "stopped"
        assert [row["detail"] for row in db.execute("SELECT detail FROM application_errors")] == statuses
