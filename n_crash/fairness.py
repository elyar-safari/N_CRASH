"""Verify explicit cryptographic evidence supplied for a reveal."""

import hashlib
import hmac
import json
import re
from contextlib import closing

from .storage import connect, utc


def verify_reveal(commitment, revealed, *, key=None):
    if not isinstance(commitment, str) or not isinstance(revealed, str) or (key is not None and not isinstance(key, str)):
        raise ValueError("Commitment, revealed input and optional key must be text.")
    expected = commitment.strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ValueError("Enter a 64-character hexadecimal SHA-256 digest.")
    if not revealed:
        raise ValueError("Enter the exact revealed input.")
    data = revealed.encode("utf-8")
    digest = hashlib.sha256(data).hexdigest() if key is None else hmac.new(
        key.encode("utf-8"), data, hashlib.sha256,
    ).hexdigest()
    return {"algorithm": "SHA-256" if key is None else "HMAC-SHA-256",
            "computed_digest": digest, "matched": hmac.compare_digest(expected, digest)}


def _record(db, commitment, revealed, key=None, round_id=None):
    result = verify_reveal(commitment, revealed, key=key)
    linked = None
    if round_id is not None:
        if type(round_id) is int:
            round_id = f"feed-{round_id}"
        if not isinstance(round_id, str) or not re.fullmatch(r"feed-[1-9][0-9]{0,15}", round_id):
            raise ValueError("Enter a feed round ID such as feed-42.")
        matches = db.execute("""SELECT r.session_id,r.multiplier FROM rounds r
            JOIN capture_sessions s ON s.id=r.session_id WHERE r.round_id=? AND s.source='live'
            AND r.multiplier IS NOT NULL ORDER BY r.crashed IS NULL,r.session_id DESC""", (round_id,)).fetchall()
        if not matches:
            raise ValueError(f"No completed captured round matches {round_id}.")
        if any(row["multiplier"] != matches[0]["multiplier"] for row in matches):
            raise ValueError(f"Captured sessions disagree about the multiplier for {round_id}.")
        linked = matches[0]
    checked = utc()
    identifier = db.execute(
        """INSERT INTO reveal_checks(checked,algorithm,expected_digest,computed_digest,matched)
           VALUES (?,?,?,?,?)""",
        (checked, result["algorithm"], commitment.strip().lower(), result["computed_digest"], result["matched"]),
    ).lastrowid
    result.update(check=identifier, checked=checked)
    if linked:
        db.execute("INSERT INTO reveal_rounds VALUES (?,?,?,?)",
                   (identifier, linked["session_id"], round_id, linked["multiplier"]))
        result.update(round_id=round_id, observed_multiplier=linked["multiplier"],
                      evidence="User-supplied digest linked to a captured result")
    return result


def record_reveal(path, commitment, revealed, key=None, *, round_id=None):
    with closing(connect(path)) as db, db:
        return _record(db, commitment, revealed, key, round_id)


def import_round_proofs(path, source):
    with source.open("rb") as stream:
        data = stream.read(1_000_001)
    if len(data) > 1_000_000:
        raise ValueError("The proof file exceeds 1 MB.")
    entries = json.loads(data)
    if not isinstance(entries, list) or not 1 <= len(entries) <= 1000:
        raise ValueError("The proof file must contain a JSON array of 1 to 1,000 round checks.")
    with closing(connect(path)) as db, db:
        results = []
        required = {"commitment", "revealed", "round_id"}
        for entry in entries:
            if (not isinstance(entry, dict) or not required <= entry.keys()
                    or not entry.keys() <= required | {"key"} or entry["round_id"] is None):
                raise ValueError("Each check needs a commitment, revealed input and captured round ID.")
            results.append(_record(db, **entry))
    return {"checked": len(results), "matches": sum(item["matched"] for item in results), "results": results}


def reveal_history(path):
    with closing(connect(path)) as db:
        return [dict(row) for row in db.execute("""SELECT a.*,b.round_id,b.observed_multiplier FROM reveal_checks a
            LEFT JOIN reveal_rounds b ON a.id=b.check_id ORDER BY a.id DESC LIMIT 100""")]
