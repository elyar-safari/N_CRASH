"""Offline formula discovery with a frozen, chronological holdout protocol."""

from dataclasses import asdict, dataclass, field
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
import math
from threading import Event
from time import monotonic

import numpy as np
from sklearn.linear_model import LogisticRegression
from threadpoolctl import threadpool_limits

from .adaptive_time import TIME_COLUMNS, TIME_DEFINITIONS, TIME_LIBRARY, fit_time_method, temporal_matrix
from .bayesian_predictive import holdout_receipt, restore_posterior
from .datasets import DEVELOPMENT_END, research_cutoff
from .diagnostics import InsufficientData, calculation_failure
from .formula_expression import SYMBOLIC_VERSION
from .formula_library import COLUMNS, DEFINITIONS, LIBRARY, Fitted, fit_method, fitted_expression, replay_matrix
from .formula_provenance import verify_inputs
from .formula_registry import candidate_metadata, definitions as registry_definitions
from .formula_search import ENGINES, OPTIMIZERS, adapter_expressions, ranked_expressions
from .leakage import canonical
from .model_provenance import numeric_input_identity
from .optimizer_evidence import OptimizerStopped, fitted_optimizer, logistic_stopping
from .research import ADAPTIVE_VERSION, CATALOG_VERSION, FORMULA_VERSION as VERSION, list_runs, read_run, save_run
from .research_control import ResearchCancelled, check_cancelled
from .research_data import Round, fingerprint, fit_partition, load_rounds, microseconds, split_indices, utc_text
from .research_models import fit_with_solver_observations, quality
from .research_statistics import adjusted_pvalues
from .storage import utc

CHECKPOINT = VERSION + "-checkpoint"
NO_FORMULA = "No validated predictive formula."
PERMUTATIONS = 4999
BOOTSTRAPS = 1999
ALPHA = .05
MAX_ROUNDS = 100_000
MINIMUM_ROUNDS = 360
MINIMUM_PARTITION = 36


@dataclass(frozen=True)
class Configuration:
    threshold: float = 2.
    seed: int = 42
    engine: str = ENGINES[0]
    optimizer: str = OPTIMIZERS[0]
    candidates: int = 96
    finalists: int = 5
    seconds: int = 120
    workers: int = 2
    methods: tuple = tuple(method.name for method in LIBRARY)
    adaptive: bool = False
    window_minutes: int = 15
    recent_days: int = 3
    anchor_hour: int = 6
    catalog: bool = False

    def validate(self):
        if not math.isfinite(self.threshold) or not 1 < self.threshold <= 1000:
            raise ValueError("Choose a threshold above 1× and at most 1000×.")
        if self.engine not in ENGINES or self.optimizer not in OPTIMIZERS:
            raise ValueError("Choose a supported symbolic engine and optimizer.")
        if not (30 <= self.candidates <= 512 and 1 <= self.finalists <= 10 and 5 <= self.seconds <= 1800
                and 1 <= self.workers <= 4 and 0 <= self.seed < 2**31):
            raise ValueError("The formula research settings exceed the supported budget.")
        library = (*LIBRARY, *TIME_LIBRARY) if self.adaptive else LIBRARY
        if set(self.methods).difference(method.name for method in library):
            raise ValueError("Choose registered mathematical methods.")
        if self.catalog and not self.adaptive:
            raise ValueError("The full formula catalog requires Istanbul features.")
        if not 1 <= self.window_minutes <= 120 or not 1 <= self.recent_days <= 14 or not 0 <= self.anchor_hour <= 23:
            raise ValueError("Choose a valid Istanbul window, reference hour and recent-date length.")


class FormulaTimeout(Exception):
    """The active time budget ended at a cooperative checkpoint."""


@dataclass
class Control:
    seconds: float
    progress: object = lambda _: None
    cancel: Event = field(default_factory=Event)
    pause: Event = field(default_factory=Event)
    started: float = field(default_factory=monotonic)
    paused: float = 0.

    def remaining(self):
        return self.seconds - (monotonic() - self.started - self.paused)

    def check(self):
        if self.pause.is_set():
            start = monotonic()
            self.progress("Paused · resume or cancel the experiment")
            try:
                while self.pause.is_set():
                    self.cancel.wait(.08)
                    check_cancelled(self.cancel)
            finally:
                self.paused += monotonic() - start
        check_cancelled(self.cancel)
        if self.remaining() <= 0:
            raise FormulaTimeout("The formula experiment reached its active time limit.")


def digest(value):
    return sha256(canonical(value).encode()).hexdigest()


def versions(adaptive=False):
    result = {}
    extra = ("statsmodels", "ruptures", "river", "sympy") if adaptive else ()
    for package in ("numpy", "scipy", "scikit-learn", "hmmlearn", "optuna", "pysr", "gplearn", "tzdata", *extra):
        try:
            result[package] = version(package)
        except PackageNotFoundError:
            result[package] = "unavailable"
    return result


def imputation(matrix):
    if np.isinf(matrix).any():
        raise ValueError("A feature contains infinity.")
    return np.array([np.median(column[np.isfinite(column)]) if np.isfinite(column).any() else 0.
                     for column in matrix.T])


def impute(matrix, medians):
    if np.isinf(matrix).any():
        raise ValueError("A feature contains infinity.")
    return np.where(np.isnan(matrix), medians, matrix)


def inner_folds(rounds, train):
    count = len(train)
    edges = [int(count * share) for share in (.4, .6, .8, 1.)]
    folds = []
    for left, right in zip(edges, edges[1:]):
        seen = np.array([i for i in range(left) if rounds[train[i]].available < rounds[train[left]].start])
        usable = np.array([i for i in range(left, right) if right == count or
                           rounds[train[i]].available < rounds[train[right]].start])
        if len(seen) >= 24 and len(usable) >= 12:
            folds.append((seen, usable))
    if len(folds) < 2:
        raise ValueError("Insufficient chronologically isolated inner folds.")
    return folds


def compare_losses(losses, seed):
    """Sample contiguous loss blocks and test with paired block sign permutations."""
    losses = np.asarray(losses, dtype=float)
    width = max(2, round(len(losses) ** (1 / 3)))
    blocks = np.add.reduceat(losses, np.arange(0, len(losses), width))
    sizes = np.minimum(width, len(losses) - np.arange(0, len(losses), width))
    rng = np.random.default_rng(seed)
    samples, extreme = [], 0
    total = float(blocks.sum())
    for first in range(0, BOOTSTRAPS, 128):
        shape = (min(128, BOOTSTRAPS - first), len(blocks))
        choice = rng.integers(len(blocks), size=shape)
        samples.extend(blocks[choice].sum(axis=1) / sizes[choice].sum(axis=1))
    for first in range(0, PERMUTATIONS, 128):
        shape = (min(128, PERMUTATIONS - first), len(blocks))
        signed = rng.integers(0, 2, size=shape, dtype=np.int8) * 2 - 1
        extreme += int(np.sum(signed @ blocks >= total - 1e-12))
    wins = [float(part.mean()) for part in np.array_split(losses, 4)]
    # Check whether the result survives dropping its largest favorable block.
    without_best = (total - float(blocks.max())) / (len(losses) - int(sizes[np.argmax(blocks)]))
    return {"gain": float(losses.mean()), "ci95": np.quantile(samples, [.025, .975]).tolist(),
            "p": (1 + extreme) / (1 + PERMUTATIONS), "block_length": width,
            "quarter_gains": wins, "gain_without_best_block": float(without_best)}


def probability_fit(points, y, threshold, *, diagnostics=None):
    hit = y >= threshold
    prior = (int(hit.sum()) + 1) / (len(y) + 2)
    values = np.log(points)
    settings = {"training_rows": len(y), "positive_rows": int(hit.sum()), "event_threshold": float(threshold),
                "response": "multiplier_at_or_above_threshold", "input": "log_floored_point",
                "precision": values.dtype.name}
    reason = "single_class" if len(np.unique(hit)) < 2 else "constant_log_points" if np.ptp(values) < 1e-10 else None
    if reason:
        parameters = (math.log(prior / (1 - prior)), 0.)
        settings["solver"] = "laplace_smoothed_rate"
        stopping = {"status": reason, "iterations": None}
    else:
        model = LogisticRegression(C=1., solver="lbfgs")
        observed = fit_with_solver_observations(model, values[:, None], hit)
        parameters = float(model.intercept_[0]), float(model.coef_[0, 0])
        settings.update(effective=model.get_params(deep=False), backend_version=version("scikit-learn"),
                        solver=model.solver, objective="L2-regularized binary log loss", initialization="zero")
        stopping = logistic_stopping(settings["effective"], model.n_iter_.tolist(), observed)
    if diagnostics is not None:
        diagnostics["optimization"] = fitted_optimizer("formula_probability_calibration", settings, stopping, parameters)
    return parameters


def probabilities(points, calibration):
    intercept, slope = calibration
    logits = np.clip(intercept + slope * np.log(points), -25., 25.)
    return 1. / (1. + np.exp(-logits))


def point_outputs(model, x, history, indices, medians):
    raw, guarded = model.predict(impute(x[indices], medians), history[indices])
    raw = np.asarray(raw, dtype=float)
    if not np.isfinite(raw).all() or np.any(np.abs(raw) > 1e12):
        raise ValueError("Point estimates were non-finite or exceeded the numerical ceiling.")
    if guarded.mean() > .01:
        raise ValueError("Numerical protection affected over 1% of evaluated rows.")
    return raw, np.maximum(raw, 1.), guarded


def supported_indices(model, x, history, indices, *, minimum=1):
    supported = indices if model.supports is None else indices[model.supports(x[indices], history[indices])]
    if len(supported) < minimum:
        raise ValueError(f"Supports {len(supported)} of {len(indices)} rounds. At least {minimum} are required.")
    return supported


def metrics(y, points, probability, threshold):
    error = np.abs(y - points)
    score = quality(y >= threshold, probability)
    return {"rounds": len(y), "mae": float(error.mean()), "rmse": float(np.sqrt(np.mean(error**2))),
            "median_ae": float(np.median(error)), **{k: score[k] for k in ("brier", "log_loss", "ece")}}


def inspect_split(y, raw, points, guards, calibration, baseline, config, *, infer, trace=False):
    reference = np.full(len(y), baseline["point"])
    reference_p = np.full(len(y), baseline["probability"])
    p = probabilities(points, calibration)
    evidence = {
        "metrics": metrics(y, points, p, config.threshold),
        "baseline": metrics(y, reference, reference_p, config.threshold),
        "numerical": {"raw_distinct": len(np.unique(raw)), "raw_min": float(raw.min()), "raw_max": float(raw.max()),
                      "display_distinct": len(np.unique(np.round(points, 2))),
                      "constant_raw": bool(np.ptp(raw) <= 1e-10), "protected_rows": int(guards.sum()),
                      "floored_rows": int(np.sum(raw < 1.))},
    }
    if evidence["baseline"]["mae"]:
        evidence["relative_mae_gain"] = 1 - evidence["metrics"]["mae"] / evidence["baseline"]["mae"]
    if infer:
        hit = y >= config.threshold
        evidence["point_test"] = compare_losses(np.abs(y - reference) - np.abs(y - points), config.seed)
        evidence["probability_test"] = compare_losses((hit - reference_p)**2 - (hit - p)**2, config.seed + 1)
    if trace:
        evidence["raw_outputs"] = raw.tolist()
        evidence["point_estimates"] = points.tolist()
        evidence["threshold_probabilities"] = p.tolist()
    return evidence


def simplified_expression(tree, parameters):
    """Render an algebraic equivalent while retaining the protected scoring tree."""
    try:
        import sympy as sp
    except ImportError:
        return None

    def expression(node):
        op, *parts = node
        if op == "const":
            return sp.Float(str(parts[0]))
        if op == "var":
            return sp.Symbol(parts[0])
        if op not in ("add", "sub", "mul"):
            raise ValueError("Protected operators keep their original notation.")
        left, right = map(expression, parts)
        if op == "add":
            return left + right
        return left - right if op == "sub" else left * right

    try:
        return str(sp.factor_terms(parameters["intercept"] + parameters["slope"] * expression(tree)))
    except ValueError:
        return None


def apply_verdicts(rows):
    # The preregistered multiplicity family includes both metrics at both gates.
    families = ("validation", "holdout")
    for split in families:
        for key in ("point_test", "probability_test"):
            pvals = {row["id"]: row.get(split, {}).get(key, {}).get("p", 1.) for row in rows}
            adjusted = adjusted_pvalues(pvals)
            for row in rows:
                if key in row.get(split, {}):
                    row[split][key]["p_holm"] = adjusted[row["id"]]
    for row in rows:
        if row["status"] in ("Invalid", "Unavailable"):
            continue
        failures = []
        folds = [fold for fold in row["expanding_replay"] if "metrics" in fold]
        for key, label, metric in (("point_test", "MAE", "mae"), ("probability_test", "Brier", "brier")):
            passed = len(folds) >= 2 and sum(fold["metrics"][metric] < fold["baseline"][metric]
                                             for fold in folds) >= 2
            for name in families:
                evidence = row[name][key]
                if (evidence["p_holm"] > ALPHA / 4 or evidence["ci95"][0] <= 0 or
                        sum(gain > 0 for gain in evidence["quarter_gains"]) < 3 or
                        evidence["gain_without_best_block"] <= 0):
                    passed = False
            if passed:
                row.setdefault("validated_targets", []).append(label)
            else:
                failures.append(label)
        if row.get("validated_targets"):
            row.update(status="Validated", reason="Passed both corrected chronological gates for " +
                       " and ".join(row["validated_targets"]) + ".")
        else:
            reason = "No consistent corrected improvement over the independent baseline for " + " or ".join(failures) + "."
            train = row["train"]
            validation = row["validation"]
            if (train["metrics"]["mae"] < .95 * train["baseline"]["mae"] and
                    validation["metrics"]["mae"] >= validation["baseline"]["mae"]):
                reason = "Training MAE improved by at least 5%, but validation MAE failed to improve. " + reason
            row.update(status="Rejected", reason=reason)


def walk_forward(folds, train, x, history, y, config, fit_candidate, control, rounds, partitions):
    results = []
    for (training, scoring), partition in zip(folds, partitions, strict=True):
        control.check()
        left, right = train[training], train[scoring]
        observed = y[left]
        medians = imputation(x[left])
        record = {"partition": partition, "preprocessing": {"median_fill": medians.tolist()}}
        try:
            fit = fit_candidate(impute(x[left], medians), history[left], observed)
            record.update(expression=fit.expression, parameters=fit.parameters, convergence=fit.convergence)
            calibration_rows = supported_indices(fit, x, history, left)
            record["calibration_sha256"] = fingerprint(rounds[index] for index in calibration_rows)
            _, calibration_points, _ = point_outputs(fit, x, history, calibration_rows, medians)
            diagnostics = {}
            calibration = probability_fit(calibration_points, y[calibration_rows], config.threshold, diagnostics=diagnostics)
            record["calibration_optimization"] = diagnostics["optimization"]
            right = supported_indices(fit, x, history, right)
            record["supported_scoring_sha256"] = fingerprint(rounds[index] for index in right)
            _, points, _ = point_outputs(fit, x, history, right, medians)
            prior = (int(np.sum(observed >= config.threshold)) + 1) / (len(observed) + 2)
            measure = metrics(y[right], points, probabilities(points, calibration), config.threshold)
            reference = metrics(y[right], np.full(len(right), np.median(observed)),
                                np.full(len(right), prior), config.threshold)
            results.append({**record, "training": len(left), "scoring": len(right), "metrics": measure,
                            "calibration": list(calibration), "baseline_parameters": [float(np.median(observed)), prior],
                            "baseline": reference, "mae_gain": reference["mae"] - measure["mae"]})
        except (ValueError, FloatingPointError, np.linalg.LinAlgError, RuntimeError) as exc:
            failure = calculation_failure(exc)
            if isinstance(exc, OptimizerStopped):
                record["convergence"] = {"optimization": exc.evidence}
            results.append({**record, "training": len(left), "scoring": len(right),
                            "failure_code": failure.code, "error": failure.detail})
    return results


def experiment(rounds, config, control, *, dataset=None, checkpoint=None, resume=None, include_holdout=True,
               screen_null=True, symbolic_sources=None, registered=None):
    config.validate()
    if len(rounds) < MINIMUM_ROUNDS:
        raise InsufficientData(f"Collect at least {MINIMUM_ROUNDS} verified, timed rounds before discovery.", minimum=MINIMUM_ROUNDS)
    if any(not math.isfinite(row.multiplier) or row.multiplier < 1 or
           not row.start <= row.crash <= row.available for row in rounds):
        raise ValueError("The historical cohort contains invalid rounds.")
    if any(left.crash >= right.start for left, right in zip(rounds, rounds[1:])):
        raise ValueError("The historical cohort must be strictly chronological and non-overlapping.")
    splits, purged = split_indices(rounds)
    if any(len(indices) < MINIMUM_PARTITION for indices in splits.values()):
        raise ValueError("Too few usable rounds remain in a chronological partition after purging.")
    split = {name: np.array(indices) for name, indices in splits.items()}
    boundary = split["holdout"][0]
    definition = {"seed": config.seed, "bootstrap_draws": BOOTSTRAPS, "permutation_draws": PERMUTATIONS,
                  "alpha": ALPHA, "correction": "Holm + four gates",
                  "inner_order": [.4, .6, .8, 1.], "feature_clock": "Istanbul",
                  "baseline": "Fixed training median and matched Laplace-smoothed threshold frequency",
                  "threshold": config.threshold}
    columns = TIME_COLUMNS if config.adaptive else COLUMNS
    features = {**DEFINITIONS, **TIME_DEFINITIONS} if config.adaptive else DEFINITIONS
    library = (*LIBRARY, *TIME_LIBRARY) if config.adaptive else LIBRARY
    if config.adaptive:
        definition["adaptive_calendar"] = {"window_minutes": config.window_minutes, "recent_days": config.recent_days,
                                           "comparison_hour": config.anchor_hour}

    def replay(cohort):
        if config.adaptive:
            return temporal_matrix(cohort, config.threshold, control.check, window_minutes=config.window_minutes,
                                   recent_days=config.recent_days)
        return replay_matrix(cohort, config.threshold, control.check)

    provenance = dataset or {"sha256": fingerprint(rounds), "rounds": len(rounds),
                             "cutoff": utc_text(rounds[-1].available), "source": "supplied replay"}
    partitions = {name: {"rows": len(indices), "purged": purged[name],
                         "first": utc_text(rounds[indices[0]].start), "last": utc_text(rounds[indices[-1]].start)}
                  for name, indices in split.items()}
    control.progress("Building the development cohort")
    x, history, times = replay(rounds[:boundary])
    calendar = (config.window_minutes, config.recent_days) if config.adaptive else None
    input_verification = verify_inputs(rounds[:boundary], x, history, times, config.threshold, control.check,
                                       calendar=calendar)
    y = np.asarray([row.multiplier for row in rounds[:boundary]])
    train = split["train"]
    training_y = y[train]
    medians = imputation(x[train])
    fitting_x = impute(x[train], medians)
    shared_training = {"history": numeric_input_identity(history[train]), "target": numeric_input_identity(training_y)}
    common_design = numeric_input_identity(fitting_x)
    baseline = {"point": float(np.median(training_y)),
                "probability": (int(np.sum(training_y >= config.threshold)) + 1) / (len(training_y) + 2)}
    calibration_y = y[split["calibration"]]
    holdout_baseline = dict(baseline, probability=(int(np.sum(calibration_y >= config.threshold)) + 1)
                            / (len(calibration_y) + 2))
    folds = inner_folds(rounds, train)
    fold_partitions = [fit_partition(rounds, train[left], train[right]) for left, right in folds]
    quick = {}
    if config.catalog or registered:
        from .formula_catalog import QUICK_KEYS, replay_quick_formulas
        from .formula_forecast import METHODS

        quick = {key: i for i, key in enumerate(QUICK_KEYS) if config.catalog or key in registered}
        if quick:
            control.progress("Replaying the registered desktop formulas")
            quick_matrix = replay_quick_formulas(rounds[:boundary], control.check)
            definition["missing_formula_output"] = "Keep unsupported predictions missing. Compare the baseline on matching rows."
    with threadpool_limits(limits=1):
        if resume:
            trees, search = resume["trees"], resume["search"]
            trees = [tuple_tree(item) for item in trees]
        elif registered is not None:
            trees, search = [], {"status": "registered_families_only", "attempted": 0, "eligible": 0}
        else:
            search_x = x[train]
            fold_data = []
            search_preprocessing = []
            for fit_positions, eval_positions in folds:
                local_medians = imputation(search_x[fit_positions])
                search_preprocessing.append(local_medians.tolist())
                fold_data.append((impute(search_x[fit_positions], local_medians), training_y[fit_positions],
                                  impute(search_x[eval_positions], local_medians), training_y[eval_positions]))
            adapter, ranking = {}, {}
            try:
                external, engine = adapter_expressions(*fold_data[0][:2], config, control, columns=columns, receipt=adapter)
                trees, attempted, eligible = ranked_expressions(fold_data, config, control, external, columns=columns,
                                                                receipt=ranking)
            except (ResearchCancelled, FormulaTimeout) as error:
                status = "cancelled" if isinstance(error, ResearchCancelled) else "time_limit"
                if ranking:
                    ranking["optimization"]["stopping"]["status"] = status
                else:
                    adapter["status"] = status
                error.search_evidence = {"status": status, "adapter": adapter, "ranking": ranking,
                                         "folds": fold_partitions, "fold_median_fill": search_preprocessing}
                raise
            search = {"engine": engine, "optimizer": config.optimizer, "attempted": attempted, "eligible": eligible,
                      "external_candidates": len(external), "external_trees": external, "adapter": adapter,
                      "ranking": ranking, "folds": fold_partitions, "fold_median_fill": search_preprocessing}
            if config.catalog and symbolic_sources:
                source_cutoff = rounds[train[folds[0][0][-1]]].start
                sources = symbolic_sources(source_cutoff)
                saved_trees = [tuple_tree(tree) for source in sources
                               for tree in source.get("checkpoint", {}).get("trees", ())]
                trees = list(dict.fromkeys([*trees, *saved_trees]))
                search["earlier_symbolic_runs"] = [source["id"] for source in sources if source.get("checkpoint", {}).get("trees")]
            if checkpoint:
                checkpoint({"stage": "search", "trees": trees, "search": search, "dataset": provenance,
                            "feature_definitions": features, "fitted_inputs": {"search_folds": fold_partitions}})
        requests = [(f"model:{method.name}", method.name, method, None)
                    for method in library if config.catalog or (f"model:{method.name}" in registered
                    if registered is not None else method.name in config.methods)]
        requests.extend((f"symbol:{digest(tree)[:16]}", f"Symbolic {i}", None, tree) for i, tree in enumerate(trees, 1))
        if quick:
            requests.extend((key, f"{METHODS[key][0]} · desktop", None, None) for key in quick)
        rows, fitted = [], {}
        registry = registry_definitions()
        for key, name, method, tree in requests:
            control.check()
            control.progress(f"Fitting and replaying {name}")
            identity = ("desktop", key) if key in quick else tree if tree else name
            row = {"id": digest([VERSION, identity])[:16], "method": name, "expression": name,
                   "live_key": key, "status": "Pending", "reason": "", "counts": {k: len(v) for k, v in split.items()}}
            row["formula_family"], _ = candidate_metadata(row, registry=registry)
            row["formula_version"] = registry[key].version if key in registry else SYMBOLIC_VERSION
            if tree:
                row["origin"] = ("Optional symbolic adapter" if tree in
                                 [tuple_tree(item) for item in search.get("external_trees", ())] else "Native")
            rows.append(row)
            try:
                is_quick = key in quick
                candidate_x = quick_matrix[:, quick[key]:quick[key] + 1] if is_quick else x
                local_medians = imputation(candidate_x[train]) if is_quick else medians

                def fit_candidate(matrix, past, observed):
                    if is_quick:
                        return Fitted(METHODS[key][1], {}, 1,
                                      lambda values, _: (values[:, 0], np.zeros(len(values), dtype=bool)),
                                      lambda values, _: np.isfinite(values[:, 0]))
                    if method in TIME_LIBRARY:
                        return fit_time_method(method, matrix, past, observed)
                    return (fit_method(method, matrix, past, observed, config.seed) if method else
                            fitted_expression(tree, matrix, observed, columns))

                fit_x = impute(candidate_x[train], local_medians) if is_quick else fitting_x
                fit = fit_candidate(fit_x, history[train], training_y)
                repeated = fit_candidate(fit_x, history[train], training_y)
                parameter_hash = digest(fit.parameters)
                row.update(expression=fit.expression, complexity=fit.complexity,
                           parameters=fit.parameters, parameter_sha256=parameter_hash)
                if fit.convergence is not None:
                    row["convergence"] = fit.convergence
                fit_columns = (key,) if is_quick else columns
                row["preprocessing"] = {"columns": list(fit_columns),
                                        "median_fill": local_medians.tolist()}
                row["training_inputs"] = {"version": 1, "columns": list(fit_columns), **shared_training,
                                          "imputed_design": numeric_input_identity(fit_x) if is_quick else common_design}
                if config.adaptive and tree:
                    row["simplified_expression"] = simplified_expression(tree, fit.parameters)
                if parameter_hash != digest(repeated.parameters):
                    raise ValueError("Identical training inputs did not reproduce the fitted parameters.")
                posterior_state = (fit.convergence or {}).get("posterior")
                if posterior_state is not None and posterior_state != repeated.convergence["posterior"]:
                    raise ValueError("Identical training inputs did not reproduce the Bayesian predictive state.")
                row["expanding_replay"] = walk_forward(folds, train, candidate_x, history, y, config, fit_candidate,
                                                       control, rounds, fold_partitions)
                indices = supported_indices(fit, candidate_x, history, train, minimum=36)
                raw, points, guards = point_outputs(fit, candidate_x, history, indices, local_medians)
                diagnostics = {}
                train_cal = probability_fit(points, y[indices], config.threshold, diagnostics=diagnostics)
                row["training_calibration"] = {"parameters": list(train_cal),
                                               "training_sha256": fingerprint(rounds[index] for index in indices),
                                               **diagnostics}
                row["train"] = inspect_split(y[indices], raw, points, guards, train_cal, baseline, config, infer=False)
                indices = supported_indices(fit, candidate_x, history, split["validation"], minimum=36)
                raw, points, guards = point_outputs(fit, candidate_x, history, indices, local_medians)
                row["validation"] = inspect_split(y[indices], raw, points, guards, train_cal, baseline, config, infer=True)
                indices = supported_indices(fit, candidate_x, history, split["calibration"], minimum=36)
                _, points, _ = point_outputs(fit, candidate_x, history, indices, local_medians)
                diagnostics = {}
                calibration = probability_fit(points, y[indices], config.threshold, diagnostics=diagnostics)
                row["calibration_sha256"] = fingerprint(rounds[index] for index in indices)
                row["calibration_optimization"] = diagnostics["optimization"]
                radius = float(np.quantile(np.abs(y[indices] - points), .9, method="higher"))
                row.update(calibration=list(calibration), uncertainty_radius_90=radius)
                row["calibration_metrics"] = metrics(y[indices], points, probabilities(points, calibration),
                                                     config.threshold)
                fitted[row["id"]] = fit, calibration, local_medians
            except (ResearchCancelled, FormulaTimeout):
                raise
            except Exception as exc:
                failure = calculation_failure(exc)
                if isinstance(exc, OptimizerStopped):
                    row["convergence"] = {"optimization": exc.evidence}
                row.update(status="Unavailable" if failure.code in ("missing-dependency", "unsupported-method",
                           "unavailable") else "Invalid", failure_code=failure.code, reason=failure.detail)

        frozen = [{name: row.get(name) for name in ("id", "method", "expression", "parameters", "complexity",
                                                   "calibration", "status", "reason")} for row in rows]
        if config.adaptive:
            for item, row in zip(frozen, rows):
                item["uncertainty_radius_90"] = row.get("uncertainty_radius_90")
        freeze = digest({"candidates": frozen, "features": columns, "imputation": medians.tolist(),
                         "definition": definition, "baseline": [baseline, holdout_baseline],
                         "training": fingerprint(rounds[:boundary])})
        record = {"stage": "frozen", "trees": trees, "search": search, "dataset": provenance,
                  "freeze_sha256": freeze, "frozen_candidates": frozen, "partitions": partitions,
                  "imputation": dict(zip(columns, medians.tolist())), "protocol": definition}
        # Retain the existing freeze digest so older checkpoints can still be resumed.
        fitted_inputs = {"training_sha256": fingerprint(rounds[index] for index in train),
                         "feature_context_sha256": fingerprint(rounds[:boundary]),
                         "training_partition": fit_partition(rounds, train, split["validation"])}
        checkpoint_keys = ("live_key", "formula_family", "formula_version", "parameter_sha256", "training_inputs",
                           "preprocessing", "calibration_sha256", "uncertainty_radius_90", "convergence",
                           "expanding_replay", "training_calibration", "calibration_optimization")
        for frozen_row, row in zip(frozen, rows):
            frozen_row.update({name: row[name] for name in checkpoint_keys if name in row})
        fitting_features = dict(features)
        if quick:
            fitting_features.update({key: registry[key].description for key in quick})
        record.update(fitted_inputs=fitted_inputs, feature_definitions=fitting_features,
                      preprocessing={"location": "frozen_candidates[].preprocessing"})
        if resume and resume.get("freeze_sha256", freeze) != freeze:
            raise ValueError("Recreated candidate parameters differ from the frozen checkpoint.")
        if checkpoint:
            checkpoint(record)
        if include_holdout:
            control.progress("Scoring the frozen formulas on the final holdout")
            control.check()
            full_x, full_history, full_times = replay(rounds)
            input_verification = verify_inputs(rounds, full_x, full_history, full_times, config.threshold,
                                               control.check, calendar=calendar)
            if not (np.array_equal(x, full_x[:boundary], equal_nan=True) and
                    np.array_equal(history, full_history[:boundary], equal_nan=True) and times == full_times[:boundary]):
                raise ValueError("Holdout isolation failed. A development feature changed after release.")
            if quick:
                from .formula_reference import verify_preview

                full_quick = replay_quick_formulas(rounds, control.check)
                if not np.array_equal(quick_matrix, full_quick[:boundary], equal_nan=True):
                    raise ValueError("Holdout isolation failed for a desktop formula.")
                input_verification["desktop_preview"] = verify_preview(rounds, full_quick, control.check,
                                                                       allow_missing=True)
            indices = split["holdout"]
            prepared = {}
            for row in rows:
                control.check()
                if row["id"] not in fitted:
                    continue
                fit, calibration, local_medians = fitted[row["id"]]
                column = quick.get(row["live_key"])
                candidate_x = full_x if column is None else full_quick[:, column:column + 1]
                try:
                    supported = supported_indices(fit, candidate_x, full_history, indices, minimum=36)
                    prepared[row["id"]] = (supported, *point_outputs(fit, candidate_x, full_history, supported,
                                                                     local_medians), calibration)
                except (ResearchCancelled, FormulaTimeout):
                    raise
                except Exception as exc:
                    failure = calculation_failure(exc)
                    row.update(status="Invalid", failure_code=failure.code, reason=failure.detail)
            generated_at = utc()
            holdout = np.asarray([rounds[i].multiplier for i in indices])
            for row in rows:
                control.check()
                if row["id"] not in prepared:
                    continue
                supported, raw, points, guards, calibration = prepared.pop(row["id"])
                offsets = np.searchsorted(indices, supported)
                actual = holdout[offsets]
                row["holdout"] = inspect_split(actual, raw, points, guards, calibration, holdout_baseline, config,
                                              infer=True, trace=True)
                traces = ("raw_outputs", "point_estimates", "threshold_probabilities")
                if row["live_key"].startswith("symbol:"):
                    row["holdout"]["protection_flags"] = guards.tolist()
                    traces += ("protection_flags",)
                if len(supported) != len(indices):
                    for key in traces:
                        aligned = [None] * len(indices)
                        for position, value in zip(offsets, row["holdout"][key]):
                            aligned[position] = value
                        row["holdout"][key] = aligned
                radius = row["uncertainty_radius_90"]
                row["holdout"]["interval90_coverage"] = float(np.mean(np.abs(actual - points) <= radius))
                posterior_state = row.get("convergence", {}).get("posterior")
                if posterior_state is not None and microseconds(provenance["cutoff"]) <= microseconds(DEVELOPMENT_END):
                    fit, _, local_medians = fitted[row["id"]]
                    try:
                        posterior = restore_posterior(posterior_state, fit.parameters, columns, fit.convergence)
                        row["holdout"]["posterior_predictive"] = holdout_receipt(
                            posterior, posterior_state["sha256"], impute(full_x[supported], local_medians), actual, offsets, raw)
                    except ValueError as exc:
                        row["holdout"]["posterior_predictive_issue"] = calculation_failure(exc).code
                if config.adaptive:
                    from .temporal_diagnostics import period_metrics

                    row["holdout"]["by_date"] = period_metrics(rounds, supported, points, actual,
                                                               holdout_baseline["point"])
            apply_verdicts(rows)
    winners = [row for row in rows if row["status"] == "Validated"]
    null_screen = {"status": "No provisional formula qualified for the secondary IID screen."}
    if winners and screen_null:
        control.progress("Checking provisional formulas on an independent random control")
        iid_seed = (config.seed + 1009) % 2**31
        null = experiment(synthetic_rounds("iid", iid_seed), config, control,
                          resume={"trees": trees, "search": search}, screen_null=False, registered=registered)
        false_positives = set(null["validated"])
        null_screen = {"status": "Completed", "seed": iid_seed, "rounds": 900,
                       "validated_on_iid": sorted(false_positives)}
        for row in winners:
            if row["id"] in false_positives:
                row.update(status="Rejected", reason="The candidate also passed the gates on the independent random control.")
                row.pop("validated_targets", None)
        winners = [row for row in winners if row["status"] == "Validated"]
    # Independent scores determine acceptance only. Ordering uses development MAE and complexity.
    winners.sort(key=lambda row: (round(row["validation"]["metrics"]["mae"], 3), row["complexity"], row["id"]))
    observations = comparison_observations(rounds, split["holdout"]) if include_holdout else []
    diagnostics = {}
    if config.adaptive and include_holdout and screen_null:
        from .temporal_diagnostics import calendar_report, regime_report

        control.progress("Analyzing calendar coverage and retrospective regime changes")
        diagnostics = {"calendar": calendar_report(rounds, config.window_minutes, anchor_seconds=config.anchor_hour*3600),
                       "regimes": regime_report(rounds, len(train), control.check)}
        diagnostics["regimes"]["fitted_state_durations"] = [
            {"method": row["method"], "expected_rounds": [1 / (1 - value) if value < 1 else None
                                                          for value in np.diag(row["parameters"]["transition"])]}
            for row in rows if row["method"] in ("Hidden Markov model", "Markov switching regression")
            and "transition" in row.get("parameters", {})
        ]
    return {"status": "completed" if include_holdout else "frozen", "dataset": provenance, "partitions": partitions,
            "input_verification": input_verification,
            "features": features, "feature_definitions": fitting_features, "fitted_inputs": fitted_inputs,
            "preprocessing": {"location": "candidates[].preprocessing"},
            "configuration": asdict(config), "protocol": definition,
            "versions": versions(config.adaptive), "adaptive_diagnostics": diagnostics,
            "checkpoint": record, "candidates": rows, "validated": [row["id"] for row in winners],
            "message": (f"{len(winners)} formula(s) passed the independent replay gates." if winners else NO_FORMULA),
            "baseline": {"development": baseline, "holdout": holdout_baseline},
            "independent_random_screen": null_screen,
            "trained_at": utc(), "holdout_opened": include_holdout,
            "holdout_round_ids": [row["round_id"] for row in observations], "holdout_observations": observations,
            "replay_generated_at": generated_at if include_holdout else None,
            "active_seconds": config.seconds - control.remaining()}


def comparison_observations(rounds, indices):
    return [{"round_id": row.identifier, "started": utc_text(row.start), "actual": row.multiplier}
            for row in (rounds[index] for index in indices)]


def tuple_tree(value):
    return tuple(tuple_tree(element) if isinstance(element, (list, tuple)) else element for element in value)


def run_formula_lab(path, config, *, cutoff=None, control=None, resume_id=None, development_only=False):
    if config.catalog:
        from .sequence_models import enable_optional_runtime

        enable_optional_runtime()
    control = control or Control(config.seconds)
    resume = read_run(path, resume_id) if resume_id else None
    model_version = CATALOG_VERSION if config.catalog else ADAPTIVE_VERSION if config.adaptive else VERSION
    checkpoint_version = model_version + "-checkpoint"
    if resume_id and (not resume or resume["version"] != checkpoint_version):
        raise ValueError("The formula checkpoint is missing or belongs to a different version.")
    configuration = {"options": asdict(config), "versions": versions(config.adaptive)}
    if resume:
        previous = resume["configuration"]
        normalized = {"options": asdict(Configuration(**previous["options"])), "versions": previous["versions"]}
        if digest(normalized) != digest(configuration):
            raise ValueError("The checkpoint options or dependency versions have changed.")
    cutoff = resume["dataset"]["cutoff"] if resume else cutoff
    cutoff_exclusive = development_only or bool(resume and resume["dataset"].get("cutoff_exclusive") is True)
    cutoff = research_cutoff(cutoff) if cutoff_exclusive else cutoff or utc()
    control.progress("Loading verified historical round events")
    control.check()
    rounds, exclusions = (load_rounds(path, cutoff, cutoff_exclusive=True) if cutoff_exclusive
                          else load_rounds(path, cutoff))
    eligible_total = len(rounds)
    rounds = rounds[-MAX_ROUNDS:]
    cohort = {"rounds": len(rounds), "sha256": fingerprint(rounds), "cutoff": cutoff,
              "available_total": eligible_total, "max_rounds": MAX_ROUNDS, "excluded": exclusions,
              "source": "verified passive live capture replay"}
    if cutoff_exclusive:
        cohort["cutoff_exclusive"] = True
    if resume and cohort["sha256"] != resume["dataset"]["sha256"]:
        raise ValueError("The historical cohort changed since the checkpoint.")
    saved = {}

    def checkpoint(record):
        control.check()
        saved.update(save_run(path, record, configuration, checkpoint_version))

    try:
        from .live_formula_models import saved_plans

        result = experiment(rounds, config, control, dataset=cohort, checkpoint=checkpoint, resume=resume,
                            symbolic_sources=lambda instant: saved_plans(path, instant))
    except (ResearchCancelled, FormulaTimeout, ValueError) as exc:
        failure = calculation_failure(exc)
        result = {"dataset": cohort, "status": type(exc).__name__, "failure_code": failure.code,
                  "message": failure.detail, "candidates": [], "validated": [], "trained_at": utc()}
        if evidence := getattr(exc, "search_evidence", None):
            result.update(search=evidence, fitted_inputs={"search_folds": evidence["folds"]})
    result["checkpoint_id"] = saved.get("id", resume_id)
    return save_run(path, result, configuration, model_version)


def latest_formula_run(path, *, adaptive=False, include_catalog=False):
    available = list_runs(path, ADAPTIVE_VERSION if adaptive else VERSION, limit=1)
    if adaptive and include_catalog:
        available += list_runs(path, CATALOG_VERSION, limit=1)
    latest = max(available, key=lambda run: run["created"], default=None)
    return with_comparison_observations(path, read_run(path, latest["id"])) if latest else None


def with_comparison_observations(path, result):
    if not result or "holdout_observations" in result or not result.get("holdout_round_ids"):
        return result
    # Older runs retained identifiers and predictions. Reuse original outcomes
    # only after verifying the complete cohort and exact chronological order.
    dataset = result["dataset"]
    cutoff = dataset["cutoff"]
    rounds, _ = (load_rounds(path, cutoff, cutoff_exclusive=True) if dataset.get("cutoff_exclusive") is True
                 else load_rounds(path, cutoff))
    rounds = rounds[-dataset.get("max_rounds", MAX_ROUNDS):]
    if len(rounds) == dataset["rounds"] and fingerprint(rounds) == dataset["sha256"]:
        splits, _ = split_indices(rounds)
        observations = comparison_observations(rounds, splits["holdout"])
        if [row["round_id"] for row in observations] == result["holdout_round_ids"]:
            return dict(result, holdout_observations=observations)
    return dict(result, comparison_unavailable="The source rounds no longer match this saved run.")


def synthetic_rounds(kind, seed, count=900):
    from datetime import datetime

    from .istanbul import ISTANBUL

    random = np.random.default_rng(seed)
    initial = microseconds("2025-01-01T00:00:00+00:00")
    result = []
    for index in range(count):
        start = initial + 480_000_000 * index
        local = datetime.fromtimestamp(start / 1e6, ISTANBUL)
        angle = 2 * math.pi * (local.hour * 3600 + local.minute * 60 + local.second) / 86400
        multiplier = (2.5 + 1.15 * math.sin(angle) + random.normal(0, .02) if kind == "known" else
                      min(120., 1 / random.uniform(.002, 1)))
        result.append(Round(f"{kind}-{index}", start, start + 2_000_000, start + 3_000_000,
                            float(multiplier), 1))
    return result
