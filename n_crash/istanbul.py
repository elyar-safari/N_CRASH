"""IANA time conversion and a monotonic check of the local UTC clock."""

from datetime import datetime, timezone
from time import monotonic
from zoneinfo import ZoneInfo


ISTANBUL = ZoneInfo("Europe/Istanbul")


def istanbul(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if value.tzinfo is None:
        raise ValueError("An offset-aware timestamp is required.")
    return value.astimezone(ISTANBUL)


class ClockCheck:
    def __init__(self):
        self.wall = self.elapsed = None
        self.last_jump = None

    def read(self, wall=None, elapsed=None):
        if wall is None:
            wall = datetime.now(timezone.utc)
        if elapsed is None:
            elapsed = monotonic()
        if self.wall is not None:
            difference = (wall - self.wall).total_seconds() - (elapsed - self.elapsed)
            if abs(difference) >= 5:
                self.last_jump = difference
        self.wall, self.elapsed = wall, elapsed
        return istanbul(wall)
