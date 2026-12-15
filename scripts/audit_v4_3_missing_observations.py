"""Evaluate preregistered incomplete-observation controls using unchanged V4.3 methods."""

import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
from subprocess import check_output
from types import SimpleNamespace

import numpy as np
from scipy.stats import binomtest

from scripts.accept_v4_3_quality_review import runtime


PROTOCOL = Path("docs/V4_3_INCOMPLETE_OBSERVATION_PROTOCOL.md")
PREREG = "7301da1efffde7c45ceb955a7095de20018b440b"
N = 256
THRESHOLD = 3.
SIZE = 8
DRAWS = 199
SEED = 2026120828
LAWS = ("normal_log_excess", "student_t_log_excess")
MASKS = ("complete", "uniform_missing", "outcome_dependent_missing", "capture_outage", "terminal_truncation", "incompatible_sessions")


def fixtures(stage, law, shifted, trial):
    outcomes, masks, testing = (np.random.default_rng(np.random.SeedSequence([SEED, stage, law, shifted, trial, stream]))
                                for stream in range(3))
    values = outcomes.normal(-.25, .75, (2, N)) if law == 0 else -.25 + .75 * outcomes.standard_t(3, (2, N))
    values[1] += .5 * shifted
    values = 1. + np.exp(np.clip(values, -8., 6.))
    original = np.arange(N)
    random = tuple(np.sort(masks.choice(N, size=N-32, replace=False)) for _ in range(2))
    tail = np.sort(np.argsort(-values[1], kind="stable")[32:])
    plans = ((original, original), random, (random[0], tail), (original, np.r_[0:96, 128:N]),
             (original[:224], original[:224]), (original, original))
    values.flags.writeable = False
    for left, right in plans:
        left.flags.writeable = right.flags.writeable = False
    return values, plans, int(testing.integers(0, 2**32, dtype=np.uint32))


def pair_record(values, indices, mask, seed, verify_test):
    from n_crash.historical_regimes import MIN_COVERAGE, MIN_PAIRS, MINIMUM, collection, endpoints, matched_blocks, permutation
    from n_crash.model_provenance import state_digest
    from n_crash.regime_references import near, paired_reference, rank_runs, scores
    from n_crash.research_data import Round, fingerprint

    a, b = (values[column, index] for column, index in enumerate(indices))
    result = endpoints(a, b, THRESHOLD)
    independent = scores(a.tolist(), b.tolist(), THRESHOLD)
    assert all(near(value, independent[key]) for key, value in result.items())
    outcomes = []
    for column in (0, 1):
        session = 2 if column == 1 and mask == "incompatible_sessions" else 1
        readings = [Round(f"feed-{1 + column*N + i}", 4*(column*N + i), 4*(column*N + i)+1,
                          4*(column*N + i)+2, float(values[column, i]), session) for i in map(int, indices[column])]
        runs, quality = collection(readings)
        independent_runs, gaps, jumps = rank_runs(readings)
        assert independent_runs == runs and gaps == quality["long_or_overlapping_intervals"]
        assert jumps == quality["provider_identifier_discontinuities"]
        outcomes.append((runs, quality, fingerprint(readings)))
    (left, lq, ld), (right, rq, rd) = outcomes
    pairs = matched_blocks(left, right, SIZE)
    fractions = [len(pairs)*SIZE/len(a), len(pairs)*SIZE/len(b)]
    continuity = not any(q["long_or_overlapping_intervals"] or q["provider_identifier_discontinuities"] for q in (lq, rq))
    available = continuity and min(len(a), len(b)) >= MINIMUM and len(pairs) >= MIN_PAIRS and min(fractions) >= MIN_COVERAGE
    passed_reference = False
    tests = None
    if available:
        matrices = [np.array([[row.multiplier for row in pair[column]] for pair in pairs]) for column in (0, 1)]
        tests = permutation(*matrices, THRESHOLD, DRAWS, seed, lambda: None)
        if verify_test:
            config = SimpleNamespace(size=SIZE, threshold=THRESHOLD, draws=DRAWS, seed=seed)
            saved = {"tests": tests, "matched_block_pairs": len(pairs),
                     "paired_blocks_sha256": state_digest([[fingerprint(x), fingerprint(y)] for x, y in pairs])}
            assert paired_reference(left, right, config, saved, None)
            passed_reference = True
    hi_a, hi_b = (int(np.count_nonzero(group > THRESHOLD)) for group in (a, b))
    bounds = [(hi_b-hi_a-(N-len(a)))/N, (hi_b+(N-len(b))-hi_a)/N]
    complete = int(np.count_nonzero(values[1] > THRESHOLD)) - int(np.count_nonzero(values[0] > THRESHOLD))
    assert bounds[0] <= complete/N <= bounds[1]
    return {"sample_sha256": [ld, rd], "retained_indices": [x.tolist() for x in indices],
            "retained_counts": [len(a), len(b)], "complete_tail_rate_bounds": bounds,
            "effects": result, "tested": available, "tested_reference": passed_reference,
            "shared_sessions": len(left.keys() & right.keys()), "retained_continuity": bool(continuity),
            "pairs": len(pairs), "matched_fractions": fractions, "endpoint_tests": tests,
            "holm_rejected": bool(min(item["holm_p"] for item in tests.values()) < .05) if tests else None}


def ratio(count, total):
    interval = binomtest(count, total).proportion_ci(method="wilson")
    return {"events": count, "trials": total, "rate": count/total, "wilson_95": [interval.low, interval.high]}


def summarize(trials, shifted):
    measures = defaultdict(list)
    for trial in trials:
        baseline = trial["masks"]["complete"]["effects"]
        for mask, case in trial["masks"].items():
            difference = {key: value-baseline[key] for key, value in case["effects"].items()}
            measures[mask].append((case, difference))
    result = {}
    for mask, values in measures.items():
        available = [case for case, _ in values if case["tested"]]
        departures = {key: [difference[key] for _, difference in values] for key in values[0][1]}
        summary = {"availability": ratio(len(available), len(values)),
                   "rejections_given_available": ratio(sum(case["holm_rejected"] for case in available), len(available)) if available else None,
                   "errors": {key: {"mean_signed": float(np.mean(errors)), "mean_absolute": float(np.mean(np.abs(errors))),
                                    "signed_quantiles_05_50_95": np.quantile(errors, (.05, .5, .95)).tolist()}
                              for key, errors in departures.items()},
                   "mean_synthetic_tail_rate_bound_width": float(np.mean([case["complete_tail_rate_bounds"][1]
                                                                         - case["complete_tail_rate_bounds"][0] for case, _ in values]))}
        if not shifted and available:
            summary["marginal_null_coverage"] = {key: ratio(sum(case["endpoint_tests"][key]["bootstrap_percentile_95"][0]
                                                                <= 0 <= case["endpoint_tests"][key]["bootstrap_percentile_95"][1]
                                                                for case in available), len(available)) for key in ("median_log", "tail_rate")}
        result[mask] = summary
    return result


def evaluate(folder):
    registered = check_output(["git", "show", f"{PREREG}:{PROTOCOL.as_posix()}"]).replace(b"\r\n", b"\n")
    assert PROTOCOL.read_bytes().replace(b"\r\n", b"\n") == registered
    trials, summaries = {}, {}
    hashes = [set(), set()]
    scalar_checks = 0
    for stage in (0, 1):
        for law, label in enumerate(LAWS):
            for shifted in (0, 1) if stage else (0,):
                batch = []
                for index in range(72 if stage else 24):
                    values, masks, seed = fixtures(stage, law, shifted, index)
                    checksum = sha256(values.astype("<f8").tobytes()).hexdigest()
                    assert checksum not in hashes[stage]
                    hashes[stage].add(checksum)
                    records = {name: pair_record(values, entries, name, seed, bool(stage and index == 0))
                               for name, entries in zip(MASKS, masks, strict=True)}
                    assert [name for name, case in records.items() if case["tested"]] == ["complete", "terminal_truncation"]
                    scalar_checks += sum(item["tested_reference"] for item in records.values())
                    batch.append({"index": index, "fixture_sha256": checksum, "seed": seed, "masks": records})
                key = f"{stage}/{label}/{'planted' if shifted else 'null'}"
                trials[key] = batch
                summaries[key] = summarize(batch, shifted)
    assert hashes[0].isdisjoint(hashes[1]) and len(hashes[0]) == 48 and len(hashes[1]) == 288 and scalar_checks == 8
    integrity = {"preregistration_commit": PREREG, "protocol_sha256": sha256(registered).hexdigest(), "stage_disjoint": True,
                 "reference_pairs": 48, "evaluation_pairs": 288, "scalar_descriptive_checks": 336*len(MASKS),
                 "scalar_inference_checks": scalar_checks, "tuned_settings": False}
    for name, data in (("missing-observation-trials.json", trials), ("missing-observation-summary.json", {"integrity": integrity, "results": summaries})):
        (folder / name).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(integrity))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    with runtime():
        evaluate(args.folder)
