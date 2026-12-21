# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec do Monitor de Ofertas (GUI) -> dist\MonitorDeOfertas.exe (arquivo único, sem console).
# Gere com:  .\build.ps1   (ou: python -m PyInstaller MonitorDeOfertas.spec --clean --noconfirm)
from PyInstaller.utils.hooks import collect_data_files, collect_submodules
from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct,
                                                 StringTable, VarFileInfo, VarStruct,
                                                 VSVersionInfo)

APP_NAME = "MonitorDeOfertas"
VERSION = (1, 0, 0, 0)
VERSION_STR = ".".join(map(str, VERSION))

datas = []
datas += collect_data_files("customtkinter")          # temas .json, fontes, ícones
datas += collect_data_files("tzdata")                 # zoneinfo: America/Sao_Paulo no Windows
datas += [("monitor/gui/assets", "monitor/gui/assets")]               # icon.ico (theme.resource_path)

hiddenimports = []
hiddenimports += collect_submodules("tzdata")          # zoneinfo importa tzdata.zoneinfo.* por nome
hiddenimports += ["matplotlib.backends.backend_tkagg", "matplotlib.backends.backend_agg",
                  "PIL._tkinter_finder"]

excludes = [
    # backends do matplotlib / toolkits gráficos que não usamos (só TkAgg)
    "matplotlib.backends.backend_qt", "matplotlib.backends.backend_qtagg",
    "matplotlib.backends.backend_qtcairo", "matplotlib.backends.backend_qt5",
    "matplotlib.backends.backend_qt5agg", "matplotlib.backends.backend_qt5cairo",
    "matplotlib.backends.backend_gtk3", "matplotlib.backends.backend_gtk3agg",
    "matplotlib.backends.backend_gtk3cairo", "matplotlib.backends.backend_gtk4",
    "matplotlib.backends.backend_gtk4agg", "matplotlib.backends.backend_gtk4cairo",
    "matplotlib.backends.backend_wx", "matplotlib.backends.backend_wxagg",
    "matplotlib.backends.backend_wxcairo", "matplotlib.backends.backend_macosx",
    "matplotlib.backends.backend_webagg", "matplotlib.backends.backend_webagg_core",
    "matplotlib.backends.backend_nbagg", "matplotlib.backends.backend_pgf",
    "matplotlib.backends.backend_ps", "matplotlib.backends.backend_svg",
    "matplotlib.backends.backend_pdf", "matplotlib.backends.backend_cairo",
    "matplotlib.backends.backend_template", "matplotlib.tests", "matplotlib.testing",
    "PyQt5", "PyQt6", "PySide2", "PySide6", "qtpy", "sip", "wx", "gi", "cairo", "tornado",
    # ferramentas de desenvolvimento / científicas pesadas
    "IPython", "ipykernel", "jupyter_client", "jupyter_core", "notebook", "nbformat",
    "pytest", "_pytest", "pluggy", "py", "hypothesis",
    "numpy.tests", "numpy.testing", "numpy.f2py", "numpy.distutils",
    "scipy", "pandas", "sympy", "PIL.ImageQt",
    "pydoc_data", "lib2to3", "test", "tkinter.test", "idlelib", "turtledemo",
]

version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=VERSION, prodvers=VERSION, mask=0x3F, flags=0x0,
                      OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
    kids=[
        StringFileInfo([StringTable("041604B0", [
            StringStruct("CompanyName", "Monitor de Ofertas"),
            StringStruct("FileDescription", "Monitor de Ofertas"),
            StringStruct("FileVersion", VERSION_STR),
            StringStruct("InternalName", APP_NAME),
            StringStruct("OriginalFilename", APP_NAME + ".exe"),
            StringStruct("ProductName", "Monitor de Ofertas"),
            StringStruct("ProductVersion", VERSION_STR),
        ])]),
        VarFileInfo([VarStruct("Translation", [0x0416, 1200])]),
    ],
)

a = Analysis(
    ["app.py"],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={"matplotlib": {"backends": ["TkAgg"]}},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="monitor/gui/assets/icon.ico",
    version=version_info,
)
