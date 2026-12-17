"""Quản lý trạng thái: danh sách video, lấy thông tin (yt-dlp) và tải song song."""
import copy
import json
import re
import shutil
import tempfile
import os
import random
import subprocess
import threading
import time
from contextlib import nullcontext
from concurrent.futures import ThreadPoolExecutor

import yt_dlp

from . import douyin as DY, platforms, scanner
from . import license as LIC
from .updater import Updater
from .paths import COOKIE_FILE, SETTINGS_FILE, default_download_dir, find_tool

DEFAULT_SETTINGS = {
    "folder": default_download_dir(),
    "quality": "best",        # best | 1080 | 720 | 480 | audio
    "parallel": 3,            # số video tải cùng lúc
    "fragments": 8,           # số luồng / video
    "show_browser": False,
    "kinds": ["video", "reel"],
    "limit": 0,
    "subfolder": True,
    "auto_update": True,
    "tg_enabled": False,
    "tg_token": "",
    "tg_owner": "",
    "tg_panel_id": 0,
    "tg_send_file": False,
}

FORMATS = {
    "best": "bv*+ba/b",
    "1080": "bv*[height<=?1080]+ba/b[height<=?1080]/b",
    "720": "bv*[height<=?720]+ba/b[height<=?720]/b",
    "480": "bv*[height<=?480]+ba/b[height<=?480]/b",
    "audio": "ba/b",
}


class Cancelled(Exception):
    pass


# Facebook hay trả trang thiếu dữ liệu khi bị đọc dồn dập -> thử lại; video cần đăng nhập -> báo rõ, không thử lại
RETRY_RE = re.compile(r"No video found|Cannot parse data|HTTP Error 429|HTTP Error 5\d\d|timed out|Connection (reset|aborted)"
                      r"|Unable to download (webpage|JSON)|Unable to extract", re.I)
LOGIN_RE = re.compile(r"age-restricted|requires authentication|login required|must be logged|log in to|"
                      r"registered users|cookies-from-browser", re.I)
FB_PAGE_LIMIT = 3   # số trang Facebook đọc cùng lúc (file video vẫn tải song song theo cài đặt)


class Engine:
    def __init__(self):
        self.lock = threading.RLock()
        self.items = {}          # id -> dict
        self.order = []          # thứ tự quét (Facebook hiển thị mới nhất trước)
        self.version = 0
        self.logs = []
        self.scan_state = {"running": False, "target": "", "found": 0, "phase": ""}
        self.info_pool = ThreadPoolExecutor(max_workers=8)
        self.yt_pool = ThreadPoolExecutor(max_workers=4)
        self.dl_pool = None
        self.dl_cancel = threading.Event()
        self.fb_gate = threading.Semaphore(FB_PAGE_LIMIT)
        self.scan_stop = threading.Event()
        self.login_running = False
        self.logged_in = scanner.is_logged_in_file()
        self.dy_logged_in = DY.is_logged_in_file()
        self.dy_login_running = False
        self.dy_pool = ThreadPoolExecutor(max_workers=1)   # Douyin dùng cửa sổ trình duyệt: lần lượt từng việc
        self.settings = dict(DEFAULT_SETTINGS)
        if SETTINGS_FILE.exists():
            try:
                self.settings.update(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
            except Exception:
                pass
        self.info_cache = {}     # id -> (time, info dict của yt-dlp)
        self.updater = Updater(self.log)
        self.tg = None            # TelegramControl, gắn từ app.py
        self._lic = (0, None)
        self.ffmpeg = find_tool("ffmpeg")
        self.aria2c = find_tool("aria2c")

    # ---------- tiện ích ----------
    def bump(self):
        self.version += 1

    def log(self, msg):
        with self.lock:
            self.logs.append({"t": time.strftime("%H:%M:%S"), "m": msg})
            self.logs = self.logs[-200:]
            self.bump()

    def save_settings(self, data):
        with self.lock:
            for k in DEFAULT_SETTINGS:
                if k in data:
                    self.settings[k] = data[k]
            self.settings["parallel"] = max(1, min(10, int(self.settings["parallel"])))
            self.settings["fragments"] = max(1, min(32, int(self.settings["fragments"])))
            SETTINGS_FILE.write_text(json.dumps(self.settings, ensure_ascii=False, indent=2), encoding="utf-8")
            self.bump()

    def license_status(self, force=False):
        t, st = self._lic
        if force or st is None or time.time() - t > 30:
            st = LIC.status()
            self._lic = (time.time(), st)
        return st

    def require_license(self):
        if not self.license_status().get("ok"):
            raise RuntimeError("FDown chưa kích hoạt bản quyền (hoặc đã hết hạn dùng thử).")

    def snapshot(self, since=-1):
        with self.lock:
            st = {
                "version": self.version,
                "scan": dict(self.scan_state),
                "logged_in": self.logged_in,
                "login_running": self.login_running,
                "dy_logged_in": self.dy_logged_in,
                "dy_login_running": self.dy_login_running,
                "dy_bookmarklet": DY.BOOKMARKLET,
                "settings": self.settings,
                "logs": self.logs[-60:],
                "tools": {"ffmpeg": bool(self.ffmpeg), "aria2c": bool(self.aria2c)},
                "downloading": self.dl_pool is not None,
                "update": dict(self.updater.state),
                "license": self.license_status(),
                "telegram": self.tg.public_state() if self.tg else {},
            }
            if since != self.version:
                st["items"] = [{k: v for k, v in self.items[i].items() if k != "dl"} for i in self.order]
            return st

    # ---------- đăng nhập ----------
    def login(self):
        if self.login_running:
            return
        self.login_running = True
        self.bump()

        def run():
            try:
                self.logged_in = scanner.login_flow(self.log)
                self.log("Đăng nhập: " + ("OK" if self.logged_in else "chưa thành công"))
            except Exception as e:
                self.log(f"Lỗi đăng nhập: {e}")
            finally:
                self.login_running = False
                self.bump()
        threading.Thread(target=run, daemon=True).start()

    def login_dy(self):
        if self.dy_login_running:
            return
        self.dy_login_running = True
        self.bump()

        def run():
            try:
                self.dy_logged_in = DY.login_flow(self.log)
                self.log("Đăng nhập Douyin: " + ("OK" if self.dy_logged_in else "chưa thành công"))
            except Exception as e:
                self.log(f"Lỗi đăng nhập Douyin: {e}")
            finally:
                self.dy_login_running = False
                self.bump()
        threading.Thread(target=run, daemon=True).start()

    def logout_dy(self):
        DY.logout()
        self.dy_logged_in = False
        self.log("Đã đăng xuất Douyin (xoá cookie Douyin của FDown).")
        self.bump()

    def import_cookies(self, text):
        if "facebook.com" not in text:
            raise ValueError("File cookie không có cookie của facebook.com")
        if not text.lstrip().startswith("#"):
            text = "# Netscape HTTP Cookie File\n" + text
        COOKIE_FILE.write_text(text, encoding="utf-8")
        self.logged_in = scanner.is_logged_in_file()
        self.log("Đã nhập cookies.txt" + (" (đã đăng nhập)" if self.logged_in else " (không thấy c_user)"))

    def logout(self):
        if COOKIE_FILE.exists():
            COOKIE_FILE.unlink()
        import shutil
        from .paths import PROFILE_DIR
        shutil.rmtree(PROFILE_DIR, ignore_errors=True)
        PROFILE_DIR.mkdir(exist_ok=True)
        self.logged_in = False
        self.log("Đã đăng xuất, xoá cookie.")

    # ---------- quét ----------
    def start_scan(self, target, kinds=None, limit=0, clear=True):
        if self.scan_state["running"]:
            raise RuntimeError("Đang quét, vui lòng đợi")
        target = (target or "").strip()
        if not target:
            raise ValueError("Bạn chưa nhập link")
        self.require_license()
        links = re.findall(r"https?://[^\s<>\"']+", target)
        if len(links) > 1:
            if self.scan_state["running"]:
                raise RuntimeError("Đang quét, vui lòng đợi")
            return self._start_multi(links, clear)
        if len(links) == 1 and links[0] != target:
            target = links[0]   # vd. đoạn chữ chia sẻ của app Douyin/TikTok có kèm link
        platform, url, single = platforms.resolve(target)
        if platform == "fb":
            fb_single = scanner.detect_single(target)
            if not fb_single:
                scanner.normalize_target(target)  # kiểm tra link trước khi chạy
        if clear:
            with self.lock:
                self.items = {k: v for k, v in self.items.items() if v["status"] in ("downloading", "queued")}
                self.order = [i for i in self.order if i in self.items]
                self.bump()
        if platform == "fb" and fb_single:
            kind, vid = fb_single
            self.add_items([{"id": vid, "kind": kind, "platform": "fb", "url": scanner.canonical_url(kind, vid), "owner": "Facebook"}])
            return vid
        if platform == "dy" and single:
            vid = single[1]
            self.add_items([{"id": f"dy_{vid}", "vid": vid, "kind": "video", "platform": "dy", "url": url,
                             "owner": "Douyin", "title": f"Douyin {vid}"}])
            return f"dy_{vid}"
        if single:
            kind, vid = single
            key = f"{platform}_{vid or abs(hash(url))}"
            self.add_items([{"id": key, "vid": vid, "kind": kind, "platform": platform,
                             "url": platforms.single_url(platform, kind, vid, url),
                             "owner": "YouTube" if platform == "yt" else "TikTok"}], force_info=True)
            return key
        kinds = kinds or self.settings["kinds"]
        self.scan_stop.clear()
        pname = {"fb": "Facebook", "yt": "YouTube", "tt": "TikTok", "dy": "Douyin"}[platform]
        self.scan_state = {"running": True, "target": target, "found": 0, "platform": platform,
                           "phase": "Đang mở trình duyệt..." if platform in ("fb", "dy") else f"Đang kết nối {pname}..."}
        self.bump()

        def run():
            try:
                if platform == "fb":
                    hl = not self.settings["show_browser"]
                    args = (target, kinds, int(limit or 0), hl, self.add_items, self._scan_log, self.scan_stop)
                    n, name = 0, None
                    if self.login_running or scanner._browser_lock.locked():
                        self._scan_log("Cửa sổ đăng nhập Facebook đang mở — quét ở chế độ khách (không đăng nhập).")
                    elif not scanner.is_logged_in_file():
                        self._scan_log("Chưa đăng nhập Facebook — quét ở chế độ khách.")
                    else:
                        try:
                            name, n = scanner.scan(*args)
                        except Exception as ex:
                            self.log(f"Trình duyệt FDown đang bận ({str(ex)[:80]}) — chuyển sang chế độ khách.")
                        self.logged_in = scanner.is_logged_in_file()
                    if n == 0 and not self.scan_stop.is_set():
                        if name is not None:
                            self._scan_log("Không thấy video với tài khoản hiện tại — thử lại ở chế độ khách (không đăng nhập)...")
                        name, n = scanner.scan(*args, guest=True)
                elif platform == "dy":
                    name, n = DY.scan(url, int(limit or 0), self.add_items, self._scan_log, self.scan_stop)
                    self.dy_logged_in = DY.is_logged_in_file()
                else:
                    name, n = platforms.scan(platform, url, kinds, int(limit or 0),
                                             self.add_items, self._scan_log, self.scan_stop)
                self.log(f"Quét xong {name} ({pname}): {n} video.")
                if n == 0:
                    tip = {"fb": "Trang này có thể chỉ hiện video khi đăng nhập — bấm 'Đăng nhập Facebook' rồi quét lại.",
                       "dy": "Lấy cả kênh Douyin bằng nút 'Lấy link Douyin' (⚙ Cài đặt → Douyin) rồi dán vào FDown."}.get(
                    platform, "Kiểm tra lại link kênh hoặc thử lại sau ít phút.")
                    self.log("Không tìm thấy video. " + tip)
            except Exception as e:
                self.log(f"Lỗi khi quét: {e}")
            finally:
                self.scan_state["running"] = False
                self.scan_state["phase"] = "Hoàn tất"
                self.bump()
        threading.Thread(target=run, daemon=True).start()

    def _scan_log(self, m):
        self.scan_state["phase"] = m
        self.log(m)

    def stop_scan(self):
        self.scan_stop.set()

    def add_items(self, lst, force_info=False, dy_fetch=True):
        dy_wait = []
        with self.lock:
            for it in lst:
                if it["id"] in self.items:
                    continue
                base = {"title": "", "thumb": "", "views": None, "duration": None, "timestamp": None,
                        "status": "info", "progress": 0, "speed": 0, "eta": None, "size": None, "platform": "fb",
                        "file": "", "error": "", "idx": len(self.order), "width": None, "height": None}
                base.update({k: v for k, v in it.items() if v not in (None, "")})
                p = base["platform"]
                self.items[it["id"]] = base
                self.order.append(it["id"])
                # TikTok đã có đủ thông tin từ danh sách; FB/YouTube cần lấy thêm ngày đăng, view...
                if p == "dy":
                    if base.get("dl"):
                        base["status"] = "ready"
                    else:
                        base["status"] = "info"
                        dy_wait.append(it["id"])
                    continue
                need = force_info or p == "fb" or (p == "yt") or not base.get("timestamp")
                if need:
                    (self.yt_pool if p == "yt" else self.info_pool).submit(self._fetch_info, it["id"])
                else:
                    base["status"] = "ready"
            self.scan_state["found"] = len(self.order)
            self.bump()
        if dy_wait and dy_fetch:
            self.dy_pool.submit(self._fetch_dy_many, dy_wait)   # cả loạt trong 1 cửa sổ trình duyệt

    def _ydl_base(self, platform="fb"):
        o = {"quiet": True, "no_warnings": True, "noprogress": True, "retries": 10,
             "fragment_retries": 10, "socket_timeout": 30, "noplaylist": True}
        # chỉ gửi cookie khi đã đăng nhập thật (có c_user): cookie khách cũ hay bị Facebook đưa vào checkpoint
        if platform == "fb" and scanner.is_logged_in_file():
            # mỗi lượt dùng 1 bản sao cookie để các luồng không ghi đè file gốc cùng lúc
            fd, tmp = tempfile.mkstemp(suffix=".txt", prefix="fdc_")
            os.close(fd)
            shutil.copyfile(COOKIE_FILE, tmp)
            o["cookiefile"] = tmp
        if self.ffmpeg:
            o["ffmpeg_location"] = self.ffmpeg
        return o

    def _extract(self, ydl, url, platform, cancel=None):
        """extract_info(download=False) có giới hạn số trang Facebook cùng lúc + tự thử lại khi bị chặn tạm."""
        tries = 4 if platform == "fb" else 2
        for n in range(tries):
            if cancel and cancel():
                raise Cancelled()
            try:
                with (self.fb_gate if platform == "fb" else nullcontext()):
                    return ydl.extract_info(url, download=False)
            except Cancelled:
                raise
            except Exception as e:
                msg = str(e)
                jar = getattr(ydl, "cookiejar", None)
                if platform == "fb" and jar is not None and len(jar) and ("checkpoint" in msg or n == 1):
                    jar.clear()   # tài khoản bị Facebook chặn tạm -> thử như khách (video công khai vẫn tải được)
                    continue
                if LOGIN_RE.search(msg) or not RETRY_RE.search(msg) or n == tries - 1:
                    raise
                time.sleep(3 * 2 ** n + random.random() * 3)

    @staticmethod
    def _cleanup(o):
        c = o.get("cookiefile")
        if c and os.path.basename(c).startswith("fdc_"):
            try:
                os.remove(c)
            except OSError:
                pass

    def _fetch_dy(self, key):
        return self._fetch_dy_many([key]) > 0

    def _fetch_dy_many(self, keys, stop=None):
        items = {self.items[k]["vid"]: self.items[k] for k in keys if k in self.items}
        if not items:
            return 0
        self.log(f"Douyin: đang lấy {len(items)} video (cửa sổ trình duyệt sẽ mở)…")

        def on_item(vid, got):
            it = items.get(str(vid))
            if not it:
                return
            with self.lock:
                if got:
                    got = dict(got)
                    got.pop("id", None)
                    got.pop("status", None)
                    it.update(got)
                    it["error"] = ""
                    if it["status"] in ("info", "error"):
                        it["status"] = "ready"
                else:
                    it["error"] = "Không lấy được video Douyin (video riêng tư/đã xoá, hoặc cần Đăng nhập Douyin)."
                    if it["status"] == "info":
                        it["status"] = "error"
                self.bump()
        n = 0
        try:
            n = DY.fetch_many(list(items), on_item, self.log, stop or threading.Event())
        except Exception as e:
            self.log(f"Douyin lỗi: {e}")
        with self.lock:
            for it in items.values():
                if it["status"] == "info":
                    it["status"] = "error"
                    it["error"] = it["error"] or "Không lấy được video Douyin."
            self.bump()
        self.dy_logged_in = DY.is_logged_in_file()
        return n

    def _start_multi(self, links, clear):
        """Dán nhiều link cùng lúc (vd. danh sách copy bằng nút 'Lấy link Douyin')."""
        if clear:
            with self.lock:
                self.items = {k: v for k, v in self.items.items() if v["status"] in ("downloading", "queued")}
                self.order = [i for i in self.order if i in self.items]
                self.bump()
        dy, skipped = [], 0
        for link in dict.fromkeys(links):
            try:
                p, url, single = platforms.resolve(link)
            except Exception:
                skipped += 1
                continue
            if p == "dy" and single:
                dy.append({"id": f"dy_{single[1]}", "vid": single[1], "kind": "video", "platform": "dy", "url": url,
                           "owner": "Douyin", "title": f"Douyin {single[1]}"})
            elif single or (p == "fb" and scanner.detect_single(link)):
                self.start_scan(link, clear=False)
            else:
                skipped += 1
        if skipped:
            self.log(f"Bỏ qua {skipped} link không phải link 1 video (link kênh hãy dán riêng).")
        if not dy:
            return None
        self.add_items(dy, dy_fetch=False)
        keys = [d["id"] for d in dy]
        self.scan_stop.clear()
        self.scan_state = {"running": True, "target": f"{len(keys)} link Douyin", "found": len(self.order),
                           "platform": "dy", "phase": f"Douyin: đang lấy {len(keys)} video..."}
        self.bump()

        def run():
            try:
                n = self._fetch_dy_many(keys, self.scan_stop)
                self.log(f"Douyin: lấy xong {n}/{len(keys)} video.")
            finally:
                self.scan_state["running"] = False
                self.scan_state["phase"] = "Hoàn tất"
                self.bump()
        threading.Thread(target=run, daemon=True).start()
        return keys[0]

    def _download_dy(self, vid, it, folder, s):
        # đợi lấy xong thông tin (link 1 video vừa dán)
        t0 = time.time()
        while not it.get("dl") and time.time() - t0 < 240:
            if self.dl_cancel.is_set():
                raise Cancelled()
            if it.get("error") and not it.get("dl"):
                raise RuntimeError(it["error"])
            time.sleep(1)
        if not it.get("dl"):
            raise RuntimeError("Hết thời gian chờ lấy video Douyin.")
        day = time.strftime("%Y-%m-%d", time.localtime(it["timestamp"])) if it.get("timestamp") else "NA"
        base = os.path.join(folder, f"{day} - {_safe(it.get('title') or 'douyin', 80)} [{it['vid']}]")
        path = base + ".mp4"

        def prog(done, total, speed):
            with self.lock:
                it["speed"] = speed
                if total:
                    it["progress"] = round(done / total * 100, 1)
                    it["size"] = total
                    it["eta"] = int((total - done) / speed) if speed else None
                self.bump()

        for attempt in range(2):
            fmt = DY.pick_format(it["dl"], s["quality"])
            try:
                if not os.path.exists(path):
                    DY.download(fmt, path, prog, self.dl_cancel.is_set)
                break
            except InterruptedError:
                raise Cancelled()
            except Exception:
                if attempt:
                    raise
                # link video Douyin hết hạn -> lấy lại rồi thử lần nữa
                f = self.dy_pool.submit(self._fetch_dy, vid)
                if not f.result(timeout=300):
                    raise
        if s["quality"] == "audio" and self.ffmpeg:
            mp3 = base + ".mp3"
            subprocess.run([self.ffmpeg, "-y", "-loglevel", "error", "-i", path, "-vn", "-b:a", "192k", mp3],
                           creationflags=0x08000000, check=True)
            os.remove(path)
            path = mp3
        return path

    def _fetch_info(self, vid):
        it = self.items.get(vid)
        if not it:
            return
        o = self._ydl_base(it.get("platform", "fb"))
        try:
            with yt_dlp.YoutubeDL(o) as ydl:
                info = self._extract(ydl, it["url"], it.get("platform", "fb"))
            self.info_cache[vid] = (time.time(), info)
            with self.lock:
                title = _clean_title(info.get("title") or info.get("description") or "")
                if title and (not it.get("title") or len(title) > len(it["title"]) or "|" in it["title"]):
                    it["title"] = title
                elif not it.get("title"):
                    it["title"] = f"Video {vid}"
                if info.get("thumbnail") and (it.get("platform") == "fb" or not it.get("thumb")):
                    it["thumb"] = info["thumbnail"]
                if it.get("platform", "fb") == "fb":
                    # ưu tiên số view Facebook hiển thị lúc quét, thiếu mới dùng yt-dlp
                    if it.get("views") is None:
                        it["views"] = _views_from_title(info.get("title")) or info.get("view_count")
                elif info.get("view_count") is not None:
                    it["views"] = info["view_count"]
                it["duration"] = info.get("duration") or it.get("duration")
                ts = info.get("timestamp") or info.get("release_timestamp")
                if not ts and info.get("upload_date"):
                    ts = int(time.mktime(time.strptime(info["upload_date"], "%Y%m%d")))
                it["timestamp"] = ts or it.get("timestamp")
                it["width"], it["height"] = info.get("width"), info.get("height")
                it["size"] = info.get("filesize") or info.get("filesize_approx")
                if info.get("uploader") or info.get("channel"):
                    it["owner"] = info.get("channel") or info.get("uploader")
                if it["status"] == "info":
                    it["status"] = "ready"
                self.bump()
        except Exception as e:
            with self.lock:
                if it["status"] == "info":
                    it["status"] = "ready"   # vẫn cho phép thử tải
                    it["error"] = "Không lấy được thông tin: " + _short(e)
                    if LOGIN_RE.search(str(e)):
                        it["error"] = _short(e)
                self.bump()
        finally:
            self._cleanup(o)

    # ---------- tải ----------
    def start_download(self, ids):
        self.require_license()
        with self.lock:
            ids = [i for i in ids if i in self.items and self.items[i]["status"] not in ("downloading", "queued")]
            if not ids:
                return 0
            self.dl_cancel.clear()
            if self.dl_pool is None:
                self.dl_pool = ThreadPoolExecutor(max_workers=self.settings["parallel"])
                self._pending = 0
            for i in ids:
                it = self.items[i]
                it.update(status="queued", progress=0, error="", speed=0, eta=None)
                self._pending += 1
                self.dl_pool.submit(self._download_one, i)
            self.bump()
            self.log(f"Bắt đầu tải {len(ids)} video ({self.settings['parallel']} video song song).")
            return len(ids)

    def cancel_download(self):
        self.dl_cancel.set()
        with self.lock:
            for it in self.items.values():
                if it["status"] == "queued":
                    it["status"] = "ready"
            self.bump()
        self.log("Đã dừng tải.")

    def _download_one(self, vid):
        it = self.items[vid]
        dl_opts = None
        try:
            if self.dl_cancel.is_set() or it["status"] != "queued":
                return
            it["status"] = "downloading"
            self.bump()
            s = self.settings
            folder = s["folder"]
            title = _safe(it.get("title") or "video", 80).replace("%", "%%")
            name_tpl = "%(upload_date>%Y-%m-%d|NA)s - " + title + " [%(id)s].%(ext)s"
            if s.get("subfolder", True):
                owner = _safe(it.get("owner") or "FDown")
                folder = os.path.join(folder, owner)
            os.makedirs(folder, exist_ok=True)

            def hook(d):
                if self.dl_cancel.is_set():
                    raise Cancelled()
                if d["status"] == "downloading":
                    tot = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                    done = d.get("downloaded_bytes") or 0
                    # format tách video+audio: chia tiến độ 2 phần
                    with self.lock:
                        it["speed"] = d.get("speed") or 0
                        it["eta"] = d.get("eta")
                        if tot:
                            it["progress"] = round(done / tot * 100, 1)
                        it["size"] = tot or it["size"]
                        self.bump()
                elif d["status"] == "finished":
                    with self.lock:
                        it["progress"] = 100
                        it["file"] = d.get("filename", "")
                        self.bump()

            if it.get("platform") == "dy":
                path = self._download_dy(vid, it, folder, s)
                with self.lock:
                    it.update(status="done", progress=100, speed=0, eta=None, file=path, size=os.path.getsize(path))
                    self.bump()
                return
            o = self._ydl_base(it.get("platform", "fb"))
            dl_opts = o
            o.update({
                "format": FORMATS.get(s["quality"], FORMATS["best"]),
                "outtmpl": os.path.join(folder, name_tpl),
                "merge_output_format": "mp4",
                "concurrent_fragment_downloads": s["fragments"],
                "progress_hooks": [hook],
                "windowsfilenames": True,
                "overwrites": False,
                "http_chunk_size": 10 * 1024 * 1024,
                "format_sort": ["res", "ext:mp4:m4a"],   # cùng độ phân giải thì ưu tiên mp4 (dễ mở)
            })
            if s["quality"] == "audio":
                o["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}]
                o.pop("merge_output_format")
            if self.aria2c:
                o["external_downloader"] = {"default": self.aria2c, "m3u8": "native", "dash": "native"}
                o["external_downloader_args"] = {"aria2c": ["-x16", "-s16", "-k1M", "--summary-interval=1"]}
                o.pop("http_chunk_size")
            info = None
            with yt_dlp.YoutubeDL(o) as ydl:
                cached = self.info_cache.get(vid)
                errors = []
                if cached and time.time() - cached[0] < 3000:
                    try:
                        info = ydl.process_ie_result(copy.deepcopy(cached[1]), download=True)
                    except Cancelled:
                        raise
                    except Exception as ex:
                        errors.append(ex)
                if info is None:
                    for u in _url_variants(it):
                        try:
                            raw = self._extract(ydl, u, it.get("platform", "fb"), self.dl_cancel.is_set)
                            self.info_cache[vid] = (time.time(), copy.deepcopy(raw))
                            info = ydl.process_ie_result(raw, download=True)
                            break
                        except Cancelled:
                            raise
                        except Exception as ex:
                            errors.append(ex)
                            if self.dl_cancel.is_set():
                                raise Cancelled()
                            if LOGIN_RE.search(str(ex)):
                                break
                            time.sleep(1.5)
                if info is None:
                    raise errors[-1]
                path = (info.get("requested_downloads") or [{}])[0].get("filepath") or ydl.prepare_filename(info)
            size = os.path.getsize(path) if path and os.path.exists(path) else it["size"]
            with self.lock:
                it.update(status="done", progress=100, speed=0, eta=None, file=path, size=size)
                self.bump()
        except Cancelled:
            with self.lock:
                it.update(status="ready", progress=0, speed=0)
                self.bump()
        except Exception as e:
            with self.lock:
                it.update(status="error", speed=0, error=_short(e))
                self.bump()
        finally:
            if dl_opts:
                self._cleanup(dl_opts)
            self._finish_one()

    def _finish_one(self):
        with self.lock:
            self._pending -= 1
            if self._pending <= 0 and self.dl_pool is not None:
                pool, self.dl_pool = self.dl_pool, None
                pool.shutdown(wait=False)
                if not self.dl_cancel.is_set():
                    n = sum(1 for x in self.items.values() if x["status"] == "done")
                    self.log(f"Hoàn tất! Đã tải {n} video.")
            self.bump()

    def remove(self, ids):
        with self.lock:
            for i in ids:
                if i in self.items and self.items[i]["status"] not in ("downloading", "queued"):
                    del self.items[i]
            self.order = [i for i in self.order if i in self.items]
            self.bump()


def _short(e):
    s = str(e).replace("ERROR: ", "")
    if LOGIN_RE.search(s):
        return "Video giới hạn độ tuổi / riêng tư — cần Đăng nhập Facebook (⚙ Cài đặt) rồi bấm Tải lại."
    if "No video found" in s or "Cannot parse data" in s:
        return "Facebook tạm thời không trả video (đọc quá nhanh). Đợi 1–2 phút rồi bấm Tải lại."
    s = re.sub(r";?\s*please report this issue.*$", "", s, flags=re.S)
    return s[:220]


def _safe(name, n=60):
    bad = '<>:"/\\|?*\n\r\t'
    return "".join("_" if c in bad else c for c in name).strip(" .")[:n].strip(" .") or "FDown"


def _clean_title(t):
    t = (t or "").strip()
    # "667K views · 8.1K reactions | Tiêu đề thật" -> "Tiêu đề thật"
    m = re.match(r"^[\d.,]+\s*[KMB]?\s*(views|lượt xem)[^|]*\|\s*(.+)$", t, re.I | re.S)
    if m:
        t = m.group(2)
    return re.sub(r"\s+", " ", t)[:200]


def _views_from_title(t):
    m = re.match(r"^([\d.,]+)\s*([KMB]?)\s*(views|lượt xem)", t or "", re.I)
    if not m:
        return None
    n = float(m.group(1).replace(",", "")) * {"": 1, "K": 1e3, "M": 1e6, "B": 1e9}[m.group(2).upper()]
    return int(n)


def _url_variants(it):
    vid, owner = it["id"], it.get("owner") or ""
    urls = [it["url"]]
    if it.get("platform", "fb") != "fb":
        return urls
    if it["kind"] == "reel":
        urls += [f"https://www.facebook.com/watch/?v={vid}", f"https://m.facebook.com/reel/{vid}"]
    else:
        urls += [f"https://www.facebook.com/reel/{vid}", f"https://m.facebook.com/watch/?v={vid}"]
    return urls
