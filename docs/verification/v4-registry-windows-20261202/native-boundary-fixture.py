from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import multiprocessing
import os
from pathlib import Path
import ssl
from threading import Thread
from time import monotonic, sleep
from uuid import uuid4

import psutil

base = Path("build/v4-closeout-acceptance-20261202")
certificates = (base / "tls-fixture").resolve()
output = base / "native-boundary-20261203"


def run():
    output.mkdir()
    os.environ["N_CRASH_DATA_DIR"] = str((output / "profile").resolve())
    os.environ["SSL_CERT_FILE"] = str(certificates / "ca.pem")
    os.environ.pop("QTWEBENGINE_DISABLE_SANDBOX", None)
    os.environ.pop("QTWEBENGINE_CHROMIUM_FLAGS", None)
    from PySide6 import QtCore, QtWebEngineCore, QtWidgets
    from n_crash import gui
    from n_crash.ai_assistant import Endpoint, ask, delete_key, load_key, save_key

    secret = uuid4().hex
    observations = {}
    browser_requests, provider_requests = [], []

    class BrowserPage(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            browser_requests.append(self.headers.get("Authorization"))
            body = b"<title>Credential boundary</title><p>Authorized local browser fixture</p>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            content = self.rfile.read(int(self.headers["Content-Length"]))
            provider_requests.append({"authorized": self.headers.get("Authorization") == f"Bearer {secret}",
                                      "credential_absent_from_body": secret.encode() not in content,
                                      "tls_version": self.connection.version(), "path": self.path})
            body = json.dumps({"choices": [{"message": {"content": f"method:bayesian auth={secret}"}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), BrowserPage) as browser, ThreadingHTTPServer(("127.0.0.1", 0), Provider) as provider:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(certificates / "server.pem", certificates / "server-key.pem")
        provider.socket = tls.wrap_socket(provider.socket, server_side=True)
        serving = [Thread(target=item.serve_forever, daemon=True) for item in (browser, provider)]
        for thread in serving:
            thread.start()
        endpoint = Endpoint(provider="Disposables", url=f"https://localhost:{provider.server_port}/v1",
                            model=f"fixture-{uuid4().hex}", enabled=True, timeout=10)
        credential = endpoint.credential_target
        assert load_key(credential) is None
        app = QtWidgets.QApplication([])
        window = gui.Window(v4=True)
        try:
            save_key(credential, secret)
            assert load_key(credential) == secret
            window.show()
            window.embedded_browser.address.setText(f"http://127.0.0.1:{browser.server_port}")
            window.open_page("Built-in Browser")
            expires = monotonic()+30
            while window.embedded_browser.navigation != "Loaded" and monotonic() < expires:
                app.processEvents()
                sleep(.02)
            assert window.embedded_browser.navigation == "Loaded" and browser_requests
            renderer_processes = [process for process in psutil.Process().children(recursive=True)
                                  if process.name().casefold() == "qtwebengineprocess.exe" and "--type=renderer" in process.cmdline()]
            assert renderer_processes and all("--no-sandbox" not in process.cmdline() for process in renderer_processes)
            answer = ask(endpoint, f"Explain method:bayesian with example api_key={secret}")
            assert len(provider_requests) == 1 and provider_requests[0]["authorized"]
            assert provider_requests[0]["credential_absent_from_body"] and provider_requests[0]["tls_version"] in ("TLSv1.2", "TLSv1.3")
            assert "method:bayesian" in answer and secret not in answer
            assert all(request is None for request in browser_requests)
            observations.update(renderer_count=len(renderer_processes), browser_requests_without_auth=len(browser_requests),
                                no_sandbox_disabling_flags=True, provider=provider_requests[0], credential_redacted_from_answer=True)
        finally:
            delete_key(credential)
            window.close()
            app.processEvents()
            browser.shutdown()
            provider.shutdown()
            for thread in serving:
                thread.join(5)
        assert load_key(credential) is None
        observations["temporary_credential_removed"] = True
    observations["versions"] = {"qt": QtCore.qVersion(), "webengine": QtWebEngineCore.qWebEngineVersion(),
                                "openssl": ssl.OPENSSL_VERSION}
    observations["ca_trust_was_process_scoped"] = True
    (output / "receipt.json").write_text(json.dumps(observations, indent=2)+"\n", encoding="utf-8")
    print(json.dumps(observations), flush=True)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    run()
