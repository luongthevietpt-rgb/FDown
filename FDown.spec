# -*- mode: python ; coding: utf-8 -*-
# Build: pyinstaller FDown.spec  -> dist/FDown/FDown.exe
from PyInstaller.utils.hooks import collect_submodules, collect_data_files

hidden = collect_submodules("yt_dlp") + collect_submodules("curl_cffi")
datas = [("web", "web"), ("logo.ico", ".")] + collect_data_files("curl_cffi")

a = Analysis(
    ["app.py"],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hidden,
    excludes=["matplotlib", "numpy", "pandas", "PIL", "pytest", "requests"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="FDown",
    icon="logo.ico",
    console=False,
    upx=False,
    version="installer/version_info.txt",
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="FDown")
