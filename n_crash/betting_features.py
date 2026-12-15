"""Versioned statistics for independently qualified, complete pre-start snapshots."""

from collections import Counter, defaultdict, deque
from dataclasses import asdict, dataclass
from hashlib import sha256
from itertools import groupby
from math import fsum, log2, sqrt
from statistics import median

from .datasets import research_cutoff
from .istanbul import istanbul
from .leakage import canonical
from .research_data import microseconds, receipt_instant


LEGACY_VERSION = "betting-snapshot-statistics-1"
VERSION = "betting-snapshot-statistics-2"
DISTRIBUTION = ("minimum", "maximum", "median", "variance", "standard_deviation", "skewness",
                "excess_kurtosis", "stake_share_hhi")
ROLLING_WINDOW = 20
MEASURES = ("bet_count", "total_bet_amount")
STATISTICS = ("change", "relative_change", "trailing_mean", "trailing_volatility", "activity_z_score",
              "istanbul_hour_centered")
LEGACY_FEATURES = (*MEASURES, "average_bet_amount", *DISTRIBUTION, "distribution_missing",
                   *(f"{measure}_{statistic}" for measure in MEASURES for statistic in STATISTICS))
CALENDAR_SCOPES = {"minute": "%H:%M", "weekday": "%w", "date": "%Y-%m-%d"}
FEATURES = (*LEGACY_FEATURES, "participant_count", "stake_q25", "stake_q75", "stake_iqr", "stake_gini",
            "stake_frequency_entropy_bits", "average_bet_amount_change",
            *(f"{measure}_istanbul_{scope}_centered" for measure in MEASURES for scope in CALENDAR_SCOPES))


@dataclass(frozen=True, slots=True)
class Snapshot:
    """A cumulative observation in integer atomic units, attested by an external source review."""

    round_key: tuple[int, str]
    evidence: str
    source: str
    normalization: str
    unit: str
    provider_time: str
    receipt_time: str
    count: int
    total: int
    stakes: tuple[int, ...] | None = None
    participant_count: int | None = None


def moments(stakes, total):
    count = len(stakes)
    centered = [(stake * count - total) / count for stake in stakes]
    variance = fsum(value**2 for value in centered) / count
    deviation = sqrt(variance)
    standardized = [value / deviation for value in centered] if deviation else ()
    return dict(zip(DISTRIBUTION, (min(stakes), max(stakes), median(stakes), variance, deviation,
                                  fsum(value**3 for value in standardized) / count if deviation and count >= 3 else None,
                                  fsum(value**4 for value in standardized) / count - 3 if deviation and count >= 4 else None,
                                  fsum((stake / total)**2 for stake in stakes) if total else None), strict=True))


def extended_distribution(stakes, total):
    ordered = sorted(stakes)
    count = len(ordered)

    def quartile(numerator):
        index, fraction = divmod((count - 1) * numerator, 4)
        lower = ordered[index]
        return 4 * lower + (ordered[index + 1] - lower) * fraction if fraction else 4 * lower

    low, high = quartile(1), quartile(3)
    gini_numerator = sum((2 * index - count + 1) * stake for index, stake in enumerate(ordered))
    frequencies = [amount_count / count for amount_count in Counter(ordered).values()]
    return {"stake_q25": low / 4, "stake_q75": high / 4, "stake_iqr": (high - low) / 4,
            "stake_gini": gini_numerator / (count * total) if total else None,
            "stake_frequency_entropy_bits": -fsum(share * log2(share) for share in frequencies)}


def summarize(snapshot, prior, version):
    result = {feature: None for feature in (FEATURES if version == VERSION else LEGACY_FEATURES)}
    result.update(bet_count=snapshot.count, total_bet_amount=snapshot.total,
                  average_bet_amount=snapshot.total / snapshot.count if snapshot.count else None,
                  distribution_missing=snapshot.stakes is None)
    if snapshot.stakes:
        result.update(moments(snapshot.stakes, snapshot.total))
    if version == VERSION:
        result["participant_count"] = snapshot.participant_count
        if snapshot.stakes:
            result.update(extended_distribution(snapshot.stakes, snapshot.total))
        if snapshot.count and prior and prior[-1].count:
            previous = prior[-1]
            result["average_bet_amount_change"] = (snapshot.total * previous.count - previous.total * snapshot.count) / (
                snapshot.count * previous.count)
    local_time = istanbul(snapshot.provider_time)
    prior_times = [istanbul(item.provider_time) for item in prior]
    for name, attribute in zip(MEASURES, ("count", "total"), strict=True):
        current = getattr(snapshot, attribute)
        past = [getattr(item, attribute) for item in prior]
        local = [value for at, value in zip(prior_times, past, strict=True) if at.hour == local_time.hour]
        if past:
            mean = fsum(past) / len(past)
            volatility = sqrt(fsum((value - mean)**2 for value in past) / len(past)) if len(past) > 1 else None
            change = current - past[-1]
            result.update({f"{name}_change": change, f"{name}_relative_change": change / past[-1] if past[-1] else None,
                           f"{name}_trailing_mean": mean, f"{name}_trailing_volatility": volatility,
                           f"{name}_activity_z_score": (current - mean) / volatility if volatility else None,
                           f"{name}_istanbul_hour_centered": current - fsum(local) / len(local) if local else None})
            if version == VERSION:
                for scope, pattern in CALENDAR_SCOPES.items():
                    bucket = local_time.strftime(pattern)
                    matched = [value for at, value in zip(prior_times, past, strict=True) if at.strftime(pattern) == bucket]
                    result[f"{name}_istanbul_{scope}_centered"] = current - fsum(matched) / len(matched) if matched else None
    return result


def qualified_rows(snapshots, round_starts, cutoff=None, *, version=VERSION):
    """Calculate rows from an explicitly reviewed input contract. Raw signal fields have no adapter."""
    if version not in (LEGACY_VERSION, VERSION):
        raise ValueError("Unsupported betting snapshot feature version.")
    cutoff = research_cutoff(cutoff)
    boundary = microseconds(cutoff)
    groups, identities, conflicts = {}, {}, set()
    for item in snapshots:
        if version == LEGACY_VERSION and item.participant_count is not None:
            raise ValueError("Participant count requires the current feature version.")
        previous = identities.setdefault(item.evidence, item)
        if previous != item:
            conflicts.add(item.evidence)
    for item in identities.values():
        if not item.evidence or item.evidence in conflicts or not (item.source and item.normalization and item.unit):
            continue
        start = receipt_instant(round_starts.get(item.round_key))
        provider, received = receipt_instant(item.provider_time), receipt_instant(item.receipt_time)
        if None in (start, provider, received) or not provider <= received < start < boundary:
            continue
        if any(type(value) is not int or not 0 <= value <= 2**63 - 1 for value in (item.count, item.total)):
            continue
        if item.count == 0 and item.total:
            continue
        participants = item.participant_count
        if participants is not None and (type(participants) is not int or not 0 <= participants <= item.count
                                         or bool(participants) != bool(item.count)):
            continue
        if item.stakes is not None and (len(item.stakes) != item.count or sum_invalid(item.stakes, item.total)):
            continue
        groups.setdefault((start, item.round_key), []).append((received, provider, item))

    selected = []
    for (start, key), candidates in sorted(groups.items()):
        if len({(item.source, item.normalization, item.unit) for _, _, item in candidates}) != 1:
            continue
        latest = max((provider, received) for received, provider, _ in candidates)
        latest_items = [item for received, provider, item in candidates if (provider, received) == latest]
        if len({(item.count, item.total, item.stakes, item.participant_count) for item in latest_items}) != 1:
            continue
        selected.append((start, key, min(latest_items, key=lambda row: row.evidence)))

    def evidence_record(item):
        record = asdict(item)
        if version == LEGACY_VERSION:
            del record["participant_count"]
        return record

    rows = []
    history = defaultdict(lambda: deque(maxlen=ROLLING_WINDOW))
    for _, group in groupby(selected, key=lambda row: row[0]):
        additions = []
        for _, key, item in group:
            scope = item.source, item.normalization, item.unit
            prior = history[scope]
            evidence = {"version": version, "cutoff": cutoff, "round_start": round_starts[key],
                        "snapshot": evidence_record(item), "trailing_snapshots": [evidence_record(row) for row in prior]}
            rows.append({"round_key": key, "unit": item.unit, "evidence": item.evidence,
                         "trailing_evidence": [row.evidence for row in prior], "feature_version": version,
                         "input_sha256": sha256(canonical(evidence).encode()).hexdigest(),
                         "features": summarize(item, prior, version)})
            additions.append((scope, item))
        # Same-start rounds cannot provide history to one another.
        for scope, item in additions:
            history[scope].append(item)
    return rows


def sum_invalid(stakes, total):
    return any(type(stake) is not int or not 0 <= stake <= total for stake in stakes) or sum(stakes) != total
