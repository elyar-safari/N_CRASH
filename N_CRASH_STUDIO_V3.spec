# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all, copy_metadata
import hashlib
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys

datas = []
binaries = []
# PyTorch lives in the optional runtime outside the frozen archive.
hiddenimports = ['cProfile', 'profile', 'pstats', 'unittest.mock']
# The benchmark loads these optional estimators dynamically.
hiddenimports += ['catboost', 'lightgbm', 'xgboost']
# Canonical PyInstaller Qt WebEngine hooks collect QtWebEngineProcess.exe,
# the Chromium resource packs, ICU data, locales, and linked Qt libraries.
hiddenimports += ['PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets']
tmp_ret = collect_all('playwright')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('winrt')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
# Fitted model receipts read distribution versions in the frozen application.
for package in ('numpy', 'scipy', 'scikit-learn', 'statsmodels', 'threadpoolctl', 'gplearn',
                'catboost', 'lightgbm', 'xgboost', 'hmmlearn', 'optuna', 'tzdata'):
    datas += copy_metadata(package)

source_root = Path(SPECPATH)
edition = os.environ.get("N_CRASH_BUILD_EDITION", "V3")
if edition not in {"V3", "V4"}:
    raise ValueError("N_CRASH_BUILD_EDITION must be V3 or V4")
release_name = "N_CRASH_RESEARCH_STUDIO_V4" if edition == "V4" else "N_CRASH_STUDIO_FINAL"
if edition == "V4":
    for package in ("charset-normalizer", "matplotlib", "psutil", "reportlab", "sympy"):
        datas += copy_metadata(package)
    datas.append((str(source_root / "docs/verification/v4-auto-formula-20261204/AUTO_FORMULA_USER_GUIDE.md"), "guides"))
    datas.append((str(source_root / "docs/verification/v4-final-integration-20261204/USER_GUIDE.md"), "guides"))
    datas.append((str(source_root / "docs/verification/v4-remaining-20261204/USER_GUIDE.md"), "guides/remaining-math"))
    datas.append((str(source_root / "docs/verification/v4-consolidated-20261205/USER_GUIDE.md"), "guides/consolidated"))
    datas.append((str(source_root / "docs/verification/v4-final-closeout-20261205/USER_GUIDE.md"), "guides/final-closeout"))
    datas.append((str(source_root / "docs/verification/v4-local-engineering-20261205/USER_GUIDE.md"), "guides/local-engineering"))
    datas.append((str(source_root / "docs/verification/v4-stable-candidate-20261205/USER_GUIDE.md"), "guides/stable-candidate"))
    datas.append((str(source_root / "docs/verification/v4-statistical-completion-20261205/UPDATED_USER_GUIDE.md"), "guides/statistical-completion"))
    datas.append((str(source_root / "n_crash/pysr_worker.py"), "pysr-source"))
    datas.append((str(source_root / "reports/time-research/ROUND_ID_RESEARCH_PROTOCOL.md"), "reports/time-research"))
sources = [source_root / "main.py", *sorted((source_root / "n_crash").rglob("*.py"))]
modules = {item.relative_to(source_root).as_posix(): hashlib.sha256(item.read_bytes()).hexdigest()
           for item in sources}
fingerprint = hashlib.sha256(json.dumps(modules, sort_keys=True).encode()).hexdigest()
qt_dir = Path(find_spec("PySide6").origin).parent
crt_files = {name.casefold(): qt_dir / name for name in ("VCRUNTIME140.dll", "VCRUNTIME140_1.dll")}
qt_webengine_files = {name: qt_dir / name for name in ("Qt6Core.dll", "Qt6WebEngineCore.dll",
                      "Qt6WebEngineWidgets.dll", "QtWebEngineCore.pyd", "QtWebEngineProcess.exe")}
python_version = sys.version.split()[0]
python_dll = Path(sys.base_prefix) / f"python{sys.version_info.major}{sys.version_info.minor}.dll"
openssl_files = {name: Path(sys.base_prefix) / "DLLs" / name
                 for name in ("libcrypto-3-x64.dll", "libssl-3-x64.dll")
                 if (Path(sys.base_prefix) / "DLLs" / name).is_file()}
build_inputs = {"source": fingerprint,
                "spec": hashlib.sha256((source_root / "N_CRASH_STUDIO_V3.spec").read_bytes()).hexdigest(),
                "constraints": hashlib.sha256((source_root / "requirements-studio-lock.txt").read_bytes()).hexdigest(),
                "runtime": {name: hashlib.sha256(path.read_bytes()).hexdigest()
                            for name, path in {**crt_files, **openssl_files, **qt_webengine_files,
                                               python_dll.name: python_dll}.items()},
                "python_version": python_version, "edition": edition}
build_fingerprint = hashlib.sha256(json.dumps(build_inputs, sort_keys=True).encode()).hexdigest()
try:
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source_root, stderr=subprocess.DEVNULL,
                                       text=True).strip()
except (OSError, subprocess.CalledProcessError):
    revision = None
identity = Path(workpath) / "build-identity.json"
identity.parent.mkdir(parents=True, exist_ok=True)
identity.write_text(json.dumps({"source_sha256": fingerprint, "build_sha256": build_fingerprint,
                                "revision": revision, "modules": modules, "build_inputs": build_inputs}), encoding="utf-8")
datas.append((str(identity), "."))

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={"matplotlib": {"backends": ["Agg"]}},
    runtime_hooks=[],
    excludes=['torch', 'functorch', 'torchgen', 'pysr', 'juliacall', 'juliapkg'],
    noarchive=False,
    optimize=0,
)
# The bootloader may load the top-level CRT before importing Qt. Keep it
# aligned with the signed Qt wheel's redistributable instead of Python's older copy.
# Qt 6.11 uses the Windows ICU C ABI. A third-party DLL of the same name
# selected from PATH can export version-suffixed symbols and shadow Windows ICU.
runtime_files = {**crt_files, **openssl_files}
a.binaries = [entry for entry in a.binaries if entry[0].casefold() not in (*runtime_files, "icuuc.dll")]
a.binaries.extend((name, str(path), "BINARY") for name, path in runtime_files.items())
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=release_name,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name=release_name,
)

