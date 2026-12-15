from contextlib import closing
from hashlib import sha256
from http.client import HTTPConnection
import json
from time import time
from uuid import uuid4

from n_crash.browser_pairing import sign


ORIGIN = "chrome-extension://" + "a" * 32


class RelayClient:
    def __init__(self, port):
        self.port = int(port)
        self.client = uuid4().hex
        self.stream = uuid4().hex
        self.key = None
        self.epoch = None

    def send(self, path, raw, headers, origin=ORIGIN):
        with closing(HTTPConnection("127.0.0.1", self.port, timeout=3)) as connection:
            connection.request("POST", path, raw, headers={
                "Content-Type": "application/json", "Origin": origin, "X-NCrash-Client": self.client, **headers,
            })
            r = connection.getresponse()
            return r.status, r.read(), dict(r.getheaders())

    def enroll(self, code):
        nonce = uuid4().hex
        key = code.encode("ascii")
        self.key = bytes.fromhex(sign(key, "credential", self.client, nonce))
        body = {"client": self.client, "nonce": nonce, "proof": sign(key, "enroll", self.client, nonce)}
        status, raw, _ = self.send("/pair", json.dumps(body), {})
        if status == 200:
            assert json.loads(raw)["proof"] == sign(self.key, "paired", self.client, nonce)
        return status

    def hello(self):
        nonce = uuid4().hex
        status, raw, _ = self.send("/hello", json.dumps({"nonce": nonce}), {})
        if status in (200, 410) or status == 403 and raw:
            reply = json.loads(raw)
            self.epoch = reply["epoch"]
            key = bytes.fromhex(sign(self.key, "status-only")) if status == 403 else self.key
            assert reply["proof"] == sign(key, "desktop", str(status), self.client, nonce, self.epoch)
        return status

    def signed(self, path, body, *, stream=None, stamp=None, nonce=None):
        raw = json.dumps(body).encode()
        stamp = stamp or str(int(time()))
        nonce = nonce or uuid4().hex
        stream = stream or self.stream
        proof = sign(self.key, "request", self.epoch, self.client, stream, stamp, nonce, path,
                     sha256(raw).hexdigest(), "", "")
        return raw, {"X-NCrash-Stream": stream, "Authorization": f"NCrash {stamp}.{nonce}.{proof}"}

    def post(self, path, body, **kwargs):
        raw, headers = self.signed(path, body, **kwargs)
        return self.send(path, raw, headers)[0]
