# PyInstaller recipe for the one-file Windows program. Build it with build_windows.bat (or: pyinstaller WeexBot.spec).
from PyInstaller.utils.hooks import collect_data_files

datas = [("tb/web", "tb/web"), ("config.example.toml", "."), ("README.md", ".")]
datas += collect_data_files("certifi")          # the certificate list used for https connections

a = Analysis(
    ["run.py"],
    pathex=["."],
    datas=datas,
    hiddenimports=["pystray._win32"],
    excludes=["ccxt.pro", "ccxt.async_support", "tkinter", "numpy", "pandas", "matplotlib", "playwright", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name="WeexBot",
    icon="tb/web/app.ico",
    console=False,            # no black window; what would be printed goes to bot.log in the settings folder
    upx=False,                # packed programs are flagged by antivirus more often
)
