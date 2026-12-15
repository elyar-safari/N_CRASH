import math


LOG_CHART_WINDOW = 8
LOG_CHART_PATTERNS = (
    "Three rises, then two falls from a spike",
    "Two falls from a spike",
    "Three rises, then two falls",
    "Four alternating moves",
    "Three consecutive rises",
    "Three consecutive falls",
    "Eight-round climb",
    "Eight-round decline",
)


def log_chart_shapes(values):
    """Describe the trailing shape using the dashboard's log2 coordinates."""
    levels = [math.log2(value) for value in values[-LOG_CHART_WINDOW:]]
    moves = [right - left for left, right in zip(levels, levels[1:])]
    up_then_down = len(moves) >= 5 and min(moves[-5:-2]) > 0 and max(moves[-2:]) < 0
    spike_then_down = (
        len(moves) >= 2 and max(moves[-2:]) < 0
        and levels[-3] >= math.log2(5) and levels[-3] - levels[-1] >= 1
    )
    last_four = moves[-4:]
    alternating = len(last_four) == 4 and all(
        left * right < 0 for left, right in zip(last_four, last_four[1:])
    )
    last_three = moves[-3:]
    climb = len(moves) == 7 and levels[-1] - levels[0] >= 1 and sum(move > 0 for move in moves) >= 5
    decline = len(moves) == 7 and levels[0] - levels[-1] >= 1 and sum(move < 0 for move in moves) >= 5
    matches = (
        up_then_down and spike_then_down,
        spike_then_down,
        up_then_down,
        alternating,
        len(last_three) == 3 and min(last_three) > 0,
        len(last_three) == 3 and max(last_three) < 0,
        climb,
        decline,
    )
    return tuple(name for name, matched in zip(LOG_CHART_PATTERNS, matches) if matched)
