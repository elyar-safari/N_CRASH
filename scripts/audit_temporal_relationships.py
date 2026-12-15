"""Archive descriptive temporal relationships from a verified development snapshot."""

import argparse
from collections import defaultdict
import json
from pathlib import Path

import numpy as np
from scipy.stats import kendalltau, pearsonr, spearmanr
from statsmodels.tsa.stattools import pacf

from n_crash.calendar_features import GROUPS, historical_matrix
from n_crash.historical_temporal import load_timeline
from n_crash.istanbul import istanbul
from n_crash.research_data import utc_text
from n_crash.research_statistics import autocorrelations, mutual_information
from n_crash.v4_health import sha256
from n_crash.v4_math import spectral


def quantile_groups(values):
    edges = np.unique(np.quantile(values, [.2, .4, .6, .8]))
    return np.searchsorted(edges, values)


def relationships(values, target, negative, days):
    good = np.isfinite(values)
    x, y, control, dates = (column[good] for column in (values, target, negative, days))
    if len(x) < 12 or not np.ptp(x) or not np.ptp(y):
        return {"eligible_rows": len(x), "status": "Unavailable"}
    design = np.column_stack((np.ones(len(x)), dates))

    def residual(column):
        return column - design @ np.linalg.lstsq(design, column, rcond=None)[0]

    rx, ry = residual(x), residual(y)
    partial = (float(pearsonr(rx, ry).statistic) if np.std(rx) > 1e-12 and np.std(ry) > 1e-12 else None)
    return {"eligible_rows": len(x), "pearson_for_log_multiplier": float(pearsonr(x, y).statistic),
            "spearman": float(spearmanr(x, y).statistic), "kendall_tau_b": float(kendalltau(x, y).statistic),
            "partial_pearson_linear_day_adjustment": partial,
            "quantile_bin_mutual_information_bits": mutual_information(quantile_groups(x), quantile_groups(y), 5),
            "negative_control_pearson": float(pearsonr(x, control).statistic) if np.ptp(control) else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new result path.")
    original = sha256(args.snapshot)
    timeline = load_timeline(args.snapshot)
    rounds = [item.round for item in timeline.observations]
    if len(rounds) < 60:
        raise ValueError("Select a snapshot with at least 60 qualified development rounds.")
    features, _ = historical_matrix(rounds, lambda: None)
    chosen = {name: features[group][:, GROUPS[group].index(name)] for group, name in
              (("calendar", "hour_sin"), ("calendar", "hour_cos"), ("calendar", "minute"), ("calendar", "weekday"),
               ("round", "numeric_round_id"), ("multipliers", "prior_log_multiplier"))}
    days = np.asarray([istanbul(utc_text(row.start)).date().toordinal() for row in rounds], dtype=float)
    days -= days[0]
    chosen["calendar_day_offset"] = days
    actual = np.asarray([row.multiplier for row in rounds])
    target = np.log(actual)
    sequences = defaultdict(list)
    for index, row in enumerate(rounds):
        sequences[row.session].append(index)
    control = target.copy()
    rng = np.random.default_rng(42)
    for indices in sequences.values():
        if len(indices) > 1:
            control[indices] = np.roll(target[indices], int(rng.integers(1, len(indices))))
    details = {name: relationships(values, target, control, days) for name, values in chosen.items()}
    period = spectral(actual, [row.start for row in rounds])
    if sha256(args.snapshot) != original:
        raise ValueError("The historical snapshot changed during the audit.")
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump({"cohort_fingerprint": timeline.input_sha256, "exclusive_cutoff": timeline.cutoff,
                   "observations": len(rounds), "snapshot_sha256": original, "measures": details,
                   "index_lag_autocorrelation": autocorrelations(target, 20),
                   "index_lag_partial_autocorrelation": pacf(target, nlags=20, method="ywm")[1:].tolist(),
                   "spectral": period, "negative_control": "Seed 42 sampled nonzero cyclic outcome shift within each capture session",
                   "scope": "Descriptive log outcomes. Index lags combine adjacent retained observations. Calendar relations "
                            "can reflect observation gaps and capture conditions. The shift is a sensitivity control."},
                  stream, indent=2, allow_nan=False)


if __name__ == "__main__":
    main()
