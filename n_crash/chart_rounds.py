"""Track chart observations across a rise, a plateau, and the next reset."""

import re
from dataclasses import dataclass

EVIDENCE = "Screen-inferred chart result; timing approximate"
HISTORY_EVIDENCE = "Visible completed-round history; observation time only"

DISPLAY = re.compile(r"([0-9]{1,6})\s*[.,]\s*([0-9]{2})\s*[x×]", re.IGNORECASE)


def multiplier_from_text(text):
    match = DISPLAY.fullmatch(text.strip())
    if not match:
        return None
    hundredths = int(match[1]) * 100 + int(match[2])
    return hundredths if hundredths >= 100 else None


@dataclass(frozen=True)
class ChartResult:
    first_seen: str
    plateau_seen: str
    hundredths: int


class ChartTracker:
    """Track a single, continuously sampled crop using integer hundredths."""

    def __init__(self):
        self.segment = None
        self.last_tick = None
        self.clear()

    def clear(self):
        self.peak = None
        self.first_seen = None
        self.peak_seen = None
        self.peak_tick = None
        self.rises = 0
        self.repeats = 0
        self.plateau = None
        self.reset_value = None

    def sample(self, value, tick, observed, segment):
        if (segment != self.segment or self.last_tick is None
                or tick < self.last_tick or tick - self.last_tick > 1.4):
            self.clear()
        self.segment, self.last_tick = segment, tick

        if value is None:
            return None

        if self.peak is None:
            self.first_seen = observed
            self.peak, self.peak_seen, self.peak_tick = value, observed, tick
            return None
        if tick - self.peak_tick > 25:
            self.clear()
            return self.sample(value, tick, observed, segment)

        if self.reset_value is not None:
            if self.reset_value <= value <= 160 and self.peak - value >= 6:
                result = self.plateau
                self.clear()
                self.sample(value, tick, observed, segment)
                return result
            self.reset_value = None

        if value > self.peak:
            self.peak, self.peak_seen, self.peak_tick = value, observed, tick
            self.rises += 1
            self.repeats = 0
            self.plateau = None
        elif value == self.peak:
            self.repeats += 1
            if self.rises >= 2 and self.repeats >= 2 and tick - self.peak_tick >= 0.45:
                self.plateau = ChartResult(self.first_seen, self.peak_seen, self.peak)
        elif value <= 125 and self.peak - value >= 6:
            if self.plateau:
                self.reset_value = value
            else:
                self.clear()
                self.sample(value, tick, observed, segment)
        return None
