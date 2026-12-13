"""FDown - Tải hàng loạt video Facebook, TikTok, YouTube. Chạy: python app.py"""
import json
import mimetypes
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from core.paths import WEB_DIR, UI_PROFILE_DIR, LOG_FILE, FROZEN

# bản đóng gói không có console: ghi log ra file để tránh lỗi khi in
if sys.stdout is None or sys.stderr is None or FROZEN:
    _log = open(LOG_FILE, "a", encoding="utf-8", buffering=1)
    sys.stdout = _log
    sys.stderr = _log
else:
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass



def _ascii_cacert():
    """libcurl (curl_cffi, dùng cho TikTok) không đọc được file chứng chỉ nằm trong đường dẫn có dấu."""
    try:
        import certifi
        src = certifi.where()
    except Exception:
        return
    if src.isascii() or os.environ.get("CURL_CA_BUNDLE"):
        return
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        if ctypes.windll.kernel32.GetShortPathNameW(src, buf, 1024) and buf.value.isascii():
            os.environ["CURL_CA_BUNDLE"] = buf.value
            return
    except Exception:
        pass
    import shutil
    import tempfile
    for base in (tempfile.gettempdir(), os.environ.get("PUBLIC", ""), os.environ.get("ProgramData", "")):
        if not base or not base.isascii():
            continue
        try:
            dst = os.path.join(base, "FDown", "cacert.pem")
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(src, dst)
            os.environ["CURL_CA_BUNDLE"] = dst
            return
        except OSError:
            continue


_ascii_cacert()
from core.engine import Engine
from core import license as LIC
from core.telegram import TelegramControl

ENGINE = Engine()
TG = TelegramControl(ENGINE)
ENGINE.tg = TG
LAST_PING = [time.time()]
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("text/javascript", ".js")


def pick_folder(initial):
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    path = filedialog.askdirectory(initialdir=initial, title="Chọn thư mục lưu video")
    root.destroy()
    return path


def pick_file():
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    path = filedialog.askopenfilename(title="Chọn file cookies.txt", filetypes=[("Cookies", "*.txt"), ("Tất cả", "*.*")])
    root.destroy()
    return path


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, data, code=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/api/state":
            LAST_PING[0] = time.time()
            since = int((parse_qs(u.query).get("v") or ["-1"])[0])
            return self._json(ENGINE.snapshot(since))
        rel = "index.html" if u.path in ("/", "") else u.path.lstrip("/")
        f = (WEB_DIR / rel).resolve()
        if WEB_DIR not in f.parents or not f.is_file():
            self.send_error(404)
            return
        data = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", (mimetypes.guess_type(str(f))[0] or "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        # chỉ nhận request từ chính giao diện FDown
        origin = self.headers.get("Origin", "")
        if origin and not origin.startswith(("http://127.0.0.1", "http://localhost")):
            return self._json({"error": "forbidden"}, 403)
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            body = {}
        path = urlparse(self.path).path
        try:
            res = self.route(path, body)
            self._json(res if res is not None else {"ok": True})
        except Exception as e:
            self._json({"error": str(e)}, 400)

    def route(self, path, b):
        e = ENGINE
        if path == "/api/scan":
            e.start_scan(b.get("url", ""), b.get("kinds"), b.get("limit", 0), b.get("clear", True))
        elif path == "/api/stop_scan":
            e.stop_scan()
        elif path == "/api/download":
            return {"count": e.start_download(b.get("ids", []))}
        elif path == "/api/cancel":
            e.cancel_download()
        elif path == "/api/remove":
            e.remove(b.get("ids", []))
        elif path == "/api/settings":
            tg_keys = ("tg_enabled", "tg_token")
            changed = any(k in b and b[k] != e.settings.get(k) for k in tg_keys)
            e.save_settings(b)
            if changed:
                TG.apply()
        elif path == "/api/tg_unpair":
            TG.unpair()
        elif path == "/api/tg_panel":
            TG.pin_panel(new=True)
        elif path == "/api/license":
            return e.license_status(force=True)
        elif path == "/api/activate":
            r = LIC.activate(b.get("key", ""))
            e.license_status(force=True)
            return r
        elif path == "/api/login":
            e.login()
        elif path == "/api/logout":
            e.logout()
        elif path == "/api/login_dy":
            e.login_dy()
        elif path == "/api/logout_dy":
            e.logout_dy()
        elif path == "/api/import_cookies":
            p = pick_file()
            if p:
                e.import_cookies(Path(p).read_text(encoding="utf-8", errors="ignore"))
            return {"path": p}
        elif path == "/api/pick_folder":
            p = pick_folder(e.settings["folder"])
            if p:
                e.save_settings({"folder": os.path.normpath(p)})
            return {"folder": e.settings["folder"]}
        elif path == "/api/open":
            target = b.get("path") or e.settings["folder"]
            os.makedirs(e.settings["folder"], exist_ok=True)
            if b.get("select") and os.path.exists(target):
                subprocess.Popen(["explorer", "/select,", os.path.normpath(target)])
            else:
                os.startfile(target if os.path.isdir(target) else os.path.dirname(target) or e.settings["folder"])
        elif path == "/api/update_check":
            return e.updater.check()
        elif path == "/api/update_install":
            e.cancel_download()
            e.updater.install()
        elif path == "/api/copy":
            subprocess.run("clip", input=str(b.get("text", "")).encode("utf-16-le"), check=False)
        elif path == "/api/quit":
            threading.Timer(0.3, lambda: os._exit(0)).start()
        else:
            raise ValueError("Không có API này")


def free_port(pref=17890):
    for p in range(pref, pref + 50):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    return 0


def find_browser():
    cands = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    ]
    return next((c for c in cands if os.path.exists(c)), None)


def watchdog():
    # tự tắt khi cửa sổ giao diện đã đóng
    while True:
        time.sleep(5)
        if time.time() - LAST_PING[0] > 20 and ENGINE.dl_pool is None and not ENGINE.updater.state["installing"]:
            os._exit(0)


def main():
    port = free_port()
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    print(f"FDown đang chạy tại {url}")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    br = find_browser()
    if "--no-window" in sys.argv:
        pass
    elif br and "--browser" not in sys.argv:
        subprocess.Popen([br, f"--app={url}", f"--user-data-dir={UI_PROFILE_DIR}", "--window-size=1360,880",
                          "--no-first-run", "--no-default-browser-check"])
    else:
        webbrowser.open(url)
    if ENGINE.settings.get("tg_enabled") and ENGINE.settings.get("tg_token"):
        TG.start()
    if ENGINE.settings.get("auto_update", True):
        threading.Timer(3, ENGINE.updater.check_async).start()
    if "--keep" not in sys.argv:
        threading.Thread(target=watchdog, daemon=True).start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
