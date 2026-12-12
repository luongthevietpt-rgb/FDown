"""Tự động cập nhật: kiểm tra GitHub Releases, tải FDown-Setup-x.y.z.exe và cài đặt im lặng."""
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import urllib.request

from .version import GITHUB_REPO, __version__

API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
UA = {"User-Agent": "FDown-Updater", "Accept": "application/vnd.github+json"}


def _ver(s):
    nums = re.findall(r"\d+", s or "")
    return tuple(int(n) for n in nums[:3]) + (0,) * (3 - len(nums[:3]))


def is_frozen():
    return getattr(sys, "frozen", False)


class Updater:
    def __init__(self, log):
        self.log = log
        self.state = {"current": __version__, "latest": None, "available": False, "checked": False,
                      "notes": "", "url": f"https://github.com/{GITHUB_REPO}/releases/latest",
                      "can_install": False, "installing": False, "progress": 0, "status": ""}
        self._asset = None

    def check(self):
        try:
            req = urllib.request.Request(API, headers=UA)
            with urllib.request.urlopen(req, timeout=15) as r:
                data = json.loads(r.read().decode("utf-8"))
        except Exception as e:
            self.state["checked"] = True
            return {**self.state, "error": "Không kết nối được GitHub" if "404" not in str(e) else "Chưa có bản phát hành"}
        tag = data.get("tag_name", "")
        asset = next((a for a in data.get("assets", []) if a["name"].lower().endswith(".exe")), None)
        notes = (data.get("body") or "").strip().splitlines()
        self._asset = asset
        self.state.update(
            latest=tag.lstrip("vV"), checked=True, url=data.get("html_url") or self.state["url"],
            available=_ver(tag) > _ver(__version__),
            notes=next((n.strip("-* #") for n in notes if n.strip("-* #")), ""),
            can_install=bool(asset) and is_frozen(),
        )
        if self.state["available"]:
            self.log(f"Có bản mới v{self.state['latest']} (đang dùng v{__version__}).")
        return dict(self.state)

    def check_async(self):
        threading.Thread(target=self.check, daemon=True).start()

    def install(self, before_exit=None):
        if self.state["installing"]:
            return
        if not self._asset:
            self.check()
        if not self._asset or not is_frozen():
            raise RuntimeError("Bản chạy từ mã nguồn: hãy tải bộ cài mới trên GitHub")
        self.state.update(installing=True, progress=0, status="Đang tải bản cập nhật...")
        threading.Thread(target=self._run, args=(before_exit,), daemon=True).start()

    def _run(self, before_exit):
        a = self._asset
        dest = os.path.join(tempfile.gettempdir(), a["name"])
        try:
            req = urllib.request.Request(a["browser_download_url"], headers={"User-Agent": "FDown-Updater"})
            with urllib.request.urlopen(req, timeout=60) as r, open(dest + ".part", "wb") as f:
                total = int(r.headers.get("Content-Length") or a.get("size") or 0)
                done = 0
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    if total:
                        self.state["progress"] = int(done * 100 / total)
            if a.get("size") and os.path.getsize(dest + ".part") != a["size"]:
                raise RuntimeError("File tải về không đầy đủ")
            os.replace(dest + ".part", dest)
            self.state["status"] = "Đang cài đặt, app sẽ tự mở lại..."
            self.log(f"Đã tải {a['name']}, bắt đầu cài đặt.")
            if before_exit:
                before_exit()
            # Inno Setup: cài im lặng, đóng app cũ, cài xong tự mở lại (mục [Run] postinstall)
            subprocess.Popen([dest, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"],
                             close_fds=True, creationflags=0x00000008)  # DETACHED_PROCESS
            threading.Timer(1.0, lambda: os._exit(0)).start()
        except Exception as e:
            self.state.update(installing=False, status="", progress=0)
            self.log(f"Cập nhật lỗi: {e}")
