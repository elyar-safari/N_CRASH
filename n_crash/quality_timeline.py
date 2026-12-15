"""Calendar summaries derived from a single development quality snapshot."""

from collections import Counter, defaultdict
from datetime import date

from .istanbul import istanbul
from .research_data import utc_text


TIMESTAMP_REASONS = frozenset(("missing_provider_timestamps", "invalid_timestamp", "incorrect_event_order",
                               "late_receipt", "receipt_outside_cutoff"))
COUNTS = ("missing_completions", "timestamp_findings", "quarantined_features", "gaps_started",
          "gaps_ended", "session_interruptions")


def day_for(timestamp):
    return istanbul(timestamp).date().isoformat()


def build_timeline(cutoff, classifications, rounds, issues, gaps, feature_issues, unscoped):
    daily = defaultdict(Counter)
    evidence = defaultdict(list)
    undated = Counter()

    def add(category, stamp, details=None):
        if not stamp:
            undated[category] += 1
            return
        key = day_for(stamp)
        daily[key][category] += 1
        if details is not None:
            evidence[key].append({"kind": category, **details})

    for item in rounds:
        add("verified", utc_text(item.start))
    for item in issues:
        add(item["classification"], item["first_seen"], item)
        if item["reason"] in ("missing_completion", "started_without_completion"):
            add("missing_completions", item["first_seen"])
        if item["reason"] in TIMESTAMP_REASONS:
            add("timestamp_findings", item["first_seen"])
    for item in feature_issues:
        if item["classification"] == "quarantined":
            add("quarantined_features", item["observed"], item)
    for gap in gaps:
        add("gaps_started", gap["start"], gap)
        add("gaps_ended", gap["end"], gap)
        if gap["cross_session"]:
            add("session_interruptions", gap["end"])
    columns = (*classifications, *COUNTS)
    counts = [{"date": key, **{column: tallies[column] for column in columns}}
              for key, tallies in sorted(daily.items())]
    return {"timezone": "Europe/Istanbul", "exclusive_cutoff": cutoff, "columns": columns, "days": counts,
            "evidence": dict(evidence), "undated": {"unscoped_first_seen": unscoped, **undated},
            "basis": {"verified": "Immutable round start", "other_observations": "First seen",
                      "quarantined_features": "Target start or first receipt. Orphans use their in-scope cutoff.",
                      "missing_completions": "Observed rounds without a stored result",
                      "session_interruptions": "Observed gaps that ended in a different capture session"}}


def select_dates(timeline, first, last):
    start, end = date.fromisoformat(first), date.fromisoformat(last)
    if start > end:
        raise ValueError("Select a start date on or before the end date.")
    columns = timeline["columns"]
    evidence = timeline["evidence"]
    days = [item for item in timeline["days"] if first <= item["date"] <= last]
    groups = {item["date"]: evidence[item["date"]] for item in days if item["date"] in evidence}
    return {**timeline, "days": days, "evidence": groups, "dates": [first, last],
            "totals": {column: sum(item[column] for item in days) for column in columns}}
