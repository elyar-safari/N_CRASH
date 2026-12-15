from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import sympy

from n_crash.formula_expression import evaluate, parse
from n_crash.formula_lab import Configuration, Control
from n_crash.formula_library import affine_fit
from n_crash.formula_search import adapter_expressions
from n_crash.model_provenance import numeric_input_identity, software_identity, state_digest


base = Path("build/v4-engineering-next-20261203/pysr-evidence")
rng = np.random.default_rng(57)
matrix = rng.uniform(-1.5, 1.5, (100, 2))
target = 2.5 + np.cos(matrix[:, 0]) + .02 * matrix[:, 1]
columns = ("x", "z")
configuration = Configuration(engine="PySR", optimizer="Grid", seconds=180, candidates=40, seed=42)
source_identity = numeric_input_identity(matrix)
response_identity = numeric_input_identity(target)
depot = Path("build/windows-final/julia-project/Manifest.toml")
lock_before = sha256(depot.read_bytes()).hexdigest()
variables = sympy.symbols("x z")
baseline_mae = float(np.mean(np.abs(target[75:] - np.mean(target[:75]))))
results = []
for attempt in range(2):
    worker = {}
    start = perf_counter()
    trees, status = adapter_expressions(matrix[:75], target[:75], configuration, Control(configuration.seconds),
                                         columns=columns, receipt=worker)
    assert trees and status.startswith("PySR"), (status, worker)
    compared = []
    for expression in worker["worker"]["expressions"]:
        try:
            tree = parse(expression, columns)
        except ValueError:
            continue
        direct, guarded = evaluate(tree, matrix[75:], columns)
        independent = sympy.lambdify(variables, sympy.sympify(expression), "numpy")(*matrix[75:].T)
        fitted, train_guards = evaluate(tree, matrix[:75], columns)
        if guarded.any() or train_guards.any() or not np.isfinite(independent).all():
            continue
        intercept, slope = affine_fit(fitted, target[:75])
        mae = float(np.mean(np.abs(intercept+slope*direct-target[75:])))
        compared.append({"expression": expression, "mae": mae,
                         "independent_max_abs_delta": float(np.max(np.abs(direct-independent)))})
    assert compared and max(row["independent_max_abs_delta"] for row in compared) < 1e-7
    best = min(compared, key=lambda row: row["mae"])
    assert best["mae"] <= baseline_mae * .2, (best, baseline_mae)
    results.append({"status": status, "seconds": perf_counter()-start, "worker": worker,
                    "recovered": compared, "best": best})
    print(attempt+1, best, flush=True)
assert results[0]["worker"]["worker"]["expressions"] == results[1]["worker"]["worker"]["expressions"]
assert results[0]["recovered"] == results[1]["recovered"]
assert source_identity == numeric_input_identity(matrix) and response_identity == numeric_input_identity(target)
assert lock_before == sha256(depot.read_bytes()).hexdigest()
receipt = {"build": software_identity(), "scope": "Optional offline Julia/PySR on the original sealed synthetic-input fixture",
           "input": source_identity, "target": response_identity, "manifest_sha256": lock_before,
           "same_seeded_equations_and_holdout_metrics": True, "baseline_mae": baseline_mae,
           "candidate_heldout_count": 25, "solver_calls": results,
           "release_runtime_dependency_added": False, "source_fixture_unchanged": True}
(base / "receipt.json").write_text(json.dumps(receipt, indent=2)+"\n", encoding="utf-8")
