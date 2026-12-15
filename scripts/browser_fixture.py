"""Loopback page and WebSocket pulse source for browser acceptance tests."""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
from threading import Event, Thread
from time import sleep

from websockets.exceptions import ConnectionClosed
from websockets.sync.server import serve


def socket_page(socket_port, *, start=True):
    launch = """if (location.pathname !== '/require-profile' ||
        (document.cookie.includes('fixture_persistent=yes') &&
         localStorage.getItem('ncrash-fixture') === 'persisted')) socket();""" if start else ""
    return f"""
<!doctype html>
<meta charset="utf-8">
<title>N_CRASH loopback browser fixture</title>
<p>Passive WebSocket fixture</p>
<script>
window.documentId = Math.random().toString();
window.pulses = 0;
window.closes = 0;
window.visibilityChanges = [];
window.focusChanges = [];
document.addEventListener('visibilitychange', () => visibilityChanges.push(document.visibilityState));
window.addEventListener('focus', () => focusChanges.push('focus'));
window.addEventListener('blur', () => focusChanges.push('blur'));
if (location.pathname === '/seed') {{
    localStorage.setItem('ncrash-fixture', 'persisted');
    document.cookie = 'fixture_session_only=yes; SameSite=Lax';
}}
function socket() {{
    const ws = new WebSocket('ws://127.0.0.1:{socket_port}/pulses');
    ws.onmessage = () => {{ pulses++; document.body.dataset.socket = 'received'; }};
    ws.onclose = () => {{ closes++; setTimeout(socket, 300); }};
}}
{launch}
</script>
"""


@contextmanager
def browser_fixture():
    paused, stop = Event(), Event()

    def pulses(connection):
        try:
            while not stop.wait(.15):
                if paused.is_set():
                    connection.close(1012, "Fixture restart")
                    break
                connection.send('{"type":1,"target":"OnStage","arguments":[{"l":42}]}\u001e')
        except ConnectionClosed:
            pass

    with serve(pulses, "127.0.0.1", 0, close_timeout=1) as websocket:
        socket_port = websocket.socket.getsockname()[1]
        worker = Thread(target=websocket.serve_forever, daemon=True)
        worker.start()

        class Page(BaseHTTPRequestHandler):
            def do_GET(self):
                path = self.path.split("?", 1)[0]
                cookies = SimpleCookie(self.headers.get("Cookie", ""))
                authenticated = ("fixture_persistent" in cookies
                                 and cookies["fixture_persistent"].value == "yes")
                if path == "/slow":
                    sleep(2)
                alerts = {
                    "/expired": "<h1>Session has expired</h1>",
                    "/unsupported": "<h1>Unsupported browser</h1>",
                    "/missing": "<h1>Page not found</h1>",
                    "/unauthorized": "<h1>Unauthorized</h1>",
                    "/private-path": "<script>console.error('fixture-private-message')</script>",
                }
                denied = path == "/unauthorized" or (path == "/require-profile" and not authenticated)
                body = ("<h1>Unauthorized</h1>" if denied else
                        socket_page(socket_port) + alerts.get(path, "")).encode()
                self.send_response(401 if denied else 200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                if path == "/seed":
                    self.send_header("Set-Cookie", "fixture_persistent=yes; Max-Age=86400; SameSite=Lax")
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Page) as server:
            http = Thread(target=server.serve_forever, daemon=True)
            http.start()
            try:
                yield f"http://127.0.0.1:{server.server_port}", socket_port, paused
            finally:
                stop.set()
                server.shutdown()
                http.join(timeout=3)
                websocket.shutdown()
                worker.join(timeout=3)
