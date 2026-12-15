"""Audit the Windows source dependency boundaries, including deferred imports."""

import argparse
import ast
from collections import Counter
from importlib.util import resolve_name
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
STORAGE = {"storage", "v4_store", "ingress"}
DESKTOP = {"gui", "studio", "audit_view", "embedded_browser", "embedded_engine", "mobile_settings", "ui_theme"}
RESEARCH = {"analysis", "adaptive_time", "experiment_worker", "experiments", "fitted_replay", "high_threshold", "leakage",
            "model_provenance", "registry_eval", "round_context", "sequence_models", "sequence_replay", "v4_math",
            "v4_verification"}
RESEARCH_PREFIXES = ("bayesian_", "benchmark_", "context_", "formula_", "phase2", "power_", "research",
                     "temporal_", "time_validation")
SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


def layer(module):
    if module == "PySide6" or module.startswith("PySide6."):
        return "desktop"
    if not module.startswith("n_crash."):
        return None
    if module == "n_crash.studio.archive":
        # The archive reader serves both the desktop and companion without importing Qt.
        return "services and shared"
    area = module.split(".")[1]
    if area in DESKTOP or area.endswith("_ui"):
        return "desktop"
    if area in STORAGE:
        return "storage"
    if area in RESEARCH or area.startswith(RESEARCH_PREFIXES):
        return "research"
    return "services and shared"


def source_imports(node, package, deferred=False):
    if isinstance(node, ast.Import):
        for alias in node.names:
            yield alias.name, node.lineno, deferred, "import"
    elif isinstance(node, ast.ImportFrom):
        base = node.module or ""
        if node.level:
            base = resolve_name("." * node.level + base, package)
        targets = (f"{base}.{alias.name}" for alias in node.names) if base == "n_crash" else (base,)
        for target in targets:
            yield target, node.lineno, deferred, "from"
    elif isinstance(node, ast.Call) and node.args:
        name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
        if name in {"import_module", "__import__"}:
            argument = node.args[0]
            target = argument.value if isinstance(argument, ast.Constant) and isinstance(argument.value, str) else None
            if target and target.startswith("."):
                target = resolve_name(target, package)
            yield target, node.lineno, deferred, "dynamic lookup"
    for child in ast.iter_child_nodes(node):
        yield from source_imports(child, package, deferred or isinstance(node, SCOPES))


def audit(source):
    files = sorted(source.rglob("*.py"))
    if not files:
        raise ValueError("The source tree has no Python modules.")
    counts = Counter()
    touched = Counter()
    violations, unresolved = [], []
    for file in files:
        relative = file.relative_to(source)
        qualified = ("n_crash", *relative.with_suffix("").parts)
        module = ".".join(qualified)
        category = layer(module)
        touched[category] += 1
        owner = ".".join(qualified[:-1])
        for target, line, deferred, kind in source_imports(ast.parse(file.read_bytes()), owner):
            scope = "deferred" if deferred else "module scope"
            if target is None:
                unresolved.append({"module": module, "line": line, "scope": scope})
                continue
            destination = layer(target)
            if destination is None:
                continue
            counts[f"{category} → {destination} ({scope})"] += 1
            if ((category != "desktop" and destination == "desktop")
                    or (category == "storage" and destination == "research")):
                violations.append({"module": module, "line": line, "target": target, "scope": scope, "kind": kind})
    return {"modules_by_layer": dict(touched), "edges_by_scope": dict(sorted(counts.items())),
            "dynamic_targets_needing_review": unresolved, "violations": violations}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT / "n_crash")
    arguments = parser.parse_args()
    result = audit(arguments.source)
    print(json.dumps(result, indent=2, ensure_ascii=True))
    return bool(result["violations"])


if __name__ == "__main__":
    raise SystemExit(main())
