# PyInstaller build for the Windows app:  pyinstaller leiloes_app.spec
# Produces dist/PreencherLeiloes.exe (single file, no console window).
from PyInstaller.utils.hooks import collect_all

pw_datas, pw_binaries, pw_hidden = collect_all("playwright")  # includes the Node driver

a = Analysis(
    ["leiloes_app.py"],
    pathex=["."],
    binaries=pw_binaries,
    datas=[("prompts", "prompts"), *pw_datas],
    hiddenimports=pw_hidden,
    excludes=["pytest", "tests"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name="PreencherLeiloes",
    console=False,
    upx=False,
)
