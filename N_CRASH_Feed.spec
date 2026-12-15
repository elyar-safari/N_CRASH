# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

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


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['torch', 'functorch', 'torchgen'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='N_CRASH_Feed',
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
    name='N_CRASH_Feed',
)
