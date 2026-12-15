"""Search a protected expression space using only inner training folds."""

from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
import json
import os
from pathlib import Path
from random import Random
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

import numpy as np
from scipy.optimize import differential_evolution

from .formula_expression import BINARY, UNARY, complexity, equivalence_key, evaluate, parse
from .formula_library import COLUMNS, affine_fit
from .model_provenance import numeric_input_identity, state_digest
from .optimizer_evidence import receipt as optimizer_receipt

OPTIMIZERS = ("Genetic programming", "Evolutionary symbolic", "Bayesian", "Differential evolution",
              "Random", "Grid", "Optuna")
ENGINES = ("Auto (PySR preferred)", "Native", "PySR", "gplearn")


def ranked_expressions(folds, config, control, external=(), *, columns=COLUMNS, receipt=None):
    rng = Random(config.seed)
    terms = [("var", name) for name in columns]
    seeds = list(dict.fromkeys([*terms, *external]))
    operations = [(op, term) for term in terms for op in UNARY]
    pairs = [(op, terms[i], terms[j]) for i in range(len(terms)) for j in range(i, len(terms)) for op in BINARY]
    bank = [*seeds, *operations, *pairs]
    pending = max(0, config.candidates - len(seeds))
    rng.shuffle(operations)
    population = {}
    canonical_scores = {}
    attempts = 0
    trials = []
    optimizer_state = {}

    def score(tree):
        try:
            errors = []
            fitted = []
            for x_train, y_train, x_score, y_score in folds:
                values, guarded = evaluate(tree, x_train, columns)
                future, future_guarded = evaluate(tree, x_score, columns)
                if guarded.mean() > .01 or future_guarded.mean() > .01:
                    return float("inf"), fitted
                bias, slope = affine_fit(values, y_train)
                forecast = np.maximum(1., bias + slope * future)
                errors.extend(np.abs(y_score - forecast))
                if receipt is not None:
                    fitted.append({"intercept": bias, "slope": slope,
                                   "mae": float(np.mean(np.abs(y_score - forecast)))})
            return float(np.mean(errors)) + .001 * complexity(tree), fitted
        except (FloatingPointError, ValueError):
            return float("inf"), []

    def batch(trees):
        nonlocal attempts
        control.check()
        trees = list(dict.fromkeys(tree for tree in trees if tree not in population))
        trees = trees[:config.candidates - attempts]
        for offset in range(0, len(trees), max(1, config.workers * 2)):
            control.check()
            local = trees[offset:offset + config.workers * 2]
            for tree, (value, fitted) in zip(local, pool.map(score, local), strict=True):
                key = equivalence_key(tree)
                if receipt is not None:
                    trials.append({"tree": tree, "objective": value if np.isfinite(value) else None,
                                   "fold_fits": fitted, "distinct": key not in canonical_scores})
                if key in canonical_scores:
                    continue
                population[tree] = value
                canonical_scores[key] = value
            attempts += len(local)
            control.progress(f"Searching expressions · {attempts}/{config.candidates}")

    def objective(index):
        control.check()
        tree = bank[min(len(bank) - 1, max(0, int(round(index))))]
        batch([tree])
        value = canonical_scores.get(equivalence_key(tree), float("inf"))
        return value if np.isfinite(value) else 1e15

    terminal = False
    try:
        with ThreadPoolExecutor(max_workers=config.workers) as pool:
            batch(seeds)
            if config.optimizer == "Grid":
                batch(bank)
            elif config.optimizer == "Random":
                remaining = [*operations, *pairs]
                rng.shuffle(remaining)
                batch(remaining)
            elif config.optimizer == "Differential evolution":
                if pending:
                    result = differential_evolution(lambda point: objective(point[0]), [(0, len(bank) - 1)],
                                                    seed=config.seed, maxiter=max(1, pending // 5), popsize=5, polish=False,
                                                    callback=lambda *_: attempts >= config.candidates)
                    optimizer_state.update(iterations=result.nit, calls=result.nfev, success=bool(result.success),
                                           message=str(result.message), best_point=result.x.tolist(), objective=float(result.fun))
            elif config.optimizer in ("Bayesian", "Optuna") and find_spec("optuna"):
                import optuna

                sampler = (optuna.samplers.TPESampler(seed=config.seed, n_startup_trials=8)
                           if config.optimizer == "Bayesian" else optuna.samplers.RandomSampler(seed=config.seed))
                study = optuna.create_study(sampler=sampler, direction="minimize")
                for _ in range(pending):
                    trial = study.ask()
                    study.tell(trial, objective(trial.suggest_int("expression_index", 0, len(bank) - 1)))
                optimizer_state["proposals"] = [{"number": row.number, "parameters": row.params, "objective": row.value}
                                                 for row in study.trials]
            elif config.optimizer in ("Bayesian", "Optuna"):
                raise ValueError("This optimizer requires the optional Optuna dependency.")
            else:
                batch(operations[:max(4, min(pending // 4, 24))])
                generation = 0
                while attempts < config.candidates and generation < config.candidates:
                    generation += 1
                    elite = sorted(population, key=lambda tree: (population[tree], complexity(tree)))[:12]
                    generated = []
                    for _ in range(max(8, config.workers * 2)):
                        if config.optimizer == "Genetic programming":
                            contenders = rng.choices(list(population), k=5)
                            parent = min(contenders, key=population.get)
                            other = rng.choice(elite + terms)
                            child = (rng.choice(tuple(BINARY)), parent, other)
                        else:
                            parent = rng.choice(elite)
                            child = ((rng.choice(tuple(UNARY)), parent) if rng.random() < .5 else
                                     (rng.choice(tuple(BINARY)), parent, rng.choice(terms)))
                        if complexity(child) <= 16:
                            generated.append(child)
                    batch([*generated, rng.choice(operations)])
                optimizer_state["generations"] = generation
        terminal = True
    finally:
        if receipt is not None:
            status = "interrupted"
            if terminal:
                if attempts >= config.candidates:
                    status = "candidate_limit"
                elif config.optimizer in ("Grid", "Random"):
                    status = "candidate_space_exhausted"
                elif config.optimizer in ("Optuna", "Bayesian"):
                    status = "proposal_budget_completed"
                elif config.optimizer == "Differential evolution":
                    status = "backend_terminated" if pending else "initial_candidates_complete"
                else:
                    status = "generation_limit"
            settings = {"optimizer": config.optimizer, "seed": config.seed, "candidate_limit": config.candidates,
                        "finalist_limit": config.finalists, "workers": config.workers, "configured_seconds": config.seconds,
                        "proposal_budget": pending, "column_count": len(columns),
                        "fold_sizes": [[len(left), len(right)] for left, _, right, _ in folds],
                        "fold_inputs": [{"training_design": numeric_input_identity(x_train),
                                         "training_target": numeric_input_identity(y_train),
                                         "scoring_design": numeric_input_identity(x_score),
                                         "scoring_target": numeric_input_identity(y_score)}
                                        for x_train, y_train, x_score, y_score in folds]}
            if config.optimizer == "Differential evolution":
                settings.update(popsize=5, maxiter=max(1, pending // 5), polish=False, bounds=[0, len(bank) - 1])
            elif config.optimizer in ("Bayesian", "Optuna"):
                settings.update(sampler="TPE" if config.optimizer == "Bayesian" else "random", direction="minimize")
                if config.optimizer == "Bayesian":
                    settings["startup_trials"] = 8
            receipt.update(seed=config.seed, optimizer=config.optimizer, candidate_limit=config.candidates,
                           finalist_limit=config.finalists, workers=config.workers, input_columns=list(columns),
                           objective="Mean absolute error plus .001 times expression complexity", trials=trials,
                           optimizer_result=optimizer_state,
                           optimization=optimizer_receipt("symbolic_search", settings, {
                               "status": status, "attempted": attempts, "trials_sha256": state_digest(trials),
                               "objective_history_available": bool(trials)}))
    ordered = sorted(((value, complexity(tree), tree) for tree, value in population.items() if np.isfinite(value)),
                     key=lambda item: (item[0], item[1], repr(item[2])))
    return [tree for _, _, tree in ordered[:config.finalists]], attempts, len(ordered)


def adapter_expressions(x, y, config, control, *, columns=COLUMNS, receipt=None, strict=False):
    """Provide candidate structures from a separately budgeted local process."""
    engine = config.engine
    if engine == ENGINES[0]:
        engine = "PySR" if find_spec("pysr") and shutil.which("julia") else "Native"
    if receipt is not None:
        receipt.update(requested=config.engine, selected=engine, seed=config.seed, input_columns=list(columns))
    prefix = engine if strict else "Native"
    if engine == "Native":
        detail = "Native"
        if config.engine == ENGINES[0]:
            detail += " · local PySR/Julia unavailable"
        if receipt is not None:
            receipt["status"] = "native_selected"
        return (), detail
    frozen = getattr(sys, "frozen", False)
    if frozen and engine == "PySR":
        if receipt is not None:
            receipt["status"] = "unsupported_runtime"
        return (), f"{prefix} · {engine} requires the source Python runtime."
    if not find_spec(engine.lower()) or (engine == "PySR" and not shutil.which("julia")):
        if receipt is not None:
            receipt["status"] = "dependency_unavailable"
        return (), f"{prefix} · {engine} dependencies unavailable."
    remaining = control.remaining()
    allotted = min(45. if engine == "PySR" else 15., remaining * (.85 if strict else .30))
    if allotted < 1:
        if receipt is not None:
            receipt["status"] = "insufficient_budget"
        return (), f"{prefix} · insufficient budget for {engine}."
    if receipt is not None:
        from hashlib import sha256

        receipt.update(worker_budget_seconds=allotted, input_rows=min(1500, len(y)),
                       input_sha256=sha256(x[-1500:].tobytes() + y[-1500:].tobytes()).hexdigest(),
                       input_dtypes=[str(x.dtype), str(y.dtype)],
                       transformed_fit_inputs={"design": numeric_input_identity(x[-1500:]),
                                               "response": numeric_input_identity(y[-1500:])})
    with TemporaryDirectory(prefix="ncrash-formula-") as directory:
        source = Path(directory) / "train.npz"
        target = Path(directory) / "equations.json"
        np.savez(source, x=x[-1500:], y=y[-1500:], columns=np.asarray(columns, dtype=str))
        env = dict(os.environ, PYTHON_JULIAPKG_OFFLINE="yes", PYTHON_JULIAPKG_EXE=shutil.which("julia") or "",
                   JULIA_PKG_OFFLINE="true", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
        control.progress(f"Searching with the local {engine} adapter")
        inputs = [str(source), str(target), str(config.seed)]
        command = ([sys.executable, "--gplearn-worker", *inputs] if frozen else
                   [sys.executable, "-B", "-m", "n_crash.formula_search", engine, *inputs,
                    str(max(1, int(allotted - 1)))])
        try:
            process = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError:
            if receipt is not None:
                receipt["status"] = "launch_failed"
            return (), f"{prefix} · {engine} worker could not be started."
        expires = monotonic() + allotted
        try:
            while process.poll() is None and monotonic() < expires:
                control.check()
                try:
                    process.wait(timeout=.075)
                except subprocess.TimeoutExpired:
                    continue
            exit_code = process.poll()
            completed = exit_code == 0 and target.is_file()
            if receipt is not None:
                receipt.update(status="worker_completed" if completed else "time_limit" if exit_code is None
                               else "worker_failed", worker_exit_code=exit_code)
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
        if not completed:
            reason = "worker exceeded its budget" if exit_code is None else "worker exited without a valid result"
            return (), f"{prefix} · {reason}."
        expressions = []
        try:
            output = json.loads(target.read_text(encoding="utf-8"))
            if not isinstance(output["expressions"], list) or not all(isinstance(item, str) for item in output["expressions"]):
                raise ValueError("Invalid adapter output.")
        except (KeyError, TypeError, ValueError):
            if not strict or receipt is None:
                raise
            receipt["status"] = "invalid_backend_result"
            return (), f"{engine} · worker returned an invalid result."
        if receipt is not None:
            receipt["worker"] = output
        for item in output["expressions"]:
            try:
                expressions.append(parse(item, columns, gplearn=engine == "gplearn"))
            except ValueError:
                continue
        if strict and receipt is not None:
            receipt.update(emitted=len(output["expressions"]), admitted=len(expressions),
                           status="worker_completed" if expressions else "empty_candidates")
        return tuple(expressions), (f"{engine} → separate expression evaluation" if strict and expressions else
                                    f"{engine} → native causal validation" if expressions else
                                    f"{prefix} · {engine} emitted no admissible expression.")


def adapter_worker(engine, source, target, seed, timeout):
    from importlib.metadata import version

    if engine == "PySR":
        from .pysr_worker import fit

        target.write_text(json.dumps(fit(source, target, seed, timeout, COLUMNS), allow_nan=False), encoding="utf-8")
        return
    data = np.load(source, allow_pickle=False)
    columns = data["columns"].tolist() if "columns" in data else list(COLUMNS)
    from gplearn.genetic import SymbolicRegressor

    model = SymbolicRegressor(population_size=120, generations=5, parsimony_coefficient=.003,
                              function_set=("add", "sub", "mul", "div", "sqrt", "log", "abs",
                                            "min", "max", "sin", "cos"),
                              n_jobs=1, random_state=seed, feature_names=columns)
    model.fit(data["x"], data["y"])
    expressions = [str(model._program)]
    diagnostics = {"generations": {key: [float(value) if np.isfinite(value) else None for value in values]
                                  for key, values in model.run_details_.items()},
                   "program": [int(item) if isinstance(item, (int, np.integer)) else
                               float(item) if isinstance(item, (float, np.floating)) else item.name
                               for item in model._program.program]}
    settings = {key: value for key, value in model.get_params().items()
                if key in ("niterations", "populations", "population_size", "maxsize", "maxdepth", "binary_operators",
                           "unary_operators", "parsimony", "random_state", "deterministic", "parallelism",
                           "timeout_in_seconds", "generations", "parsimony_coefficient", "function_set", "n_jobs",
                           "stopping_criteria", "metric", "tournament_size", "init_depth", "init_method", "max_samples",
                           "p_crossover", "p_subtree_mutation", "p_hoist_mutation", "p_point_mutation", "p_point_replace")}
    completed = len(model.run_details_["generation"])
    diagnostics["status"] = "generation_budget" if completed == model.generations else "fitness_threshold"
    diagnostics["generations_completed"] = completed
    target.write_text(json.dumps({"expressions": expressions, "settings": settings, "diagnostics": diagnostics,
                                  "version": version(engine.lower())}, allow_nan=False), encoding="utf-8")


if __name__ == "__main__":
    selected, input_path, output_path, random_seed, time_limit = sys.argv[1:]
    adapter_worker(selected, Path(input_path), Path(output_path), int(random_seed), int(time_limit))
