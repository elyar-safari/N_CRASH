"""Exercise the prepared Windows companion over isolated loopback without publishing a route."""

import argparse
from hashlib import sha256
from http.client import HTTPConnection
import json
from pathlib import Path
import socket
import subprocess
import sys
from time import monotonic, sleep
from uuid import uuid4

from n_crash import mobile_runtime
from n_crash.mobile_auth import Devices
from n_crash.storage import initialize


ORIGIN = "https://acceptance-fixture.example.ts.net:8443"


def request(path, *, identity=False, cookie=None, payload=None):
    headers = {"Host":ORIGIN.removeprefix("https://")}
    if identity:
        headers["Tailscale-User-Login"] = "local-check@fixture.test"
    if cookie:
        headers["Cookie"] = cookie
    if payload is not None:
        headers.update({"Content-Type":"application/json","Origin":ORIGIN})
    browser = HTTPConnection("127.0.0.1",mobile_runtime.LOOPBACK,timeout=5)
    try:
        browser.request("POST" if payload is not None else "GET",path,
                        body=json.dumps(payload) if payload is not None else None,headers=headers)
        response=browser.getresponse()
        return response.status,dict(response.getheaders()),response.read()
    finally:
        browser.close()


def verify(output):
    fixture = output/"companion-lifecycle-fixture"
    fixture.mkdir(exist_ok=False)
    if mobile_runtime.is_up():
        raise RuntimeError("A companion already uses the loopback port. Leave it running and use its existing status.")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1",mobile_runtime.LOOPBACK))
    capture=fixture/"capture.sqlite3"
    state=fixture/"mobile"
    initialize(capture)
    original=sha256(capture.read_bytes()).hexdigest()
    configure=argparse.Namespace(state=state,database=capture,remote=ORIGIN,lan_ip=None,
                                 rotate_lan=False,tailnet_only=True)
    data=mobile_runtime.configure(configure)
    assert data["tailnet_only"] and data["local"] is None and not data["running"]
    diagnostic=mobile_runtime.diagnose_remote(state)
    assert diagnostic["status"] != "ready"
    try:
        mobile_runtime.start(state)
    except ValueError as failure:
        assert str(failure)==diagnostic["detail"]
    else:
        raise AssertionError("The ordinary start gate admitted a fixture without a private route.")

    run=uuid4().hex
    service=state/"service.json"
    mobile_runtime.write_json(service,{"run":run,"state":"starting"})
    with (fixture/"companion-service.log").open("wb") as log:
        process=subprocess.Popen([sys.executable,"-m","n_crash.mobile_runtime","--state",str(state),"serve",run],
                                 stdin=subprocess.DEVNULL,stdout=log,stderr=log,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            deadline=monotonic()+15
            while not mobile_runtime.is_up() and process.poll() is None and monotonic()<deadline:
                sleep(.1)
            assert mobile_runtime.status(state)["running"]
            assert request("/api/session")[0]==403
            assert request("/api/session",identity=True)[0]==401
            link=mobile_runtime.pair(state,"remote")
            assert "svg" in link["svg"] and len(link["code"])==43
            code=link["code"]
            status,headers,_=request("/api/pair",identity=True,payload={"code":code,"label":"Disposable iPhone fixture"})
            assert status==200
            header=next(value for name,value in headers.items() if name.lower()=="set-cookie")
            assert all(field in header.lower() for field in ("secure","httponly","samesite=strict"))
            cookie=header.split(";",1)[0]
            assert request("/api/session",identity=True,cookie=cookie)[0]==200
            assert request("/api/session",cookie=cookie)[0]==403
            assert request("/api/pair",identity=True,payload={"code":code,"label":"Fixture reuse"})[0]==401
            device,=Devices(state/"devices.sqlite3").list()
            assert Devices(state/"devices.sqlite3").revoke(device["id"])
            assert request("/api/session",identity=True,cookie=cookie)[0]==401
        finally:
            if process.poll() is None:
                try:
                    mobile_runtime.stop(state)
                    process.wait(timeout=10)
                finally:
                    if process.poll() is None:
                        process.terminate()
                        process.wait(timeout=5)
    assert process.returncode==0 and not mobile_runtime.is_up()
    assert sha256(capture.read_bytes()).hexdigest()==original
    receipt={"private_route_diagnostic":diagnostic,"ordinary_start_blocked_without_verified_route":True,
             "actual_loopback_service_started_and_stopped":True,"listener":"127.0.0.1:8765",
             "fixture_https_reverse_proxy_identity":"controlled local HTTP header",
             "qr_generated":True,"device_paired":True,"single_use_pairing_verified":True,"device_revoked":True,
             "unauthorized_requests_rejected":True,"fixture_capture_sha256":original,
             "test_capture_unchanged":True,"physical_iphone_tested":False,"private_url_verified":False}
    (output/"companion-lifecycle.json").write_text(json.dumps(receipt,indent=2)+"\n",encoding="utf-8")


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    verify(parser.parse_args().output.resolve())
