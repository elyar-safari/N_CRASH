import base64
import sqlite3
import time
from contextlib import AbstractContextManager, closing
from queue import Empty, Full, Queue
from threading import Event
from typing import Protocol
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.sync_api import BrowserContext, Error, sync_playwright

from .diagnostics import OBSERVATION_DATABASE_RETRY, browser_retry_detail, log_application_error
from .feed_rounds import store_cdp_rounds
from .capture_delivery import gap_active, interrupted
from .storage import DATA, TARGET, close_connection, connect, safe_url, save_message, utc


OBSERVATION_PAGE_UNAVAILABLE = "Target displays a page-not-found screen."
BROWSERS = {"chrome": ("Google Chrome", "chrome-profile"), "msedge": ("Microsoft Edge", "edge-cdp-profile")}


class BrowserLauncher(Protocol):
    def launch_persistent_context(self, user_data_dir: str, *, channel: str, headless: bool,
                                  accept_downloads: bool, chromium_sandbox: bool,
                                  timeout: int) -> AbstractContextManager[BrowserContext]: ...


class CollectorRuntime(Protocol):
    @property
    def chromium(self) -> BrowserLauncher: ...


class CollectorTransport(Protocol):
    def __call__(self) -> AbstractContextManager[CollectorRuntime]: ...


def monitor(path, stop: Event, status, *, headless=False, hosts=(), channel="chrome", rounds_changed=None,
            transport: CollectorTransport = sync_playwright):
    """Own Playwright and the SQLite writer on a dedicated worker thread."""
    browser_name, profile = BROWSERS[channel]
    allowed = {urlsplit(TARGET).hostname, *hosts}
    with closing(connect(path)) as db:
        with db:
            session = db.execute(
                "INSERT INTO capture_sessions(source,started,status) VALUES (?,?,?)",
                ("live", utc(), "starting"),
            ).lastrowid
        phase = "stopped"
        try:
            with transport() as playwright:
                while not stop.is_set():
                    try:
                        with playwright.chromium.launch_persistent_context(
                            str(DATA / profile), channel=channel,
                            headless=headless, accept_downloads=False, chromium_sandbox=True, timeout=15000,
                        ) as context:
                            capture_page(context, db, session, stop, status, allowed, browser_name=browser_name,
                                         rounds_changed=rounds_changed)
                            if not stop.is_set():
                                raise Error("Page closed")
                    except Error as exc:
                        message = browser_retry_detail(exc)
                        with db:
                            interrupted(db, session, utc(), "separate browser interrupted")
                            log_application_error(db, utc(), message, session=session)
                        status(message)
                        stop.wait(5)
        except Exception:
            phase = "failed"
            with db:
                log_application_error(db, utc(), "Capture worker stopped after an internal error", session=session)
            raise
        finally:
            with db:
                db.execute("UPDATE capture_sessions SET ended=?,status=? WHERE id=?",
                           (utc(), phase, session))


def capture_page(context, db, session, stop, status, allowed, *, browser_name="Google Chrome", rounds_changed=None):
    page = context.pages[0] if context.pages else context.new_page()
    pending = Queue(maxsize=2048)
    frames = {}
    targets = {}
    observed_sequences = {}
    batch = []
    dropped = 0
    instrument_errors = 0
    write_failures = 0

    def enqueue(kind, *values):
        nonlocal dropped
        if batch and len(batch) + pending.qsize() >= pending.maxsize:
            dropped += 1
            return
        try:
            pending.put_nowait((kind, values))
        except Full:
            dropped += 1

    def resource(kind, request, detail=""):
        parts = urlsplit(request.url)
        if parts.scheme in {"http", "https"} and parts.hostname:
            enqueue("resource", kind, request.resource_type, safe_url(request.url), detail, utc())

    def frame_id(frame):
        return frames.setdefault(frame, uuid4().hex)

    def frame_record(frame, state):
        enqueue("frame", frame_id(frame), frame_id(frame.parent_frame)
                if frame.parent_frame else None, safe_url(frame.url), utc(), state)

    def attach(frame):
        nonlocal instrument_errors
        if frame in targets or frame.is_detached():
            return
        try:
            cdp = context.new_cdp_session(page if frame == page.main_frame else frame)
            info = cdp.send("Target.getTargetInfo")["targetInfo"]
            if frame != page.main_frame and info["type"] != "iframe":
                cdp.detach()
                return
            if any(target_id == info["targetId"] for _, target_id in targets.values()):
                cdp.detach()
                return
            targets[frame] = (cdp, info["targetId"])
            sockets = {}
            association = frame_id(frame)

            def opened(event):
                url = event["url"]
                connection = uuid4().hex
                capture_payload = urlsplit(url).hostname in allowed
                sockets[event["requestId"]] = [connection, capture_payload, 0]
                observed_sequences[connection] = 0
                enqueue("open", connection, association, safe_url(url), utc())

            def received(event, direction):
                socket = sockets.get(event["requestId"])
                if socket is None:
                    return
                socket[2] += 1
                observed_sequences[socket[0]] = socket[2]
                response = event["response"]
                payload = response.get("payloadData", "")
                opcode = response.get("opcode")
                payload_size = len(payload.encode("utf-8"))
                retention = None
                if direction == "outgoing" or not socket[1]:
                    payload = "[payload withheld]"
                    retention = "withheld by scope"
                elif len(payload) > 256_000:
                    payload = "[oversize payload withheld]"
                    retention = "oversize withheld"
                elif opcode == 2:
                    retention = "opaque withheld"
                    try:
                        payload = base64.b64decode(payload, validate=True)
                    except ValueError:
                        payload = "[invalid binary encoding]"
                enqueue("message", socket[0], socket[2], utc(), direction, payload, time.monotonic_ns(),
                        opcode, payload_size, retention)

            def closed(event):
                socket = sockets.pop(event["requestId"], None)
                if socket:
                    enqueue("close", utc(), socket[0])

            cdp.on("Network.webSocketCreated", opened)
            cdp.on("Network.webSocketFrameReceived", lambda event: received(event, "incoming"))
            cdp.on("Network.webSocketFrameSent", lambda event: received(event, "outgoing"))
            cdp.on("Network.webSocketClosed", closed)
            cdp.on("Network.webSocketFrameError", lambda event: enqueue(
                "error", utc(), "Browser reported a WebSocket frame error"))
            cdp.send("Network.enable")
        except Error as exc:
            # Same-process frames share the main target.
            if "does not have a separate" not in str(exc):
                instrument_errors += 1

    def detached(frame):
        if frame in frames:
            frame_record(frame, "detached")
        binding = targets.pop(frame, None)
        frames.pop(frame, None)
        if binding:
            try:
                binding[0].detach()
            except Error:
                pass

    def write_batch():
        changed = False
        with db:
            if dropped or instrument_errors:
                interrupted(db, session, utc(), "separate browser queue or attachment loss")
                log_application_error(db, utc(), f"Queue drops: {dropped}; target attachment errors: {instrument_errors}",
                                      session=session)
            if write_failures:
                noun = "failure" if write_failures == 1 else "failures"
                log_application_error(db, utc(), f"Observation database recovered after {write_failures} write {noun}.",
                                      session=session)
            for kind, args in batch:
                if kind == "frame":
                    db.execute(
                        """INSERT INTO frames VALUES (?,?,?,?,?,?)
                           ON CONFLICT(session_id,id) DO UPDATE SET
                           url=excluded.url,last_seen=excluded.last_seen,state=excluded.state""",
                        (session, *args),
                    )
                elif kind == "resource":
                    event_kind, resource_type, origin, detail, observed = args
                    db.execute(
                        """INSERT INTO resource_observations VALUES (?,?,?,?,?,?,?,1)
                           ON CONFLICT(session_id,kind,resource_type,origin,detail)
                           DO UPDATE SET last_seen=excluded.last_seen,count=count+1""",
                        (session, event_kind, resource_type, origin, detail, observed, observed),
                    )
                elif kind == "open":
                    db.execute("INSERT INTO connections VALUES (?,?,?,?,?,NULL)", (session, *args))
                elif kind == "close":
                    close_connection(db, session, args[1], args[0], observed_sequences.get(args[1]))
                elif kind == "error":
                    log_application_error(db, *args, session=session)
                elif kind == "message":
                    connection, sequence, observed, direction, payload, arrival_ns, opcode, size, retention = args
                    message = save_message(db, session, connection, sequence, observed, direction, payload,
                                           arrival_ns=arrival_ns, opcode=opcode, payload_size=size,
                                           retention=retention, source="browser_cdp")
                    if message is not None and direction == "incoming":
                        changed |= store_cdp_rounds(db, session, message, observed)
        return changed

    def flush():
        nonlocal dropped, instrument_errors, write_failures
        if not batch:
            for _ in range(512):
                try:
                    batch.append(pending.get_nowait())
                except Empty:
                    break
        if not (batch or dropped or instrument_errors or write_failures):
            return True
        try:
            changed = write_batch()
        except sqlite3.OperationalError as error:
            code = getattr(error, "sqlite_errorcode", 0) & 0xff
            if code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise
            write_failures += 1
            status(OBSERVATION_DATABASE_RETRY)
            return False
        for kind, args in batch:
            if kind == "close":
                observed_sequences.pop(args[1], None)
        batch.clear()
        dropped = instrument_errors = write_failures = 0
        if gap_active(db, session, None):
            status("Capture data gaps unresolved.")
        if changed and rounds_changed:
            rounds_changed()
        return True

    def navigated(frame):
        frame_record(frame, "navigated")

    page.on("request", lambda request: resource("request", request))
    page.on("response", lambda response: resource("response", response.request, str(response.status)))
    page.on("requestfailed", lambda request: resource("failed", request))
    page.on("framenavigated", navigated)
    page.on("frameattached", lambda frame: frame_record(frame, "attached"))
    page.on("framedetached", detached)
    frame_record(page.main_frame, "attached")
    attach(page.main_frame)
    try:
        response = page.goto(TARGET, wait_until="commit", timeout=15000)
        if gap_active(db, session, None):
            status("Capture data gaps unresolved.")
        else:
            status(f"{browser_name} connected | HTTP {response.status if response else '?'}")
        with db:
            db.execute("UPDATE capture_sessions SET status='observing' WHERE id=?", (session,))
        next_attach = 0.0
        missing_route = False
        while not stop.is_set() and not page.is_closed():
            if time.monotonic() >= next_attach:
                for frame in page.frames:
                    attach(frame)
                if not missing_route and page.get_by_text("Aradığınız sayfa bulunamadı", exact=False).count():
                    missing_route = True
                    detail = f"{OBSERVATION_PAGE_UNAVAILABLE} Waiting in {browser_name}."
                    status(detail)
                    enqueue("error", utc(), detail)
                next_attach = time.monotonic() + 1
            flush()
            page.wait_for_timeout(100)
    finally:
        while batch or not pending.empty() or dropped or instrument_errors or write_failures:
            if not flush() and not flush():
                raise sqlite3.OperationalError("Observation database is still unavailable during shutdown.")
        with db:
            observed = utc()
            for connection, sequence in observed_sequences.items():
                close_connection(db, session, connection, observed, sequence)
            db.execute("UPDATE connections SET closed=? WHERE session_id=? AND closed IS NULL",
                       (observed, session))
