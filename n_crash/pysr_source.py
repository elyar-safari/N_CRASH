"""Local configuration, confinement and protocol validation for the optional PySR adapter."""

from contextlib import contextmanager
from dataclasses import asdict, dataclass
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep

import numpy as np

from .formula_expression import parse
from .model_provenance import numeric_input_identity
from .pysr_worker import JULIA, SETTINGS, VERSIONS
from .storage import DATA, ROOT
from .windows_job import WorkerMemory


LIMIT = 2048
RESEARCH_LIMIT = 2560
FIELDS = ("python", "julia", "project", "depot", "packages")
STAGES = {"loading_julia": "Initializing local Julia", "searching": "Searching with PySR",
          "returned": "PySR returned its equation table"}
ERRORS = {
    "profile_invalid": "The PySR source runtime profile has missing or invalid local paths.",
    "dependency_version": "The PySR source runtime package versions differ from the required versions. "
                          "Review the package directories in Configure PySR source runtime.",
    "dependency_missing": "A required package is missing. Choose the local package directories in Configure PySR source runtime.",
    "julia_version": "The local Julia version differs from the verified version.",
    "offline_unverified": "Offline configuration could not be verified.",
    "julia_startup_failed": "Local Julia could not initialize. Check the Julia project and cached depot in the saved profile.",
    "manifest_changed": "The Julia environment manifest changed during execution.",
    "worker_failed": "The local worker stopped without a valid result. Check the runtime and worker memory budget.",
    "launch_failed": "The local worker could not be started.",
    "resource_limit_unavailable": "Windows could not apply the PySR process-tree memory limit.",
    "research_budget_too_low": f"PySR requires a Research worker RAM budget of at least {RESEARCH_LIMIT} MiB. "
                               "Set a custom budget in System Health.",
    "memory_exhausted": "The local fitting process reported a memory allocation failure.",
    "time_limit": "The PySR startup and fitting time budget expired. Use up to 120 search seconds for a cold start.",
    "fit_failed": "The local PySR fitting process reported a numerical or runtime failure.",
    "invalid_output": "The local worker returned invalid or unsupported equation evidence.",
    "insufficient_budget": "The remaining budget is too short to start PySR.",
}


def local_path(raw, *, file=False):
    if not isinstance(raw, str) or not raw or raw.startswith(("//", "\\")):
        raise ValueError("A local absolute path is required.")
    path = Path(raw)
    if not path.is_absolute() or not (path.is_file() if file else path.is_dir()):
        raise ValueError("A local absolute path is required.")
    return path.resolve(strict=True)


@dataclass(frozen=True)
class Profile:
    python: str
    julia: str
    project: str
    depot: str
    packages: tuple[str, ...]

    def checked(self):
        python, julia = (local_path(getattr(self, name), file=True) for name in ("python", "julia"))
        project, depot = (local_path(getattr(self, name)) for name in ("project", "depot"))
        if (python.suffix.lower() != ".exe" or julia.name.lower() != "julia.exe"
                or not (project / "Project.toml").is_file() or not (project / "Manifest.toml").is_file()):
            raise ValueError("The interpreter or Julia project is invalid.")
        if not isinstance(self.packages, (tuple, list)) or not 1 <= len(self.packages) <= 4:
            raise ValueError("Choose one to four package directories.")
        return Profile(str(python), str(julia), str(project), str(depot),
                       tuple(str(local_path(item)) for item in self.packages))


def profile_path():
    return DATA / "research-v4" / "pysr-source.json"


def load():
    try:
        with profile_path().open(encoding="utf-8") as source:
            payload = json.loads(source.read(32769))
        return Profile(**payload).checked(), None
    except FileNotFoundError:
        return None, None if not profile_path().exists() else "profile_invalid"
    except (OSError, TypeError, ValueError, RecursionError):
        return None, "profile_invalid"


def detected():
    """Suggest the verified development layout. Saving the dialog explicitly authorizes its use."""
    build = ROOT / "build"
    profile = Profile(str(build / "v4-candidate-final-20261202/verified-cpython-3510/python.exe"),
                      str(build / "windows-final/julia/julia-1.10.14/bin/julia.exe"),
                      str(build / "windows-final/julia-project"), str(build / "windows-final/julia-depot"),
                      (str(build / "windows-final/pysr-python"),
                       str(build / "stabilization/venv-isolated/Lib/site-packages")))
    try:
        return profile.checked()
    except (OSError, ValueError):
        return None


def save(profile):
    checked = profile.checked()
    path = profile_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent, prefix="pysr-profile-") as directory:
        temp = Path(directory) / "profile.json"
        temp.write_text(json.dumps(asdict(checked)), encoding="utf-8")
        temp.replace(path)


def environment(profile, scratch):
    system = {name: os.environ[name] for name in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "USERPROFILE",
                                                 "LOCALAPPDATA", "APPDATA") if name in os.environ}
    system_bin = Path(system.get("SYSTEMROOT", r"C:\Windows")) / "System32"
    env = dict(system, PATH=os.pathsep.join(map(str, (Path(profile.julia).parent, system_bin))),
               TEMP=str(scratch), TMP=str(scratch),
               JULIA_DEPOT_PATH=os.pathsep.join((str(scratch / "depot"), profile.depot)),
               JULIA_PYTHONCALL_EXE=profile.python, JULIA_CONDAPKG_BACKEND="Null", JULIA_PKG_SERVER="",
               JULIA_PKG_OFFLINE="true", JULIA_PKG_PRECOMPILE_AUTO="0", JULIA_NUM_THREADS="1",
               PYTHON_JULIAPKG_PROJECT=profile.project, PYTHON_JULIAPKG_EXE=profile.julia, PYTHON_JULIAPKG_OFFLINE="yes",
               OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
    return env


def read_object(path, limit):
    with path.open("rb") as source:
        raw = source.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Result exceeds the protocol limit.")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("Invalid result data type.")
    return value


def result(path, seed, timeout, columns):
    output = read_object(path, 65536)
    settings = dict(SETTINGS, random_state=seed, timeout_in_seconds=timeout)
    if output["version"] != VERSIONS["pysr"] or output["settings"] != settings:
        raise ValueError("Unexpected worker settings.")
    env = output["environment"]
    if (env["versions"] != VERSIONS or env["julia"] != JULIA or env["offline"] is not True
            or not re.fullmatch(r"[a-f0-9]{64}", env["manifest_sha256"])
            or any(not re.fullmatch(r"[0-9a-z.+-]{1,32}", env[key]) for key in ("numpy", "sympy"))):
        raise ValueError("Unverified worker environment.")
    expressions = output["expressions"]
    equations = output["diagnostics"]["equations"]
    if (not isinstance(expressions, list) or not isinstance(equations, list) or len(expressions) != len(equations)
            or not 0 <= len(expressions) <= 20):
        raise ValueError("Invalid equation table.")
    trees, accepted, diagnostics, rejected = [], [], [], 0
    for expression, row in zip(expressions, equations, strict=True):
        if not isinstance(row, dict) or set(row) != {"complexity", "loss", "score"}:
            raise ValueError("Invalid optimizer diagnostics.")
        if (type(row["complexity"]) is not int or not 1 <= row["complexity"] <= SETTINGS["maxsize"]
                or type(row["loss"]) not in (float, int) or not math.isfinite(row["loss"]) or row["loss"] < 0
                or (row["score"] is not None and (type(row["score"]) not in (float, int)
                                                  or not math.isfinite(row["score"])))):
            raise ValueError("Invalid optimizer values.")
        if not isinstance(expression, str) or not 1 <= len(expression) <= 1024:
            raise ValueError("Invalid symbolic expression data.")
        try:
            tree = parse(expression, columns)
        except ValueError:
            rejected += 1
        else:
            trees.append(tree)
            accepted.append(expression)
            diagnostics.append(row)
    if rejected and not trees:
        raise ValueError("No expression matched the executable grammar.")
    evidence = {"version": VERSIONS["pysr"], "expressions": accepted, "settings": settings,
                "diagnostics": {"status": "worker_returned_backend_stop_unreported",
                                "equations": diagnostics, "unsupported_expressions": rejected},
                "environment": {name: env[name] for name in
                                ("versions", "julia", "offline", "manifest_sha256", "numpy", "sympy")}}
    return trees, evidence


def entry_point():
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "pysr-source" / "pysr_worker.py"
    return Path(__file__).with_name("pysr_worker.py")


@contextmanager
def worker_workspace():
    temporary = TemporaryDirectory(prefix="ncrash-pysr-")
    try:
        yield Path(temporary.name)
    finally:
        deadline = monotonic() + 1.5
        while True:
            try:
                temporary.cleanup()
                break
            except PermissionError:
                if monotonic() >= deadline:
                    raise
                sleep(.05)


def search(profile, x, y, columns, seed, control, receipt):
    def failed(code):
        receipt["status"] = code
        return (), ERRORS[code]

    allotted = control.remaining() - 2
    if allotted < 1:
        return failed("insufficient_budget")
    job = WorkerMemory()
    inherited_limit = job.current_commit_limit()
    if inherited_limit is not None and inherited_limit < RESEARCH_LIMIT:
        receipt["research_job_commit_mib"] = inherited_limit
        return failed("research_budget_too_low")
    timeout = max(1, min(45, int(allotted)))
    expires = monotonic() + allotted
    receipt.update(requested="PySR", selected="PySR", seed=seed, input_columns=list(columns),
                   worker_budget_seconds=allotted, worker_job_commit_mib=LIMIT, worker_threads=1,
                   research_job_commit_mib=inherited_limit,
                   input_rows=len(y), transformed_fit_inputs={"design": numeric_input_identity(x),
                                                               "response": numeric_input_identity(y)})
    with worker_workspace() as scratch:
        np.savez(scratch / "train.npz", x=x, y=y, columns=np.asarray(columns, dtype=str))
        (scratch / "request.json").write_text(
            json.dumps({"packages": profile.packages, "seed": seed, "timeout": timeout}), encoding="utf-8")
        control.progress("Starting isolated PySR source runtime")
        try:
            process = subprocess.Popen([profile.python, "-I", "-B", str(entry_point()), str(scratch)],
                                       cwd=scratch, env=environment(profile, scratch), stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError:
            return failed("launch_failed")
        code = None
        try:
            try:
                job.configure(LIMIT, child_pid=process.pid)
            except OSError:
                return failed("resource_limit_unavailable")
            receipt["job_limit_applied"] = True
            (scratch / "start").touch()
            while process.poll() is None and monotonic() < expires:
                control.check()
                try:
                    latest = read_object(scratch / "startup.json", 2048).get("code")
                except (OSError, ValueError):
                    latest = None
                if isinstance(latest, str) and latest in STAGES and latest != code:
                    code = latest
                    receipt["initialization"] = STAGES[code]
                    control.progress(STAGES[code])
                try:
                    process.wait(timeout=.09)
                except subprocess.TimeoutExpired:
                    continue
            if process.poll() is None:
                return failed("time_limit")
            receipt["peak_job_commit_bytes"] = job.peak_commit()
            if process.returncode != 0:
                try:
                    code = read_object(scratch / "startup.json", 2048).get("code")
                except (OSError, ValueError):
                    code = None
                return failed(code if isinstance(code, str) and code in ERRORS else "worker_failed")
            try:
                trees, evidence = result(scratch / "equations.json", seed, timeout, columns)
            except (KeyError, TypeError, ValueError, OSError, OverflowError, RecursionError):
                return failed("invalid_output")
            receipt.update(worker=evidence, version=evidence["version"],
                           status="completed" if trees else "empty_candidates")
            return trees, "PySR · isolated offline source worker"
        finally:
            if receipt.get("job_limit_applied"):
                receipt["process_tree_drained"] = job.drain_children()
            job.close()
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
