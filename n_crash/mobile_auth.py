"""Local pairing tickets and device sessions, isolated from capture storage."""

from contextlib import closing
from hashlib import sha256
import re
import secrets
import sqlite3
from time import time

COOKIE = "__Host-ncrash-mobile"
SESSION_SECONDS = 30 * 86400
PAIR_SECONDS = 300
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}\Z")


def digest(value):
    return sha256(value.encode("ascii")).hexdigest()


class Devices:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS pairing(
                    hash TEXT PRIMARY KEY, origin TEXT NOT NULL, expires INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS devices(
                    id TEXT PRIMARY KEY, hash TEXT UNIQUE NOT NULL, label TEXT NOT NULL,
                    origin TEXT NOT NULL, created INTEGER NOT NULL, expires INTEGER NOT NULL,
                    last_seen INTEGER NOT NULL);
            """)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=3)
        db.row_factory = sqlite3.Row
        return db

    def ticket(self, origin):
        code = secrets.token_urlsafe(32)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM pairing WHERE expires<=? OR origin=?", (int(time()), origin))
            db.execute("INSERT INTO pairing VALUES (?,?,?)", (digest(code), origin, int(time()) + PAIR_SECONDS))
        return code

    def claim(self, code, label, origin, previous=None):
        if not TOKEN.fullmatch(code):
            return None
        token = secrets.token_urlsafe(32)
        now = int(time())
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            accepted = db.execute("DELETE FROM pairing WHERE hash=? AND origin=? AND expires>?",
                                  (digest(code), origin, now))
            if not accepted.rowcount:
                return None
            if previous and TOKEN.fullmatch(previous):
                db.execute("DELETE FROM devices WHERE hash=? AND origin=?", (digest(previous), origin))
            db.execute("DELETE FROM devices WHERE expires<=?", (now,))
            db.execute("INSERT INTO devices VALUES (?,?,?,?,?,?,?)",
                       (secrets.token_hex(12), digest(token), label, origin, now, now + SESSION_SECONDS, now))
        return token

    def lookup(self, token, origin, *, seen=False):
        if not token or not TOKEN.fullmatch(token):
            return None
        now = int(time())
        with closing(self.connect()) as db, db:
            row = db.execute("SELECT id,label,last_seen,expires FROM devices WHERE hash=? AND origin=? AND expires>?",
                             (digest(token), origin, now)).fetchone()
            if row and seen and now - row["last_seen"] >= 30:
                db.execute("UPDATE devices SET last_seen=? WHERE id=?", (now, row["id"]))
        return dict(row) if row else None

    def list(self):
        with closing(self.connect()) as db:
            return [dict(row) for row in db.execute(
                "SELECT id,label,origin,created,expires,last_seen FROM devices WHERE expires>? ORDER BY created DESC",
                (int(time()),))]

    def revoke(self, identifier):
        with closing(self.connect()) as db, db:
            return bool(db.execute("DELETE FROM devices WHERE id=?", (identifier,)).rowcount)
