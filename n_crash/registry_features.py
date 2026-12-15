"""Versioned feature contracts for fitted and frozen Formula Registry studies."""

from dataclasses import asdict, dataclass
from math import fsum, isclose

import numpy as np
from scipy.special import expit

from .calendar_features import GROUPS, VERSION, historical_matrix
from .model_provenance import numeric_input_identity, state_digest
from .research_data import fingerprint, split_indices
from .registry_models import METHODS as EXTENDED_METHODS
from . import (registry_adaptive_bayes, registry_benchmark, registry_calendar, registry_conditionals, registry_context, registry_lab_fixed,
               registry_level, registry_point_sequences, registry_preview, registry_rolling, registry_sequences,
               registry_time_validation)


POINT = "model:Logarithmic regression"
PROBABILITY = "probability:logistic-regression"
GROUP_LABELS = {"multipliers": "Prior multipliers", "calendar": "Istanbul calendar", "round": "Round metadata"}
CONTRACT_VERSION = "registry-feature-contract-1"


@dataclass(frozen=True)
class Contract:
    engine: str
    domain: str
    minimum_training_rows: int
    preprocessing: str
    groups: tuple = tuple(GROUPS)
    feature_version: str = VERSION
    version: str = CONTRACT_VERSION

    def payload(self):
        return asdict(self)


CONTRACTS = {
    POINT: Contract("Formula Laboratory Ridge", "multiplier", 12, "Training medians then centered population standard deviation"),
    PROBABILITY: Contract("Benchmark logistic regression", "probability", 12, "Zero fill and training missing indicators then standardized"),
}
CONTRACTS.update({
    key: Contract(method.solver, method.domain, 12,
                  "Outcome-only training estimate" if method.univariate else
                  "Training medians and versioned basis" if method.domain == "multiplier" else
                  "Training zero fill and missing indicators; float32 tree traversal",
                  groups=() if method.univariate else tuple(GROUPS), version="registry-feature-contract-2")
    for key, method in EXTENDED_METHODS.items()
})
CONTRACTS.update({
    key: Contract(name, "multiplier" if key == registry_sequences.SWITCHING else "probability",
                  registry_sequences.SWITCHING_MIN_ROWS if key == registry_sequences.SWITCHING else 12,
                  "Released same-session log outcomes" if key == registry_sequences.SWITCHING else
                  "Causally released binary threshold outcomes" if key == registry_sequences.HMM_KEY else
                  "Train-only scaling, missing indicators and padded causal sequences",
                  groups=("multipliers",) if key == registry_sequences.SWITCHING else
                  () if key == registry_sequences.HMM_KEY else tuple(GROUPS), version=registry_sequences.CONTRACT_VERSION)
    for key, name in registry_sequences.MODELS.items()
})
CONTRACTS.update({
    key: Contract(f"Formula Laboratory {method.name}", "multiplier", 24,
                  "Released same-session outcome buckets" if method.kind == "hmm" else
                  "Released same-session log outcomes with conditional innovations",
                  groups=("multipliers",), version=registry_point_sequences.CONTRACT_VERSION)
    for key, method in registry_point_sequences.MODELS.items()
})
CONTRACTS.update({
    key: Contract(f"Formula Laboratory {method.name}", "multiplier", 12,
                  "Istanbul harmonics and earlier-date same-clock log outcomes with training median fill",
                  groups=registry_calendar.GROUPS, feature_version=registry_calendar.FEATURE_VERSION,
                  version=registry_calendar.CONTRACT_VERSION)
    for key, method in registry_calendar.MODELS.items()
})
CONTRACTS[registry_adaptive_bayes.KEY] = Contract(
    f"Formula Laboratory {registry_adaptive_bayes.METHOD.name}", "multiplier", 12,
    "Earlier-date Istanbul clock and recent same-session history with training median fill and scaling",
    groups=registry_calendar.GROUPS, feature_version=registry_calendar.FEATURE_VERSION,
    version=registry_adaptive_bayes.CONTRACT_VERSION)
CONTRACTS.update({
    key: Contract(f"Formula Laboratory {method.name}", "multiplier", 12,
                  "Fixed Istanbul clock harmonics" if key == registry_calendar.HARMONIC else
                  "Istanbul calendar, earlier-date same-clock aggregates and released recent history",
                  groups=registry_calendar.model_groups(key), feature_version=registry_calendar.FEATURE_VERSION,
                  version=registry_calendar.AFFINE_CONTRACT_VERSION)
    for key, method in registry_calendar.AFFINE_MODELS.items()
})
CONTRACTS[registry_calendar.POLYNOMIAL] = Contract(
    "Formula Laboratory Calendar polynomial", "multiplier", 12,
    "Istanbul civil time with training median fill and squared and cubed clock fraction",
    groups=("calendar",), feature_version=registry_calendar.FEATURE_VERSION,
    version=registry_calendar.POLYNOMIAL_CONTRACT_VERSION)
CONTRACTS[registry_level.KEY] = Contract(
    "Formula Laboratory Rolling state-space level", "multiplier", 12,
    "Trailing released same-session log multipliers with missing updates skipped",
    groups=registry_level.GROUPS, feature_version=registry_level.FEATURE_VERSION, version=registry_level.CONTRACT_VERSION)
CONTRACTS.update({
    key: Contract(f"Formula Laboratory {method.name}", "multiplier", 8 if method.kind == "markov" else 1,
                  "Previous released same-session outcome bucket" if method.kind == "markov" else
                  "Trailing same-session streak below the fixed multiplier cutoff",
                  groups=registry_conditionals.GROUPS, feature_version=registry_conditionals.FEATURE_VERSION,
                  version=registry_conditionals.CONTRACT_VERSION)
    for key, method in registry_conditionals.MODELS.items()
})
CONTRACTS.update({
    key: Contract(f"Formula Laboratory {method.name}", "multiplier", 0,
                  "Fixed window of released same-session multipliers with no learned parameters",
                  groups=registry_rolling.GROUPS, feature_version=registry_rolling.CONTRACT_VERSIONS[key][1],
                  version=registry_rolling.CONTRACT_VERSIONS[key][0])
    for key, method in registry_rolling.MODELS.items()
})
CONTRACTS.update({
    key: Contract(f"Formula Laboratory {method.name}", "multiplier", 12,
                  "Original registered coordinates with training-only median fill" if method.features else
                  "Outcome-only maximum likelihood with fixed shift",
                  groups=registry_lab_fixed.required_groups(key), feature_version=registry_lab_fixed.FEATURES,
                  version=registry_lab_fixed.CONTRACT)
    for key, method in registry_lab_fixed.METHODS.items()
})
CONTRACTS.update({key: Contract("Original desktop historical preview", "multiplier", 0,
                                "Bounded released history and registered Istanbul clock policy",
                                groups=registry_preview.required_groups(key), feature_version=registry_preview.FEATURES,
                                version=registry_preview.CONTRACT)
                  for key in registry_preview.QUICK_KEYS})
CONTRACTS.update({key: Contract(f"Benchmark {name}", "probability", 12,
                                "Registered benchmark features and chronological validation and calibration partitions",
                                groups=registry_benchmark.required_groups(key), feature_version=registry_benchmark.FEATURE_VERSION,
                                version=registry_benchmark.CONTRACT)
                  for key, name in registry_benchmark.MODELS.items()})
CONTRACTS.update({key: Contract(f"Announcement {entry[2]}", "multiplier", registry_context.MIN_CONTEXT_ROUNDS,
                                "Only verified pre-start OnStage receipts frozen in the dataset",
                                groups=registry_context.required_groups(key), feature_version=registry_context.FEATURES,
                                version=registry_context.CONTRACT)
                  for key, entry in registry_context.MODELS.items()})
CONTRACTS.update({key: Contract(f"Time comparison {name}", "probability", 40,
                                "Original time-ablation features and chronological estimator and ensemble partitions",
                                groups=registry_time_validation.required_groups(key), feature_version=registry_time_validation.FEATURE_VERSION,
                                version=registry_time_validation.CONTRACT)
                  for key, name in registry_time_validation.MODELS.items()})


def describe(item):
    profile = CONTRACTS.get(item["key"])
    if profile:
        result = profile.payload()
        if method := EXTENDED_METHODS.get(item["key"]):
            result.update(objective=method.objective, required_groups=["multipliers"] if method.needs_prior else [],
                          configurable_covariates=not method.univariate)
        elif item["key"] in registry_sequences.MODELS:
            key = item["key"]
            result.update(objective=registry_sequences.OBJECTIVES.get(key, registry_sequences.NEURAL_OBJECTIVE),
                          required_groups=["multipliers"] if key == registry_sequences.SWITCHING else [],
                          configurable_covariates=key not in (registry_sequences.SWITCHING, registry_sequences.HMM_KEY))
        elif method := registry_point_sequences.MODELS.get(item["key"]):
            result.update(objective=registry_point_sequences.OBJECTIVES[method.kind],
                          required_groups=["multipliers"], configurable_covariates=False)
        elif method := registry_conditionals.MODELS.get(item["key"]):
            result.update(objective=registry_conditionals.OBJECTIVES[method.kind], required_groups=list(profile.groups),
                          coordinates=[f"Last {registry_conditionals.history_width(method)} released same-session log outcomes"],
                          configurable_covariates=False)
        elif item["key"] in registry_rolling.MODELS:
            key = item["key"]
            result.update(objective=registry_rolling.OBJECTIVES[key], required_groups=list(profile.groups),
                          fixed_settings=registry_rolling.settings(key), configurable_covariates=False)
        elif item["key"] in registry_lab_fixed.METHODS:
            key = item["key"]
            result.update(objective=registry_lab_fixed.objective(key), required_groups=list(profile.groups),
                          coordinates=list(registry_lab_fixed.METHODS[key].features), configurable_covariates=False)
        elif item["key"] in registry_preview.QUICK_KEYS:
            key = item["key"]
            result.update(required_groups=list(profile.groups), fixed_settings=registry_preview.settings(key),
                          configurable_covariates=False)
        elif item["key"] in registry_benchmark.MODELS:
            result.update(required_groups=list(profile.groups), configurable_covariates=False,
                          coordinates=list(registry_benchmark.FEATURES) if profile.groups else ["training threshold outcomes"])
        elif item["key"] in registry_context.MODELS:
            columns = registry_context.MODELS[item["key"]][1]
            result.update(required_groups=list(profile.groups), configurable_covariates=False,
                          coordinates=list(registry_context.CONTEXT_FEATURES[columns]))
        elif item["key"] in registry_time_validation.MODELS:
            result.update(required_groups=list(profile.groups), configurable_covariates=False,
                          coordinates=list(registry_time_validation.coordinates(item["key"]) or item["features"]))
        elif method := registry_calendar.METHODS.get(item["key"]):
            result.update(objective=registry_calendar.OBJECTIVES[method.kind],
                          required_groups=list(profile.groups), coordinates=list(method.features),
                          configurable_covariates=False)
        elif item["key"] == registry_level.KEY:
            result.update(objective=registry_level.OBJECTIVE, required_groups=list(profile.groups),
                          coordinates=["Trailing same-session log multiplier window"], configurable_covariates=False)
        return result
    if item["key"].startswith("discovery:"):
        return {"engine": "Archived symbolic program", "domain": "multiplier", "version": CONTRACT_VERSION,
                "feature_version": item.get("reevaluation", {}).get("feature_version"),
                "groups": item.get("reevaluation", {}).get("groups", ()), "preprocessing": "Original frozen imputation"}
    return None


def incompatibility(item, groups, *, sequences=False, point_sequences=False, calendar=False, adaptive_bayes=False,
                    affine_calendar=False, calendar_level=False, conditionals=False, medians=False, tail_means=False,
                    geometric_block=False, damped_trend=False, direct=False, fixed_lab=False, retrospective=False,
                    time_validation=False):
    if item["key"].startswith("discovery:"):
        frozen = item.get("reevaluation", {})
        if not frozen.get("available"):
            return frozen.get("reason") or "The saved program has no compatible historical feature contract."
        if groups and tuple(groups) != tuple(frozen["groups"]):
            return "A discovered expression requires its original ordered feature groups."
        return None
    if item["key"] in EXTENDED_METHODS:
        from .registry_models import reason

        return reason(item["key"], groups)
    if sequences and item["key"] in registry_sequences.MODELS:
        return registry_sequences.incompatibility(item["key"], groups)
    if point_sequences and item["key"] in registry_point_sequences.MODELS:
        return registry_point_sequences.incompatibility(groups)
    if conditionals and item["key"] in registry_conditionals.MODELS:
        return registry_conditionals.incompatibility(groups)
    if ((medians and item["key"] in registry_rolling.MEDIAN_MODELS)
            or (tail_means and item["key"] in registry_rolling.TAIL_MEAN_MODELS)
            or (geometric_block and item["key"] in registry_rolling.GEOMETRIC_BLOCK_MODELS)
            or (damped_trend and item["key"] == registry_rolling.DAMPED_TREND)
            or (direct and item["key"] in registry_rolling.DIRECT_OPERATIONS)):
        return registry_rolling.incompatibility(item["key"], groups)
    if fixed_lab and item["key"] in registry_lab_fixed.METHODS:
        return registry_lab_fixed.incompatibility(item["key"], groups)
    if retrospective and item["key"] in registry_preview.QUICK_KEYS:
        return registry_preview.incompatibility(item["key"], groups)
    if retrospective and item["key"] in registry_benchmark.MODELS:
        return registry_benchmark.incompatibility(item["key"], groups)
    if item["key"] in registry_context.MODELS:
        return (registry_context.incompatibility(item["key"], groups) if retrospective else
                "This registered version requires frozen announcement inputs.")
    if item["key"] in registry_time_validation.MODELS:
        return (registry_time_validation.incompatibility(item["key"], groups) if time_validation else
                "This registered time comparison requires Registry evaluation version 19.")
    if calendar and item["key"] in registry_calendar.MODELS:
        return registry_calendar.incompatibility(groups)
    if adaptive_bayes and item["key"] == registry_adaptive_bayes.KEY:
        return registry_calendar.incompatibility(groups)
    if affine_calendar and item["key"] in registry_calendar.AFFINE_MODELS:
        return registry_calendar.incompatibility(groups, key=item["key"])
    if calendar_level and item["key"] == registry_calendar.POLYNOMIAL:
        return registry_calendar.incompatibility(groups, key=item["key"])
    if calendar_level and item["key"] == registry_level.KEY:
        return registry_level.incompatibility(groups)
    if groups and (item["key"] not in CONTRACTS or item["key"] in registry_sequences.MODELS
                   or item["key"] in registry_point_sequences.METHODS or item["key"] in registry_calendar.METHODS
                   or item["key"] == registry_level.KEY or item["key"] in registry_rolling.MODELS
                   or item["key"] in registry_lab_fixed.METHODS or item["key"] in registry_preview.QUICK_KEYS
                   or item["key"] in registry_benchmark.MODELS):
        return "This registered version supports its original fixed input contract only."
    return None


class Prepared:
    def __init__(self, rounds, check, *, holdout=None):
        from .research_control import check_cancelled

        self.rounds = rounds
        self.blocks, self.receipts = historical_matrix(rounds, lambda: check_cancelled(check))
        self.splits, self.purged = split_indices(rounds)
        self.target = np.asarray([row.multiplier for row in rounds], dtype=np.float64)
        self.train = self.splits["train"]
        self.holdout = self.splits["holdout"] if holdout is None else list(holdout)

    def design(self, groups):
        return (np.column_stack([self.blocks[group] for group in groups]) if groups else
                np.empty((len(self.rounds), 0), dtype=np.float64)), tuple(
            name for group in groups for name in GROUPS[group])

    def identity(self, groups, matrix):
        return {"feature_version": VERSION, "feature_groups": list(groups),
                "train": numeric_input_identity(matrix[self.train]), "holdout": numeric_input_identity(matrix[self.holdout]),
                "training_sha256": fingerprint(self.rounds[i] for i in self.train),
                "holdout_sha256": fingerprint(self.rounds[i] for i in self.holdout),
                "release_sha256": state_digest(self.receipts),
                "missing": {kind: np.isnan(matrix[indices]).sum(axis=0).tolist() for kind, indices in self.splits.items()}}


def fit(item, row, prepared, groups, threshold):
    from .formula_lab import imputation, impute
    from .formula_library import linear_formula
    from .research_models import fit_predict, logistic, quality

    profile = CONTRACTS[item["key"]]
    train, holdout, target = prepared.train, prepared.holdout, prepared.target
    if len(train) < profile.minimum_training_rows or len(holdout) < 2:
        return dict(row, reason="The frozen cohort has too few eligible training or holdout observations.")
    matrix, names = prepared.design(groups)
    raw_inputs = prepared.identity(groups, matrix)
    if profile.domain == "multiplier":
        medians = imputation(matrix[train])
        fit_matrix = impute(matrix[train], medians)
        fitted = linear_formula(fit_matrix, target[train], list(names), "ridge")
        predicted, flags = fitted.predict(impute(matrix[holdout], medians), None)
        points = np.maximum(1., predicted)
        metrics = {"mae": float(np.mean(abs(target[holdout] - points))), "rounds": len(holdout)}
        row.update(expression=fitted.expression, parameters=fitted.parameters, convergence=fitted.convergence)
        raw_inputs["train_imputation"] = medians.tolist()
    else:
        label = target >= threshold
        if np.unique(label[train]).size < 2:
            return dict(row, reason="Logistic regression requires both threshold outcome classes in training.")
        state = {}
        points = fit_predict(logistic, matrix, label, train, holdout, receipt=state)
        flags = np.zeros(len(holdout), dtype=bool)
        metrics = dict(quality(label[holdout], points), rounds=len(holdout))
        row.update(expression="Logistic function of the archived standardized features and missing indicators.",
                   parameters=state, convergence={"optimization": state["logisticregression"]["optimization"]})
        raw_inputs["training_response"] = numeric_input_identity(label[train].astype(np.uint8))
    row.update(status="Evaluated", reason="Fit uses chronological development training rows and scores the locked holdout.",
               feature_groups=list(groups), feature_contract=asdict(profile), training_inputs=raw_inputs,
               parameter_sha256=state_digest(row["parameters"]), holdout={
                   "point_estimates": points.tolist(), "protection_flags": flags.tolist(), "metrics": metrics})
    return row


def replay_discovery(path, source, row, prepared, *, reference=False):
    from .datasets import load_dataset
    from .discovery_archive import scalar_value
    from .formula_expression import archived_symbolic_tree, evaluate, structural_hash
    from .formula_lab import impute

    dataset = source["dataset"]
    _, origin = load_dataset(path, dataset["id"])
    groups = source["configuration"]["groups"]
    original_keys = {(item.session, item.identifier) for item in origin}
    if (any((item.session, item.identifier) in original_keys for item in prepared.rounds)
            or not prepared.holdout or max(item.available for item in origin) >= prepared.rounds[prepared.holdout[0]].start):
        return dict(row, reason="Choose a nonoverlapping frozen development dataset with a holdout after the original archive.")
    matrix, names = prepared.design(groups)
    candidate = source["candidate"]
    if (source["training_scope"]["feature_version"] != VERSION or tuple(candidate["columns"]) != names):
        return dict(row, reason="The archived program has an incompatible feature version or coordinate order.")
    tree = archived_symbolic_tree(candidate["tree"], names)
    if structural_hash(tree) != source["identity"]:
        raise ValueError("The archived expression failed its structural identity check.")
    design = impute(matrix[prepared.holdout], source["training_scope"]["train_imputation"])
    if reference:
        values = [scalar_value(tree, dict(zip(names, map(float, values), strict=True))) for values in design]
    else:
        values = zip(*evaluate(tree, design, names), strict=True)
    points, guarded = [], []
    for value, flag in values:
        points.append(float(value) if not flag and value >= 1. else None)
        guarded.append(bool(flag))
    return dict(row, status="Evaluated", reason="Original coefficients and imputation applied without refitting.",
                expression=candidate["expression"], parameters={"coefficients": candidate["coefficients"],
                "program": candidate["tree"], "imputation": source["training_scope"]["train_imputation"]},
                parameter_sha256=source["identity"], feature_groups=list(groups), feature_contract={
                    "version": CONTRACT_VERSION, "feature_version": VERSION, "domain": source["domain"]},
                source_result_sha256=source["result_sha256"], scoring_design=numeric_input_identity(design),
                holdout={"point_estimates": points, "protection_flags": guarded})


def check_fit(row, prepared, threshold):
    from .formula_lab import imputation, impute
    from .formula_library import TINY

    groups = row["feature_groups"]
    matrix, _ = prepared.design(groups)
    train, holdout, target = prepared.train, prepared.holdout, prepared.target
    actual = np.asarray(row["holdout"]["point_estimates"])
    state = row["parameters"]
    evidence = prepared.identity(groups, matrix)
    if row["live_key"] == POINT:
        medians = imputation(matrix[train])
        design = impute(matrix[train], medians)
        center, scale = design.mean(axis=0), design.std(axis=0)
        scale[scale < TINY] = 1.
        training = (design - center) / scale
        response = target[train] - target[train].mean()
        coefficients = np.linalg.solve(training.T @ training + np.eye(len(scale)), training.T @ response)
        expected = np.maximum(1., target[train].mean() +
                              ((impute(matrix[holdout], medians) - center) / scale) @ coefficients)
        evidence["train_imputation"] = medians.tolist()
    else:
        imputer = state["simpleimputer"]
        scoring = matrix[holdout]
        missing = np.isnan(scoring)
        design = np.column_stack((np.where(missing, imputer["fill"], scoring),
                                  missing[:, imputer["missing_indicators"]]))
        scale = state["standardscaler"]
        model = state["logisticregression"]
        normalized = (design - scale["mean"]) / scale["scale"]
        weights, = model["coefficients"]
        expected = expit([fsum(x * beta for x, beta in zip(values, weights, strict=True)) + model["intercept"][0]
                          for values in normalized])
        evidence["training_response"] = numeric_input_identity((target[train] >= threshold).astype(np.uint8))
    error = float(max(abs(actual - expected)))
    return bool(np.allclose(actual, expected, atol=1e-9, rtol=1e-9) and evidence == row["training_inputs"]), error


def check_replay(archived, independent):
    old, new = archived["holdout"], independent["holdout"]
    if old["protection_flags"] != new["protection_flags"] or archived["scoring_design"] != independent["scoring_design"]:
        return False, 1.
    differences = []
    for a, b in zip(old["point_estimates"], new["point_estimates"], strict=True):
        if a is None or b is None:
            if a is not b:
                return False, 1.
        else:
            if not isclose(a, b, abs_tol=1e-9, rel_tol=1e-9):
                return False, abs(a - b)
            differences.append(abs(a - b))
    return True, max(differences, default=0.)
