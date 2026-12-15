"""Audit the frozen V4.1 PySR adapter through independent synthetic equations."""

import argparse
import ast
from dataclasses import dataclass
from hashlib import file_digest, sha256
from importlib.metadata import version
import json
import math
import operator
from pathlib import Path
import re
import subprocess
import sys

COLLECT_CHILD = __name__ == "__main__" and sys.argv[1:2] == ["collect"]
if not COLLECT_CHILD:
    import mpmath as mp
    import numpy as np


OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
FUNCTIONS = frozenset(("abs", "Abs", "sin", "cos", "exp"))
SETTINGS_NAMES = ("niterations", "populations", "population_size", "parsimony", "maxsize", "maxdepth",
                  "binary_operators", "unary_operators", "seed", "random_state", "deterministic", "parallelism",
                  "precision", "batching", "timeout_in_seconds", "early_stop_condition", "max_evals",
                  "loss_scale", "elementwise_loss", "model_selection")
LOSS_ATOL = 5e-7
LOSS_RTOL = 4e-6


def fingerprint(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


@dataclass(frozen=True)
class Expression:
    """Parse just the ordinary syntax produced by the configured Julia operators."""

    identifier: str
    nodes: tuple
    complexity: int

    @classmethod
    def parse(cls, text, columns):
        text = re.sub(r"(?<=\d)f(?=[-+]?\d)", "e", text)
        try:
            tree = ast.parse(text, mode="eval").body
        except SyntaxError as error:
            raise ValueError("Unsupported PySR expression syntax.") from error

        def parse(node):
            if isinstance(node, ast.Name) and node.id in columns:
                return ("variable", columns.index(node.id)), 1
            if isinstance(node, ast.Constant) and type(node.value) in (int, float) and math.isfinite(node.value):
                return ("number", float(node.value)), 1
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
                item, size = parse(node.operand)
                if item[0] == "number":
                    signed = -item[1] if isinstance(node.op, ast.USub) else item[1]
                    return ("number", signed), size
                if isinstance(node.op, ast.UAdd):
                    return item, size
                return (ast.Sub, ("number", 0.), item), size + 2
            if isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
                left, n = parse(node.left)
                right, k = parse(node.right)
                return (type(node.op), left, right), n + k + 1
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id in FUNCTIONS and len(node.args) == 1 and not node.keywords):
                child, size = parse(node.args[0])
                return (node.func.id, child), size + 1
            raise ValueError("Unsupported PySR operator or variable.")

        nodes, size = parse(tree)
        identity = sha256(ast.dump(tree, include_attributes=False).encode()).hexdigest()
        return cls(identity, nodes, size)

    def evaluate(self, window, *, binary32=False):
        def evaluate(tree):
            key, *args = tree
            if key == "variable":
                return window[args[0]]
            if key == "number":
                return cast(args[0])
            if key in FUNCTIONS:
                return cast((abs if key in ("abs", "Abs") else getattr(mp, key))(evaluate(args[0])))
            return cast(OPERATORS[key](*map(evaluate, args)))

        def cast(value):
            if not binary32:
                return mp.mpf(value)
            if not mp.isfinite(value) or abs(value) > float(np.finfo(np.float32).max):
                raise ValueError("Value exceeds the ordinary Float32 domain.")
            return mp.mpf(float(np.float32(float(value))))

        return evaluate(self.nodes)


def preparation(matrix, response):
    return ([[mp.mpf(float(v)) for v in row] for row in matrix.astype(np.float32)],
            [mp.mpf(float(value)) for value in response.astype(np.float32)])


def meansquare(expression, fixtures, *, binary32=True):
    matrix, target = fixtures
    try:
        residuals = [(expression.evaluate(row, binary32=binary32) - expected)**2
                     for row, expected in zip(matrix, target, strict=True)]
    except (ArithmeticError, ValueError):
        return None
    return float(mp.fsum(residuals) / len(residuals))


def comparable(observed, expected):
    if observed is None or not math.isfinite(observed):
        return expected is None
    return expected is not None and math.isclose(observed, expected, rel_tol=LOSS_RTOL, abs_tol=LOSS_ATOL)


def scores(rows):
    """Reconstruct published PySR log-loss scores from the full-precision frontier."""
    result = [0.]
    for previous, current in zip(rows, rows[1:]):
        gap = current["complexity"] - previous["complexity"]
        if gap <= 0 or not 0 <= current["loss"] < previous["loss"]:
            raise ValueError("The PySR table is not a strictly improving complexity frontier.")
        result.append(None if current["loss"] == 0. else -math.log(current["loss"] / previous["loss"]) / gap)
    return result


def best_index(rows, ranking):
    threshold = 1.5 * min(row["loss"] for row in rows)
    eligible = [i for i, row in enumerate(rows) if row["loss"] <= threshold]
    return max(eligible, key=lambda index: math.inf if ranking[index] is None else ranking[index])


def collect(mode, input_path, destination, packages, root):
    if not (sys.flags.isolated and sys.flags.no_user_site):
        raise ValueError("The audit worker requires isolated Python startup.")
    sys.path[:0] = [*(str(path) for path in packages), str(root)]
    from juliacall import Main as julia
    import numpy as np
    import scipy
    import sklearn
    from pysr import PySRRegressor
    import pysr
    from n_crash.pysr_worker import SETTINGS

    assert (np.__version__, scipy.__version__, sklearn.__version__) == ("2.2.6", "1.15.3", "1.8.0")
    assert Path(pysr.__file__).resolve().is_relative_to(packages[0])
    assert Path(sklearn.__file__).resolve().is_relative_to(packages[1])
    assert str(julia.VERSION) == "1.10.14"
    assert bool(julia.seval("import Pkg; Pkg.OFFLINE_MODE[]"))
    with np.load(input_path, allow_pickle=False) as fixture:
        x, y, columns = fixture["x"], fixture["y"], fixture["columns"].tolist()
    x.flags.writeable = y.flags.writeable = False
    if mode == "legacy":
        from n_crash.formula_lab import Configuration, Control
        from n_crash.formula_search import adapter_expressions

        original = {}
        structures, detail = adapter_expressions(x, y, Configuration(engine="PySR", seconds=120),
                                                Control(120), columns=tuple(columns), receipt=original, strict=True)
        assert structures and original["status"] == "worker_completed", (detail, original)
        save(destination, {"worker": original, "returned_structures": structures, "detail": detail, "source_only": True})
        return
    model = PySRRegressor(**SETTINGS, random_state=42, timeout_in_seconds=45,
                         progress=False, verbosity=0, output_directory=str(destination.parent / "native-output"))
    model.fit(x, y, variable_names=columns)
    rows = []
    for index, row in model.equations_.iterrows():
        rows.append({"index": int(index), "complexity": int(row["complexity"]), "loss": float(row["loss"]),
                     "score": float(row["score"]) if np.isfinite(row["score"]) else None,
                     "raw_equation": str(row["equation"]), "sympy_export": str(row["sympy_format"])})
    backend = {"python": sys.version.split()[0], "pysr": version("pysr"), "numpy": np.__version__,
               "scipy": scipy.__version__, "scikit_learn": sklearn.__version__, "julia": str(julia.VERSION),
               "symbolic_regression": str(julia.seval("import SymbolicRegression; pkgversion(SymbolicRegression)")),
               "juliacall": version("juliacall"), "juliapkg": version("juliapkg"), "offline": True}
    effective = {key: value for key, value in model.get_params().items() if key in SETTINGS_NAMES}
    save(destination, {"mode":"source observation of managed settings", "backend": backend, "settings": effective,
                       "frontier": rows, "selected_index": int(model.get_best().name),
                       "reported_native_stop": None})


def frozen_validation(module, native, profile, run):
    from n_crash import automatic_discovery as discovery
    from n_crash.model_provenance import numeric_input_identity
    from n_crash.pysr_source import result as admit
    from n_crash.symbolic_reference import review
    from unittest.mock import patch

    result = {}
    for name in ("linear", "trigonometric", "random"):
        config=discovery.Configuration(engine="PySR", fixture=name)
        manifest, columns, partitions, _, _ = discovery.prepare(None, None, config, lambda: None)
        x, y = partitions[0]
        x.flags.writeable = y.flags.writeable = False
        folder = run / name
        folder.mkdir()
        path = folder / "input.npz"
        np.savez(path, x=x, y=y, columns=np.asarray(columns))
        before = fingerprint(path)
        outputs = []
        for repetition in range(2 if name == "linear" else 1):
            work = folder / str(repetition)
            work.mkdir()
            response = work / "backend.json"
            run_child(module, "observe", path, response, profile, work)
            outputs.append(json.loads(response.read_bytes()))
        if len(outputs) == 2:
            assert outputs[0]["frontier"] == outputs[1]["frontier"] and outputs[0]["selected_index"] == outputs[1]["selected_index"]
        assert fingerprint(path) == before
        observed = outputs[0]
        assert observed["backend"]["symbolic_regression"] == "1.11.3" and observed["backend"]["offline"]
        assert observed["settings"]["precision"] == 32 and observed["settings"]["parallelism"] == "serial"
        assert observed["settings"]["random_state"] == 42 and observed["settings"]["deterministic"]
        rows = observed["frontier"]
        ranking = scores(rows)
        assert observed["selected_index"] == rows[best_index(rows, ranking)]["index"]
        rows_with_reference = verify_frontier(rows, columns, x, y, partitions[-1])
        result[name] = {"synthetic_manifest_sha256": manifest["fingerprint"], "training_sha256": before,
                        "backend": observed["backend"], "settings": observed["settings"],
                        "selected_index": observed["selected_index"], "reported_native_stop": None,
                        "paired_repeat_matches": True if len(outputs) == 2 else None,
                        "frontier": rows_with_reference}

    result["native_archives"] = {}
    report = json.loads(native.read_bytes())
    for name in ("linear", "random"):
        case = report["cases"]["pysr_" + name]
        config = discovery.Configuration(engine="PySR", fixture=name)
        manifest, columns, partitions, _, inputs = discovery.prepare(None, None, config, lambda: None)
        archive = case["result"]
        findings = archive["calculation"]["findings"]
        backend = findings["backend"]
        worker = backend["worker"]
        assert archive["dataset"] == manifest and findings["inputs"] == inputs
        assert backend["transformed_fit_inputs"] == {
            "design": numeric_input_identity(partitions[0][0]), "response": numeric_input_identity(partitions[0][1])}
        assert worker["diagnostics"]["status"] == "worker_returned_backend_stop_unreported"
        if name == "linear":
            assert case["verification"]["passed"] and findings["status"] == "completed"
        else:
            assert findings["status"] == "no_supported_relationship" and not any(item["supported"] for item in findings["candidates"])
        reference = [Expression.parse(eq, columns) for eq in worker["expressions"]]
        training = preparation(*partitions[0])
        equations = worker["diagnostics"]["equations"]
        losses = [meansquare(item, training) for item in reference]
        assert all(comparable(row["loss"], expected) for row, expected in zip(equations, losses, strict=True))
        candidates = []
        score_x, score_y = partitions[-1]
        from n_crash.formula_expression import archived_symbolic_tree
        for item in findings["candidates"]:
            check = review(archived_symbolic_tree(item["tree"], columns), columns, score_x,
                           item["estimates"], item["protection"], None)
            assert check["passed"]
            mae = float(np.mean(np.abs(score_y - np.asarray(item["estimates"]))))
            assert math.isclose(mae, item["mae"], abs_tol=1e-12)
            candidates.append({"holdout_mae": mae, "holdout_rows": len(score_x), "refitted_expression": item["expression"],
                               "identity": item["identity"], "independent_holdout_passed": True})
        result["native_archives"][name] = {"result_sha256": case["result_sha256"], "scientific_status": findings["status"],
                    "saved_worker_stop": worker["diagnostics"]["status"], "wrapper_deadline_is_separate": True,
                    "released_training_losses": [row["loss"] for row in equations], "independent_binary32_losses": losses,
                    "candidates": candidates}
        if name == "linear":
            emitted = run / "admission-case.json"
            save(emitted, worker)
            admit(emitted, worker["settings"]["random_state"], worker["settings"]["timeout_in_seconds"], columns)
            worker["diagnostics"]["equations"][0]["loss"] = -1
            save(emitted, worker)
            try:
                admit(emitted, worker["settings"]["random_state"], worker["settings"]["timeout_in_seconds"], columns)
            except ValueError:
                result["negative_optimizer_loss_rejected"] = True
            else:
                raise AssertionError("The frozen worker admitted an invalid objective.")
    timeout = report["cases"]["pysr_timeout"]["result"]["calculation"]["findings"]["backend"]
    assert timeout["status"] == "time_limit"
    cancelled = report["cases"]["pysr_cancelled"]
    assert cancelled["experiment"]["state"] == "cancelled" and cancelled["result"] is None
    result["worker_controls"] = {"timed_out_wrapper_status": timeout["status"], "cancelled_has_no_result": True,
                                  "unavailable_profile_case_present": "unavailable" in report["cases"]}

    config=discovery.Configuration(engine="PySR", fixture="linear", seconds=120)
    x, y = discovery.prepare(None, None, config, lambda: None)[2][0]
    from n_crash.formula_search import adapter_expressions
    from n_crash.formula_lab import Control
    refusal={}
    with patch.object(sys, "frozen", True, create=True):
        trees, message = adapter_expressions(x, y, config, Control(120), columns=("x",), receipt=refusal, strict=True)
    assert not trees and refusal["status"] == "unsupported_runtime"
    folder = run / "legacy"
    folder.mkdir()
    path = run / "linear/input.npz"
    run_child(module, "legacy", path, folder / "legacy.json", profile, folder)
    legacy = json.loads((folder/"legacy.json").read_bytes())
    worker = legacy["worker"]["worker"]
    training = preparation(x, y)
    comparisons = []
    for equation, row in zip(worker["expressions"], worker["diagnostics"]["equations"], strict=True):
        source = Expression.parse(equation, ("x",))
        estimate = meansquare(source, training)
        assert comparable(row["loss"], estimate)
        comparisons.append({"expression_id":source.identifier,"reported_loss":row["loss"],"independent_mse":estimate})
    result["legacy"] = {"frozen_route_refusal": refusal["status"], "frozen_route_message": message,
                        "actual_isolated_source_worker": legacy["worker"]["status"], "synthetic_expressions": comparisons,
                        "source_only": True}
    return result


def run_child(module, mode, path, response, profile, scratch):
    from n_crash.pysr_source import environment

    parent = Path(__file__).resolve().parents[1]
    env = environment(profile, scratch)
    # The legacy launcher deliberately uses ordinary Python module invocation in its own child.
    if mode == "legacy":
        import os
        env.update(PYTHONNOUSERSITE="1", PYTHONPATH=os.pathsep.join((*profile.packages, str(parent))))
    result = subprocess.run([profile.python, "-I", "-B", str(module), "collect", mode, str(path),
                             str(response), str(parent), *profile.packages],
                            env=env, cwd=scratch, stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
    (scratch / "stderr.log").write_bytes(result.stderr)
    assert result.returncode == 0, result.stderr[-5000:].decode(errors="replace")


def verify_frontier(rows, columns, train_x, train_y, holdout):
    estimates = []
    train = preparation(train_x, train_y)
    hold = preparation(*holdout)
    for row, score in zip(rows, scores(rows), strict=True):
        formula = Expression.parse(row["raw_equation"], columns)
        assert formula.complexity == row["complexity"], row
        loss = meansquare(formula, train)
        assert comparable(row["loss"], loss), (row, loss)
        assert (row["score"] is None and score is None) or math.isclose(row["score"], score, rel_tol=0., abs_tol=2e-13)
        exported = Expression.parse(row["sympy_export"], columns)
        probes_x = [[mp.mpf(float(value)) for value in row] for row in (*train_x, *holdout[0])]
        delta = max(abs(formula.evaluate(entry) - exported.evaluate(entry)) for entry in probes_x)
        assert delta < mp.mpf("1e-12"), (row, delta)
        estimates.append(dict(row, raw_identity=formula.identifier, sympy_identity=exported.identifier,
                              independent_training_mse=loss, independent_raw_holdout_mse=meansquare(formula, hold),
                              ordinary_export_max_abs_delta=float(delta)))
    return estimates


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("identity", type=Path)
    parser.add_argument("profile", type=Path)
    parser.add_argument("native", type=Path)
    parser.add_argument("output", type=Path)
    opts=parser.parse_args()
    from scripts.audit_v4_1_point_hmm_exact import FrozenProject
    info=json.loads(opts.identity.read_bytes())
    exe=Path(info["executable"])
    assert fingerprint(exe)==info["executable_sha256"]
    loader=FrozenProject(exe)
    sys.meta_path.insert(0,loader)
    from n_crash.pysr_source import Profile
    profile=Profile(**json.loads(opts.profile.read_bytes())).checked()
    before=fingerprint(Path(profile.project)/"Manifest.toml")
    mp.mp.dps = 75
    opts.output.parent.mkdir(parents=True, exist_ok=True)
    receipts=frozen_validation(Path(__file__).resolve(), opts.native, profile, opts.output.resolve().parent)
    assert before==fingerprint(Path(profile.project)/"Manifest.toml")
    save(opts.output, dict(executable_sha256=info["executable_sha256"],
                           manifest_sha256=before, receipts=receipts, unchanged_release_manifest=True,
                           project_bytecode_modules=sorted(loader.loaded)))


if __name__=="__main__":
    if sys.argv[1:2] == ["collect"]:
        _, _, mode, path, output, root, *packages = sys.argv
        collect(mode, Path(path), Path(output), tuple(map(Path, packages)), Path(root))
    else:
        main()
