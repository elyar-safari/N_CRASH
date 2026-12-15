"""Offline structure discovery on frozen inputs, using the Formula Lab expression grammar."""

from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from importlib.util import find_spec
from itertools import combinations, combinations_with_replacement
from math import isfinite
from random import Random
from shutil import which
import sys
from time import monotonic

import numpy as np

from .calendar_features import GROUPS, VERSION as CALENDAR_VERSION, historical_matrix
from .formula_expression import BOUND, MAX_COMPLEXITY, complexity, evaluate, notation, structural_hash
from .formula_search import adapter_expressions
from .model_provenance import numeric_input_identity, state_digest
from .research_control import check_cancelled
from .temporal_ablation import MISSING_BETTING


METHOD = "automatic-discovery"
VERSION = "automatic-discovery-1"
FIXTURE_VERSION = "discovery-synthetic-1"
BACKENDS = ("Native", "gplearn", "PySR")
FIXTURES = {
    "linear": "Linear", "polynomial": "Polynomial", "nonlinear": "Nonlinear absolute value",
    "exponential": "Exponential", "logarithmic": "Logarithmic", "trigonometric": "Trigonometric",
    "multiple": "Multiple independent inputs", "constant": "Constant negative control",
    "random": "Independent random negative control", "missing": "Linear with missing inputs",
    "invalid": "Independent data with invalid log and square-root domains",
}
KNOWN = frozenset(FIXTURES) - {"constant", "random", "invalid"}
DOMAIN = "Finite IEEE 754 binary64 inputs. Native log and power require positive bases; sqrt requires nonnegative input. Guarded candidates are excluded."


@dataclass(frozen=True)
class Configuration:
    engine: str = "Native"
    fixture: str | None = "linear"
    groups: tuple = ("multipliers",)
    candidates: int = 180
    seconds: int = 30
    seed: int = 42
    tolerance: float = .2
    numerical_threads: int = 1

    def validate(self):
        if self.engine not in BACKENDS or (self.fixture is not None and self.fixture not in FIXTURES):
            raise ValueError("Choose a registered discovery backend and an immutable input.")
        if not isinstance(self.groups, (tuple, list)) or not self.groups or len(set(self.groups)) != len(self.groups):
            raise ValueError("Choose distinct historical feature groups.")
        if "betting" in self.groups:
            raise ValueError(MISSING_BETTING)
        if any(group not in GROUPS for group in self.groups):
            raise ValueError("Choose supported historical feature groups.")
        if type(self.seed) is not int or not 0 <= self.seed < 2**32 or self.numerical_threads != 1:
            raise ValueError("Use a 32-bit unsigned seed and one numerical thread.")
        if type(self.candidates) is not int or not 1 <= self.candidates <= 8000:
            raise ValueError("Choose a candidate evaluation budget between 1 and 8000.")
        if type(self.seconds) is not int or not 1 <= self.seconds <= 120:
            raise ValueError("Choose a time budget between 1 and 120 seconds.")
        if not isfinite(self.tolerance) or not 1e-12 <= self.tolerance <= 1e6:
            raise ValueError("Choose a finite absolute tolerance between 10⁻¹² and 10⁶.")


def backend_info(engine, *, synthetic=True, managed=None):
    frozen = bool(getattr(sys, "frozen", False))
    dependency = None
    if engine == "PySR" and (frozen or managed is not None):
        from .pysr_source import ERRORS, VERSIONS, load

        profile, error = load() if managed is None else managed
        if error:
            dependency = ERRORS[error]
        elif not profile:
            dependency = "Configure a local PySR source runtime for offline synthetic fixtures."
        elif not synthetic or sys.platform != "win32":
            dependency = "The isolated PySR source runtime requires a disposable synthetic fixture on Windows."
        return {"name": engine, "version": VERSIONS["pysr"] if profile else None,
                "available": dependency is None, "dependency_error": dependency, "managed_source": bool(profile),
                "initialization": "Startup checks pending", "domain": DOMAIN,
                "cancellation": "Windows Job Object terminates the process tree"}
    if engine == "Native":
        package = VERSION
    else:
        try:
            package = version(engine.lower())
        except PackageNotFoundError:
            package = None
        if not find_spec(engine.lower()):
            dependency = f"The local {engine} package is missing."
        elif engine == "PySR" and not which("julia"):
            dependency = "A local Julia executable is missing from PATH."
    return {"name": engine, "version": package, "available": dependency is None, "dependency_error": dependency,
            "initialization": "Not started", "domain": DOMAIN + (
                " gplearn uses documented protected sqrt, log and division." if engine == "gplearn" else ""),
            "cancellation": "Cooperative checkpoints" if engine == "Native" else "Local adapter process killed and reaped"}


def synthetic_fixture(name, seed):
    rng = np.random.default_rng(seed)
    x, z = rng.uniform(-2., 2., (2, 240))
    if name == "logarithmic":
        x = x + 2.5
    truth = {
        "linear": lambda: 2.5 * x - 3, "polynomial": lambda: .7 * x**3 - 2 * x**2 + .5 * x + 1,
        "nonlinear": lambda: 1.5 * np.abs(x) - 2, "exponential": lambda: .8 * np.exp(x) - 2,
        "logarithmic": lambda: 2.3 * np.log(x) + .2, "trigonometric": lambda: 3.2 * np.sin(x) - .5,
        "multiple": lambda: 1.1 * x - 2 * z + 1.25, "constant": lambda: np.full(len(x), -4.),
        "random": lambda: rng.normal(0., 1., len(x)), "missing": lambda: 2.5 * x - 3,
        "invalid": lambda: np.random.default_rng(np.random.SeedSequence([seed, 411])).normal(0., 1., len(x)),
    }[name]()
    if name == "missing":
        x[::9] = np.nan
    return (np.column_stack((x, z)), truth, ("x", "z")) if name in ("multiple", "random", "invalid") else (
        x.reshape(-1, 1), truth, ("x",))


def prepare(path, dataset, config, check):
    if dataset:
        from .datasets import load_dataset
        from .research_data import split_indices

        manifest, rounds = load_dataset(path, dataset)
        blocks, received = historical_matrix(rounds, check)
        # A feature without any history remains missing. Imputation is fitted on training rows only.
        columns = tuple(name for group in config.groups for name in GROUPS[group])
        design = np.column_stack([blocks[group] for group in config.groups])
        actual = np.asarray([row.multiplier for row in rounds], dtype=np.float64)
        positions, purged = split_indices(rounds)
        evaluation_indices = positions["holdout"]
        keys = [{"session": rounds[i].session, "round_id": rounds[i].identifier, "start_us": rounds[i].start,
                 "latest_prior_receipt_us": received[i]} for i in evaluation_indices]
        feature_version = CALENDAR_VERSION
    else:
        design, actual, columns = synthetic_fixture(config.fixture, config.seed)
        manifest = {"kind": "versioned synthetic formula fixture", "fixture": config.fixture, "seed": config.seed,
                    "count": len(actual), "fixture_version": FIXTURE_VERSION,
                    "fingerprint": state_digest([FIXTURE_VERSION, config.fixture, config.seed,
                                                numeric_input_identity(design), numeric_input_identity(actual)])}
        positions = {"train": range(132), "validation": range(132, 168), "calibration": range(168, 196),
                     "holdout": range(196, len(actual))}
        keys = [{"fixture_index": i} for i in positions["holdout"]]
        purged, feature_version = {}, FIXTURE_VERSION
    indices = [np.asarray(positions[part], dtype=np.int64) for part in ("train", "validation", "holdout")]
    missing = [[int(value) for value in (~np.isfinite(design[index])).sum(axis=0)] for index in indices]
    if dataset:
        from .formula_lab import imputation, impute

        fills = imputation(design[indices[0]])
        partitions = [(impute(design[index], fills), actual[index]) for index in indices]
    else:
        fills = None
        partitions = []
        for position, index in enumerate(indices):
            valid = np.isfinite(design[index]).all(axis=1) & np.isfinite(actual[index])
            partitions.append((design[index][valid], actual[index][valid]))
            if position == 2:
                keys = [key for key, keep in zip(keys, valid, strict=True) if keep]
    definitions = {
        "calendar": "Calendar coordinate at the current verified start in Europe/Istanbul.",
        "multipliers": "Same-clock or recent completed multiplier receipts strictly before the current round start.",
        "round": "Verified round ID or previous completed round timing available before the current start.",
    }
    input_definitions = ([{"name": column, "group": group, "definition": definitions[group], "type": "float64"}
                          for group in config.groups for column in GROUPS[group]] if dataset else
                         [{"name": name, "definition": "Versioned seeded synthetic independent coordinate.", "type": "float64"}
                          for name in columns])
    identity = {"feature_version": feature_version, "columns": list(columns), "input_definitions": input_definitions,
                "purged": purged,
                "calibration_used": False, "train_imputation": fills.tolist() if fills is not None else None,
                "missing_input_counts": missing, "partitions": {
                    name: {"rows": len(y), "design": numeric_input_identity(x), "response": numeric_input_identity(y)}
                    for name, (x, y) in zip(("train", "validation", "holdout"), partitions, strict=True)}}
    return manifest, columns, partitions, keys, identity


class SearchTimeout(Exception):
    pass


class Control:
    def __init__(self, seconds, callback, cancel):
        self.deadline = monotonic() + seconds
        self.callback, self.cancel = callback, cancel
        self.last = 0.

    def remaining(self):
        return self.deadline - monotonic()

    def publish(self, detail, *, force=False):
        check_cancelled(self.cancel)
        now = monotonic()
        if self.callback and (force or now - self.last >= .2):
            self.callback(0., detail=detail)
            self.last = now

    def check(self):
        self.publish(None)
        if self.remaining() <= 0.:
            raise SearchTimeout

    def progress(self, detail):
        self.publish(detail, force=True)


def native_bases(columns, seed):
    from .formula_expression import UNARY

    variables = [("var", name) for name in columns]
    yield from ((term,) for term in variables)
    for term in variables:
        yield from (((op, term),) for op in UNARY)
        square = ("mul", term, term)
        cube = ("mul", term, square)
        yield (square,)
        yield (cube,)
        yield (term, square)
        yield (term, square, cube)
    pairs = list(combinations(variables, 2))
    Random(seed).shuffle(pairs)
    yield from pairs
    for a, b in pairs:
        yield (("mul", a, b),)
        yield (a, b, ("mul", a, b))
        yield (("mul", ("sin", a), ("cos", b)),)
    for op in ("div", "min", "max", "pow"):
        pairing = combinations_with_replacement if op == "pow" else combinations
        for a, b in pairing(variables, 2):
            yield ((op, a, b),)


def basis_matrix(basis, design, columns):
    values = [evaluate(term, design, columns) for term in basis]
    if any(flags.any() for _, flags in values):
        raise ValueError("Expression requires domain protection on observed inputs.")
    return np.column_stack([np.ones(len(design)), *(value for value, _ in values)])


def fitted_tree(basis, coefficients):
    tree = ("const", float(coefficients[0]))
    for term, coefficient in zip(basis, coefficients[1:], strict=True):
        tree = ("add", tree, ("mul", ("const", float(coefficient)), term))
    if complexity(tree) > MAX_COMPLEXITY:
        raise ValueError("Fitted expression exceeds the complexity budget.")
    return tree


def candidate(basis, partitions, columns):
    train, validation = partitions[:2]
    features = basis_matrix(basis, train[0], columns)
    coefficients, _, rank, singular = np.linalg.lstsq(features, train[1], rcond=None)
    if rank != features.shape[1] or not np.isfinite(coefficients).all() or np.max(abs(coefficients)) > BOUND:
        raise ValueError("Fitting design is rank deficient or the coefficients exceed numerical bounds.")
    expression = fitted_tree(basis, coefficients)
    prediction, guarded = evaluate(expression, validation[0], columns)
    if guarded.any():
        raise ValueError("Expression requires domain protection on validation inputs.")
    return {"tree": expression, "expression": notation(expression), "identity": structural_hash(expression),
            "basis": [notation(term) for term in basis], "coefficients": coefficients.tolist(),
            "basis_trees": basis,
            "fit": {"schema": "discovery-affine-lstsq-1",
                    "inputs": {"design": numeric_input_identity(features), "response": numeric_input_identity(train[1])},
                    "settings": {"solver": "numpy.linalg.lstsq", "rcond": None,
                                 "effective_rcond": max(features.shape) * np.finfo(np.float64).eps},
                    "stop": "direct_full_rank_solution", "rank": int(rank), "singular_values": singular.tolist(),
                    "residual_sum_squares": float(np.square(features @ coefficients - train[1]).sum())},
            "complexity": complexity(expression), "validation_mae": float(np.mean(abs(validation[1] - prediction)))}


def score(item, holdout, baseline, config):
    from .formula_lab import compare_losses

    design, actual = holdout
    forecast, guarded = evaluate(item["tree"], design, item["columns"])
    errors = abs(actual - forecast)
    relative = [float(error / abs(y)) if abs(y) > 1e-12 else None for error, y in zip(errors, actual, strict=True)]
    losses = compare_losses(abs(actual - baseline) - errors, config.seed)
    item.update(estimates=forecast.tolist(), protection=guarded.tolist(), mae=float(errors.mean()),
                abs_error=errors.tolist(), relative_error=relative, tolerance_coverage=float(np.mean((~guarded) & (
                    errors <= config.tolerance))), paired_loss=losses,
                scientific_verdict="Unvalidated research candidate")


def execute(path, dataset, config, *, callback=None, cancel=None):
    from .research_statistics import adjusted_pvalues

    config.validate()
    control = Control(config.seconds, callback, cancel)
    managed = None
    if config.engine == "PySR":
        from .pysr_source import load

        configured = load()
        if any(configured) or getattr(sys, "frozen", False):
            managed = configured
    synthetic = dataset is None and config.fixture is not None
    backend = backend_info(config.engine, synthetic=synthetic, managed=managed)
    control.progress("Initializing the selected discovery backend")
    control.progress("Validating immutable data")
    manifest, columns, partitions, keys, inputs = prepare(path, dataset, config, lambda: control.publish(None))
    control.deadline = monotonic() + config.seconds
    backend.update(initialization="Ready" if config.engine == "Native" else "Not initialized", status="not_started")
    if synthetic and config.engine == "Native":
        backend["symbolic_reference"] = "ordinary-sympy-1"
    findings = {"backend": backend, "inputs": inputs, "candidates": [], "attempted": 0, "warnings": {},
                "observations": [dict(key, actual=float(actual)) for key, actual in zip(keys, partitions[-1][1], strict=True)]}

    def finish(status, reason):
        findings.update(status=status, reason=reason)
        control.progress("Saving discovery diagnostics and evidence")
        return {"dataset": manifest, "calculation": {"method": METHOD, "version": VERSION,
                "sample_size": manifest["count"], "findings": findings,
                "assumptions": "Structure and fit use only chronological development partitions. The locked holdout "
                               "is scored against the training median. The paired block test assumes exchangeable "
                               "block signs. Retrospective screening does not establish future performance."}}

    if not backend["available"]:
        backend.update(status="unavailable", initialization="Unavailable")
        return finish("failed", backend["dependency_error"])
    if min(len(y) for _, y in partitions) < 12:
        return finish("failed", "At least 12 eligible rows are required in each chronological partition.")
    train = partitions[0]
    if np.ptp(train[1]) <= 1e-12:
        backend["status"] = "constant_training_response"
        return finish("no_supported_relationship", "The training response is constant. The training median is the reference.")
    try:
        control.check()
        control.progress(f"Searching with {config.engine} · 0 expressions evaluated")
        if config.engine == "Native":
            backend["status"] = "search_running"
            structures = native_bases(columns, config.seed)
        else:
            if managed:
                from .pysr_source import search

                structures_out, reason = search(managed[0], *train, columns, config.seed, control, backend)
            else:
                structures_out, reason = adapter_expressions(*train, config, control, columns=columns,
                                                             receipt=backend, strict=True)
            if not structures_out:
                return finish("no_supported_relationship" if backend["status"] == "empty_candidates" else "failed", reason)
            backend["initialization"] = "Initialized"
            structures = ((tree,) for tree in structures_out)
        selected = []
        seen = set()
        for basis in structures:
            control.check()
            if findings["attempted"] >= config.candidates:
                break
            findings["attempted"] += 1
            try:
                item = candidate(basis, partitions, columns)
            except (ValueError, ArithmeticError, np.linalg.LinAlgError) as error:
                reason = str(error) if isinstance(error, ValueError) else type(error).__name__
                findings["warnings"][reason] = findings["warnings"].get(reason, 0) + 1
            else:
                if item["identity"] not in seen:
                    seen.add(item["identity"])
                    item["columns"] = list(columns)
                    selected.append(item)
            if findings["attempted"] % 40 == 0:
                control.progress(f"Searching with {config.engine} · {findings['attempted']} expressions evaluated")
        count = findings["attempted"]
        findings["stop"] = "candidate_budget" if count == config.candidates else "candidate_space_exhausted"
        if config.engine == "Native":
            backend["status"] = findings["stop"]
        control.progress(f"Evaluating · {count} expressions searched")
        baseline = findings["training_median"] = float(np.median(train[1]))
        top = sorted(selected, key=lambda item: (item["validation_mae"] + .0001 * item["complexity"],
                                                item["identity"]))[:3]
        for item in top:
            control.check()
            score(item, partitions[-1], baseline, config)
        control.check()
        corrected = adjusted_pvalues({item["identity"]: item["paired_loss"]["p"] for item in top})
        for item in top:
            loss = item["paired_loss"]
            loss["holm"] = corrected[item["identity"]]
            item["supported"] = bool(not any(item["protection"]) and loss["holm"] <= .05
                                     and loss["ci95"][0] > 0 and loss["gain_without_best_block"] > 0
                                     and min(loss["quarter_gains"]) > 0)
        findings["candidates"] = top
        if any(item["supported"] for item in top):
            return finish("completed", "A candidate passed the held-out improvement screen. Independent verification is available.")
        return finish("no_supported_relationship", "No candidate cleared the held-out improvement and domain checks.")
    except SearchTimeout:
        backend["status"] = "time_limit"
        return finish("failed", "The search exceeded its wall-clock budget. Increase the budget or select fewer features.")
