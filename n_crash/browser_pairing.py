"""One-browser loopback pairing. Windows stores the credential, never the invitation."""
import base64
from collections import OrderedDict
from hashlib import sha256
import hmac
import json
from pathlib import Path
import re
import secrets
from time import monotonic, time

from .ai_assistant import load_key, save_key

ID = re.compile(r"[0-9a-f]{32}\Z")
PROOF = re.compile(r"[0-9a-f]{64}\Z")
INVITATION_SECONDS = 300
CREDENTIAL_SECONDS = 90 * 86400
SKEW_SECONDS = 60


def sign(key, purpose, *fields):
    return hmac.new(key, "\n".join((purpose, *fields)).encode("ascii"), sha256).hexdigest()


class WindowsPairing:
    def __init__(self, database):
        database = Path(database).resolve()
        binding = database.with_suffix(".pairing-id")
        if binding.is_file():
            identity = binding.read_text(encoding="ascii").strip()
            if not PROOF.fullmatch(identity):
                raise ValueError("The saved Chrome pairing identity is invalid.")
        else:
            identity = sha256(str(database).casefold().encode()).hexdigest()
        self.target = "N_CRASH Chrome capture " + identity
        self.port = 20000 + int(identity[:8], 16) % 28000

    def read(self):
        record = load_key(self.target)
        return json.loads(base64.urlsafe_b64decode(record)) if record else {}

    def write(self, record):
        save_key(self.target, base64.urlsafe_b64encode(json.dumps(record).encode()).decode("ascii"))


class MemoryPairing:
    """Disposable relay credentials for callers that do not supply a Windows profile."""
    port = 0

    def __init__(self):
        self.record = {}

    def read(self):
        return self.record.copy()

    def write(self, record):
        self.record = record.copy()


class BrowserPairing:
    def __init__(self, store, port, notify):
        self.store, self.port, self.notify = store, port, notify
        self.record = store.read()
        self.epoch = secrets.token_hex(16)
        self.used = OrderedDict()
        self.invitation = None

    def save(self, **fields):
        record = {**self.record, **fields}
        self.store.write(record)
        self.record = record

    def issue(self):
        self.invitation = secrets.token_urlsafe(24), monotonic() + INVITATION_SECONDS
        self.notify(f"{self.port}:{self.invitation[0]}")

    def expire_invitation(self):
        if self.invitation and self.invitation[1] <= monotonic():
            self.invitation = None
            self.notify("")

    def revoke(self):
        key = self.record.get("key")
        if key:
            self.save(key=None, auto=False, expires=0,
                      revoked={"client": self.record["client"], "origin": self.record["origin"],
                               "status_key": sign(bytes.fromhex(key), "status-only")})
        else:
            self.save(key=None, auto=False, expires=0)
        self.used.clear()
        self.issue()

    def pair(self, body, origin):
        self.expire_invitation()
        if not self.invitation or not isinstance(body, dict):
            return 403, None
        client, nonce, proof = (body.get(name, "") for name in ("client", "nonce", "proof"))
        if not all(isinstance(value, str) and ID.fullmatch(value) for value in (client, nonce)):
            return 400, None
        code = self.invitation[0].encode("ascii")
        if not isinstance(proof, str) or not PROOF.fullmatch(proof) or not hmac.compare_digest(
                proof, sign(code, "enroll", client, nonce)):
            return 403, None
        if self.state() == "active":
            return 409, None
        key = bytes.fromhex(sign(code, "credential", client, nonce))
        self.save(client=client, origin=origin, key=key.hex(), expires=int(time()) + CREDENTIAL_SECONDS,
                  auto=True)
        self.invitation = None
        self.notify("")
        self.used.clear()
        return 200, {"proof": sign(key, "paired", client, nonce)}

    def state(self):
        if not self.record.get("client"):
            return "unpaired"
        if not self.record.get("key"):
            return "revoked"
        return "expired" if self.record["expires"] <= time() else "active"

    def identity(self, client, origin):
        if self.record.get("client") != client or self.record.get("origin") != origin:
            return 403
        return {"revoked": 403, "expired": 410, "active": 200}.get(self.state(), 403)

    def hello(self, body, client, origin):
        status = self.identity(client, origin)
        key = self.record.get("key")
        if status == 403:
            revoked = self.record.get("revoked", {})
            if (revoked.get("client"), revoked.get("origin")) != (client, origin):
                return 403, None
            key = revoked["status_key"]
        nonce = body.get("nonce") if isinstance(body, dict) else None
        if not isinstance(nonce, str) or not ID.fullmatch(nonce):
            return 400, None
        return status, {"epoch": self.epoch,
                        "proof": sign(bytes.fromhex(key), "desktop", str(status), client, nonce, self.epoch)}

    def verify(self, client, origin, auth, stream, path, raw, game, ack):
        status = self.identity(client, origin)
        if status != 200:
            revoked = self.record.get("revoked", {})
            same_browser = (client, origin) in (
                (self.record.get("client"), self.record.get("origin")),
                (revoked.get("client"), revoked.get("origin")),
            )
            return (401 if same_browser else status), None
        match = re.fullmatch(r"NCrash ([0-9]{10})\.([0-9a-f]{32})\.([0-9a-f]{64})", auth)
        if not match or not ID.fullmatch(stream) or not game.isascii() or not ack.isascii():
            return 401, None
        stamp, nonce, proof = match.groups()
        clock = time()
        if abs(clock - int(stamp)) > SKEW_SECONDS:
            return 401, None
        key = bytes.fromhex(self.record["key"])
        check = sign(key, "request", self.epoch, client, stream, stamp, nonce, path,
                     sha256(raw).hexdigest(), game, ack)
        if not hmac.compare_digest(proof, check):
            return 401, None
        now = monotonic()
        while self.used and next(iter(self.used.values())) <= now:
            self.used.popitem(last=False)
        if nonce in self.used:
            return 401, None
        if len(self.used) >= 4096:
            return 429, None
        self.used[nonce] = now + 2 * SKEW_SECONDS
        return 200, (key, nonce)
