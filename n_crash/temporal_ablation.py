"""Matched retrospective comparisons through the existing Formula Lab Ridge engine."""

from math import isclose

from .calendar_features import GROUPS, VERSION as FEATURE_VERSION, historical_matrix
from .model_provenance import numeric_input_identity, state_digest
from .research_control import check_cancelled
from .research_data import fingerprint, split_indices


METHOD = "temporal-feature-ablation"
VERSION = "temporal-feature-ablation-1"
ARMS = {"A": ("multipliers",), "B": ("calendar",), "C": ("betting",), "D": ("round",),
        "E": ("calendar", "multipliers"), "F": ("calendar", "betting"), "G": ("multipliers", "betting"),
        "H": ("calendar", "betting", "multipliers"), "I": tuple(GROUPS)}
MISSING_BETTING = "The archive has no pre-start betting snapshot with independently verified units and round linkage."


def prepare(rounds, check):
    import numpy as np

    from .formula_lab import imputation, impute

    partitions, purged = split_indices(rounds)
    train, holdout = partitions["train"], partitions["holdout"]
    if min(len(train), len(holdout)) < 12:
        raise ValueError("The chronological study needs at least twelve training and twelve holdout observations.")
    features, observed = historical_matrix(rounds, check)
    target = np.asarray([item.multiplier for item in rounds], dtype=np.float64)
    inputs = {}
    for arm, groups in ARMS.items():
        if "betting" not in groups:
            design = np.column_stack([features[name] for name in groups])
            fitting = design[train]
            medians = imputation(fitting)
            inputs[arm] = (tuple(column for name in groups for column in GROUPS[name]), impute(fitting, medians),
                           impute(design[holdout], medians), medians.tolist(), np.isfinite(fitting).sum(axis=0).tolist(),
                           np.isfinite(design[holdout]).sum(axis=0).tolist())
    return inputs, target, partitions, purged, observed


def evaluate(rounds, config, *, callback=None, cancel=None):
    import numpy as np

    from .formula_lab import compare_losses
    from .formula_library import linear_formula
    from .point_tolerance import point_metrics, sensitivity
    from .research_statistics import adjusted_pvalues

    def check():
        check_cancelled(cancel)

    inputs, truth, partitions, purged, observed = prepare(rounds, check)
    train, holdout = partitions["train"], partitions["holdout"]
    fitting, actual = truth[train], truth[holdout]
    baseline = float(np.median(fitting))
    rows = [{"session": rounds[index].session, "round_id": rounds[index].identifier, "start_us": rounds[index].start,
             "actual": float(truth[index])} for index in holdout]
    outcomes = {}
    for index, (arm, groups) in enumerate(ARMS.items()):
        check()
        if arm not in inputs:
            outcomes[arm] = {"groups": groups, "status": "Unavailable", "reason": MISSING_BETTING}
            continue
        names, design, unseen, medians, train_coverage, holdout_coverage = inputs[arm]
        fitted = linear_formula(design, fitting, list(names), "ridge")
        predictions = np.maximum(1, fitted.predict(unseen, None)[0])
        scores = point_metrics(actual.tolist(), predictions.tolist(), baseline)
        coverage = sensitivity(actual.tolist(), {arm: predictions.tolist()}, unit="absolute", limit=.20)["formulas"][arm]["coverage"]
        outcomes[arm] = {"groups": groups, "status": "Evaluated", "variables": names, "estimates": predictions.tolist(),
                         "parameters": fitted.parameters, "parameters_sha256": state_digest(fitted.parameters),
                         "expression": fitted.expression, "optimizer": fitted.convergence["optimization"],
                         "imputation": medians, "fitting_coverage": train_coverage, "holdout_coverage": holdout_coverage,
                         "training_design": numeric_input_identity(design), "holdout_design": numeric_input_identity(unseen),
                         "metrics": scores, "tolerance_intervals": coverage,
                         "paired_loss": compare_losses(np.abs(baseline - actual) - np.abs(predictions - actual), config.seed)}
        if callback is not None:
            callback((index + 1) / len(ARMS))
    corrected = adjusted_pvalues({arm: item["paired_loss"]["p"] for arm, item in outcomes.items() if arm in inputs})
    for arm, value in corrected.items():
        outcomes[arm]["paired_loss"]["holm"] = value
    changes = {}
    for original, expanded in (("A", "E"), ("B", "E"), ("E", "I")):
        check()
        before = abs(np.asarray(outcomes[original]["estimates"]) - actual)
        after = abs(np.asarray(outcomes[expanded]["estimates"]) - actual)
        changes[f"{original}_to_{expanded}"] = compare_losses(before - after, config.seed)
    for contrast, value in adjusted_pvalues({key: row["p"] for key, row in changes.items()}).items():
        changes[contrast]["holm"] = value
    check()
    return {"method": METHOD, "version": VERSION, "sample_size": len(rounds),
            "assumptions": "Paired contiguous blocks describe retrospective held-out loss. "
            "Block sign tests require exchangeable block signs. Tolerance Wilson intervals assume independent trials.",
            "findings": {"feature_version": FEATURE_VERSION, "coverage_positions": [len(rounds), len(train), len(holdout)],
                         "training_sha256": fingerprint(rounds[index] for index in train),
                         "holdout_sha256": fingerprint(rounds[index] for index in holdout),
                         "feature_receipt_times_sha256": state_digest(observed), "reference_training_median": baseline,
                         "partitions": {name: len(indices) for name, indices in partitions.items()}, "purged": purged,
                         "estimand": "absolute error gain against the training median on matched held-out rounds",
                         "seed": config.seed, "observations": rows, "arms": outcomes, "incremental_paired_loss": changes}}


def references(calculation, rounds, check):
    # Re-solve Ridge with the centered normal equations, independently of sklearn.
    import numpy as np

    from .formula_library import TINY

    inputs, truth, partitions, _, observed = prepare(rounds, check)
    train, holdout = partitions["train"], partitions["holdout"]
    result = []
    for arm, (_, design, unseen, _, _, _) in inputs.items():
        check()
        scale = np.std(design, axis=0)
        scale[scale < TINY] = 1
        normalized = (design - design.mean(axis=0)) / scale
        target = truth[train] - truth[train].mean()
        coefficients = np.linalg.solve(normalized.T @ normalized + np.eye(design.shape[1]), normalized.T @ target)
        points = np.maximum(1, truth[train].mean() + ((unseen - design.mean(axis=0)) / scale) @ coefficients)
        saved = calculation["findings"]["arms"][arm]
        difference = float(np.max(abs(points - np.asarray(saved["estimates"]))))
        mean_error = float(np.mean(abs(truth[holdout] - points)))
        result.append({"method": METHOD, "reference": f"Independent Ridge normal equations for arm {arm}",
                       "passed": bool(np.allclose(points, saved["estimates"], atol=1e-9, rtol=1e-9))
                       and isclose(mean_error, saved["metrics"]["mae"], abs_tol=1e-9, rel_tol=1e-9),
                       "maximum_prediction_difference": difference})
    result.append({"method": METHOD, "reference": "Every outcome input was available strictly before its target start",
                   "passed": all(value is None or value < row.start for row, value in zip(rounds, observed, strict=True))})
    return result
