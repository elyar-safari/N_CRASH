"""Match a retrospective window inside the already frozen Registry holdout."""

from datetime import date, time

from .historical_temporal import CLOCKS, Match, Observation, Timeline, match_rounds
from .research_data import fingerprint, split_indices


def settings(window):
    if not isinstance(window, dict) or window.keys() - {
            "timestamp", "first_date", "last_date", "dates", "clock", "tolerance_seconds"}:
        raise ValueError("Choose valid historical window settings.")
    kind = window.get("timestamp", "start")
    dates = window.get("dates", ())
    seconds = window.get("tolerance_seconds", 0)
    clock = window.get("clock")
    if (kind not in CLOCKS or not isinstance(dates, (list, tuple)) or type(seconds) is not int
            or not 0 <= seconds < 86400 or (seconds and not clock)):
        raise ValueError("Choose a timestamp and a valid clock tolerance.")

    def day(value):
        if not isinstance(value, str):
            raise ValueError("Enter Istanbul dates as YYYY-MM-DD.")
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError("Enter Istanbul dates as YYYY-MM-DD.")
        return parsed

    first = day(window["first_date"]) if window.get("first_date") else None
    last = day(window["last_date"]) if window.get("last_date") else None
    if first and last and first > last:
        raise ValueError("The first Istanbul date must precede the last date.")
    if clock is not None and not isinstance(clock, str):
        raise ValueError("Enter an Istanbul clock time.")
    local_clock = time.fromisoformat(clock) if clock else time(0)
    if local_clock.tzinfo:
        raise ValueError("Use Istanbul wall time without an offset.")
    return Match(timestamp=kind, group="clock" if clock else "all", reference_time=local_clock,
                 start_date=first, end_date=last, dates=tuple(day(value) for value in dates), tolerance_seconds=seconds)


def window_rows(rounds, manifest, announcements, window, *, cancel=None):
    partitions, _ = split_indices(rounds)
    holdout = partitions["holdout"]
    opts = settings(window)
    observations = []
    for i in holdout:
        row = rounds[i]
        announced, stage = announcements.get(str(i), (None, None))
        observations.append(Observation(row, announced, stage, row.available, 0, 0, None))
    timeline = Timeline(manifest["research_cutoff"], manifest["fingerprint"], tuple(observations), (), ())
    matches = match_rounds(timeline, opts, cancel=cancel)
    by_key = {(row["session_id"], row["round_id"]): row for row in matches}
    # Maintain archive order even when receipt clocks change the order of matched rows.
    eligible = [i for i in holdout if (rounds[i].session, rounds[i].identifier) in by_key]
    coverage = {"dataset": manifest["id"], "development_cutoff": manifest["research_cutoff"],
                "timestamp": opts.timestamp, "locked_holdout": len(holdout), "training_rows": len(partitions["train"]),
                "matched_rows": len(eligible), "missing_timestamps": sum(item.clock(opts.timestamp) is None for item in observations),
                "holdout_sha256": fingerprint(rounds[i] for i in eligible), "settings": window}
    clock_rows = [by_key[rounds[i].session, rounds[i].identifier] for i in eligible]
    return eligible, coverage, clock_rows


def preview(path, identifier, window):
    from .datasets import load_dataset

    manifest, rounds, announcements = load_dataset(path, identifier, include_clocks=True)
    return window_rows(rounds, manifest, announcements, window)[1]
