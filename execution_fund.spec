# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（单目录模式，Windows 10/11 64 位）。

构建：
    pyinstaller --noconfirm --clean execution_fund.spec

产物：
    dist/执行款核算与分配工具/执行款核算与分配工具.exe
"""

from PyInstaller.utils.hooks import collect_submodules

datas = [
    ("app/rules/rules.json", "app/rules"),
    ("app/rules/lpr_seed.json", "app/rules"),
]

hiddenimports = collect_submodules("sqlcipher3") + [
    "sqlcipher3.dbapi2",
    "sqlite3",
]

a = Analysis(
    ["run.py"],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "pandas", "PIL", "pytest"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="执行款核算与分配工具",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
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
    upx=False,
    upx_exclude=[],
    name="执行款核算与分配工具",
)
