import csv
import json
from contextlib import closing
from urllib.parse import urlsplit

from .feed_features import PHASE_EVENTS
from .storage import connect


LIVE_QUERY = """
SELECT m.id, m.session_id, m.observed, c.url, c.target AS frame, m.direction,
       m.format, e.protocol, e.target AS event, e.body AS parsed, m.payload
FROM raw_messages m JOIN connections c ON c.session_id=m.session_id AND c.id=m.connection
LEFT JOIN parsed_events e ON m.id=e.message_id
WHERE (?='' OR instr(c.url,?)>0)
  AND (?='' OR instr(coalesce(e.target,''),?)>0)
  AND (?='' OR instr(coalesce(m.payload,''),?)>0)
ORDER BY m.id DESC, e.ordinal
"""


PUBLIC_KEYS = frozenset(("type", "target", "arguments", "score", "multiplier", "l", "f", "r", "g", "s", "t",
                         "fs", "ts", "n", "b", "note", "event_code", "userId", "playerId", "account", "email",
                         "roundId", "timestamp"))
REDACTED_FIELDS = frozenset(("userId", "playerId", "account", "email"))
PUBLIC_HOSTS = frozenset(("localhost", "127.0.0.1", "::1", "fixture.invalid", "ca.1xbet.com"))
PUBLIC_VALUES = {
    "direction": {"incoming", "outgoing"},
    "format": {"text", "json", "binary", "base64", "opaque", "redacted"},
    "protocol": {"signalr-json", "signalr-handshake", "json", "text", "binary"},
    "frame": {"root", "top", "page"},
    "event": set(PHASE_EVENTS),
}


def public_origin(value):
    try:
        url = urlsplit(value or "")
        if url.hostname in PUBLIC_HOSTS and url.scheme in ("http", "https", "ws", "wss"):
            host = f"[{url.hostname}]" if ":" in url.hostname else url.hostname
            return f"{url.scheme}://{host}"
    except (ValueError, TypeError):
        pass
    return "[origin withheld]" if value else None


def public_payload(value, key=None):
    if isinstance(value, dict):
        result = {name: "[redacted]" if name in REDACTED_FIELDS else public_payload(item, name)
                  for name, item in value.items() if name in PUBLIC_KEYS}
        if any(name not in PUBLIC_KEYS for name in value):
            result["_other_fields"] = "[withheld]"
        return result
    if isinstance(value, list):
        return [public_payload(item, key) for item in value]
    if isinstance(value, str) and value != "[redacted]":
        if key != "target" or value not in PHASE_EVENTS:
            return "[text withheld]"
    return value


def public_event(value):
    return value if value in PUBLIC_VALUES["event"] else "[withheld]"


def public_message_text(value):
    if not isinstance(value, str):
        return None
    trailing = value.endswith("\x1e")
    parts = value.removesuffix("\x1e").split("\x1e")
    safe = []
    for part in parts:
        try:
            structured = json.loads(part)
            safe.append(json.dumps(public_payload(structured), ensure_ascii=False, allow_nan=False)
                        if isinstance(structured, (dict, list)) else "[unstructured data withheld]")
        except (ValueError, RecursionError):
            safe.append("[unstructured data withheld]")
    return "\x1e".join(safe) + ("\x1e" if trailing else "")


def public_schema_fields(value):
    try:
        fields = json.loads(value)
        if not isinstance(fields, list):
            raise ValueError("Invalid schema.")
        visible = []
        for field in fields:
            if not isinstance(field, str):
                continue
            path, _, kind = field.partition(":")
            keys = path.replace("[]", "").split(".")
            if keys[0] == "$" and all(key in PUBLIC_KEYS for key in keys[1:]) and kind in (
                    "dict", "list", "str", "int", "float", "bool", "NoneType"):
                visible.append(field)
        if len(visible) < len(fields):
            visible.append("[additional fields withheld]")
        return json.dumps(visible, ensure_ascii=False)
    except (TypeError, ValueError, RecursionError):
        return "[schema details withheld]"


def sanitized_record(row):
    record = dict(row)
    record["url"] = public_origin(record["url"])
    for field, allowed in PUBLIC_VALUES.items():
        if record.get(field) is not None and record[field] not in allowed:
            record[field] = "[withheld]"
    for field in ("parsed", "payload"):
        record[field] = public_message_text(record[field])
    return record


def export(path, destination, filters):
    with closing(connect(path, read_only=True)) as db:
        rows = db.execute(LIVE_QUERY, filters)
        if destination.suffix.lower() == ".parquet":
            return export_parquet(rows, destination)
        with destination.open("x", encoding="utf-8", newline="") as stream:
            if destination.suffix.lower() == ".csv":
                writer = csv.writer(stream)
                writer.writerow([column[0] for column in rows.description])
                for row in rows:
                    writer.writerow([
                        "'" + value if isinstance(value, str) and value.startswith(
                            ("=", "+", "-", "@", "\t", "\r", "\n")
                        ) else value for value in sanitized_record(row).values()
                    ])
            else:
                stream.write("[\n")
                for index, row in enumerate(rows):
                    if index:
                        stream.write(",\n")
                    stream.write(json.dumps(sanitized_record(row), ensure_ascii=False))
                stream.write("\n]\n")


def export_parquet(rows, destination):
    try:
        import pyarrow as arrow
        import pyarrow.parquet as parquet
    except ImportError as error:
        raise RuntimeError("Parquet export requires the optional PyArrow package.") from error
    fields = [column[0] for column in rows.description]
    schema = arrow.schema([(name, arrow.int64() if name in {"id", "session_id"} else arrow.string())
                           for name in fields])
    stream = destination.open("xb")
    try:
        with stream, parquet.ParquetWriter(stream, schema) as writer:
            while batch := rows.fetchmany(4096):
                writer.write_table(arrow.Table.from_pylist([sanitized_record(row) for row in batch], schema=schema))
    except Exception:
        destination.unlink(missing_ok=True)
        raise
