"""Authenticated loopback link for one explicitly selected Chrome tab."""

import json
import math
import re
import sqlite3
import socket
from contextlib import closing
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
from time import monotonic, monotonic_ns, time_ns
from urllib.parse import urlsplit
from uuid import uuid4

from .analysis import forecast_for_db
from . import capture_delivery, occurrences
from .research_data import microseconds
from .browser_pairing import BrowserPairing, MemoryPairing, sign
from .chart_ocr import ChartReader
from .chart_rounds import EVIDENCE, HISTORY_EVIDENCE, ChartTracker
from .diagnostics import log_application_error
from .feed_features import PHASE_EVENTS, FeedFeatures
from .feed_rounds import HISTORY, LIVE, round_fields, server_time, store_round_event
from .model_provenance import LEGACY_FEED_VERSION, legacy_fit_id
from .research import insert_run
from .storage import TARGET, close_connection, connect, reject_message, save_message, utc

MAX_BODY = 256 * 1024
MAX_EVENTS = 256
HEARTBEAT_SECONDS = 15
STANDBY_SECONDS = 65
ID = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")
EVENT_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,47}\Z")
CRASH_PATH = re.compile(r"/(?:tr|en|fr)/games/crash/?\Z")
TARGET_HOST = urlsplit(TARGET).hostname
TAB_REPORTS = {
    "missing": ("waiting_tab", "Chrome found no eligible Crash tab."),
    "multiple": ("waiting_tab", "Several Crash tabs match. Select one in the extension."),
    "unknown": ("waiting_tab", "Chrome is reachable and has not reported an active capture tab."),
    "searching": ("reconnecting", "Chrome is rediscovering the Crash tab."),
    "eligible": ("reconnecting", "Chrome found a Crash tab and is retrying attachment."),
    "attach_failed": ("failed", "Chrome could not attach. Close DevTools on the Crash tab and retry."),
    "paused": ("paused", "Capture was paused in Chrome."),
}
STOP_REASONS = {"navigation", "tab_closed", "debugger_detached", "paused", "attach_failed", "interrupted"}


def game_url(value):
    if not isinstance(value, str):
        return None
    parts = urlsplit(value)
    if parts.netloc.lower() == TARGET_HOST and parts.scheme == "https" and CRASH_PATH.fullmatch(parts.path):
        return f"https://{TARGET_HOST}{parts.path.rstrip('/')}"
    return None


def origin(value, schemes):
    parts = urlsplit(value)
    if parts.scheme in schemes and parts.hostname:
        return f"{parts.scheme}://{parts.hostname}"
    return "(local)"


def protocol_summary(records, events=None, *, decisions=None):
    """Build a payload for the existing parser from a narrow set of safe fields."""
    clean = []

    def record_decision(ordinal, parsed, reason, count=1):
        if decisions is not None:
            decisions.append((ordinal, parsed, reason, count))

    if isinstance(records, list):
        for ordinal, record in enumerate(records[:20]):
            if not isinstance(record, dict):
                record_decision(ordinal, None, "projection_invalid_record")
                continue
            name = record.get("target")
            if not isinstance(name, str) or not EVENT_NAME.fullmatch(name):
                record_decision(ordinal, None, "projection_invalid_target")
                continue
            item = {"type": 1, "target": name, "arguments": []}
            if name == "OnBets":
                fields = {key: record[key] for key in ("bid", "n")
                          if type(record.get(key)) in {int, float} and 0 <= record[key] <= 1e15}
            else:
                fields = round_fields(record)
            if fields:
                item["arguments"] = [fields]
            if events is not None and (fields or name in PHASE_EVENTS):
                events.append((name, fields))
            record_decision(ordinal, len(clean), "projected_fields" if fields else "metadata_only")
            clean.append(json.dumps(item, separators=(",", ":")))
        if len(records) > 20:
            record_decision(20, None, "projection_limit", len(records) - 20)
    else:
        record_decision(None, None, "projection_missing" if records is None else "projection_not_list")
    return "\x1e".join(clean) + "\x1e" if clean else "[payload withheld]"


class TabCapture:
    def __init__(self, db, status, *, forecast_threshold=None, archive=None, rounds_changed=None):
        self.db = db
        self.rounds_changed = rounds_changed
        self.status = status
        self.forecast_threshold = forecast_threshold
        self.archive = archive
        self.session = None
        self.last_seen = None
        self.chart_reader = None
        self.chart_tracker = ChartTracker()
        self.reading_chart = False
        self.feed_features = {}
        self.compare_previous_rounds = False

    def begin(self, url):
        if self.session is not None:
            return 409
        clean = game_url(url)
        if clean is None:
            return 400
        with self.db:
            self.session = self.db.execute(
                "INSERT INTO capture_sessions(source,started,status) VALUES ('live',?,'observing')",
                (utc(),),
            ).lastrowid
            self.db.execute("INSERT INTO frames VALUES (?,?,?,?,?,?)",
                            (self.session, "root", None, clean, utc(), "attached"))
        self.last_seen = monotonic()
        return 204

    def finish(self, final_sequences=None):
        if self.session is None:
            return
        now = utc()
        with self.db:
            if isinstance(final_sequences, list) and len(final_sequences) <= 1024:
                for event in final_sequences:
                    if isinstance(event, dict):
                        connection = event.get("connection")
                        if isinstance(connection, str) and ID.fullmatch(connection):
                            self.close_socket(connection, now, event.get("finalSequence"))
            self.db.execute("UPDATE connections SET closed=? WHERE session_id=? AND closed IS NULL",
                            (now, self.session))
            self.db.execute("UPDATE capture_sessions SET ended=?,status='stopped' WHERE id=?",
                            (now, self.session))
        self.session = self.last_seen = None
        self.feed_features.clear()
        self.chart_tracker = ChartTracker()
        self.reading_chart = False
        if self.chart_reader is not None:
            self.chart_reader.close()
            self.chart_reader = None

    def close_socket(self, connection, observed, final_sequence):
        close_connection(self.db, self.session, connection, observed, final_sequence)
        if capture_delivery.sequence(final_sequence, 0):
            count = self.db.execute("""SELECT count(*) FROM raw_messages
                WHERE session_id=? AND connection=? AND seq BETWEEN 1 AND ?""",
                                    (self.session, connection, final_sequence)).fetchone()[0]
            if count < final_sequence:
                capture_delivery.interrupted(self.db, self.session, observed, "socket sequence incomplete")

    def history(self, rounds):
        if self.session is None:
            return 409
        if not isinstance(rounds, list) or not 1 <= len(rounds) <= 32:
            return 400
        records = []
        for item in rounds:
            if not isinstance(item, dict):
                return 400
            key, value = item.get("id"), item.get("multiplier")
            if (not isinstance(key, str) or not ID.fullmatch(key)
                    or type(value) not in (int, float) or not 1 <= value < 1_000_000
                    or not math.isfinite(value)):
                return 400
            records.append((self.session, f"history-{key}", utc(), value, HISTORY_EVIDENCE))
        with self.db:
            self.db.executemany(
                """INSERT INTO rounds(session_id,round_id,first_seen,multiplier,evidence)
                   VALUES (?,?,?,?,?) ON CONFLICT(session_id,round_id) DO NOTHING""",
                records,
            )
        self.status(f"History result recorded: {records[-1][-2]:.2f}x")
        return 204

    def chart(self, sample):
        if self.session is None:
            return 409
        if not isinstance(sample, dict):
            return 400
        segment, image = sample.get("segment"), sample.get("png")
        if not isinstance(segment, str) or not ID.fullmatch(segment) or not isinstance(image, str):
            return 400
        if self.chart_reader is None:
            try:
                self.chart_reader = ChartReader()
            except (ImportError, OSError, RuntimeError):
                self.status("Chart reader unavailable. Check Windows OCR language support.")
                return 503
        try:
            value = self.chart_reader.read(image)
        except (ValueError, OSError):
            return 400
        if value is not None and not self.reading_chart:
            self.reading_chart = True
            self.status("Reading the chart. Waiting for a complete round and the next reset.")
        observed = utc()
        result = self.chart_tracker.sample(value, monotonic(), observed, segment)
        if result is not None:
            multiplier = result.hundredths / 100
            with self.db:
                self.db.execute(
                    """INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                       VALUES (?,?,?,?,?,?,?)""",
                    (self.session, f"screen-{uuid4().hex}", result.first_seen, result.first_seen,
                     result.plateau_seen, multiplier, EVIDENCE),
                )
            self.status(f"Chart result recorded: {multiplier:.2f}x")
        return 204

    def batch(self, events, *, stream=None):
        if isinstance(events, dict):
            if self.session is None:
                return 409
            if not capture_delivery.envelope(events):
                return 400
            stages = {}
            scoring = set()
            changed = False

            def process(item):
                nonlocal changed
                kind = item.get("kind")
                if kind == "message":
                    connection, seq = item.get("connection"), item.get("seq")
                    if not isinstance(connection, str) or not capture_delivery.sequence(seq):
                        return "unresolved"
                    if not self.db.execute("SELECT 1 FROM connections WHERE session_id=? AND id=?",
                                           (self.session, connection)).fetchone():
                        return "unresolved"
                    existing = self.db.execute("""SELECT id FROM raw_messages
                        WHERE session_id=? AND connection=? AND seq=?""",
                                               (self.session, connection, seq)).fetchone()
                    if existing is not None:
                        # A fresh delivery number must not silently alias an earlier frame.
                        capture_delivery.anomaly(self.db, stream, self.session, utc(), "reused socket sequence", seq)
                        return "unresolved"
                    changed |= bool(self.record(item, stages, deferred_scores=scoring))
                    return "accepted" if self.db.execute("""SELECT 1 FROM raw_messages
                        WHERE session_id=? AND connection=? AND seq=?""",
                                                         (self.session, connection, seq)).fetchone() else "unresolved"
                if kind not in ("frame", "open", "close", "gap", "overflow"):
                    return "unresolved"
                changed |= bool(self.record(item, stages))
                return "accepted"

            with self.db:
                was_incomplete = capture_delivery.gap_active(self.db, self.session, stream)
                if not capture_delivery.reconcile(self.db, stream, self.session, events, utc(), process):
                    return 400
                if was_incomplete and not capture_delivery.gap_active(self.db, self.session, stream):
                    scoring.update(row[0] for row in self.db.execute("""SELECT DISTINCT o.id
                        FROM round_occurrences o JOIN predictions p ON p.occurrence_id=o.id
                        WHERE o.session_id=? AND o.crash_ms IS NOT NULL AND o.quarantined=0
                        AND NOT EXISTS (SELECT 1 FROM prediction_scores s WHERE s.prediction_id=p.id)""",
                                                                     (self.session,)))
                for occurrence_id in scoring:
                    occurrences.score_pending(self.db, occurrence_id, utc())
                self.forecast_staged(stages)
            self.last_seen = monotonic()
            if changed and self.rounds_changed:
                self.rounds_changed()
            return 204
        if self.session is None:
            return 409
        if not isinstance(events, list) or len(events) > MAX_EVENTS:
            return 400
        if not all(isinstance(item, dict) for item in events):
            return 400
        changed = False
        with self.db:
            stages = {}
            for item in events:
                changed |= bool(self.record(item, stages))
            self.forecast_staged(stages)
        self.last_seen = monotonic()
        if changed and self.rounds_changed:
            self.rounds_changed()
        return 204

    def forecast_staged(self, stages):
        if self.forecast_threshold and stages:
            latest = self.db.execute("""SELECT id FROM round_occurrences WHERE session_id=? AND stage_message IS NOT NULL
                ORDER BY stage_message DESC,rowid DESC LIMIT 1""", (self.session,)).fetchone()
            if latest and latest["id"] in stages:
                identifier, features = stages[latest["id"]]
                self.forecast_round(latest["id"], identifier, features)

    def record(self, item, stages, *, deferred_scores=None):
        kind = item.get("kind")
        now = utc()
        if kind == "gap":
            capture_delivery.interrupted(self.db, self.session, now, "capture interrupted")
            log_application_error(self.db, now, "Chrome observation interrupted; collection continuity unknown",
                                  session=self.session)
            return
        if kind == "overflow":
            capture_delivery.interrupted(self.db, self.session, now, "relay overflow")
            log_application_error(self.db, now, "Chrome tab capture buffer overflowed", session=self.session)
            return
        if kind == "frame":
            frame, parent, url = item.get("frame"), item.get("parent"), item.get("url")
            if all(isinstance(key, str) and ID.fullmatch(key) for key in (frame, parent)) and isinstance(url, str):
                self.db.execute(
                    "INSERT INTO frames VALUES (?,?,?,?,?,?) ON CONFLICT(session_id,id) DO NOTHING",
                    (self.session, frame, parent, origin(url, {"https", "http"}), now, "attached"),
                )
            return
        connection = item.get("connection")
        if not isinstance(connection, str) or not ID.fullmatch(connection):
            if kind == "message":
                reject_message(self.db, self.session, item.get("seq"), now, source="chrome_relay",
                               reason="invalid_connection_identity")
            return
        if kind == "open":
            frame, url = item.get("frame"), item.get("url")
            if not isinstance(frame, str) or not ID.fullmatch(frame):
                return
            if item.get("alreadyOpen") is True:
                endpoint = "(already-open WebSocket)"
            elif isinstance(url, str):
                endpoint = origin(url, {"ws", "wss"})
            else:
                return
            if endpoint != "(local)":
                self.db.execute(
                    "INSERT INTO connections VALUES (?,?,?,?,?,NULL) ON CONFLICT(session_id,id) DO NOTHING",
                    (self.session, connection, frame, endpoint, now),
                )
        elif kind == "close":
            self.close_socket(connection, now, item.get("finalSequence"))
            self.feed_features.pop(connection, None)
        elif kind == "message":
            seq, direction = item.get("seq"), item.get("direction")
            if type(seq) is not int or not 0 < seq < 2**53 or direction not in ("incoming", "outgoing"):
                reject_message(self.db, self.session, seq, now, source="chrome_relay", reason="invalid_message_envelope")
                return
            row = self.db.execute("SELECT 1 FROM connections WHERE session_id=? AND id=?",
                                  (self.session, connection)).fetchone()
            if row:
                records = item.get("summary") if direction == "incoming" else None
                events, projection = [], []
                payload = (protocol_summary(records, events, decisions=projection) if direction == "incoming"
                           else "[payload withheld]")
                browser_ns = item.get("browserNs")
                observed_ms = item.get("observedMs")
                if type(browser_ns) is not int or not 0 <= browser_ns < 2**53:
                    browser_ns = None
                delay = time_ns() // 1_000_000 - observed_ms if type(observed_ms) is int else -1
                opcode, size = item.get("opcode"), item.get("payloadSize")
                opcode = opcode if type(opcode) is int and 0 <= opcode <= 15 else None
                size = size if type(size) is int and 0 <= size < 2**53 else None
                message = save_message(self.db, self.session, connection, seq, now, direction,
                                       payload, arrival_ns=monotonic_ns(),
                                       browser_ns=browser_ns, relay_delay_ms=delay if 0 <= delay <= 120_000 else None,
                                       opcode=opcode, payload_size=size,
                                       retention="projected events" if direction == "incoming" else "withheld by scope",
                                       source="chrome_relay", projection_decisions=projection)
                if message is not None:
                    changed = False
                    for name, fields in events:
                        observed = self.new_round_evidence(name, fields) if self.compare_previous_rounds else fields
                        occurrence_id, disposition = store_round_event(
                            self.db, self.session, message, now, name, fields, project=observed,
                            deferred_scores=deferred_scores)
                        snapshot = None
                        if self.forecast_threshold and name in PHASE_EVENTS and disposition == "accepted":
                            if connection not in self.feed_features:
                                self.feed_features[connection] = FeedFeatures()
                            snapshot = self.feed_features[connection].observe(name, now, fields)
                        if occurrence_id and disposition in ("accepted", "unverified"):
                            self.track_forecast(name, fields, occurrence_id, stages, snapshot)
                        changed |= name in ("OnStage", "OnStart", "OnCrash") and "l" in fields
                    return changed
            else:
                reject_message(self.db, self.session, seq, now, source="chrome_relay", reason="unknown_connection")


    def new_round_evidence(self, name, fields):
        """Keep duplicate feed receipts without duplicating already recorded rounds."""
        if name == "OnRegistration":
            return {**fields, "fs": [row for row in fields.get("fs", ()) if not self.db.execute(
                """SELECT 1 FROM rounds WHERE round_id=? AND session_id!=? AND multiplier=?
                   AND evidence IN (?, ?) LIMIT 1""",
                (f"feed-{row['l']}", self.session, row["f"], LIVE, HISTORY)).fetchone()]}
        if name == "OnCrash" and "l" in fields and "f" in fields and self.db.execute(
                """SELECT 1 FROM rounds WHERE round_id=? AND session_id!=? AND multiplier=?
                   AND evidence=? AND crashed IS ? AND crashed IS NOT NULL LIMIT 1""",
                (f"feed-{fields['l']}", self.session, fields["f"], LIVE, server_time(fields.get("ts")))).fetchone():
            return None
        return fields

    def track_forecast(self, name, fields, occurrence_id, stages, snapshot):
        identifier = fields["l"]
        if name == "OnStage":
            stages.setdefault(occurrence_id, (identifier, snapshot))
        elif name in ("OnStart", "OnCrash"):
            stages.pop(occurrence_id, None)

    def forecast_round(self, occurrence_id, identifier, feed_features):
        key = f"feed-{identifier}"
        row = self.db.execute("SELECT * FROM round_occurrences WHERE id=?", (occurrence_id,)).fetchone()
        if row["quarantined"] or row["start_message"] is not None or row["score"] is not None:
            return
        prediction_id = occurrences.digest(["legacy-feed", occurrence_id])
        if self.db.execute("SELECT 1 FROM predictions WHERE id=?", (prediction_id,)).fetchone():
            return
        threshold = self.forecast_threshold()
        receipt = {}
        cutoff = utc()
        try:
            result = forecast_for_db(
                self.db, threshold, self.archive, before_round=identifier, feed_features=feed_features,
                fit_receipt=receipt, cutoff=cutoff,
            )
        except (OSError, ValueError) as exc:
            self.status(f"Pre-round forecast unavailable ({type(exc).__name__}).")
            return
        if "status" in result:
            return
        created = utc()
        if microseconds(created) < microseconds(cutoff):
            return
        occurrences.save_prediction(
            self.db, prediction_id, occurrence_id, created, cutoff, "legacy-feed", "Legacy feed",
            LEGACY_FEED_VERSION, json.dumps({k: result.get(k) for k in
                ("method", "multiplier_method", "context_probability_model", "streak_probability_used",
                 "log_chart_probability_used")}, sort_keys=True),
            occurrences.digest([receipt["fitted_inputs"], feed_features]),
            {k: result.get(k) for k in ("threshold", "probability", "estimated_multiplier", "over_five_probability")})
        receipt.update(session_id=self.session, round_id=key, prediction_id=prediction_id, occurrence_id=occurrence_id)
        compatibility_id = legacy_fit_id(self.session, key)
        if self.db.execute("SELECT 1 FROM research_runs WHERE id=?", (compatibility_id,)).fetchone():
            compatibility_id = prediction_id
        insert_run(self.db, compatibility_id, created, receipt,
                   {"threshold": threshold, "over_five_threshold": 5, "point_group_threshold": 2,
                    "bootstrap_seed": 42, "public_feed_snapshot": feed_features}, LEGACY_FEED_VERSION)
        self.db.execute(
            """INSERT INTO round_forecasts(session_id,round_id,created,threshold,
               probability,method,trained_rounds,estimated_multiplier,baseline_multiplier,multiplier_method,
               over_five_probability,over_five_baseline,streak_pattern,streak_probability_used,
               log_chart_pattern,log_chart_probability_used,context_probability_model,feed_context)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(session_id,round_id) DO NOTHING""",
            (self.session, key, created, threshold, result["probability"],
             result["method"], result["unique_completed_rounds"], result["estimated_multiplier"],
             result["baseline_multiplier"], result["multiplier_method"], result["over_five_probability"],
             result["over_five_baseline"], result["streak_pattern"], result["streak_probability_used"],
             result["log_chart_pattern"], result["log_chart_probability_used"], result["context_probability_model"],
             json.dumps(feed_features) if feed_features else None),
        )
        self.status(
            f'Estimate recorded for round {identifier} · {result["multiplier_method"]} · '
            f'{result["estimated_multiplier"]:.2f}x · timing awaiting verification'
        )


class RelayHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, result, payload=None, proof=None, command=None):
        raw = json.dumps(payload).encode() if payload is not None else b""
        self.send_response(result)
        if raw:
            self.send_header("Content-Type", "application/json")
        if proof:
            self.send_header("X-NCrash-Proof", sign(proof[0], "response", self.server.pairing.epoch,
                                                     proof[1], str(result), *(command or ("", ""))))
        if command:
            self.send_header("X-NCrash-Command-Id", command[0])
            self.send_header("X-NCrash-Command", command[1])
        self.end_headers()
        if raw:
            self.wfile.write(raw)

    def do_POST(self):
        server = self.server
        origin = self.headers.get("Origin", "")
        if (self.headers.get("Host") != f"127.0.0.1:{server.server_port}"
                or origin and not re.fullmatch(r"chrome-extension://[a-p]{32}", origin)):
            return self.reply(403)
        if self.path not in ("/pair", "/hello", "/start", "/waiting", "/events", "/chart", "/history", "/stop"):
            return self.reply(404)
        size = self.headers.get("Content-Length", "")
        if not size.isascii() or not size.isdecimal() or len(size) > 6 or not 0 < int(size) <= MAX_BODY:
            return self.reply(413)
        if self.headers.get("Content-Type") != "application/json":
            return self.reply(415)
        client = self.headers.get("X-NCrash-Client", "")
        try:
            raw = self.rfile.read(int(size))
            if len(raw) != int(size):
                return self.reply(400)
            if self.path == "/pair":
                result, response = server.pairing.pair(json.loads(raw), origin)
                if result == 200:
                    server.contact("reconnecting", "Browser paired. Waiting for tab registration.",
                                   tab="unknown", reason="pairing_accepted")
                return self.reply(result, response)
            if self.path == "/hello":
                return self.reply(*server.pairing.hello(json.loads(raw), client, origin))

            stream = self.headers.get("X-NCrash-Stream", "")
            game = self.headers.get("X-NCrash-Game", "")
            ack = self.headers.get("X-NCrash-Ack", "")
            result, proof = server.pairing.verify(client, origin, self.headers.get("Authorization", ""),
                                                  stream, self.path, raw, game, ack)
            if not proof:
                return self.reply(result)
        except (ValueError, RecursionError, socket.timeout):
            return self.reply(400)

        command = None
        try:
            payload = json.loads(raw)
            if self.path == "/start":
                result = server.begin(client, stream, payload)
                if result == 204 and server.versioned:
                    command = ("", "delivery-v2")
            elif self.path == "/waiting":
                result = server.waiting(payload)
            elif server.capture.session is None or stream != server.stream:
                if self.path == "/stop":
                    server.trace("obsolete_stop_ignored", attempt=None, stream=stream)
                result = 409
            elif self.path == "/events":
                if isinstance(payload, list) and server.versioned:
                    return self.reply(400, proof=proof)
                result = server.capture.batch(payload, stream=stream)
                if result == 204:
                    if server.recovery_only:
                        server.contact("reconnecting", "Reconciling buffered Chrome observations.",
                                       tab="searching", attachment="detached", reason="delivery_replay")
                    else:
                        if server.controls:
                            command = server.controls.exchange(client, game, ack)
                        gap = capture_delivery.gap_active(server.capture.db, server.capture.session, stream)
                        if gap and command is None:
                            command = ("", "delivery-incomplete")
                        server.contact("incomplete" if gap else "connected",
                                       "Chrome connected. Capture has unresolved delivery gaps." if gap else
                                       "Chrome capture heartbeat verified.", tab="eligible",
                                       attachment="attached", heartbeat=True, reason="heartbeat_verified")
            elif self.path == "/history":
                result = server.capture.history(payload)
            elif self.path == "/chart":
                result = server.capture.chart(payload)
            else:
                if server.versioned and isinstance(payload, dict) and "delivery" in payload:
                    result = server.capture.batch(payload["delivery"], stream=stream)
                    if result != 204:
                        return self.reply(result, proof=proof)
                sequences = payload.get("sequences") if isinstance(payload, dict) else None
                gap = isinstance(payload, dict) and payload.get("interrupted") is True
                reason = payload.get("reason") if isinstance(payload, dict) else None
                if not isinstance(reason, str) or reason not in STOP_REASONS:
                    reason = "interrupted" if gap else "paused"
                closed_session = server.capture.session
                stopping = server.finish(sequences, gap=gap, client=client)
                server.status("Chrome tab disconnected. The saved pairing remains available.")
                tab = reason if reason in ("paused", "attach_failed") else "searching"
                phase, detail = TAB_REPORTS[tab]
                server.contact(phase, detail, tab=tab, reason=reason, previous_session=closed_session,
                               attachment="failed" if tab == "attach_failed" else "detached")
                result = 204
                if stopping or server.controls and server.controls.pause_requested.is_set():
                    server.stop_event.set()
        except (ValueError, RecursionError):
            result = 400
        except (OSError, sqlite3.Error):
            result = 503
        self.reply(result, proof=proof, command=command)


class LocalRelay(HTTPServer):
    timeout = 0.25
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(2)
        return connection, address

    def handle_error(self, request, client_address):
        self.status("A Chrome tab relay request failed.")

    def trace(self, reason, *, attempt=None, stream=None, previous_session=None):
        if not self.diagnostic_path or not self.controls:
            return
        _, link = self.controls.ui_snapshot()
        client = self.pairing.record.get("client")
        record = {
            "at": utc(), "correlation_id": self.correlation_id,
            "browser": sha256(client.encode("ascii")).hexdigest()[:12] if client else None,
            "pairing": link.pairing, "extension": link.extension, "tab": link.tab,
            "attachment": link.attachment, "capture": link.state, "session": link.session,
            "previous_session": previous_session, "last_heartbeat": link.last_heartbeat,
            "last_communication": link.last_seen, "reason": reason,
            "reconnect_attempt": attempt, "stream": (stream or self.stream or "")[:12] or None,
        }
        try:
            self.diagnostic_path.parent.mkdir(parents=True, exist_ok=True)
            with self.diagnostic_path.open("a", encoding="utf-8") as log:
                log.write(json.dumps(record, separators=(",", ":")) + "\n")
        except OSError:
            # Diagnostics must not interrupt capture or expose filesystem details.
            pass

    def connection(self, state, detail, *, seen=None, reason=None, attempt=None, previous_session=None, **fields):
        if self.controls:
            before, after = self.controls.connection(
                state, detail, seen=seen, pairing=self.pairing.state(), session=self.capture.session, **fields)
            shape = lambda v: (v.state, v.pairing, v.extension, v.tab, v.attachment, v.session)
            attempt_changed = attempt is not None and attempt != self.trace_attempt
            if shape(before) != shape(after) or attempt_changed:
                self.trace(reason or state, attempt=attempt if attempt is not None else self.trace_attempt,
                           previous_session=previous_session)
            if attempt is not None:
                self.trace_attempt = attempt

    def contact(self, state, detail, *, heartbeat=False, **fields):
        self.seen = monotonic()
        now = utc()
        if heartbeat:
            fields["last_heartbeat"] = now
        self.connection(state, detail, seen=now, extension="online", **fields)

    @staticmethod
    def attempt(payload):
        value = payload.get("attempt")
        return value if type(value) is int and 0 <= value <= 10000 else None

    def waiting(self, payload):
        if self.capture.session is not None:
            self.trace("obsolete_standby_ignored")
            return 409
        if payload == []:
            payload = {}
        if not isinstance(payload, dict):
            return 400
        tab = payload.get("tab", "unknown")
        if not isinstance(tab, str) or tab not in TAB_REPORTS:
            return 400
        state, detail = TAB_REPORTS[tab]
        self.contact(state, detail, tab=tab, attachment="failed" if tab == "attach_failed" else "detached",
                     reason="tab_" + tab, attempt=self.attempt(payload))
        return 204

    def begin(self, client, stream, payload):
        if not isinstance(payload, dict) or game_url(payload.get("url")) is None:
            return 400
        versioned = payload.get("deliveryVersion") == 2
        recovery_only = versioned and payload.get("recoveryOnly") is True
        if self.capture.session is not None:
            if self.stream == stream:
                if recovery_only and self.versioned and not self.recovery_only:
                    self.recovery_only = True
                    self.capture.batch([{"kind": "gap"}])
                    self.contact("reconnecting", "Reconciling buffered Chrome observations.",
                                 tab="searching", attachment="detached", reason="delivery_replay")
                return 204
            self.trace("different_stream_held", attempt=self.attempt(payload), stream=stream)
            return 409
        db = self.capture.db
        previous = db.execute("SELECT * FROM relay_streams WHERE stream=?", (stream,)).fetchone() if versioned else None
        if previous and previous["client"] != client:
            return 409
        if previous:
            session = previous["session_id"]
            with db:
                db.execute("UPDATE capture_sessions SET ended=NULL,status='observing' WHERE id=?", (session,))
            self.capture.session = session
            self.capture.last_seen = monotonic()
            result = 204
        else:
            result = self.capture.begin(payload["url"])
        if result == 204:
            if versioned and previous is None:
                with db:
                    db.execute("INSERT INTO relay_streams(stream,client,session_id) VALUES(?,?,?)",
                               (stream, client, self.capture.session))
            self.versioned = versioned
            self.recovery_only = recovery_only
            try:
                self.pairing.save(session=self.capture.session, auto=True)
            except (ValueError, OSError):
                self.capture.finish()
                return 503
            self.stream = stream
            self.capture.compare_previous_rounds = True
            if payload.get("interrupted") is True:
                self.capture.batch([{"kind": "gap"}])
            if self.controls and not self.recovery_only:
                self.controls.paired(client, supports_recovery=True, show_window=payload.get("interrupted") is not True)
            if self.recovery_only:
                self.contact("reconnecting", "Reconciling buffered Chrome observations.",
                             tab="searching", attachment="detached", reason="delivery_replay")
            else:
                self.contact("reconnecting", "Crash tab registered. Waiting for the first capture heartbeat.",
                             tab="eligible", attachment="attaching", reason="tab_registered", attempt=self.attempt(payload))
        return result

    def finish(self, sequences=None, *, gap=False, client=""):
        if self.capture.session is None:
            return False
        if gap:
            with self.capture.db:
                self.capture.record({"kind": "gap"}, {})
        self.capture.finish(sequences)
        self.stream = None
        self.pairing.save(session=None)
        return self.controls.disconnected(client) if self.controls else False

    def recover_previous_segment(self):
        session = self.pairing.record.get("session")
        if type(session) is not int:
            return
        db = self.capture.db
        now = utc()
        with db:
            updated = db.execute("""UPDATE capture_sessions SET ended=?,status='interrupted'
                                    WHERE id=? AND ended IS NULL AND source='live'""", (now, session))
            if updated.rowcount:
                db.execute("UPDATE connections SET closed=? WHERE session_id=? AND closed IS NULL", (now, session))
                capture_delivery.interrupted(db, session, now, "desktop restarted during capture")
                log_application_error(db, now, "Chrome observation interrupted; collection continuity unknown", session=session)
        self.pairing.save(session=None)


def serve_tab(path, stop, status, pairing, *, forecast_threshold=None, archive=None, controls=None,
              rounds_changed=None, pairing_store=None, diagnostic_path=None):
    """Schedule capture and credential operations serially on the loopback worker."""
    store = pairing_store or MemoryPairing()
    try:
        server = LocalRelay(("127.0.0.1", store.port), RelayHandler)
    except OSError:
        raise ValueError("The Chrome relay port is unavailable. Close the other N_CRASH instance and retry.") from None
    with server, closing(connect(path)) as db:
        server.status = status
        server.controls = controls
        server.stop_event = stop
        server.capture = TabCapture(db, status, forecast_threshold=forecast_threshold, archive=archive,
                                    rounds_changed=rounds_changed)
        server.pairing = BrowserPairing(store, server.server_port, pairing)
        server.stream = None
        server.versioned = False
        server.recovery_only = False
        server.diagnostic_path = diagnostic_path
        server.correlation_id = uuid4().hex
        server.trace_attempt = None
        server.seen = monotonic() if server.pairing.state() == "active" else None
        server.recover_previous_segment()
        previous = None
        try:
            while not stop.is_set():
                state = server.pairing.state()
                if state != previous:
                    previous = state
                    if state in ("expired", "revoked"):
                        server.finish(gap=True)
                    server.connection(*{
                        "active": ("reconnecting", "Waiting for the saved Chrome extension to reconnect."),
                        "expired": ("expired", "The saved browser credential expired. Generate a new pairing code."),
                        "revoked": ("revoked", "The previous browser credential was revoked."),
                        "unpaired": ("unavailable", "Pair the N_CRASH extension once to start Chrome capture."),
                    }[state], extension="waiting" if state == "active" else "unverified",
                                      tab="unknown", attachment="detached", reason="pairing_" + state)
                    if state == "unpaired":
                        server.pairing.issue()
                if controls and controls.revocation_requested.is_set():
                    controls.revocation_requested.clear()
                    server.finish(gap=True)
                    server.pairing.revoke()
                if controls and controls.invitation_requested.is_set():
                    controls.invitation_requested.clear()
                    if state != "active":
                        server.pairing.issue()
                server.pairing.expire_invitation()
                last_seen = server.capture.last_seen
                if last_seen is not None and monotonic() - last_seen > HEARTBEAT_SECONDS:
                    closed_session = server.capture.session
                    server.finish(gap=True)
                    server.connection("reconnecting", "Chrome capture heartbeat timed out; waiting to reconnect.",
                                      extension="reconnecting", tab="unknown", attachment="detached",
                                      reason="heartbeat_timeout", previous_session=closed_session)
                elif server.seen is not None and monotonic() - server.seen > STANDBY_SECONDS:
                    server.seen = None
                    if state == "active":
                        server.connection("unavailable", "The saved extension is silent. Open Chrome and check the extension.",
                                          extension="unavailable", tab="unknown", attachment="detached",
                                          reason="extension_silent")
                server.handle_request()
        finally:
            paused = bool(controls and controls.pause_requested.is_set())
            closed_session = server.capture.session
            server.finish(gap=not paused)
            if paused and server.pairing.state() == "active":
                server.pairing.save(auto=False)
            server.connection("paused" if paused else "unavailable", "Chrome relay stopped.",
                              extension="unavailable", tab="unknown", attachment="detached",
                              reason="relay_stopped", previous_session=closed_session)
