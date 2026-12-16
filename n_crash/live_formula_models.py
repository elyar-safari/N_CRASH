"""Train in the background and score only the current announced round."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, replace
from threading import Event
from uuid import uuid4

from .feed_rounds import STAGE_WINDOW_US
from .diagnostics import InsufficientData, InvalidProvenance, calculation_failure
from .research import ADAPTIVE_VERSION, CATALOG_VERSION, FORMULA_VERSION, decode_run, insert_run
from .research_data import fingerprint, utc_text
from .storage import connect, utc

MIN_TRAINING = 120
FIT_ROUNDS = 4_000
CONTEXT_ROUNDS = 20_000
REFIT_INTERVAL = 16
SOURCE_VERSIONS = (CATALOG_VERSION, ADAPTIVE_VERSION, FORMULA_VERSION)
BANK_VERSION = "live-model-bank-1"


@dataclass(frozen=True)
class ModelBank:
    cutoff: int
    training: tuple
    fit_context: tuple
    settings: dict
    medians: object
    formulas: tuple
    dataset_hash: str
    symbols: tuple = ()
    verification: dict | None = None
    receipt: str | None = None

    def archive(self, db):
        from .adaptive_time import TIME_COLUMNS, TIME_DEFINITIONS
        from .formula_library import DEFINITIONS
        from .formula_registry import definitions
        from .round_context import CONTEXT_FEATURES

        dataset = {"sha256": self.dataset_hash, "cutoff": utc_text(self.cutoff), "rounds": len(self.fit_context)}
        training_hash = fingerprint(self.training)
        registry = definitions()
        fitted = {}
        for key, metadata, model in self.formulas:
            if model is None:
                continue
            announcement = metadata.get("input") == "announcement"
            columns = CONTEXT_FEATURES if announcement else TIME_COLUMNS
            fitted[key] = {
                "formula_id": key, "formula_version": registry[key].version if key in registry else "symbolic-1",
                "expression": model.expression, "parameters": model.parameters,
                "convergence": model.convergence,
                "training_sha256": (self.settings["announcement_training"]["sha256"]
                                    if announcement else training_hash),
                "preprocessing": {"columns": list(columns),
                                  "median_fill": [0.] * len(columns) if announcement else self.medians.tolist()},
            }
        with db:
            record = insert_run(db, uuid4().hex, utc(), {
                "dataset": dataset, "status": "completed", "input_verification": self.verification,
                "fitted_models": fitted, "imputation": self.medians.tolist(),
                "training_sha256": training_hash, "training_rounds": len(self.training),
                "fitted_inputs": {"training_sha256": training_hash,
                                  "announcement_training": self.settings.get("announcement_training"),
                                  "feature_context_sha256": self.dataset_hash},
                "feature_definitions": {**DEFINITIONS, **TIME_DEFINITIONS,
                                        "announcement": list(CONTEXT_FEATURES)},
                "preprocessing": {"location": "fitted_models[].preprocessing"},
            }, self.settings, BANK_VERSION)
        return replace(self, receipt=record["id"])

    def estimate(self, history, cutoff, session, announcement=None):
        import numpy as np

        from .adaptive_time import next_temporal_features
        from .formula_lab import point_outputs
        from .round_context import announcement_features

        x, past = next_temporal_features(history, cutoff, session, self.settings["threshold"],
                                         window_minutes=self.settings["window_minutes"],
                                         recent_days=self.settings["recent_days"])
        estimates = {}
        index = np.array([0])
        observed = int(np.isfinite(past).sum())
        stage_values = (announcement_features(*announcement) if announcement
                        and 0 <= cutoff - announcement[1] <= STAGE_WINDOW_US else None)
        stage_matrix = np.asarray([stage_values]) if stage_values is not None else None
        for key, metadata, fit in self.formulas:
            result = {"calculation_status": "unavailable", **metadata}
            minimum = result.get("minimum_history", 0)
            if result.get("direct"):
                result["n"] = min(result["direct"], observed)
            stage_model = result.get("input") == "announcement"
            if fit is not None and stage_model and stage_matrix is None:
                result["reason"] = "Waiting for a pre-start announcement with a round ID."
                result["calculation_status"] = "insufficient-data"
            elif fit is not None and observed < minimum:
                result["reason"] = f"Needs {minimum} verified earlier results in this capture session."
                result["calculation_status"] = "insufficient-data"
            elif fit is not None:
                try:
                    matrix, medians = (stage_matrix, np.zeros(stage_matrix.shape[1])) if stage_model else (x, self.medians)
                    if fit.supports is not None and not fit.supports(matrix, past)[0]:
                        result["reason"] = "Missing inputs or insufficient matching results for this formula."
                        result["calculation_status"] = "insufficient-data"
                    else:
                        raw, points, _ = point_outputs(fit, matrix, past, index, medians)
                        result.update(value=float(points[0]), raw=float(raw[0]), calculation_status="successful")
                        if raw[0] != points[0]:
                            result["reason"] = "The formula's output guard adjusted the raw estimate."
                        elif result.get("output_kind") == "fitted_constant":
                            result["reason"] = "The fitted expression returns a constant for all supported inputs."
                except Exception as exc:
                    failure = calculation_failure(exc)
                    result.update(calculation_status=failure.code, reason=failure.detail)
            estimates[key] = result
        return estimates, {"trained_cutoff": utc_text(self.cutoff), "fit_context_sha256": self.dataset_hash,
                           "fit_context_rounds": len(self.fit_context), "training_rounds": len(self.training),
                           "context_sha256": fingerprint(history), "context_rounds": len(history),
                           "settings": self.settings, "fit_record": self.receipt}


def discover_live_trees(x, y, training, configuration, control):
    from .adaptive_time import TIME_COLUMNS
    from .formula_lab import imputation, impute, inner_folds
    from .formula_search import ranked_expressions

    folds = []
    for fit, score in inner_folds(training, list(range(len(training)))):
        medians = imputation(x[fit])
        folds.append((impute(x[fit], medians), y[fit], impute(x[score], medians), y[score]))
    return ranked_expressions(folds, configuration, control, columns=TIME_COLUMNS)[0]


def saved_plans(path, cutoff):
    sources = []
    with closing(connect(path, read_only=True)) as db:
        for version in SOURCE_VERSIONS:
            records = db.execute("""SELECT * FROM research_runs WHERE model_version=? AND created<?
                                    AND cutoff<? ORDER BY rowid DESC LIMIT 20""",
                                 (version, utc_text(cutoff), utc_text(cutoff)))
            for row in records:
                try:
                    record = decode_run(row)
                except ValueError:
                    continue
                if record.get("status") == "completed":
                    sources.append(record)
                    break
    return sources


def train_models(path, history, cutoff, cancel, previous_symbols=()):
    import numpy as np
    from threadpoolctl import threadpool_limits

    from .adaptive_time import TIME_COLUMNS, TIME_LIBRARY, fit_time_method, temporal_matrix
    from .formula_lab import Configuration, Control, digest, imputation, impute, tuple_tree
    from .formula_library import LIBRARY, fit_method, fitted_expression
    from .formula_provenance import verify_inputs
    from .formula_registry import definitions
    from .round_context import (METHODS as CONTEXT_METHODS, MIN_CONTEXT_ROUNDS, fit_context_method, stage_fingerprint,
                                stage_targets, staged_rounds)
    from .sequence_models import enable_optional_runtime

    enable_optional_runtime()
    control = Control(120, cancel=cancel)
    if len(history) < MIN_TRAINING:
        raise InsufficientData("The model bank needs more completed rounds.")
    if any(not row.start <= row.crash <= row.available < cutoff for row in history):
        raise InvalidProvenance("The model bank needs eligible completed rounds strictly before its training cutoff.")
    sources = saved_plans(path, cutoff)
    options = sources[0]["configuration"].get("options", {}) if sources else {}
    settings = {"threshold": options.get("threshold", 2.), "window_minutes": options.get("window_minutes", 15),
                "recent_days": options.get("recent_days", 3), "seed": options.get("seed", 42),
                "research_runs": [source["id"] for source in sources]}
    config = Configuration(**{name: settings[name] for name in ("threshold", "window_minutes", "recent_days", "seed")},
                           adaptive=True, engine="Native", candidates=64, finalists=5, workers=1)
    training = history[-FIT_ROUNDS:]
    registry = definitions()
    samples = staged_rounds(path, training)
    settings["announcement_training"] = {"rounds": len(samples), "sha256": stage_fingerprint(samples)}
    with threadpool_limits(limits=1):
        full, past, times = temporal_matrix(history, config.threshold, control.check,
                                            window_minutes=config.window_minutes, recent_days=config.recent_days)
        proof = verify_inputs(history, full, past, times, config.threshold, control.check,
                              calendar=(config.window_minutes, config.recent_days))
        x, past = full[-len(training):], past[-len(training):]
        y = np.array([row.multiplier for row in training])
        medians = imputation(x)
        training_x = impute(x, medians)
        trees = {}
        for source in sources:
            origin = {CATALOG_VERSION: "Catalog", ADAPTIVE_VERSION: "Adaptive",
                      FORMULA_VERSION: "Formula Research"}[source["version"]]
            for position, expression in enumerate(source.get("checkpoint", {}).get("trees", ()), 1):
                tree = tuple_tree(expression)
                trees.setdefault(tree, f"{origin} symbolic {position}")
        if not trees and previous_symbols:
            trees.update(previous_symbols)
        if not trees:
            try:
                discovered = discover_live_trees(x, y, training, config, control)
            except ValueError as exc:
                settings["symbolic_research"] = calculation_failure(exc).code
            else:
                for position, tree in enumerate(discovered, 1):
                    trees[tree] = f"Live symbolic {position}"

        formulas = []
        requests = [(f"model:{method.name}", method.name, method, None) for method in (*LIBRARY, *TIME_LIBRARY)]
        requests += [(f"symbol:{digest(tree)[:16]}", name, None, tree) for tree, name in trees.items()]
        for key, name, method, tree in requests:
            control.check()
            definition = registry.get(key)
            cell = {"name": name, "n": len(training), "value": None,
                    "formula_version": definition.version if definition else "symbolic-1" if tree else BANK_VERSION}
            if method and method.kind in ("distribution", "likelihood"):
                cell["output_kind"] = "fitted_constant"
            if method and method.kind == "arima":
                cell["minimum_history"] = max(12, method.settings[-1] + 4)
            elif method and method.kind == "robust-rolling":
                _, window, minimum, _ = method.settings
                cell.update(minimum_history=minimum, direct=window)
            elif method and method.kind in ("direct", "hmm", "markov", "switching", "kalman", "streak-median"):
                cell["minimum_history"] = 1
                if method.kind == "direct":
                    cell["direct"] = 8
            fitted = None
            try:
                if method in TIME_LIBRARY:
                    fitted = fit_time_method(method, training_x, past, y)
                elif method:
                    fitted = fit_method(method, training_x, past, y, config.seed)
                else:
                    fitted = fitted_expression(tree, training_x, y, TIME_COLUMNS)
                cell["expression"] = fitted.expression
            except Exception as exc:
                failure = calculation_failure(exc)
                if failure.code == "cancelled":
                    raise
                cell.update(calculation_status=failure.code, reason=failure.detail)
            formulas.append((key, cell, fitted))
        stage_x, stage_y = stage_targets(samples)
        for method in CONTEXT_METHODS:
            control.check()
            name, _, _ = method
            cell = {"name": name, "input": "announcement", "n": len(samples), "value": None}
            fitted = None
            if len(samples) < MIN_CONTEXT_ROUNDS:
                cell.update(calculation_status="insufficient-data",
                            reason=f"Needs {MIN_CONTEXT_ROUNDS} verified pre-start announcements.")
            else:
                try:
                    fitted = fit_context_method(method, stage_x, stage_y)
                    cell["expression"] = fitted.expression
                except Exception as exc:
                    failure = calculation_failure(exc)
                    if failure.code == "cancelled":
                        raise
                    cell.update(calculation_status=failure.code, reason=failure.detail)
            formulas.append((f"model:{name}", cell, fitted))
    return ModelBank(cutoff, training, history, settings, medians, tuple(formulas), fingerprint(history),
                     tuple(trees.items()), proof)


class LiveModels:
    """Own the fitted formulas; only the capture worker reads or changes the bank."""

    def __init__(self, path):
        self.path = path
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="formula-fit")
        self.cancel = Event()
        self.future = None
        self.bank = None
        self.bindings = None
        self.pending_bindings = None
        self.attempt_count = -REFIT_INTERVAL
        self.last_revision = None
        self.problem = ""

    def close(self):
        self.cancel.set()
        self.pool.shutdown(wait=False, cancel_futures=True)

    def refresh(self, db, rows, order, revision, cutoff):
        if self.cancel.is_set() or (len(order) < MIN_TRAINING and self.bank is None and self.future is None):
            return
        end = utc_text(cutoff)
        keys = tuple(db.execute("""SELECT id,digest FROM research_runs WHERE model_version=?
                                   AND created<? AND cutoff<? ORDER BY rowid DESC LIMIT 1""",
                                (version, end, end)).fetchone() for version in SOURCE_VERSIONS)
        if self.bank is not None and self.bindings != keys:
            self.bank = None
            self.attempt_count = -REFIT_INTERVAL
        if self.future is not None and self.future.done():
            try:
                from .round_context import stage_fingerprint, staged_rounds

                candidate = self.future.result()
                # The worker may finish after an input correction or a newly saved plan.
                fits_revision = all(rows.get(row.identifier) == row for row in candidate.fit_context)
                stage_hash_matches = fits_revision and (candidate.settings["announcement_training"]["sha256"] ==
                    stage_fingerprint(staged_rounds(self.path, candidate.training)))
                if self.pending_bindings == keys and stage_hash_matches and candidate.cutoff <= cutoff and (
                        not self.bank or candidate.cutoff >= self.bank.cutoff):
                    self.bank = candidate.archive(db)
                    self.bindings = keys
                    self.last_revision = None
                elif not self.bank:
                    self.attempt_count = -REFIT_INTERVAL
                self.problem = ""
            except Exception as exc:
                self.problem = calculation_failure(exc).detail
            self.future = None
        if self.bank and self.last_revision != revision:
            if any(rows.get(row.identifier) != row for row in self.bank.fit_context):
                self.bank = None
                self.attempt_count = -REFIT_INTERVAL
            self.last_revision = revision
        if len(order) < MIN_TRAINING or self.future is not None:
            return
        if keys == self.pending_bindings and len(order) < self.attempt_count + REFIT_INTERVAL:
            return
        history = self.context(rows, order, cutoff)
        if len(history) < MIN_TRAINING:
            return
        symbols = self.bank.symbols if self.bank is not None else ()
        try:
            self.future = self.pool.submit(train_models, self.path, history, cutoff, self.cancel, symbols)
        except RuntimeError:
            if not self.cancel.is_set():
                raise
            return
        self.pending_bindings = keys
        self.attempt_count = len(order)

    @staticmethod
    def context(rows, order, cutoff):
        return tuple(rows[key] for _, key in order[-CONTEXT_ROUNDS:]
                     if rows[key].start <= rows[key].crash <= rows[key].available < cutoff)

    def estimate(self, rows, order, cutoff, session, announcement=None):
        if self.bank is None or self.bank.cutoff >= cutoff:
            return {}, None
        return self.bank.estimate(self.context(rows, order, cutoff), cutoff, session, announcement)

    def status(self, active, total):
        if self.bank is not None:
            ready = sum(fit is not None for _, _, fit in self.bank.formulas)
            running = " · refitting in background" if self.future else (" · Start capture" if not active else "")
            return (f"{ready} of {len(self.bank.formulas)} library formulas ready · "
                    f"{len(self.bank.training):,} training rounds{running}")
        if self.future is not None:
            return "Training the formula library in the background…"
        if self.problem:
            return f"Formula library unavailable · {self.problem}"
        return f"The formula library needs {MIN_TRAINING} verified rounds · {total:,} available."

    def waiting(self):
        if self.bank is None:
            return {}
        return {key: {**metadata, "ready": fit is not None,
                      "reason": metadata.get("reason", "Waiting for the next announced round.")}
                for key, metadata, fit in self.bank.formulas}
