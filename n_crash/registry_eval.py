"""Offline Formula Registry evaluations through the existing mathematical services."""

from dataclasses import dataclass, field
from math import isclose, isfinite
from time import monotonic

from .model_provenance import state_digest
from .research_data import split_indices, utc_text


METHOD = "formula-registry"
LEGACY_VERSION = "formula-registry-evaluation-1"
VERSION = "formula-registry-evaluation-2"
FEATURE_VERSION = "formula-registry-evaluation-3"
WINDOW_VERSION = "formula-registry-evaluation-4"
SEQUENCE_VERSION = "formula-registry-evaluation-5"
POINT_SEQUENCE_VERSION = "formula-registry-evaluation-6"
CALENDAR_VERSION = "formula-registry-evaluation-7"
ADAPTIVE_BAYES_VERSION = "formula-registry-evaluation-8"
AFFINE_CALENDAR_VERSION = "formula-registry-evaluation-9"
CALENDAR_LEVEL_VERSION = "formula-registry-evaluation-10"
CONDITIONAL_VERSION = "formula-registry-evaluation-11"
MEDIAN_VERSION = "formula-registry-evaluation-12"
TAIL_MEANS_VERSION = "formula-registry-evaluation-13"
GEOMETRIC_BLOCK_VERSION = "formula-registry-evaluation-14"
DAMPED_TREND_VERSION = "formula-registry-evaluation-15"
DIRECT_VERSION = "formula-registry-evaluation-16"
FIXED_LAB_VERSION = "formula-registry-evaluation-17"
RETROSPECTIVE_VERSION = "formula-registry-evaluation-18"
TIME_VALIDATION_VERSION = "formula-registry-evaluation-19"
RETROSPECTIVE_EVALUATIONS = (RETROSPECTIVE_VERSION, TIME_VALIDATION_VERSION)
FIXED_LAB_EVALUATIONS = (FIXED_LAB_VERSION, *RETROSPECTIVE_EVALUATIONS)
DIRECT_EVALUATIONS = (DIRECT_VERSION, *FIXED_LAB_EVALUATIONS)
DAMPED_TREND_EVALUATIONS = (DAMPED_TREND_VERSION, *DIRECT_EVALUATIONS)
GEOMETRIC_BLOCK_EVALUATIONS = (GEOMETRIC_BLOCK_VERSION, *DAMPED_TREND_EVALUATIONS)
TAIL_MEAN_EVALUATIONS = (TAIL_MEANS_VERSION, *GEOMETRIC_BLOCK_EVALUATIONS)
MEDIAN_EVALUATIONS = (MEDIAN_VERSION, *TAIL_MEAN_EVALUATIONS)
CONDITIONAL_EVALUATIONS = (CONDITIONAL_VERSION, *MEDIAN_EVALUATIONS)
CALENDAR_LEVEL_EVALUATIONS = (CALENDAR_LEVEL_VERSION, *CONDITIONAL_EVALUATIONS)
AFFINE_CALENDAR_EVALUATIONS = (AFFINE_CALENDAR_VERSION, *CALENDAR_LEVEL_EVALUATIONS)
ADAPTIVE_BAYES_EVALUATIONS = (ADAPTIVE_BAYES_VERSION, *AFFINE_CALENDAR_EVALUATIONS)
CALENDAR_EVALUATIONS = (CALENDAR_VERSION, *ADAPTIVE_BAYES_EVALUATIONS)
POINT_SEQUENCE_EVALUATIONS = (POINT_SEQUENCE_VERSION, *CALENDAR_EVALUATIONS)
SEQUENCE_EVALUATIONS = (SEQUENCE_VERSION, *POINT_SEQUENCE_EVALUATIONS)
WINDOW_EVALUATIONS = (WINDOW_VERSION, *SEQUENCE_EVALUATIONS)
VERSIONED_EVALUATIONS = (FEATURE_VERSION, *WINDOW_EVALUATIONS)


@dataclass(frozen=True)
class Configuration:
    formulas: tuple
    threshold: float = 2.
    seed: int = 42
    max_seconds: int = 120
    window_minutes: int = 15
    recent_days: int = 3
    authored_parameters: dict = field(default_factory=dict)
    evaluation_version: str = VERSION
    feature_groups: tuple = ()
    evaluation_window: dict = field(default_factory=dict)

    def validate(self):
        if not isinstance(self.formulas, (list, tuple)) or not 1 <= len(self.formulas) <= 12:
            raise ValueError("Select one to twelve formula versions.")
        keys = []
        for row in self.formulas:
            if (not isinstance(row, (list, tuple)) or len(row) != 2 or not isinstance(row[0], str)
                    or not isinstance(row[1], (str, int))):
                raise ValueError("Invalid formula version identity.")
            keys.append((row[0], str(row[1])))
        if len(set(keys)) != len(keys):
            raise ValueError("Choose each formula version once.")
        if (not isfinite(self.threshold) or not 1 < self.threshold <= 1000
                or type(self.seed) is not int or not 0 <= self.seed < 2**31
                or type(self.max_seconds) is not int or not 15 <= self.max_seconds <= 600
                or type(self.window_minutes) is not int or not 1 <= self.window_minutes <= 60
                or type(self.recent_days) is not int or not 1 <= self.recent_days <= 14):
            raise ValueError("Choose supported historical evaluation settings.")
        if not isinstance(self.authored_parameters, dict):
            raise ValueError("Authored parameter overrides must be an object.")
        if self.evaluation_version not in (LEGACY_VERSION, VERSION, *VERSIONED_EVALUATIONS):
            raise ValueError("The Formula Registry evaluation version is unavailable.")
        from .registry_features import GROUPS

        if (not isinstance(self.feature_groups, (tuple, list))
                or any(not isinstance(group, str) or group not in GROUPS for group in self.feature_groups)
                or len(set(self.feature_groups)) != len(self.feature_groups)
                or (self.feature_groups and self.evaluation_version not in VERSIONED_EVALUATIONS)):
            raise ValueError("Choose distinct supported groups with the versioned Registry evaluator.")
        from .registry_window import settings

        settings(self.evaluation_window)
        if self.evaluation_window and self.evaluation_version not in WINDOW_EVALUATIONS:
            raise ValueError("Historical window selection requires Registry evaluation version 4 or later.")


def capability(item):
    from .formula_catalog import QUICK_KEYS

    implementation = item.get("implementation")
    if item["key"].startswith("user:"):
        return "authored"
    if item["key"].startswith("discovery:") and item.get("reevaluation", {}).get("available"):
        return "discovery"
    if item["key"] in QUICK_KEYS or implementation in (
            "n_crash.formula_library:fit_method", "n_crash.adaptive_time:fit_time_method", "n_crash.round_context:fit_context_method"):
        return "point"
    if item["key"].startswith("probability:") and implementation in (
            "n_crash.research_models:benchmark", "n_crash.sequence_models:sequence_predictions"):
        return "probability"
    if item["key"].startswith("time-probability:") and implementation == "n_crash.time_validation:compare_time_features":
        return "probability"
    return None


def plans(research, config):
    from .formula_registry import registry_records, user_formula_versions

    config.validate()
    records = {(item["key"], str(item["version"])): item for item in registry_records(research)}
    authored = {(key, str(version)): formula for key, version, formula in user_formula_versions(research)}
    output = []
    for key, version in config.formulas:
        identity = (key, str(version))
        item = records.get(identity)
        if item is None:
            raise ValueError("A selected formula version is unavailable.")
        kind = capability(item)
        if item.get("implementation") == "n_crash.round_context:fit_context_method" and config.evaluation_version not in RETROSPECTIVE_EVALUATIONS:
            kind = None
        if key.startswith("time-probability:") and config.evaluation_version != TIME_VALIDATION_VERSION:
            kind = None
        output.append((item, kind, authored.get(identity)))
    alternatives = {formula_identity(item): formula for item, kind, formula in output if kind == "authored"}
    for key, values in config.authored_parameters.items():
        formula = alternatives.get(key)
        if formula is None or not isinstance(values, dict):
            raise ValueError("Overrides must name selected authored formula versions.")
        parameters = {entry.name: entry for entry in formula.parameters}
        for name, value in values.items():
            if (name not in parameters or type(value) not in (int, float) or not isfinite(value)
                    or not parameters[name].minimum <= value <= parameters[name].maximum):
                raise ValueError("An authored parameter override is outside its registered bounds.")
    return output


def formula_identity(item):
    return f"{item['key']}@{item['version']}"


class Check:
    def __init__(self, callback=None, cancel=None):
        self.callback = callback
        self.cancel = cancel
        self.last = 0.
        self.progress = 0.

    def is_set(self):
        now = monotonic()
        if self.callback is not None and now - self.last >= .4:
            self.last = now
            self.callback(self.progress)
        return self.cancel is not None and self.cancel.is_set()

    def stage(self, fraction):
        from .research_control import check_cancelled

        self.progress = fraction
        self.last = 0.
        check_cancelled(self)


def archived_candidate(item, status="Unavailable", reason="No supported offline evaluator exists for this version."):
    return {"id": formula_identity(item), "live_key": item["key"], "formula_version": item["version"],
            "method": item["name"], "formula_family": item["family"], "expression": item["description"],
            "status": status, "reason": reason, "parameters": None}


def evaluate(research, dataset, rounds, config, *, callback=None, cancel=None):
    from .formula_lab import Configuration as LabOptions, Control, comparison_observations, experiment
    from .research_control import ResearchCancelled, check_cancelled
    from .research_models import RANDOM_REFERENCE, benchmark
    from .sequence_models import HMM, NEURAL_MODELS
    from threadpoolctl import threadpool_limits

    declared = plans(research, config)
    if config.evaluation_version in VERSIONED_EVALUATIONS:
        return evaluate_features(research, dataset, rounds, config, declared, callback, cancel)
    check = Check(callback, cancel)
    check.stage(.05)
    holdout = split_indices(rounds)[0]["holdout"]
    matches = comparison_observations(rounds, holdout)
    cohort = {"sha256": dataset["fingerprint"], "cutoff": dataset["research_cutoff"], "rounds": len(rounds),
              "id": dataset["id"], "cutoff_exclusive": True}
    point_candidates = []
    probability_candidates = []
    benchmark_receipt = None
    point_plans = [item for item, kind, _ in declared if kind == "point"]
    lab_receipt = None
    if point_plans:
        settings = LabOptions(engine="Native", seed=config.seed, threshold=config.threshold, seconds=config.max_seconds,
                              workers=1, window_minutes=config.window_minutes, recent_days=config.recent_days,
                              adaptive=any(item["implementation"] == "n_crash.adaptive_time:fit_time_method"
                                           for item in point_plans))
        try:
            result = experiment(rounds, settings, Control(config.max_seconds, cancel=check), dataset=cohort,
                                registered={item["key"] for item in point_plans})
        except ResearchCancelled:
            raise
        except ValueError as error:
            point_candidates.extend(archived_candidate(item, reason=str(error)) for item in point_plans)
        else:
            point_candidates.extend(result["candidates"])
            lab_receipt = {key: result[key] for key in ("partitions", "input_verification", "validated",
                                                       "message", "independent_random_screen", "configuration",
                                                       "fitted_inputs", "preprocessing", "feature_definitions")}
    check.stage(.45)
    probability_plans = [item for item, kind, _ in declared if kind == "probability"]
    if probability_plans:
        names = {item["name"] for item in probability_plans}
        try:
            with threadpool_limits(limits=1):
                result = benchmark(rounds, config.threshold, config.seed,
                                   optional=bool(names & {"CatBoost", "LightGBM", "XGBoost"}),
                                   sequence_device="cpu" if names.intersection((HMM, *NEURAL_MODELS)) else None,
                                   cancel=check, reference_trace=config.evaluation_version != LEGACY_VERSION)
        except ResearchCancelled:
            raise
        except ValueError as error:
            result = {"status": "rejected", "reason": str(error)}
        traces = result.get("holdout_replay", {}).get("probabilities", {})
        if traces:
            benchmark_receipt = {key: result[key] for key in ("audit", "partitions", "purged", "selected_on_validation",
                                                               "single_holdout_improvement", "feature_registry")}
            benchmark_receipt["models"] = {name: result["models"][name] for name in names if name in traces}
        for item in probability_plans:
            name = item["name"]
            if name not in traces:
                probability_candidates.append(archived_candidate(item, reason=result.get("reason") or
                    "The benchmark did not produce a saved probability trace for this formula."))
                continue
            state = result.get("fitted_models", {}).get(name)
            negative_control = name == RANDOM_REFERENCE
            reason = ("Seeded binary draws for a negative control." if negative_control else
                      "Archived historical threshold comparison.")
            row = archived_candidate(item, "Evaluated", reason)
            row.update(parameters=state, parameter_sha256=state_digest(state) if state is not None else None,
                       holdout={"point_estimates": traces[name], "metrics": result["models"][name]["holdout"]})
            if negative_control:
                row["negative_control"] = True
            probability_candidates.append(row)
    check.stage(.8)
    coordinates = (authored_coordinates(rounds, holdout, config)
                   if any(kind == "authored" for _, kind, _ in declared) else ((), ()))
    for item, kind, formula in declared:
        check_cancelled(check)
        if kind == "authored":
            point_candidates.append(authored_candidate(item, formula, coordinates, len(holdout), config))
        elif kind is None:
            point_candidates.append(archived_candidate(item))
    binary = [dict(row, actual=float(row["actual"] >= config.threshold)) for row in matches]
    comparisons = {}
    for key, candidates, actual in (("multiplier", point_candidates, matches), ("probability", probability_candidates, binary)):
        if candidates:
            comparisons[key] = {"status": "completed", "dataset": cohort, "candidates": candidates, "output_domain": key,
                                "holdout_observations": actual, "holdout_round_ids": [row["round_id"] for row in actual]}
    check.stage(.95)
    return {"method": METHOD, "version": config.evaluation_version, "sample_size": len(rounds),
            "assumptions": "Frozen development cohort. Fitting precedes the chronological scoring window. "
                           "Authored formulas receive the latest causally released prior multiplier.",
            "findings": {"comparisons": comparisons, "formula_lab": lab_receipt, "benchmark": benchmark_receipt,
                         "holdout_rows": len(holdout)}}


def evaluate_features(research, dataset, rounds, config, declared, callback, cancel):
    from threadpoolctl import threadpool_limits

    from . import (registry_adaptive_bayes, registry_benchmark, registry_calendar, registry_conditionals, registry_context, registry_lab_fixed,
                   registry_level, registry_point_sequences, registry_preview, registry_rolling, registry_sequences,
                   registry_time_validation)
    from .discovery_archive import records
    from .formula_lab import comparison_observations
    from .registry_features import CONTRACTS, Prepared, fit, incompatibility, replay_discovery
    from .registry_models import METHODS as EXTENDED_METHODS, fit_extended
    from .research_data import fingerprint, make_features
    from .optimizer_evidence import OptimizerStopped
    from .research_control import check_cancelled

    check = Check(callback, cancel)
    check.stage(.05)
    coverage = clock_rows = None
    if config.evaluation_version in WINDOW_EVALUATIONS:
        from .datasets import load_dataset
        from .registry_window import window_rows

        _, _, clocks, announcement_receipts = load_dataset(research, dataset["id"], include_clocks=True,
                                                            include_announcement_receipts=True)
        indices, coverage, clock_rows = window_rows(rounds, dataset, clocks, config.evaluation_window, cancel=check)
        if len(indices) < 2:
            raise ValueError("Fewer than two eligible rounds matched the selected locked holdout window.")
        prepared = Prepared(rounds, check, holdout=indices)
    else:
        prepared = Prepared(rounds, check)
    sources = ({item["key"]: item for item in records(research)}
               if any(kind == "discovery" for _, kind, _ in declared) else {})
    groups = tuple(config.feature_groups)
    sequences = config.evaluation_version in SEQUENCE_EVALUATIONS
    point_sequences = config.evaluation_version in POINT_SEQUENCE_EVALUATIONS
    calendar = config.evaluation_version in CALENDAR_EVALUATIONS
    adaptive_bayes = config.evaluation_version in ADAPTIVE_BAYES_EVALUATIONS
    affine_calendar = config.evaluation_version in AFFINE_CALENDAR_EVALUATIONS
    calendar_level = config.evaluation_version in CALENDAR_LEVEL_EVALUATIONS
    conditionals = config.evaluation_version in CONDITIONAL_EVALUATIONS
    medians = config.evaluation_version in MEDIAN_EVALUATIONS
    tail_means = config.evaluation_version in TAIL_MEAN_EVALUATIONS
    geometric_block = config.evaluation_version in GEOMETRIC_BLOCK_EVALUATIONS
    damped_trend = config.evaluation_version in DAMPED_TREND_EVALUATIONS
    direct = config.evaluation_version in DIRECT_EVALUATIONS
    fixed_lab = config.evaluation_version in FIXED_LAB_EVALUATIONS
    retrospective = config.evaluation_version in RETROSPECTIVE_EVALUATIONS
    time_validation = config.evaluation_version == TIME_VALIDATION_VERSION
    point_history = None
    level_history = None
    rolling_inputs = None
    calendar_matrix = None
    fixed_lab_matrix = None
    preview_output = None
    benchmark_matrix = None
    benchmark_bundle = None
    context_inputs = None
    time_bundle = None
    calendar_inputs = {"window_minutes": config.window_minutes, "recent_days": config.recent_days}

    def check_fit_cancelled():
        check_cancelled(check)

    candidates = {"multiplier": [], "probability": []}
    benchmark_keys = [item["key"] for item, _, _ in declared if item["key"] in registry_benchmark.MODELS
                      and not registry_benchmark.incompatibility(item["key"], groups)] if retrospective else []
    for position, (item, kind, _) in enumerate(declared):
        check.stage(.15 + .7 * position / len(declared))
        row = archived_candidate(item)
        extended = item["key"] in EXTENDED_METHODS
        sequence = sequences and item["key"] in registry_sequences.MODELS
        point_sequence = ((point_sequences and item["key"] in registry_point_sequences.MODELS)
                          or (conditionals and item["key"] in registry_conditionals.MODELS))
        level_model = calendar_level and item["key"] == registry_level.KEY
        fixed_lab_model = fixed_lab and item["key"] in registry_lab_fixed.METHODS
        preview_model = retrospective and item["key"] in registry_preview.QUICK_KEYS
        benchmark_model = retrospective and item["key"] in registry_benchmark.MODELS
        context_model = retrospective and item["key"] in registry_context.MODELS
        time_model = time_validation and item["key"] in registry_time_validation.MODELS
        rolling_model = ((medians and item["key"] in registry_rolling.MEDIAN_MODELS)
                         or (tail_means and item["key"] in registry_rolling.TAIL_MEAN_MODELS)
                         or (geometric_block and item["key"] in registry_rolling.GEOMETRIC_BLOCK_MODELS)
                         or (damped_trend and item["key"] == registry_rolling.DAMPED_TREND)
                         or (direct and item["key"] in registry_rolling.DIRECT_OPERATIONS))
        calendar_model = ((calendar and item["key"] in registry_calendar.MODELS)
                          or (adaptive_bayes and item["key"] == registry_adaptive_bayes.KEY)
                          or (affine_calendar and item["key"] in registry_calendar.AFFINE_MODELS)
                          or (calendar_level and item["key"] == registry_calendar.POLYNOMIAL))
        if extended and config.evaluation_version == FEATURE_VERSION:
            reason = ("This registered version supports its original fixed input contract only." if groups else
                      "Select versioned feature groups or use the registered default inputs.")
        else:
            reason = incompatibility(item, groups, sequences=sequences, point_sequences=point_sequences,
                                     calendar=calendar, adaptive_bayes=adaptive_bayes, affine_calendar=affine_calendar,
                                     calendar_level=calendar_level, conditionals=conditionals, medians=medians,
                                     tail_means=tail_means, geometric_block=geometric_block, damped_trend=damped_trend,
                                     direct=direct, fixed_lab=fixed_lab, retrospective=retrospective,
                                     time_validation=time_validation)
        domain = "probability" if kind == "probability" or item["key"] in registry_time_validation.MODELS else "multiplier"
        if reason:
            row["reason"] = reason
        elif kind == "discovery":
            row = replay_discovery(research, sources[item["key"]], row, prepared)
        elif item["key"] in CONTRACTS and (groups or extended or sequence or point_sequence or calendar_model
                                          or level_model or rolling_model or fixed_lab_model or preview_model or benchmark_model
                                          or context_model or time_model):
            try:
                with threadpool_limits(limits=1):
                    if sequence:
                        row = registry_sequences.fit(item, row, prepared, groups, config.threshold, config.seed, check)
                    elif point_sequence:
                        if point_history is None:
                            point_history = registry_point_sequences.fit_history(rounds, config.threshold, check_fit_cancelled)
                        row = registry_point_sequences.fit(item, row, prepared, point_history, config.seed, check_fit_cancelled)
                    elif calendar_model:
                        if calendar_matrix is None:
                            calendar_matrix = registry_calendar.fit_matrix(rounds, config, check_fit_cancelled,
                                include_recent=adaptive_bayes, include_affine=affine_calendar)
                        row = registry_calendar.fit(item, row, prepared, calendar_matrix, calendar_inputs, check_fit_cancelled)
                    elif level_model:
                        if level_history is None:
                            level_history = registry_level.fit_history(rounds, config.threshold, check_fit_cancelled)
                        row = registry_level.fit(row, prepared, level_history, check_fit_cancelled)
                    elif rolling_model:
                        if rolling_inputs is None:
                            rolling_inputs = registry_rolling.fit_inputs(rounds, config.threshold, check_fit_cancelled)
                        row = registry_rolling.fit(item["key"], row, prepared, rolling_inputs, check_fit_cancelled)
                    elif fixed_lab_model:
                        if fixed_lab_matrix is None:
                            fixed_lab_matrix = registry_lab_fixed.production_matrix(rounds, config.threshold, check_fit_cancelled)
                        row = registry_lab_fixed.fit(item["key"], row, prepared, fixed_lab_matrix, config.seed)
                    elif preview_model:
                        if preview_output is None:
                            preview_output = registry_preview.replay_quick_formulas(rounds, check_fit_cancelled,
                                                                                  indices=prepared.holdout)
                        row = registry_preview.fit(item["key"], row, prepared, preview_output)
                    elif benchmark_model:
                        if registry_benchmark.required_groups(item["key"]) and benchmark_bundle is None:
                            benchmark_bundle = registry_benchmark.fit_bundle(rounds, config.threshold, config.seed,
                                                                             benchmark_keys, check)
                            if benchmark_matrix is None:
                                benchmark_matrix = make_features(rounds, config.threshold)[0]
                        row = registry_benchmark.fit(item["key"], row, prepared, config.threshold, config.seed,
                                                     benchmark_bundle, benchmark_matrix)
                    elif context_model:
                        if context_inputs is None:
                            context_inputs = registry_context.design(prepared, announcement_receipts, check_fit_cancelled)
                        row = registry_context.fit(item["key"], row, prepared, *context_inputs)
                    elif time_model:
                        if time_bundle is None:
                            time_bundle = registry_time_validation.compare_time_features(rounds, config.threshold, config.seed,
                                                                                         cancel=check, registry_trace=True)
                        if benchmark_matrix is None:
                            benchmark_matrix = make_features(rounds, config.threshold)[0]
                        row = registry_time_validation.fit(item["key"], row, prepared, config.threshold,
                                                           benchmark_matrix, time_bundle)
                    elif extended:
                        row = fit_extended(item, row, prepared, groups, config.threshold, config.seed)
                    else:
                        row = fit(item, row, prepared, groups, config.threshold)
            except OptimizerStopped as error:
                row = dict(row, status="Unavailable", reason=str(error), convergence={"optimization": error.evidence})
        else:
            row["reason"] = "Select versioned feature groups or use the registered default inputs."
        candidates[domain].append(row)
    observations = [dict(row, session_id=rounds[index].session) for index, row in zip(
        prepared.holdout, comparison_observations(rounds, prepared.holdout), strict=True)]
    if clock_rows is not None:
        for row, timestamp in zip(observations, clock_rows, strict=True):
            row.update(matched_utc=timestamp["utc_timestamp"], matched_istanbul=timestamp["istanbul_time"],
                       timestamp_type=timestamp["timestamp_type"], clock_delta_seconds=timestamp["delta_seconds"])
    cohort = {"sha256": dataset["fingerprint"], "cutoff": dataset["research_cutoff"], "rounds": len(rounds),
              "id": dataset["id"], "cutoff_exclusive": True,
              "holdout_sha256": fingerprint(rounds[index] for index in prepared.holdout)}
    comparisons = {}
    for kind, rows in candidates.items():
        if not rows:
            continue
        actual = observations if kind == "multiplier" else [
            dict(row, actual=float(row["actual"] >= config.threshold)) for row in observations]
        comparisons[kind] = {"status": "completed", "dataset": cohort, "candidates": rows,
                             "output_domain": kind, "holdout_observations": actual,
                             "holdout_round_ids": [row["round_id"] for row in actual]}
        if kind == "probability":
            comparisons[kind]["threshold"] = config.threshold
    check.stage(.95)
    evidence = {"comparisons": comparisons, "formula_lab": None, "benchmark": None,
                "holdout_rows": len(prepared.holdout), "partitions": {
                    name: {"eligible": len(indices), "purged": prepared.purged[name]}
                    for name, indices in prepared.splits.items()}}
    if coverage is not None:
        evidence["evaluation_window"] = coverage
    if calendar_matrix is not None:
        evidence["calendar_inputs"] = calendar_inputs
    return {"method": METHOD, "version": config.evaluation_version, "sample_size": len(rounds),
            "assumptions": "Frozen development cohort. Prior outcomes are available strictly before the current start. "
                           "Temporal fits use training rows only. A discovered candidate preserves its original fit.",
            "findings": evidence}


def authored_coordinates(rounds, holdout, config):
    if config.evaluation_version == LEGACY_VERSION:
        from .research_data import make_features
        import numpy as np

        matrix, _ = make_features(rounds, config.threshold)
        preceding = matrix[holdout, 0]
        active = np.flatnonzero(np.isfinite(preceding))
        return active, np.exp(preceding[active].astype(float))

    from .research_data import released_history

    positions = {index: position for position, index in enumerate(holdout)}
    matches = [(positions[index], eligible[-1].multiplier)
               for index, (_, eligible) in enumerate(released_history(rounds)) if index in positions and eligible]
    return tuple(zip(*matches)) if matches else ((), ())


def authored_candidate(item, formula, coordinates, count, config):
    from .formula_builder import inspect

    row = archived_candidate(item)
    overrides = config.authored_parameters.get(formula_identity(item), {})
    active, inputs = coordinates
    if len(active) < 2:
        return dict(row, reason="Two or more holdout rounds need a causally available prior multiplier.")
    result = inspect(formula, inputs, parameters=overrides)
    predictions = [None] * count
    guards = [None] * count
    for position, point, guard in zip(active, result["values"], result["guarded"], strict=True):
        predictions[position] = point if point is not None and point >= 1 and not guard else None
        guards[position] = guard
    return dict(row, status="Evaluated", reason="Fixed declared coefficients. Input is the released prior multiplier.",
                expression=formula.expression, parameters=result["parameter_values"],
                parameter_sha256=state_digest(result["parameter_values"]),
                holdout={"point_estimates": predictions, "protection_flags": guards})


def references(result, rounds, threshold, check, *, research=None):
    split = split_indices(rounds)[0]
    holdout = [rounds[index] for index in split["holdout"]]
    expected_ids = [round_.identifier for round_ in holdout]
    output = []
    versioned = result["version"] in VERSIONED_EVALUATIONS
    temporal = result["version"] in WINDOW_EVALUATIONS
    clocks = None
    point_history = None
    level_history = None
    rolling_history = None
    fixed_lab_matrix = None
    preview_reference = None
    benchmark_matrix = None
    context_inputs = None
    calendar_matrix = None
    if versioned:
        from .discovery_archive import records
        from .registry_features import Prepared, check_fit, check_replay, replay_discovery

        class Cancellation:
            def is_set(self):
                check()
                return False

        if temporal:
            from .datasets import load_dataset
            from .registry_window import window_rows

            frozen = result["findings"]["evaluation_window"]
            manifest, _, announcements, announcement_receipts = load_dataset(research, frozen["dataset"], include_clocks=True,
                                                                             include_announcement_receipts=True)
            indices, rebuilt, clocks = window_rows(rounds, manifest, announcements, frozen["settings"],
                                                   cancel=Cancellation())
            prepared = Prepared(rounds, Cancellation(), holdout=indices)
            holdout = [rounds[index] for index in indices]
            expected_ids = [item.identifier for item in holdout]
        else:
            prepared = Prepared(rounds, Cancellation())
        discoveries = {item["key"]: item for item in records(research)}

    def reference(label, actual, expected):
        output.append({"method": METHOD, "check": label, "actual": actual, "reference": expected,
                       "absolute_tolerance": 1e-11, "passed": isclose(actual, expected, abs_tol=1e-11, rel_tol=1e-11)})

    if temporal:
        reference("Timestamp window independently rebuilt inside the locked holdout", int(
            rebuilt == frozen and set(prepared.holdout) <= set(split["holdout"]) and
            not set(prepared.holdout).intersection(split["train"])), 1)

    for kind, group in result["findings"]["comparisons"].items():
        check()
        observed = group["holdout_observations"]
        expected = [round_.multiplier if kind == "multiplier" else float(round_.multiplier >= threshold) for round_ in holdout]
        identity = [row["round_id"] for row in observed] == expected_ids and [row["actual"] for row in observed] == expected
        if versioned:
            identity &= [(row["session_id"], row["started"]) for row in observed] == [
                (row.session, utc_text(row.start)) for row in holdout]
        if clocks is not None:
            identity &= [(row["matched_utc"], row["matched_istanbul"], row["timestamp_type"])
                         for row in observed] == [(item["utc_timestamp"], item["istanbul_time"], item["timestamp_type"])
                                                   for item in clocks]
        reference(f"{kind} holdout identities and outcomes", int(identity), 1)
        earlier = [rounds[index] for key in ("train", "validation", "calibration") for index in split[key]]
        reference(f"{kind} chronological preparation", int(bool(holdout) and
                  all(row.available < holdout[0].start for row in earlier)), 1)
        scored = 0
        for row in group["candidates"]:
            predictions = row.get("holdout", {}).get("point_estimates")
            if predictions is None:
                continue
            good = len(predictions) == len(holdout) and all(value is None or (
                isfinite(value) and (kind != "probability" or 0 <= value <= 1)) for value in predictions)
            reference(f"{row['method']} archived predictions", int(good), 1)
            if versioned:
                contract = row.get("feature_contract", {}).get("version")
                if row["live_key"].startswith("discovery:"):
                    independent = replay_discovery(research, discoveries[row["live_key"]], row, prepared, reference=True)
                    exact, difference = check_replay(row, independent)
                elif temporal and contract == "registry-feature-contract-2":
                    from .registry_models import check_extended

                    exact, difference, fit_checks = check_extended(row, prepared, threshold)
                    output.extend(fit_checks)
                elif result["version"] in SEQUENCE_EVALUATIONS and contract == "registry-feature-contract-3":
                    from .registry_sequences import verify as verify_sequence

                    exact, difference, optimization = verify_sequence(row, prepared, threshold, check, cancel=Cancellation())
                    reference(f"{row['method']} optimizer evidence and transformed training inputs", int(optimization), 1)
                elif result["version"] in POINT_SEQUENCE_EVALUATIONS and contract == "registry-feature-contract-4":
                    from . import registry_point_sequences

                    if point_history is None:
                        point_history = registry_point_sequences.reference_history(rounds, check)
                    exact, difference, optimization = registry_point_sequences.verify(row, prepared, point_history, check)
                    reference(f"{row['method']} optimizer evidence and transformed training inputs", int(optimization), 1)
                elif result["version"] in CONDITIONAL_EVALUATIONS and contract == "registry-feature-contract-10":
                    from . import registry_conditionals, registry_point_sequences

                    if point_history is None:
                        point_history = registry_point_sequences.reference_history(rounds, check)
                    exact, difference, fitted_state = registry_conditionals.verify(row, prepared, point_history, check)
                    reference(f"{row['method']} frozen group state and training inputs", int(fitted_state), 1)
                elif ((result["version"] in MEDIAN_EVALUATIONS and contract == "registry-feature-contract-11")
                      or (result["version"] in TAIL_MEAN_EVALUATIONS and contract == "registry-feature-contract-12")
                      or (result["version"] in GEOMETRIC_BLOCK_EVALUATIONS and contract == "registry-feature-contract-13")
                      or (result["version"] in DAMPED_TREND_EVALUATIONS and contract == "registry-feature-contract-14")
                      or (result["version"] in DIRECT_EVALUATIONS and contract == "registry-feature-contract-15")):
                    from . import registry_rolling

                    if rolling_history is None:
                        rolling_history = registry_rolling.reference_history(rounds, check)
                    exact, difference, frozen_windows = registry_rolling.verify(row, prepared, rolling_history, check)
                    reference(f"{row['method']} frozen settings and released windows", int(frozen_windows), 1)
                elif result["version"] in FIXED_LAB_EVALUATIONS and contract == "registry-feature-contract-16":
                    from . import registry_lab_fixed

                    if fixed_lab_matrix is None:
                        fixed_lab_matrix = registry_lab_fixed.reference_matrix(rounds, check)
                    exact, difference, frozen_fit = registry_lab_fixed.verify(row, prepared, fixed_lab_matrix)
                    reference(f"{row['method']} frozen optimizer and fit state", int(frozen_fit), 1)
                elif result["version"] in RETROSPECTIVE_EVALUATIONS and contract == "registry-feature-contract-17":
                    import numpy as np
                    from . import registry_preview

                    if preview_reference is None:
                        preview_reference = np.array(list(registry_preview.preview_reference_rows(rounds, prepared.holdout, check)))
                    exact, difference, fixed_preview = registry_preview.verify(row, prepared, preview_reference)
                    reference(f"{row['method']} frozen preview settings", int(fixed_preview), 1)
                elif result["version"] in RETROSPECTIVE_EVALUATIONS and contract == "registry-feature-contract-18":
                    from . import registry_benchmark

                    if benchmark_matrix is None and registry_benchmark.required_groups(row["live_key"]):
                        benchmark_matrix = registry_benchmark.reference_design(rounds, threshold, check)
                    exact, difference, fitted = registry_benchmark.verify(row, prepared, threshold, benchmark_matrix)
                    reference(f"{row['method']} registered benchmark settings and partitions", int(fitted), 1)
                elif result["version"] in RETROSPECTIVE_EVALUATIONS and contract == "registry-feature-contract-19":
                    from . import registry_context

                    if context_inputs is None:
                        context_inputs = registry_context.design(prepared, announcement_receipts, check)
                    exact, difference, fitted = registry_context.verify(row, prepared, *context_inputs)
                    reference(f"{row['method']} frozen announcement inputs and fitted state", int(fitted), 1)
                elif result["version"] == TIME_VALIDATION_VERSION and contract == "registry-feature-contract-20":
                    from . import registry_benchmark, registry_time_validation

                    if benchmark_matrix is None:
                        benchmark_matrix = registry_benchmark.reference_design(rounds, threshold, check)
                    exact, difference, fitted = registry_time_validation.verify(row, prepared, threshold, benchmark_matrix)
                    reference(f"{row['method']} frozen time-comparison settings and inputs", int(fitted), 1)
                elif ((result["version"] in CALENDAR_EVALUATIONS and contract == "registry-feature-contract-5")
                      or (result["version"] in ADAPTIVE_BAYES_EVALUATIONS and contract == "registry-feature-contract-6")
                      or (result["version"] in AFFINE_CALENDAR_EVALUATIONS and contract == "registry-feature-contract-7")
                      or (result["version"] in CALENDAR_LEVEL_EVALUATIONS and contract == "registry-feature-contract-8")):
                    from . import registry_calendar

                    settings = result["findings"]["calendar_inputs"]
                    if calendar_matrix is None:
                        calendar_matrix = registry_calendar.reference_matrix(rounds, settings, check,
                            include_recent=result["version"] in ADAPTIVE_BAYES_EVALUATIONS,
                            include_affine=result["version"] in AFFINE_CALENDAR_EVALUATIONS)
                    exact, difference, verified = registry_calendar.verify(row, prepared, calendar_matrix, settings, check)
                    for label, passed in verified.items():
                        reference(f"{row['method']} {label}", int(passed), 1)
                elif result["version"] in CALENDAR_LEVEL_EVALUATIONS and contract == "registry-feature-contract-9":
                    from . import registry_level

                    if level_history is None:
                        level_history = registry_level.reference_history(rounds, check)
                    exact, difference, initialization = registry_level.verify(row, prepared, level_history, check)
                    reference(f"{row['method']} frozen initialization and fit state", int(initialization), 1)
                else:
                    exact, difference = check_fit(row, prepared, threshold)
                reference(f"{row['method']} independent numerical reconstruction", int(exact), 1)
                output[-1]["maximum_prediction_difference"] = difference
            paired = [(actual, estimate) for actual, estimate in zip(expected, predictions) if estimate is not None]
            scored += len(paired)
            metrics = row.get("holdout", {}).get("metrics", {})
            if paired and kind == "multiplier" and "mae" in metrics:
                reference(f"{row['method']} holdout MAE", sum(abs(a - b) for a, b in paired) / len(paired), metrics["mae"])
            elif paired and kind == "probability" and "brier" in metrics:
                reference(f"{row['method']} holdout Brier",
                          sum((a - min(1 - 1e-8, max(1e-8, b))) ** 2 for a, b in paired) / len(paired), metrics["brier"])
        if scored or not versioned:
            reference(f"{kind} contains scored results", int(scored > 0), 1)
    if versioned:
        reference("Causal inputs strictly precede round start", int(all(
            stamp is None or stamp < row.start for row, stamp in zip(rounds, prepared.receipts, strict=True))), 1)
        reference("At least one formula produced eligible estimates", int(any(
            value is not None for group in result["findings"]["comparisons"].values() for row in group["candidates"]
            for value in row.get("holdout", {}).get("point_estimates", ()))), 1)
    return output


def reproducibility_identity(result):
    if result["version"] in VERSIONED_EVALUATIONS:
        return result
    return {kind: {"observations": group["holdout_observations"],
                   "candidates": [{field: row.get(field) for field in (
                       "id", "live_key", "formula_version", "expression", "parameters", "holdout", "status")}
                                  for row in group["candidates"]]}
            for kind, group in result["findings"]["comparisons"].items()}


def reproduced_calculation(saved, repeated):
    if saved["version"] not in RETROSPECTIVE_EVALUATIONS or repeated["version"] != saved["version"]:
        return state_digest(reproducibility_identity(saved)) == state_digest(reproducibility_identity(repeated))

    from .registry_benchmark import CONTRACT, matches_refit
    from .registry_time_validation import CONTRACT as TIME_CONTRACT

    def separate(result):
        findings = result["findings"]
        comparisons = dict(findings["comparisons"])
        separated = []
        if probability := comparisons.get("probability"):
            candidates = []
            for row in probability["candidates"]:
                if row.get("feature_contract", {}).get("version") in (CONTRACT, TIME_CONTRACT):
                    separated.append(row)
                else:
                    candidates.append(row)
            comparisons["probability"] = dict(probability, candidates=candidates)
        return dict(result, findings=dict(findings, comparisons=comparisons)), separated

    stable_saved, benchmark_saved = separate(saved)
    stable_repeated, benchmark_repeated = separate(repeated)
    return state_digest(stable_saved) == state_digest(stable_repeated) and matches_refit(benchmark_saved, benchmark_repeated)


def matched(group, kind):
    from .point_tolerance import matched_replay

    if kind == "multiplier":
        return matched_replay(group)
    observations = group["holdout_observations"]
    estimates = {row["id"]: row["holdout"]["point_estimates"] for row in group["candidates"]
                 if "point_estimates" in row.get("holdout", {})}
    indices = tuple(index for index in range(len(observations))
                    if estimates and all(series[index] is not None for series in estimates.values()))
    return indices, estimates


def comparison(group, kind, unit, limit):
    from .point_tolerance import EPSILON, tolerance_distance, tolerance_settings

    tolerance_settings(unit, limit)
    observations = group["holdout_observations"]
    indices, estimates = matched(group, kind)
    profiles, findings = {}, []
    names = {row["id"]: row["method"] for row in group["candidates"]}
    for identifier, series in estimates.items():
        sample = []
        for index in indices:
            source = observations[index]
            actual, estimate = source["actual"], series[index]
            error = abs(actual - estimate)
            relative = error * 100 / abs(actual) if actual else None
            within = error <= tolerance_distance(actual, unit, limit) + EPSILON if actual or unit == "absolute" else None
            sample.append(dict(source, formula_id=identifier, formula=names[identifier], estimate=estimate,
                               absolute_error=error, relative_error_pct=relative, within_tolerance=within))
        evaluable = [row["within_tolerance"] for row in sample if row["within_tolerance"] is not None]
        profiles[identifier] = {"name": names[identifier], "matched_rows": len(sample),
                                "mean_absolute_error": sum(row["absolute_error"] for row in sample) / len(sample) if sample else None,
                                "within_tolerance": sum(evaluable), "tolerance_rows": len(evaluable)}
        findings.extend(sample)
    return {"domain": kind, "unit": unit, "limit": limit, "matched_rounds": len(indices),
            "profiles": profiles, "rows": findings}
