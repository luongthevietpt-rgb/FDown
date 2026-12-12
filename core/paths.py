import os
import shutil
import sys
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)

if FROZEN:
    # bản cài đặt (PyInstaller): file giao diện nằm trong gói, dữ liệu người dùng ở %LOCALAPPDATA%\FDown
    ROOT = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    APP_DIR = Path(sys.executable).resolve().parent
    DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "FDown"
else:
    ROOT = Path(__file__).resolve().parent.parent
    APP_DIR = ROOT
    DATA_DIR = ROOT / "data"

WEB_DIR = ROOT / "web"
PROFILE_DIR = DATA_DIR / "browser_profile"
UI_PROFILE_DIR = DATA_DIR / "ui_profile"
COOKIE_FILE = DATA_DIR / "cookies.txt"
SETTINGS_FILE = DATA_DIR / "settings.json"
LOG_FILE = DATA_DIR / "fdown.log"
BIN_DIRS = [APP_DIR / "bin", ROOT / "bin"]

DATA_DIR.mkdir(parents=True, exist_ok=True)
PROFILE_DIR.mkdir(exist_ok=True)


def find_tool(name):
    for d in BIN_DIRS:
        local = d / f"{name}.exe"
        if local.exists():
            return str(local)
    return shutil.which(name)


def default_download_dir():
    return str(Path(os.path.expanduser("~")) / "Downloads" / "FDown")
