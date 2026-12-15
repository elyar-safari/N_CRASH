"""Source interpreter entry point. The GUI passes only disposable synthetic training inputs."""

from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import sys
from time import monotonic, sleep


VERSIONS = {"pysr": "1.5.9", "juliacall": "0.9.37", "juliapkg": "0.1.28"}
JULIA = "1.10.14"
SETTINGS = {
    "niterations": 5, "populations": 3, "population_size": 20, "maxsize": 14, "maxdepth": 5,
    "binary_operators": ["+", "-", "*", "/"], "unary_operators": ["abs", "sin", "cos", "exp"],
    "parsimony": .003, "deterministic": True, "parallelism": "serial",
}


def fit(source, target, seed, timeout, default_columns=()):
    import numpy as np
    from pysr import PySRRegressor

    settings = dict(SETTINGS, random_state=seed, timeout_in_seconds=timeout)
    model = PySRRegressor(**settings, progress=False, verbosity=0, output_directory=str(target.parent))
    with np.load(source, allow_pickle=False) as data:
        columns = data["columns"].tolist() if "columns" in data else list(default_columns)
        model.fit(data["x"], data["y"], variable_names=columns)
    diagnostics = {"equations": json.loads(model.equations_[["complexity", "loss", "score"]].head(20)
                                          .to_json(orient="records")),
                   "status": "worker_returned_backend_stop_unreported"}
    return {"expressions": [str(expr) for expr in model.equations_["sympy_format"].head(20)],
            "settings": settings, "diagnostics": diagnostics, "version": version("pysr")}


def write(path, data):
    stage = path.with_suffix(".tmp")
    stage.write_text(json.dumps(data, allow_nan=False), encoding="utf-8")
    stage.replace(path)


def main(directory):
    stage = directory / "startup.json"
    expired = monotonic() + 10
    while not (directory / "start").is_file():
        if monotonic() >= expired:
            return 1
        sleep(.025)
    request = json.loads((directory / "request.json").read_text(encoding="utf-8"))
    sys.path[:0] = request["packages"]
    try:
        installed = {name: version(name) for name in VERSIONS}
        if installed != VERSIONS:
            write(stage, {"code": "dependency_version", "versions": installed})
            return 1
    except Exception:
        write(stage, {"code": "dependency_missing"})
        return 1
    if (os.environ.get("PYTHON_JULIAPKG_OFFLINE") != "yes"
            or os.environ.get("JULIA_PKG_OFFLINE") != "true" or os.environ.get("JULIA_PKG_SERVER") != ""):
        write(stage, {"code": "offline_unverified"})
        return 1
    write(stage, {"code": "loading_julia"})
    manifest = Path(os.environ["PYTHON_JULIAPKG_PROJECT"]) / "Manifest.toml"
    try:
        before = sha256(manifest.read_bytes()).hexdigest()
        from juliacall import Main

        julia = str(Main.VERSION)
        if julia != JULIA:
            write(stage, {"code": "julia_version", "julia": julia})
            return 1
        if not Main.seval("import Pkg; Pkg.OFFLINE_MODE[]"):
            write(stage, {"code": "offline_unverified"})
            return 1
        environment = {"julia": julia, "versions": installed, "offline": True, "manifest_sha256": before,
                       "numpy": version("numpy"), "sympy": version("sympy")}
    except Exception:
        write(stage, {"code": "julia_startup_failed"})
        return 1
    write(stage, {"code": "searching"})
    try:
        target = directory / "equations.json"
        result = fit(directory / "train.npz", target, request["seed"], request["timeout"])
        if before != sha256(manifest.read_bytes()).hexdigest():
            write(stage, {"code": "manifest_changed"})
            return 1
        write(target, dict(result, environment=environment))
    except MemoryError:
        write(stage, {"code": "memory_exhausted"})
        return 1
    except Exception:
        write(stage, {"code": "fit_failed"})
        return 1
    write(stage, {"code": "returned"})
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
