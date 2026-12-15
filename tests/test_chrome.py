"""Opt-in Chrome integration using an explicitly synthetic, nested local page."""
import os
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread, Timer

import pytest
from playwright.sync_api import sync_playwright

from n_crash import browser, storage

pytestmark = pytest.mark.skipif(os.getenv("N_CRASH_CHROME_TEST") != "1",
                                reason="Enable the local Chrome integration explicitly")


@pytest.mark.parametrize("channel", ("chrome", "msedge"))
def test_nested_capture_and_restart(tmp_path, monkeypatch, channel):
    from websockets.sync.server import serve

    def send(socket):
        socket.send('{"type":1,"target":"Fixture","arguments":[{"value":7}]}\x1e'
                    '{"type":1,"target":"OnCrash","arguments":[{"l":42,"ts":1794918578908,"f":2.5}]}\x1e'
                    '{"type":1,"target":"OnStart","arguments":[{"l":42,"ts":1794918577908}]}\x1e')
        socket.close()

    with serve(send, "127.0.0.1", 0) as socket_server:
        socket_port = socket_server.socket.getsockname()[1]
        thread = Thread(target=socket_server.serve_forever, daemon=True)
        thread.start()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                port = self.server.server_address[1]
                pages = {
                    "/": f'<iframe src="http://localhost:{port}/middle"></iframe>',
                    "/middle": '<iframe src="/nested"></iframe>',
                    "/nested": f"""<script>
                    setTimeout(() => new WebSocket('ws://localhost:{socket_port}/fixture'), 3200)
                    </script>""",
                }
                page = pages.get(self.path)
                if page is None:
                    self.send_error(404)
                    return
                body = page.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
            web_thread = Thread(target=http.serve_forever, daemon=True)
            web_thread.start()
            try:
                target = f"http://127.0.0.1:{http.server_port}/"
                monkeypatch.setattr(browser, "TARGET", target)
                path = tmp_path / "fixture.sqlite3"
                storage.initialize(path)
                with closing(storage.connect(path)) as db, sync_playwright() as playwright:
                    with db:
                        session = db.execute(
                            "INSERT INTO capture_sessions(source,started,status) VALUES ('synthetic',?,'starting')",
                            (storage.utc(),),
                        ).lastrowid
                    with playwright.chromium.launch(channel=channel, headless=True,
                                                    args=["--site-per-process"]) as chrome:
                        for _ in range(2):
                            with chrome.new_context() as context:
                                stop = Event()
                                timer = Timer(5.5, stop.set)
                                timer.start()
                                try:
                                    browser.capture_page(context, db, session, stop, lambda _: None,
                                                         {"127.0.0.1", "localhost"})
                                finally:
                                    timer.cancel()
                        assert db.execute("SELECT count(*) FROM parsed_events WHERE target='Fixture'").fetchone()[0] == 2
                        assert db.execute("SELECT count(*) FROM frames WHERE parent IS NOT NULL").fetchone()[0] >= 4
                        associations = db.execute(
                            "SELECT f.url FROM connections c JOIN frames f "
                            "ON f.session_id=c.session_id AND f.id=c.target"
                        ).fetchall()
                        assert len(associations) == 2
                        assert all("localhost" in row[0] for row in associations)
                        round_row = db.execute("SELECT started,crashed,multiplier FROM rounds WHERE round_id='feed-42'").fetchone()
                        assert round_row["started"] < round_row["crashed"] and round_row["multiplier"] == 2.5
                        assert db.execute("SELECT count(*) FROM rounds WHERE round_id='feed-42'").fetchone()[0] == 1
                        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                        timing = db.execute("SELECT count(*) FROM message_arrival WHERE monotonic_ns>0").fetchone()[0]
                        assert timing >= 2
            finally:
                http.shutdown()
                socket_server.shutdown()
