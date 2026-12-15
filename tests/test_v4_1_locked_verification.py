"""Regression controls for the source-only release dependency launcher."""

import json
import os
from pathlib import Path
import subprocess
import sys

import numpy


ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "scripts/run_v4_1_locked_verification.py"


def launch(directory, *extra, env=None, isolated=True):
    flags = ("-I", "-S", "-B") if isolated else ("-B",)
    return subprocess.run([sys.executable, *flags, str(LAUNCHER), "--site-packages", str(directory), *extra],
                          cwd=ROOT, env=env, capture_output=True, text=True, timeout=45)


def test_ignores_injected_pythonpath_userbase_and_pth(tmp_path):
    original_env = dict(os.environ)
    injected = tmp_path / "injected"
    injected.mkdir()
    for module in ("numpy", "scipy", "sklearn", "sitecustomize"):
        (injected / (module + ".py")).write_text("raise RuntimeError('unexpected import')\n", encoding="utf-8")
    user_base = tmp_path / "user"
    user_packages = user_base / f"Python{sys.version_info.major}{sys.version_info.minor}" / "site-packages"
    user_packages.mkdir(parents=True)
    marker = tmp_path / "pth-loaded"
    (user_packages / "unsafe.pth").write_text(f"import pathlib; pathlib.Path({str(marker)!r}).touch()\n", encoding="utf-8")
    env = original_env | {"PYTHONPATH": str(injected), "PYTHONUSERBASE": str(user_base)}
    packages = Path(numpy.__file__).resolve().parents[1]
    from scripts.run_v4_1_locked_verification import locked_versions

    if numpy.__version__ != locked_versions(ROOT / "requirements-studio-lock.txt")["numpy"]:
        # The full positive check belongs to the release runtime. A mismatched source runtime must fail closed.
        assert launch(packages, env=env).returncode != 0
        return
    run = launch(packages, env=env)
    assert run.returncode == 0, run.stderr
    assert not marker.exists()
    receipt = json.loads(run.stdout)
    assert receipt["isolated"] and receipt["site_startup_disabled"] and not receipt["user_site_present"]
    assert {name: item["version"] for name, item in receipt["packages"].items()} == locked_versions(ROOT / "requirements-studio-lock.txt")
    assert all(Path(item["origin"]).is_relative_to(packages) for item in receipt["packages"].values())


def test_refuses_unlocked_directory_before_loading_poisoned_module(tmp_path):
    marker = tmp_path / "loaded"
    package = tmp_path / "numpy"
    package.mkdir()
    (package / "__init__.py").write_text(f"open({str(marker)!r}, 'w').close()\n", encoding="utf-8")
    metadata = tmp_path / "numpy-1.26.4.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text("Name: numpy\nVersion: 1.26.4\n", encoding="utf-8")
    failure = launch(tmp_path)
    assert failure.returncode == 2
    assert "numpy must be 2.2.6" in failure.stderr
    assert not marker.exists()


def test_refuses_normal_startup_and_explicit_user_site(tmp_path):
    import site

    unisolated = launch(tmp_path, isolated=False)
    assert unisolated.returncode == 2 and "-I -S -B" in unisolated.stderr
    user_site = Path(site.getusersitepackages())
    if user_site.is_dir():
        failure = launch(user_site)
        assert failure.returncode == 2 and "explicitly provisioned" in failure.stderr
