# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec for the QSL-2101 PAR monitor.

Build with:   python -m PyInstaller --noconfirm --clean PAR_monitor.spec
or just run:  build_exe.bat

Environment switches (build_exe.bat sets these for you):
    PAR_ONEFILE=0   build a folder instead of a single .exe (starts faster)
    PAR_CONSOLE=1   keep a console window so tracebacks are visible
"""
import os

ONEFILE = os.environ.get("PAR_ONEFILE", "1") != "0"
CONSOLE = os.environ.get("PAR_CONSOLE", "0") == "1"

hiddenimports = [
    "qsl2101",                          # the driver module next to the GUI
    "serial.tools.list_ports",
    "serial.tools.list_ports_windows",
    "matplotlib.backends.backend_qtagg",
]

# Qt ships a lot we never touch; dropping it keeps the build to a sane size.
excludes = [
    "tkinter", "PyQt5", "PyQt6", "PySide2",
    "IPython", "jupyter", "notebook", "pytest", "sphinx",
    "pandas", "scipy", "PIL.ImageQt",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
    "PySide6.QtQuick", "PySide6.QtQuick3D", "PySide6.QtQml", "PySide6.QtQuickWidgets",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.Qt3DExtras",
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtPdf",
    "PySide6.QtPdfWidgets", "PySide6.QtBluetooth", "PySide6.QtPositioning",
    "PySide6.QtDesigner", "PySide6.QtHelp", "PySide6.QtSql", "PySide6.QtTest",
]

a = Analysis(
    ["PAR_monitor_gui.py"],
    pathex=["."],
    binaries=[],
    datas=[("PAR_monitor_help.md", ".")],     # opened by Help > User guide (F1)
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)

if ONEFILE:
    exe = EXE(
        pyz, a.scripts, a.binaries, a.datas, [],
        name="PAR_monitor",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        runtime_tmpdir=None,
        console=CONSOLE,
    )
else:
    exe = EXE(
        pyz, a.scripts, [],
        exclude_binaries=True,
        name="PAR_monitor",
        debug=False,
        strip=False,
        upx=False,
        console=CONSOLE,
    )
    coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="PAR_monitor")
