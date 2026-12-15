"""Reproduce the archived HMM experiment and audit its paired holdout losses."""

import argparse
from collections import Counter
from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from hmmlearn.hmm import CategoricalHMM
import numpy as np
from scipy.stats import false_discovery_control
from threadpoolctl import threadpool_limits

from n_crash.research import run_research
from n_crash.research_data import fingerprint, load_rounds, split_indices, utc_text
from n_crash.research_statistics import bootstrap_interval
from n_crash.sequence_models import hmm_predictions, sequence_starts
from n_crash.storage import initialize


def reference_hmm(rounds, labels, train, scores, seed):
    segments = np.cumsum([True] + [
        current.session != prior.session or current.start - prior.crash > 60_000_000
        for prior, current in zip(rounds, rounds[1:])
    ])
    lengths = [sum(1 for _ in group) for _, group in groupby(
        enumerate(train), key=lambda item: (item[1] - item[0], segments[item[1]]),
    )]
    model = CategoricalHMM(n_components=2, n_features=2, n_iter=30, tol=.001,
                           random_state=seed, startprob_prior=1.1, transmat_prior=1.1,
                           emissionprob_prior=1.1, implementation="scaling")
    model.fit(labels[train, None], lengths=lengths)
    predictions = []
    for index in scores:
        state = model.startprob_.copy()
        for earlier in range(max(0, index - 16), index):
            if segments[earlier] != segments[index]:
                continue
            if rounds[earlier].available < rounds[index].start:
                state *= model.emissionprob_[:, labels[earlier]]
                state /= state.sum()
            state = state @ model.transmat_
        predictions.append(state @ model.emissionprob_[:, 1])
    return np.asarray(predictions), len(lengths), model.monitor_.iter


def circular_interval(differences, width, seed):
    count = len(differences)
    offsets = np.arange(width)
    rng = np.random.default_rng(seed)
    draws = []
    for batch_size in [100] * 99 + [99]:
        starts = rng.integers(count, size=(batch_size, (count + width - 1) // width))
        indices = ((starts[:, :, None] + offsets) % count).reshape(batch_size, -1)[:, :count]
        draws.extend(differences[indices].mean(axis=1))
    return np.quantile(draws, [.025, .975]).tolist()


def paired(differences, seed):
    width = max(2, round(len(differences) ** (1 / 3)))
    blocks = np.add.reduceat(differences, np.arange(0, len(differences), width))
    rng = np.random.default_rng(seed)
    signs = rng.choice((-1, 1), size=(1999, len(blocks)))
    observed = blocks.sum()
    return float((1 + np.count_nonzero(signs @ blocks >= observed - 1e-14)) / 2000)


def holm(values):
    adjusted = {}
    maximum = 0.
    for rank, (name, value) in enumerate(sorted(values.items(), key=lambda pair: pair[1])):
        maximum = min(1., max(maximum, (len(values) - rank) * value))
        adjusted[name] = maximum
    return adjusted


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("previous", type=Path)
    parser.add_argument("output", type=Path)
    options = parser.parse_args()
    cutoff = "2026-11-26T00:00:00+00:00"
    baseline_name, hmm_name = "Historical frequency", "Hidden Markov Model"
    previous = json.loads(options.previous.read_text(encoding="utf-8"))["cpu"]
    with TemporaryDirectory(dir=options.output.parent) as folder, threadpool_limits(limits=2):
        path = Path(folder) / "archive.sqlite3"
        copyfile(options.snapshot, path)
        initialize(path)
        rounds, exclusions = load_rounds(path, cutoff)
        partitions, purged = split_indices(rounds)
        train, validation, _, holdout = [np.asarray(part) for part in partitions.values()]
        selection = validation[len(validation) // 2:]
        labels = np.array([round_.multiplier >= 2. for round_ in rounds], dtype=int)
        baseline = (labels[train].sum() + 1) / (len(train) + 2)
        production = run_research(path, 2., cutoff, seed=42, sequence_device="cpu")
        assert production["status"] == "completed"
        family = {name: model["gain"]["p"] for name, model in production["models"].items() if model["gain"]}
        corrected = holm(family)
        fdr = dict(zip(family, false_discovery_control(list(family.values()))))
        sensitivity = []
        for seed in (0, 1, 7, 17, 42, 43, 99, 2026):
            prediction, segments, iterations = reference_hmm(
                rounds, labels, train, np.r_[selection, holdout], seed,
            )
            loss = (labels[holdout] - prediction[len(selection):]) ** 2
            differences = (labels[holdout] - baseline) ** 2 - loss
            result = {"seed": seed, "validation_selection_brier":
                      float(np.mean((labels[selection] - prediction[:len(selection)]) ** 2)),
                      "holdout_brier": float(loss.mean()), "paired_gain": float(differences.mean()),
                      "paired_p_fixed_resampling_seed": paired(differences, 42), "iterations": iterations}
            if seed == 42:
                registered = hmm_predictions(CategoricalHMM, rounds, labels, train, np.r_[selection, holdout],
                                             sequence_starts(rounds), seed)
                result["max_probability_difference"] = float(np.max(np.abs(registered - prediction)))
                np.testing.assert_allclose(registered, prediction, rtol=0, atol=1e-12)
                result["registered_interval_600"] = bootstrap_interval(differences.tolist(), 42, 600)
                result["circular_intervals_9999"] = {
                    width: circular_interval(differences, width, 4200)
                    for width in (1, 7, 13, 26, 52)
                }
                options.output.with_suffix(".npz").parent.mkdir(parents=True, exist_ok=True)
                np.savez_compressed(options.output.with_suffix(".npz"), indices=holdout,
                                    actual=labels[holdout], probabilities=prediction[len(selection):],
                                    baseline=baseline, paired_losses=differences)
            sensitivity.append(result)
        seed_correction = holm({row["seed"]: row["paired_p_fixed_resampling_seed"] for row in sensitivity})
        for row in sensitivity:
            row["exploratory_seed_holm_p"] = seed_correction[row["seed"]]
        seed_42 = next(row for row in sensitivity if row["seed"] == 42)
        data = {
            "snapshot_sha256": sha256(options.snapshot.read_bytes()).hexdigest(),
            "cohort": fingerprint(rounds), "rounds": len(rounds), "exclusions": exclusions,
            "threshold": 2., "cutoff": cutoff, "sessions": len(Counter(row.session for row in rounds)),
            "partitions": {
                name: {"size": len(part), "first_index": part[0], "last_index": part[-1],
                       "first_start_utc": utc_text(rounds[part[0]].start),
                       "last_start_utc": utc_text(rounds[part[-1]].start),
                       "latest_receipt_utc": utc_text(max(rounds[index].available for index in part)),
                       "purged": purged[name]}
                for name, part in partitions.items()
            },
            "validation_selection_first_index": int(selection[0]),
            "train_sequences": segments, "baseline_probability": baseline,
            "baseline_brier": production["models"][baseline_name]["holdout"]["brier"],
            "selected_on_validation": production["selected_on_validation"],
            "single_holdout_improvement": production["single_holdout_improvement"],
            "hmm": production["models"][hmm_name],
            "candidate_p": family, "independent_holm": corrected, "independent_bh_fdr": fdr,
            "seed_sensitivity": sensitivity, "optional_runtime": production["sequence_models"],
            "archived_cpu_scores": previous["holdout"],
            "reproduced_cpu_scores": {name: model["holdout"]["brier"] for name, model in production["models"].items()},
        }
        options.output.write_text(json.dumps(data, indent=2), encoding="utf-8")
        print(json.dumps(data, indent=2), flush=True)
        assert len(rounds) == previous["rounds"] and len(holdout) == previous["holdout_rounds"]
        assert np.isclose(data["baseline_brier"], previous["holdout"][baseline_name], atol=1e-12, rtol=0)
        assert np.isclose(seed_42["holdout_brier"], previous["holdout"][hmm_name], atol=1e-12, rtol=0)
        assert np.isclose(seed_42["holdout_brier"], data["hmm"]["holdout"]["brier"], atol=1e-12, rtol=0)
        assert seed_42["paired_p_fixed_resampling_seed"] == data["hmm"]["gain"]["p"]
        assert corrected[hmm_name] == data["hmm"]["gain"]["holm_p"]
        assert np.isclose(fdr[hmm_name], data["hmm"]["gain"]["fdr_p"])


if __name__ == "__main__":
    main()
