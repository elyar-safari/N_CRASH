"""Run source verification with the frozen Windows release's numerical dependencies."""

import argparse
import hashlib
from importlib import import_module
from importlib.metadata import distributions
from importlib.machinery import PathFinder
import json
from pathlib import Path
import runpy
import site
import sys


ROOT = Path(__file__).resolve().parents[1]
CORE = {"numpy": "numpy", "scipy": "scipy", "scikit-learn": "sklearn"}


def locked_versions(lock):
    locks = {}
    for line in lock.read_text(encoding="utf-8").splitlines():
        name, separator, version = line.partition("==")
        if separator and name in CORE:
            locks[name] = version.strip()
    if locks.keys() != CORE.keys():
        raise ValueError("The release lock is missing a numerical dependency.")
    return locks


def bind(packages):
    if not (sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode):
        raise ValueError("Launch this tool with Python -I -S -B.")
    packages = packages.resolve(strict=True)
    user = Path(site.getusersitepackages()).resolve()
    if not packages.is_dir() or packages.is_relative_to(user) or user.is_relative_to(packages):
        raise ValueError("Choose an isolated, explicitly provisioned site-packages directory.")
    if any(Path(entry).resolve().is_relative_to(user) for entry in sys.path):
        raise ValueError("A user-site package path is active.")
    lock = ROOT / "requirements-studio-lock.txt"
    expected = locked_versions(lock)
    installed = {}
    for item in distributions(path=[str(packages)]):
        name = item.metadata.get("Name", "").casefold().replace("_", "-")
        if name in CORE:
            if name in installed:
                raise ValueError(f"Duplicate distribution in the isolated directory: {name}.")
            installed[name] = item.version
    for name, module in CORE.items():
        if installed.get(name) != expected[name]:
            raise ValueError(f"{name} must be {expected[name]} in the isolated directory. Found {installed.get(name, 'missing')}.")
        spec = PathFinder.find_spec(module, [str(packages)])
        if spec is None or spec.origin is None or not Path(spec.origin).resolve().is_relative_to(packages):
            raise ValueError(f"Cannot resolve {module} inside the isolated directory.")
        if module in sys.modules:
            raise ValueError(f"{module} was loaded before release dependency verification.")
    sys.path[:0] = [str(packages), str(ROOT)]
    loaded = {}
    for name, module in CORE.items():
        loaded_module = import_module(module)
        origin = Path(loaded_module.__file__).resolve()
        if loaded_module.__version__ != expected[name] or not origin.is_relative_to(packages):
            raise ValueError(f"Imported {name} conflicts with the release lock or package directory.")
        loaded[name] = {"version": loaded_module.__version__, "origin": str(origin)}
    return {"python": sys.version.split()[0], "interpreter": sys.executable,
            "lock_sha256": hashlib.sha256(lock.read_bytes()).hexdigest(),
            "isolated": bool(sys.flags.isolated), "site_startup_disabled": bool(sys.flags.no_site),
            "user_site_present": False, "packages": loaded}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site-packages", required=True, type=Path)
    parser.add_argument("--diagnostics", type=Path)
    parser.add_argument("--module")
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    try:
        receipt = bind(args.site_packages)
    except (ImportError, OSError, ValueError) as error:
        parser.error(str(error))
    output = json.dumps(receipt, indent=2) + "\n"
    if args.diagnostics:
        args.diagnostics.write_text(output, encoding="utf-8")
    if args.module:
        arguments = args.arguments[1:] if args.arguments[:1] == ["--"] else args.arguments
        sys.argv = [args.module, *arguments]
        runpy.run_module(args.module, run_name="__main__", alter_sys=True)
    elif not args.diagnostics:
        print(output, end="")


if __name__ == "__main__":
    main()
