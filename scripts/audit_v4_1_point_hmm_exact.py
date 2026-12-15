"""Check the registered four-symbol HMM against exact Windows project bytecode."""

import argparse
from collections import Counter
from hashlib import file_digest, sha256
from importlib.abc import Loader, MetaPathFinder
from importlib.util import spec_from_loader
import json
from pathlib import Path
import sys
from unittest.mock import patch

from hmmlearn.hmm import CategoricalHMM
import mpmath as mp
import numpy as np
from PyInstaller.archive.readers import CArchiveReader


class FrozenProject(MetaPathFinder, Loader):
    def __init__(self, executable):
        self.bundle = CArchiveReader(str(executable)).open_embedded_archive("PYZ.pyz")
        self.directory = executable.parent / "_internal"
        self.loaded = set()

    def find_spec(self, fullname, path=None, target=None):
        if fullname == "n_crash" or fullname.startswith("n_crash."):
            if fullname not in self.bundle.toc:
                raise ModuleNotFoundError(fullname, name=fullname)
            return spec_from_loader(fullname, self, is_package=self.bundle.toc[fullname][0] in {1, 3})
        return None

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        code = self.bundle.extract(module.__name__)
        module.__file__ = str(self.directory / code.co_filename)
        self.loaded.add(module.__name__)
        exec(code, module.__dict__)


def sample():
    # Dense, separated pairs across all four observed symbols. Each pair is its own training segment.
    counts = ((93, 46, 2, 1), (41, 67, 1, 2), (1, 2, 86, 31), (2, 1, 33, 79))
    pairs = Counter({(i, j): count for i, row in enumerate(counts) for j, count in enumerate(row)})
    values = (1.4, 3.1, 6.7, 16.3)
    history = np.array([[np.log(values[first])] for first, _ in pairs.elements()])
    targets = np.array([values[second] for _, second in pairs.elements()])
    history.flags.writeable = targets.flags.writeable = False
    return pairs, values, history, targets


def state(model):
    return (model.startprob_.copy(), model.transmat_.copy(), model.emissionprob_.copy())


def reference(pairs, previous, updated):
    start, transition, emission = previous
    counts = [[mp.mpf("0.1")] * width for width in (2, 2, 2, 4, 4)]
    likelihood = mp.mpf(0)
    for (first, second), multiplicity in pairs.items():
        weights = [[mp.mpf(float(start[i])) * float(emission[i, first]) * float(transition[i, j])
                    * float(emission[j, second]) for j in range(2)] for i in range(2)]
        probability = mp.fsum(value for row in weights for value in row)
        likelihood += multiplicity * mp.log(probability)
        for i in range(2):
            for j in range(2):
                responsibility = multiplicity * weights[i][j] / probability
                counts[0][i] += responsibility
                counts[1 + i][j] += responsibility
                counts[3 + i][first] += responsibility
                counts[3 + j][second] += responsibility

    errors = {"update": mp.mpf(0), "scaled_stationarity": mp.mpf(0), "gradient_difference": mp.mpf(0)}
    for row, current in zip(counts, (updated[0], *updated[1], *updated[2]), strict=True):
        total = mp.fsum(row)
        current = [mp.mpf(float(value)) for value in current]
        assert min(current) > 0 and abs(mp.fsum(current) - 1) < mp.mpf("1e-14")
        for index, probability in enumerate(current[:-1]):
            score = row[index] / probability - row[-1] / current[-1]
            step = min(probability, current[-1]) * mp.mpf("1e-15")

            def objective(delta):
                return row[index] * mp.log(probability + delta) + row[-1] * mp.log(current[-1] - delta)

            central = (objective(step) - objective(-step)) / (2 * step)
            errors["gradient_difference"] = max(errors["gradient_difference"], abs(score - central) / total)
            errors["scaled_stationarity"] = max(errors["scaled_stationarity"], abs(score) / total)
        errors["update"] = max(errors["update"], max(abs(value / total - observed)
                                                     for value, observed in zip(row, current, strict=True)))
    return likelihood, errors


def fit_check():
    from n_crash import formula_library
    from n_crash.optimizer_evidence import OptimizerStopped

    pairs, values, history, targets = sample()
    input_hash = sha256(history.tobytes() + targets.tobytes()).hexdigest()
    updates = []
    native_step = CategoricalHMM._do_mstep

    def monitor(model, stats):
        before = state(model)
        native_step(model, stats)
        updates.append((before, state(model)))

    with patch.object(CategoricalHMM, "_do_mstep", monitor):
        model = formula_library.state_formula(history, targets, 17, "hmm", capture_inputs=True)
    optimizer = model.convergence["optimization"]
    stopping = optimizer["stopping"]
    assert stopping["status"] == "tolerance_met" and len(updates) == model.convergence["iterations"]
    assert optimizer["settings"]["subsequence_count"] == pairs.total()
    assert optimizer["settings"]["segment_length"] == 2
    metrics = {"likelihood": 0., "update": 0., "scaled_stationarity": 0., "gradient_difference": 0.}
    with mp.workdps(65):
        for phase, expected in zip(updates, model.convergence["log_likelihood"], strict=True):
            likelihood, errors = reference(pairs, *phase)
            metrics["likelihood"] = max(metrics["likelihood"], abs(float(likelihood) - expected))
            for key, error in errors.items():
                metrics[key] = max(metrics[key], float(error))
    assert metrics["likelihood"] < 1e-10 and metrics["update"] < 1e-12
    assert metrics["scaled_stationarity"] < 1e-9 and metrics["gradient_difference"] < 1e-20
    assert 0 <= stopping["final_improvement"] < optimizer["settings"]["effective"]["tol"]
    with patch.dict(formula_library.POINT_HMM_OPTIONS, n_iter=1):
        try:
            formula_library.state_formula(history, targets, 17, "hmm", capture_inputs=True)
        except OptimizerStopped as failure:
            limited = failure.evidence["stopping"]
            assert limited["status"] == "iteration_limit" and limited["state_sha256"] is None
        else:
            raise AssertionError("A budget-exhausted HMM published a fitted state.")
    try:
        formula_library.state_formula(history[:23], np.asarray(values * 6)[:23], 17, "hmm", capture_inputs=True)
    except ValueError as failure:
        assert "training pairs" in str(failure)
    else:
        raise AssertionError("An under-supported HMM published a fitted state.")
    posterior_inputs = ((1.4,), (3.1, 1.4), (6.7, 16.3), (3.1, 16.3, 6.7), ())
    holdout = np.full((len(posterior_inputs), 8), np.nan)
    for index, row in enumerate(posterior_inputs):
        holdout[index, 8 - len(row):] = np.log(row)
    holdout.flags.writeable = False
    holdout_hash = sha256(holdout.tobytes()).hexdigest()
    predictions, protected = model.predict(np.empty((len(holdout), 0)), holdout)
    start, transition, emission = updates[-1][-1]
    for i, row in enumerate(posterior_inputs[:-1]):
        posterior = start.tolist()
        for j, value in enumerate(row):
            if j:
                posterior = [sum(posterior[k] * transition[k, state] for k in range(2)) for state in range(2)]
            numerators = [posterior[state] * emission[state, values.index(value)] for state in range(2)]
            posterior = [n / sum(numerators) for n in numerators]
        predictive = [sum(posterior[k] * transition[k, s] * emission[s, b]
                          for k in range(2) for s in range(2)) for b in range(4)]
        bucket = next(b for b in range(4) if sum(predictive[:b + 1]) >= .5)
        assert predictions[i] == values[bucket]
    assert np.isnan(predictions[-1]) and not protected.any()
    assert sha256(holdout.tobytes()).hexdigest() == holdout_hash
    assert sha256(history.tobytes() + targets.tobytes()).hexdigest() == input_hash
    return {"immutable_inputs_sha256": input_hash, "training_segments": pairs.total(), "precision_digits": 65,
            "iterations": len(updates), "maximum_errors": metrics, "stopping": stopping,
            "one_iteration_control": limited, "insufficient_pairs_rejected": True,
            "holdout_sha256": holdout_hash, "scalar_holdout_predictions_matched": len(holdout) - 1,
            "unavailable_holdout_preserved": True}


def bounded_formula_check():
    from n_crash import formula_builder

    formula = formula_builder.Formula("Fixed convex control", "(x-0.137)^2 + 3")
    interior = formula_builder.minimize(formula, -1, 1)
    boundary = formula_builder.minimize(formula, -1, .1)
    with mp.workdps(65):
        point = mp.mpf(interior["x"])
        exact = mp.mpf("0.137")
        derivative = 2 * (point - exact)
        step = mp.mpf("1e-12")

        def objective(x):
            return (x - exact)**2 + 3

        central = (objective(point + step) - objective(point - step)) / (2 * step)
        assert abs(central - derivative) < mp.mpf("1e-45") and abs(derivative) < mp.mpf("1e-7")
        assert abs(mp.mpf(interior["value"]) - objective(point)) < mp.mpf("1e-14")
        assert boundary["x"] == .1 and abs(boundary["value"] - float(objective(mp.mpf(".1")))) < 1e-14
    native_search = formula_builder.minimize_scalar

    def single_evaluation(*args, **options):
        options["options"] = {**options["options"], "maxiter": 1}
        return native_search(*args, **options)

    with patch.object(formula_builder, "minimize_scalar", single_evaluation):
        limited = formula_builder.minimize(formula, -1, 1)
    assert not limited["converged_local_search"] and limited["x"] in np.linspace(-1, 1, 257)
    try:
        formula_builder.minimize(formula_builder.Formula("Excluded domain", "log(x)"), -2, -1)
    except ValueError as failure:
        assert "no sampled unguarded real values" in str(failure)
    else:
        raise AssertionError("An invalid domain supplied a numerical optimum.")
    return {"interior": interior, "upper_boundary": boundary, "scaled_gradient": float(derivative),
            "forced_iteration_budget": limited, "invalid_domain_rejected": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("identity", type=Path)
    parser.add_argument("output", type=Path)
    options = parser.parse_args()
    identity = json.loads(options.identity.read_bytes())
    executable = Path(identity["executable"])
    with executable.open("rb") as source:
        fingerprint = file_digest(source, "sha256").hexdigest()
    assert fingerprint == identity["executable_sha256"]
    assert not any(name == "n_crash" or name.startswith("n_crash.") for name in sys.modules)
    loader = FrozenProject(executable)
    sys.meta_path.insert(0, loader)
    result = {"point_hmm": fit_check(), "bounded_formula": bounded_formula_check(),
              "executable_sha256": fingerprint, "exact_project_modules": sorted(loader.loaded)}
    options.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
