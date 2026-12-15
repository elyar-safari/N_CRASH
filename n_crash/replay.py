"""Deterministic offline playback of previously stored observations."""

from contextlib import closing
from dataclasses import dataclass, replace
from time import monotonic

from .research_data import microseconds, utc_text
from .storage import connect


@dataclass(frozen=True, slots=True)
class ReplayEvent:
    ordinal: int
    elapsed_us: int
    connection: str
    direction: str
    payload: str | None
    kind: str = "message"


def load_events(path, session=None, *, cutoff=None, limit=50_000):
    if not 1 <= limit <= 200_000:
        raise ValueError("Replay limit must be between 1 and 200,000 messages.")
    cutoff = utc_text(microseconds(cutoff)) if cutoff else "9999"
    with closing(connect(path)) as db:
        if session is None:
            session = db.execute(
                "SELECT session_id FROM raw_messages WHERE observed<=? ORDER BY id DESC LIMIT 1",
                (cutoff,),
            ).fetchone()
            session = session[0] if session else None
        rows = db.execute(
            """SELECT m.id,m.observed,m.connection,m.direction,m.payload,a.clock_id,a.monotonic_ns
                 FROM raw_messages m LEFT JOIN message_arrival a ON a.message_id=m.id
                 WHERE m.session_id=? AND m.observed<=? ORDER BY m.id LIMIT ?""",
            (session, cutoff, limit + 1),
        ).fetchall()
    anchors, events = {}, []
    origin = microseconds(rows[0]["observed"]) if rows else 0
    elapsed = 0
    for row in rows[:limit]:
        relative = microseconds(row["observed"]) - origin
        if row["clock_id"] is not None:
            utc_anchor, monotonic_anchor = anchors.setdefault(
                row["clock_id"], (relative, row["monotonic_ns"]),
            )
            relative = utc_anchor + (row["monotonic_ns"] - monotonic_anchor) // 1000
        elapsed = max(elapsed, relative)
        events.append(ReplayEvent(row["id"], elapsed, row["connection"], row["direction"], row["payload"]))
    return session, events, len(rows) > limit


def simulate(events, *, delay_every=0, delay_us=0, drop_every=0, duplicate_every=0, outage=None):
    """Apply fixed ordinal-based disturbances without advancing observation times."""
    if min(delay_every, delay_us, drop_every, duplicate_every) < 0 or (
        outage is not None and not 0 <= outage[0] < outage[1]
    ):
        raise ValueError("Invalid replay disturbances.")
    scheduled = []
    for index, event in enumerate(events, 1):
        if drop_every and index % drop_every == 0:
            continue
        if delay_every and index % delay_every == 0:
            event = replace(event, elapsed_us=event.elapsed_us + delay_us)
        if outage and outage[0] <= event.elapsed_us < outage[1]:
            continue
        scheduled.append(event)
        if duplicate_every and index % duplicate_every == 0:
            scheduled.append(event)
    if outage:
        scheduled.extend(ReplayEvent(-1, time, "", "", None, kind) for time, kind in zip(
            outage, ("interruption", "resumed"),
        ))
    return sorted(scheduled, key=lambda event: (event.elapsed_us, event.ordinal))


class ReplayClock:
    def __init__(self, events, *, clock=monotonic):
        self._events = tuple(events)
        self._clock = clock
        self._anchor = None
        self._elapsed = 0
        self._speed = 1.0
        self.position = 0

    @property
    def finished(self):
        return self.position == len(self._events)

    @property
    def elapsed_us(self):
        delta = 0 if self._anchor is None else max(0, self._clock() - self._anchor)
        return self._elapsed + int(delta * 1_000_000 * self._speed)

    def resume(self):
        if self._anchor is None and not self.finished:
            self._anchor = self._clock()

    def pause(self):
        self._elapsed = self.elapsed_us
        self._anchor = None

    def set_speed(self, speed):
        if not 0.01 <= speed <= 1000:
            raise ValueError("Playback speed must be between 0.01 and 1,000.")
        running = self._anchor is not None
        self.pause()
        self._speed = speed
        if running:
            self.resume()

    def poll(self, limit=250):
        if self._anchor is None:
            return []
        end = self.elapsed_us
        ready = []
        while not self.finished and len(ready) < limit and self._events[self.position].elapsed_us <= end:
            ready.append(self._events[self.position])
            self.position += 1
        return ready
