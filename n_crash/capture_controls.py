"""Controls for the Chrome tab the user explicitly paired."""

from dataclasses import dataclass, replace
import re
from threading import Event, Lock
from time import monotonic
from uuid import uuid4


CLIENT_ID = re.compile(r"[a-f0-9]{32}")
COMMANDS = {
    "show-window": "Show Crash window",
    "reload": "Reload Crash page",
    "disconnect": "Disconnect capture",
    "recover": "Automatic game recovery",
}
GAME_STATES = {"waiting", "receiving", "quiet", "reconnecting"}
RECONNECT_GRACE = 20
RECOVERY_COOLDOWN = 90


@dataclass(frozen=True)
class ChromeLink:
    state: str = "starting"
    detail: str = "Starting the Chrome relay."
    pairing: str = "unpaired"
    extension: str = "waiting"
    tab: str = "unknown"
    attachment: str = "detached"
    session: int | None = None
    last_seen: str | None = None
    last_heartbeat: str | None = None

    @property
    def has_pairing(self):
        return self.pairing != "unpaired"


class CaptureControls:
    def __init__(self):
        self._lock = Lock()
        self._client = None
        self._last_client = None
        self._mode = "waiting"
        self._game = "waiting"
        self._command = None
        self._message = ""
        self._auto_recover = False
        self._can_recover = False
        self._outage_started = None
        self._recovered = False
        self._recover_after = 0
        self.invitation_requested = Event()
        self.revocation_requested = Event()
        self.pause_requested = Event()
        self._connection = ChromeLink()

    def connection(self, state, detail, *, seen=None, has_pairing=None, **fields):
        with self._lock:
            previous = self._connection
            if has_pairing is not None:
                fields["pairing"] = "active" if has_pairing else "unpaired"
            self._connection = replace(previous, state=state, detail=detail,
                                       last_seen=seen or previous.last_seen, **fields)
            return previous, self._connection

    def connection_status(self):
        with self._lock:
            link = self._connection
            return link.state, link.detail, link.last_seen, link.has_pairing

    def ui_snapshot(self):
        with self._lock:
            return self._snapshot(), self._connection

    def paired(self, client, *, supports_recovery=False, show_window=True):
        with self._lock:
            self._client = client if CLIENT_ID.fullmatch(client) else None
            self._can_recover = bool(self._client and supports_recovery)
            self._mode = "paired" if self._client else "legacy"
            self._game = "waiting"
            self._command = None
            self._message = ""
            if self._client != self._last_client:
                self._outage_started = None
                self._recovered = False
                self._recover_after = 0
            if show_window and self._client and self._client != self._last_client:
                self._queue("show-window")
            self._last_client = self._client

    def disconnected(self, client=""):
        with self._lock:
            stopping = bool(self._command and self._command[1] == "disconnect" and self._client == client)
            self._client = None
            self._can_recover = False
            self._mode = "waiting"
            self._game = "waiting"
            self._command = None
            self._message = ""
            self._outage_started = None
            return stopping

    def set_auto_recovery(self, enabled):
        with self._lock:
            self._auto_recover = enabled
            if not enabled and self._command and self._command[1] == "recover":
                self._command = None

    def _queue(self, action):
        self._command = uuid4().hex, action, monotonic() + 10
        self._message = ""

    def _expire(self):
        if self._command and monotonic() >= self._command[2]:
            _, action, _ = self._command
            self._message = f"{COMMANDS[action]} timed out."
            self._command = None

    def issue(self, action):
        with self._lock:
            self._expire()
            ready = self._mode == "connected" or (self._mode == "paired" and action == "disconnect")
            if action not in COMMANDS or action == "recover" or not ready:
                return False
            if self._command:
                if self._command[1] == action == "disconnect":
                    return True
                if action != "disconnect":
                    return False
            self._queue(action)
            if action == "reload":
                self._recover_after = monotonic() + RECOVERY_COOLDOWN
                self._recovered = True
            return True

    def accepts(self, client):
        with self._lock:
            return not self._client or self._client == client

    def exchange(self, client, game, acknowledgement):
        with self._lock:
            if not self._client or self._client != client:
                return None
            self._mode = "connected"
            if game in GAME_STATES:
                self._game = game
            self._expire()
            if self._command:
                identifier, action, _ = self._command
                if acknowledgement == f"{identifier}:ok":
                    if action == "recover":
                        self._message = "Crash page reloaded."
                    self._command = None
                elif acknowledgement == f"{identifier}:failed":
                    self._message = f"{COMMANDS[action]} failed in Chrome."
                    self._command = None
                elif action == "recover" and acknowledgement == f"{identifier}:skipped":
                    self._recovered = False
                    self._recover_after = monotonic() + RECONNECT_GRACE
                    self._command = None
            self._check_recovery()
            return self._command[:2] if self._command else None

    def _check_recovery(self):
        now = monotonic()
        if self._game != "reconnecting":
            self._outage_started = None
            if self._command and self._command[1] == "recover":
                self._command = None
            if self._game == "receiving":
                self._recovered = False
            return
        if self._outage_started is None:
            self._outage_started = now
        if (self._auto_recover and self._can_recover and not self._command and not self._recovered
                and now - self._outage_started >= RECONNECT_GRACE and now >= self._recover_after):
            self._queue("recover")
            self._recovered = True
            self._recover_after = now + RECOVERY_COOLDOWN

    def _snapshot(self):
        self._expire()
        action = self._command[1] if self._command else None
        return self._mode, self._game, action, self._message

    def snapshot(self):
        with self._lock:
            return self._snapshot()
