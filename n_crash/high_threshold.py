"""Frozen chronological validation and pre-start probabilities for scores above 7×."""

from bisect import bisect_left
from collections import defaultdict
from contextlib import closing
from datetime import datetime
from hashlib import sha256
from operator import attrgetter
from pathlib import Path
from statistics import fmean

from .istanbul import ISTANBUL
from .leakage import canonical
from .research_data import fingerprint, load_rounds, utc_text
from .statistical_estimators import shrunk_rate
from .storage import connect, utc

THRESHOLD = 7
VERSION = "above-seven-validation-1"
MIN_SPLIT = 200
MIN_CLASS = 20
SMOOTHING = 80
PROTOCOL = {"threshold": THRESHOLD, "train_fraction": .6, "validation_fraction": .2,
            "minimum_partition": MIN_SPLIT, "minimum_class": MIN_CLASS, "shrinkage_rounds": SMOOTHING,
            "grouping": "three-hour Istanbul bin and previous available result in the capture session",
            "seeds": [711, 712], "family_alpha": .05}


def is_high(multiplier):
    return multiplier > THRESHOLD


def context_key(rounds, observed):
    hour = datetime.fromtimestamp(observed // 1_000_000, ISTANBUL).hour
    before = bisect_left(rounds, observed, key=attrgetter("start"))
    previous = next((rounds[i].multiplier for i in range(before - 1, -1, -1) if rounds[i].available < observed), None)
    state = "missing" if previous is None else "low" if previous < 2 else "high" if is_high(previous) else "middle"
    return f"{hour // 3}:{state}"


def live_probability(history, observed, session, approved):
    prior = tuple(row for row in history if row.available < observed)
    if not prior:
        return None
    hits = sum(is_high(row.multiplier) for row in prior)
    baseline = shrunk_rate(hits, len(prior))
    result = {"probability": baseline, "baseline": baseline, "rounds": len(prior), "hits": hits,
              "method": "Recent historical rate", "experiment": None, "as_of": utc_text(observed),
              "history_sha256": fingerprint(prior), "session": session, "calculation_status": "successful"}
    if approved:
        key = context_key([row for row in prior if row.session == session], observed)
        probability = approved["fit"]["groups"].get(key)
        if probability is not None:
            result.update(probability=probability, method="Validated Istanbul and prior-round model",
                          experiment=approved["id"], group=key)
    from .formula_registry import historical_method

    definition = historical_method(result["method"], probability=True)
    result.update(formula_id=definition.key, classification=definition.role, version=definition.version)
    return result


def fit_model(samples):
    hits = sum(is_high(row.multiplier) for _, row, _ in samples)
    prior = shrunk_rate(hits, len(samples))
    groups = defaultdict(lambda: [0, 0])
    for _, row, key in samples:
        groups[key][0] += int(is_high(row.multiplier))
        groups[key][1] += 1
    return {"baseline": prior,
            "groups": {key: shrunk_rate(hits, count, prior=prior, strength=SMOOTHING)
                       for key, (hits, count) in groups.items()}}


def score_split(samples, fit, seed):
    from .formula_lab import compare_losses

    baseline = fit["baseline"]
    trace = []
    for received, row, key in samples:
        probability = fit["groups"].get(key, baseline)
        trace.append({"round_id": row.identifier, "session": row.session, "announcement_us": received,
                      "actual": row.multiplier, "probability": probability,
                      "classification": "experiment" if key in fit["groups"] else "statistical-baseline"})
    actuals = [is_high(item["actual"]) for item in trace]
    losses = [(item["probability"] - actual) ** 2 for item, actual in zip(trace, actuals)]
    baseline_losses = [(baseline - actual) ** 2 for actual in actuals]
    evidence = compare_losses([base - model for base, model in zip(baseline_losses, losses)], seed)
    return {"rounds": len(samples), "positives": sum(actuals), "model_brier": fmean(losses),
            "baseline_brier": fmean(baseline_losses), "paired": evidence,
            "corrected_p": min(1., 2 * evidence["p"]), "trace": trace}


def evaluate(samples):
    """Keep parameters frozen across both withheld chronological partitions."""
    if (len({row.identifier for _, row, _ in samples}) != len(samples)
            or any(not received < row.start <= row.available for received, row, _ in samples)
            or any(samples[i][0] < samples[i - 1][0] for i in range(1, len(samples)))):
        raise ValueError("The staged cohort must contain unique, chronological pre-start observations.")
    if len(samples) < 3:
        return {"status": "Insufficient data", "reason": "Too few verified pre-start announcements."}
    first, second = len(samples) * 3 // 5, len(samples) * 4 // 5
    training_edge, holdout_edge = samples[first][0], samples[second][0]
    train = [sample for sample in samples[:first] if sample[1].available < training_edge]
    validation = [sample for sample in samples[first:second] if sample[0] < holdout_edge
                  and sample[1].available < holdout_edge]
    holdout = samples[second:]
    sizes = {"training": len(train), "validation": len(validation), "holdout": len(holdout)}
    result = {"partitions": sizes, "boundaries_us": [training_edge, holdout_edge]}
    for subset in (train, validation, holdout):
        positives = sum(is_high(row.multiplier) for _, row, _ in subset)
        if len(subset) < MIN_SPLIT or min(positives, len(subset) - positives) < MIN_CLASS:
            return dict(result, status="Insufficient data",
                        reason=f"Each partition needs {MIN_SPLIT} rounds and {MIN_CLASS} outcomes in each class.")
    fit = fit_model(train)
    result["fit"] = fit
    staged = sha256()
    for observed, row, key in train:
        staged.update(canonical([observed, row.identifier, key]).encode() + b"\n")
    result["fitted_inputs"] = {"training_sha256": fingerprint(row for _, row, _ in train),
                               "training_groups_sha256": staged.hexdigest()}
    result["feature_definitions"] = {"hour_bin": "Announcement hour in Istanbul divided by three, rounded down",
                                     "previous_state": "Same-session last available result: missing, <2, >7, or middle"}
    result["preprocessing"] = {"categorical_separator": ":", "missing_previous_state": "missing"}
    failures = []
    for name, subset, seed in zip(("validation", "holdout"), (validation, holdout), PROTOCOL["seeds"]):
        metrics = score_split(subset, fit, seed)
        result[name] = metrics
        if metrics["corrected_p"] > PROTOCOL["family_alpha"] or metrics["paired"]["ci95"][0] <= 0:
            failures.append(name)
    if failures:
        return dict(result, status="Rejected",
                    reason=f"Paired Brier improvement failed the corrected confidence gate on {' and '.join(failures)}.")
    return dict(result, status="Qualified",
                reason="The candidate passed both independent chronological Brier gates.")


def run_validation(path, *, development_only=False):
    from .research import decode_run, insert_run
    from .round_context import stage_fingerprint, staged_rounds

    if development_only:
        from .datasets import research_cutoff

        cutoff = research_cutoff(None)
    else:
        cutoff = utc()
    rounds, exclusions = load_rounds(path, cutoff, cutoff_exclusive=development_only)
    sessions = defaultdict(list)
    for row in rounds:
        sessions[row.session].append(row)
    stages = staged_rounds(path, rounds)
    samples = [(observed, row, context_key(sessions[row.session], observed)) for observed, row, _ in stages]
    history_hash, stages_hash = fingerprint(rounds), stage_fingerprint(stages)
    identifier = f"{VERSION}:{history_hash}:{stages_hash}"
    if development_only:
        identifier += f":exclusive:{cutoff}"
    with closing(connect(path)) as db:
        existing = db.execute("SELECT * FROM research_runs WHERE id=?", (identifier,)).fetchone()
        if existing:
            return decode_run(existing)
    result = dict(evaluate(samples), dataset={"cutoff": cutoff, "sha256": history_hash, "rounds": len(rounds),
                                              "stage_sha256": stages_hash, "staged_rounds": len(samples),
                                              "exclusions": exclusions})
    if development_only:
        result["dataset"]["cutoff_exclusive"] = True
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT * FROM research_runs WHERE id=?", (identifier,)).fetchone()
        return decode_run(existing) if existing else insert_run(db, identifier, utc(), result, PROTOCOL, VERSION)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    result = run_validation(parser.parse_args().database)
    print(result["status"], result["reason"], result.get("partitions"))
    for split in ("validation", "holdout"):
        if split in result:
            print(split, {key: value for key, value in result[split].items() if key != "trace"})
    print(result["id"])
