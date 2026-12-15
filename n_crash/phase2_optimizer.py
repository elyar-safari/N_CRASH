"""Verify immutable Phase 2 optimizer evidence without refitting or reading capture outcomes."""

from contextlib import closing
import math

from .model_provenance import state_digest
from .optimizer_evidence import model_optimization, receipt
from .phase2 import VERSION
from .phase2_models import CANDIDATES, MIN_TRAIN, SEARCH_IMPROVEMENT
from .research import decode_run
from .storage import connect


def logistic_fit(state, partition, c):
    if "probability" in state:
        return {"status": "no_fit_single_class", "recorded": {"probability": state["probability"]}}
    model = state["logisticregression"]
    verified = model_optimization("logistic", model, {}, partition["training_count"])
    if verified["status"] != "verified" or verified["settings"]["C"] != c or verified["stopping"]["convergence_warnings"] is None:
        raise ValueError("The Phase 2 logistic receipt conflicts with the archived fit.")
    return verified


def forward_partition(partition):
    if (partition["training_count"] < MIN_TRAIN or not partition["scoring_count"]
            or partition["latest_training_receipt_us"] >= partition["first_scoring_cutoff_us"]):
        raise ValueError("The nested search partition violates chronological fit boundaries.")
    return partition


def verify_search(optimization, config, cancelled):
    evidence = optimization["receipt"]
    stopping = evidence["stopping"]
    backend = config.get("optimizer", "bounded")
    budget, patience = config["trials"], optimization["patience"]
    defaults = CANDIDATES[:budget]
    expected = {"optimizer": backend, "optimizer_version": optimization.get("optimizer_version"),
                "seed": config["seed"], "candidate_grid": list(CANDIDATES), "candidate_limit_per_search": budget,
                "patience": patience, "time_limit_seconds": config["optimization_seconds"],
                "minimum_improvement": SEARCH_IMPROVEMENT, "objective": "mean_forward_fold_brier",
                "sampler": {"name": "TPESampler", "n_startup_trials": 2,
                            "enqueued_c": defaults[0]} if backend == "optuna" else None}
    expired = optimization["time_limit_reached"]
    interrupted_at = stopping["cancelled_at"]
    status = "cancelled" if cancelled else "time_limit" if expired else "completed"
    nested, scopes, partitions = optimization["nested_outer"], stopping["scopes"], optimization["search_partitions"]
    outer = stopping["planned_outer_folds"]
    final = "final_training_search"
    if (type(outer) is not int or not 0 <= outer <= 3 or evidence != receipt("phase2_nested_search", expected, stopping)
            or any(optimization[key] != expected[key] for key in
                   ("seed", "candidate_grid", "candidate_limit_per_search", "patience", "time_limit_seconds"))
            or backend not in {"bounded", "optuna"} or not 1 <= budget <= len(CANDIDATES)
            or type(patience) is not int or patience < 1 or type(expired) is not bool
            or stopping["status"] != status or stopping["time_limit_reached"] != expired
            or not len(nested) == stopping["outer_folds_evaluated"] <= outer
            or (cancelled and interrupted_at not in {"before_search", "after_search", final,
                                                     *(f"inner_{i}" for i in range(1, outer + 1)),
                                                     *(f"outer_{i}" for i in range(1, outer + 1))})
            or (not cancelled and (interrupted_at is not None or final not in scopes))
            or not scopes.keys() <= {final, *(f"inner_{i}" for i in range(1, outer + 1))}
            or not partitions.keys() <= scopes.keys()
            or any(row["stage"] not in scopes for row in optimization["trials"])):
        raise ValueError("The archived nested search settings or stop classification conflict.")
    if cancelled and ((interrupted_at == "before_search" and (scopes or nested))
                      or (interrupted_at == "after_search" and final not in scopes)
                      or (interrupted_at.startswith("inner_") and interrupted_at not in scopes)
                      or (interrupted_at == final and final not in scopes)):
        raise ValueError("The cancellation location conflicts with the recorded search stages.")

    winners = {}
    for scope, state in scopes.items():
        folds = partitions.get(scope, [])
        rows = [row for row in optimization["trials"] if row["stage"] == scope]
        objectives = [row["brier"] for row in rows]
        count, reason = len(rows), state["stop_reason"]
        pending = state["interrupted_trial"]
        if (state["folds"] != len(folds) or len(folds) > (outer if scope == final else 2)
                or (scope == final and len(folds) != outer)
                or state["objectives"] != objectives or state["trials_completed"] != count or count > budget
                or (backend == "bounded" and [row["c"] for row in rows] != list(defaults[:count]))
                or (rows and rows[0]["c"] != defaults[0])
                or (reason == "cancelled") != (cancelled and interrupted_at == scope)):
            raise ValueError("The nested search fold or trial counts conflict with the archive.")
        best = None
        stale = 0
        for row in rows:
            scores = row["fold_brier"]
            if (row["c"] not in CANDIDATES or stale >= patience or not 0 < len(folds) == len(scores) == len(row["fitted_folds"])
                    or any(not 0 <= score <= 1 for score in scores)
                    or not math.isclose(row["brier"], math.fsum(scores) / len(scores), rel_tol=0, abs_tol=1e-15)):
                raise ValueError("A nested search objective conflicts with its recorded folds.")
            for state_fit, partition in zip(row["fitted_folds"], folds, strict=True):
                logistic_fit(state_fit, forward_partition(partition), row["c"])
            if best is None or row["brier"] < best["brier"] - SEARCH_IMPROVEMENT:
                best, stale = row, 0
            else:
                stale += 1
        allowed = {"no_folds": not folds and not count, "candidate_limit": bool(folds) and count == budget,
                   "patience": bool(folds) and count < budget and stale >= patience,
                   "time_limit": bool(folds) and expired and count < budget, "cancelled": cancelled}
        if not allowed.get(reason) or (pending is not None and (
                reason != "cancelled" or count >= budget
                or pending["c"] not in CANDIDATES
                or (backend == "bounded" and pending["c"] != defaults[count])
                or type(pending["folds_completed"]) is not int
                or not 0 <= pending["folds_completed"] <= len(folds))):
            raise ValueError("The nested search stopping reason conflicts with its recorded progress.")
        winners[scope] = best["c"] if best else defaults[0]

    indices = [row["fold"] for row in nested]
    if indices != sorted(set(indices)) or any(not 1 <= index <= outer for index in indices):
        raise ValueError("The nested search repeated or misidentified an outer fold.")
    for row in nested:
        index = row["fold"]
        partition = forward_partition(row["partition"])
        if (row["c"] != winners[f"inner_{index}"] or row["rounds"] != partition["scoring_count"]
                or not 0 <= row["brier"] <= 1 or (final in partitions and partition != partitions[final][index - 1])):
            raise ValueError("The outer holdout fit conflicts with the nested search selection.")
        logistic_fit(row["fitted"], partition, row["c"])
    if optimization["chosen_c"] != (None if cancelled else winners[final]):
        raise ValueError("The chosen regularization does not reproduce from the recorded search.")
    return {"status": "verified", **evidence}


def read_phase2_optimization(path, run_id):
    """Check recorded settings, stopping and fitted states using archive data alone."""
    with closing(connect(path, read_only=True)) as db:
        row = db.execute("SELECT * FROM research_runs WHERE id=?", (run_id,)).fetchone()
        archive = decode_run(row)
    if archive is None or archive["version"] != VERSION:
        raise ValueError("The selected record is not a Phase 2 archive.")
    try:
        state = archive.get("fitted_models", {}).get("classifier_solver")
        config = archive["configuration"]
        cancelled = archive.get("status") == "cancelled"
        optimization = archive.get("optimization", {})
        fit_record = archive.get("adversarial", {}).get("fit_diagnostic")
        summary = {"run_id": run_id, "record_sha256": row["digest"], "run_status": archive["status"]}
        if "receipt" not in optimization and state is None:
            summary["search"] = {"status": "legacy_partial" if optimization else "unavailable",
                                 "recorded": {key: optimization[key] for key in
                                              ("candidate_limit_per_search", "time_limit_seconds", "time_limit_reached", "patience")
                                              if key in optimization}}
            summary["classifier"] = ({"status": "reused", "run_id": archive["fixed_model_from"]}
                                     if "fixed_model_from" in archive else {"status": "unavailable"})
        else:
            location = archive["fit_provenance"]["fitted_state"]["location"]
            if location != ("optimization" if cancelled else "fitted_models"):
                raise ValueError("The Phase 2 receipt is not bound to its archived state.")
            summary["search"] = verify_search(optimization, config, cancelled)
            if cancelled:
                if state is not None or "artifact" in archive or fit_record is not None:
                    raise ValueError("A cancelled Phase 2 search cannot publish a final fitted model.")
                return summary
            partition = archive["fitted_inputs"]["training_partition"]
            summary["classifier"] = {"state_sha256": state_digest(state),
                                     **logistic_fit(state, partition, optimization["chosen_c"])}
            artifact = archive["artifact"]
            if "probability" in state:
                expected = {"estimator": "constant-v1", "probability": state["probability"]}
            else:
                model = state["logisticregression"]
                expected = {"estimator": "sklearn-logistic-v1", "features": archive["feature_study"]["features_used"],
                            "missing_indicator_indices": state["simpleimputer"]["missing_indicators"],
                            "imputer_fill": state["simpleimputer"]["fill"], "scaler_mean": state["standardscaler"]["mean"],
                            "scaler_scale": state["standardscaler"]["scale"], "coefficient": model["coefficients"][0],
                            "intercept": model["intercept"][0]}
            if expected != artifact or archive["artifact_sha256"] != state_digest(artifact):
                raise ValueError("The Phase 2 classifier does not match its archived artifact.")
            feature_folds = archive["feature_study"]["fitted_folds"]
            c = optimization["chosen_c"]
            for fold in feature_folds:
                partition = forward_partition(fold["partition"])
                logistic_fit(fold["full"], partition, c)
                for item in fold["removed"].values():
                    logistic_fit(item["fitted"], partition, c)
            summary["feature_study"] = {"folds": len(feature_folds),
                                        "removed_feature_fits": sum(len(fold["removed"]) for fold in feature_folds)}
        if fit_record is not None:
            forest = fit_record["fitted"]["extratreesclassifier"]
            settings = forest.get("optimization", {}).get("settings", {})
            if settings.get("training_rows") is None:
                summary["adversarial_forest"] = {"status": "legacy_partial", "recorded_tree_count": len(forest["trees"])}
            else:
                observed = model_optimization("tree", forest, {}, fit_record["partition"]["training_count"])
                effective = observed["settings"]["effective"]
                if (observed["settings"]["provider"] != "ExtraTreesClassifier"
                        or observed["settings"]["requested_rounds"] != effective["n_estimators"]
                        or fit_record["seed"] != effective["random_state"] or fit_record["seed"] != config["seed"]):
                    raise ValueError("The archived Phase 2 forest settings conflict with its training scope.")
                summary["adversarial_forest"] = {"state_sha256": state_digest(fit_record["fitted"]), **observed}
        return summary
    except (KeyError, TypeError, AttributeError, IndexError) as error:
        raise ValueError("The archived Phase 2 optimizer evidence is incomplete.") from error
