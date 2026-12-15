"""Enumerate optimizer configuration call sites and dimensions in the existing source."""

import argparse
import ast
import csv
from pathlib import Path


DIRECT = frozenset({
    "minimize", "minimize_scalar", "least_squares", "lsq_linear", "linprog", "curve_fit", "brentq",
    "differential_evolution", "root", "root_scalar", "newton", "bisect", "fixed_point",
    "Ridge", "BayesianRidge", "HuberRegressor", "QuantileRegressor", "LogisticRegression", "LinearRegression",
    "RandomForestClassifier", "RandomForestRegressor", "ExtraTreesClassifier", "ExtraTreesRegressor",
    "HistGradientBoostingClassifier", "HistGradientBoostingRegressor", "GradientBoostingClassifier",
    "GradientBoostingRegressor", "IsotonicRegression", "IsolationForest", "XGBClassifier", "XGBRegressor",
    "LGBMClassifier", "LGBMRegressor",
    "CatBoostClassifier", "CatBoostRegressor", "GaussianProcessRegressor", "GaussianMixture",
    "CategoricalHMM", "GaussianHMM", "MarkovRegression", "ARIMA", "SARIMAX", "UnobservedComponents",
    "SymbolicRegressor", "PySRRegressor", "Adam", "AdamW", "SGD", "TPESampler", "RandomSampler",
    "create_study", "CubicSpline", "UnivariateSpline", "splrep", "lstsq", "solve",
})
MODULES_WITH_FIT_OPTIONS = frozenset({
    "adaptive_time", "automatic_discovery", "formula_library", "formula_search", "phase2_models", "pysr_worker",
    "research_models", "registry_models", "round_context", "sequence_models", "time_validation",
})
SETTINGS_TOKENS = ("BOUND", "BUDGET", "GRID", "ITERATIONS", "OPTIM", "OPTION", "PARAM", "SETTING", "TOLERANCE")


def call_name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def inventory(package):
    for path in sorted(package.rglob("*.py")):
        tree = ast.parse(path.read_bytes(), filename=str(path))
        records = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = call_name(node.func)
                if name in DIRECT or name in {"fit", "optimize"} and path.stem in MODULES_WITH_FIT_OPTIONS:
                    settings = ", ".join(ast.unparse(arg) for arg in (*node.args, *node.keywords))
                    records.append((node.lineno, "call", name, settings))
            elif isinstance(node, ast.Assign) and len(node.targets) == 1:
                name = call_name(node.targets[0])
                if name.isupper() and any(token in name for token in SETTINGS_TOKENS):
                    records.append((node.lineno, "configuration", name, ast.unparse(node.value)))
        for line, kind, name, settings in sorted(records):
            yield path.as_posix(), line, kind, name, settings


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    with args.destination.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(("file", "line", "kind", "solver_or_setting", "configuration_expression"))
        writer.writerows(inventory(Path("n_crash")))
