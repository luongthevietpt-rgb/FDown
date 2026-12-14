"""Douyin (抖音): quét kênh / lấy video bằng cửa sổ trình duyệt của người dùng, tải bản gốc không logo.

Douyin hay yêu cầu đăng nhập hoặc xác minh (captcha). FDown KHÔNG vượt qua bước này:
cửa sổ trình duyệt luôn hiện ra để người dùng tự đăng nhập / kéo captcha; FDown chỉ đọc
danh sách video mà chính trang Douyin tải về (API /aweme/...) trong lúc cuộn.
"""
import http.cookiejar
import re
import time
from urllib.parse import urlparse, parse_qs

import os
import urllib.request

from .paths import DATA_DIR
from . import scanner

DY_COOKIE_FILE = DATA_DIR / "douyin_cookies.txt"
HOSTS = ("douyin.com", "iesdouyin.com")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")
VERIFY_WORDS = ("验证码", "验证", "captcha")


def is_douyin(raw):
    s = (raw or "").lower()
    return any(h in s for h in HOSTS)


def _expand_short(url):
    """v.douyin.com/xxxx -> link gốc (theo chuyển hướng)."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=15) as r:
            return r.geturl()
    except Exception:
        return url


def resolve(raw):
    """-> (url, single) ; single = ("video", aweme_id) nếu là link 1 video, None nếu là kênh."""
    url = raw.strip()
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    if "v.douyin.com" in url.lower():
        url = _expand_short(url)
    u = urlparse(url)
    qs = parse_qs(u.query)
    for key in ("modal_id", "vid"):
        if qs.get(key) and qs[key][0].isdigit():
            return f"https://www.douyin.com/video/{qs[key][0]}", ("video", qs[key][0])
    m = re.search(r"/(?:video|note|share/video|share/note)/(\d{8,})", u.path)
    if m:
        return f"https://www.douyin.com/video/{m.group(1)}", ("video", m.group(1))
    m = re.search(r"/(?:user|share/user)/([\w\-]{10,})", u.path)
    if m:
        return f"https://www.douyin.com/user/{m.group(1)}", None
    raise ValueError("Link Douyin cần dạng douyin.com/user/... (kênh) hoặc douyin.com/video/... (1 video)")


# ------------------------------------------------------------------ cookie / đăng nhập
def export_cookies(ctx):
    cookies = ctx.cookies(["https://www.douyin.com", "https://douyin.com"])
    lines = ["# Netscape HTTP Cookie File", "# Douyin - xuất bởi FDown", ""]
    for c in cookies:
        d = c["domain"]
        exp = max(0, int(c.get("expires") or 0))
        lines.append("\t".join([d, "TRUE" if d.startswith(".") else "FALSE", c.get("path", "/"),
                                "TRUE" if c.get("secure") else "FALSE", str(exp), c["name"], c["value"]]))
    DY_COOKIE_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return any(c["name"] in ("sessionid", "sessionid_ss") and c["value"] for c in cookies)


def is_logged_in_file():
    try:
        t = DY_COOKIE_FILE.read_text(encoding="utf-8")
        return "\tsessionid\t" in t or "\tsessionid_ss\t" in t
    except OSError:
        return False


def logout():
    if DY_COOKIE_FILE.exists():
        DY_COOKIE_FILE.unlink()


def _launch(pw):
    """Cửa sổ trình duyệt thường (luôn hiện), dùng chung hồ sơ trình duyệt của FDown."""
    from .paths import PROFILE_DIR
    last = None
    for channel in ("msedge", "chrome", None):
        try:
            kw = {"channel": channel} if channel else {}
            return pw.chromium.launch_persistent_context(user_data_dir=str(PROFILE_DIR), headless=False,
                                                         viewport={"width": 1280, "height": 860}, **kw)
        except Exception as e:
            last = e
    raise RuntimeError(f"Không mở được trình duyệt: {last}")


def login_flow(log):
    from playwright.sync_api import sync_playwright
    with scanner._browser_lock, sync_playwright() as pw:
        ctx = _launch(pw)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://www.douyin.com/", wait_until="domcontentloaded", timeout=60000)
        log("Hãy đăng nhập Douyin trong cửa sổ vừa mở (bấm 登录 → quét mã QR bằng app Douyin), xong thì đóng cửa sổ.")
        ok = False
        while True:
            try:
                if not ctx.pages:
                    break
                if export_cookies(ctx) and not ok:
                    ok = True
                    log("Đã đăng nhập Douyin! Có thể đóng cửa sổ trình duyệt.")
                time.sleep(1.5)
            except Exception:
                break
        try:
            ctx.close()
        except Exception:
            pass
        return ok or is_logged_in_file()


# ------------------------------------------------------------------ đọc dữ liệu video
def _urls(addr):
    return [u for u in (addr or {}).get("url_list") or [] if u]


def formats_of(video):
    """Danh sách bản tải (không logo) từ trường video của aweme, sắp tốt nhất trước."""
    out, seen = [], set()
    for br in video.get("bit_rate") or []:
        pa = br.get("play_addr") or {}
        urls = _urls(pa)
        if not urls:
            continue
        h265 = bool(br.get("is_h265") or br.get("is_bytevc1"))
        f = {"h": pa.get("height") or 0, "w": pa.get("width") or 0, "size": pa.get("data_size") or 0,
             "urls": urls, "h265": h265, "br": br.get("bit_rate") or 0}
        k = (f["h"], h265, f["br"])
        if k not in seen:
            seen.add(k)
            out.append(f)
    pa = video.get("play_addr") or {}
    if _urls(pa):
        out.append({"h": pa.get("height") or video.get("height") or 0, "w": pa.get("width") or 0,
                    "size": pa.get("data_size") or 0, "urls": _urls(pa), "h265": False, "br": 0})
    for f in out:
        f["q"] = min(f["h"], f["w"]) if f["w"] and f["h"] else (f["h"] or f["w"])  # video dọc: chất lượng = cạnh ngắn
    out.sort(key=lambda f: (f["q"], not f["h265"], f["br"]), reverse=True)
    return out


def aweme_to_item(a, owner_fallback=""):
    if not a or not a.get("aweme_id"):
        return None
    if a.get("images") or a.get("image_post_info"):
        return None  # bài ảnh, không phải video
    v = a.get("video") or {}
    fmts = formats_of(v)
    if not fmts:
        return None
    st = a.get("statistics") or {}
    plays = st.get("play_count") or 0
    cover = _urls(v.get("origin_cover")) or _urls(v.get("cover")) or _urls(v.get("dynamic_cover"))
    dur = v.get("duration") or a.get("duration") or 0
    author = a.get("author") or {}
    aid = str(a["aweme_id"])
    return {
        "id": f"dy_{aid}", "vid": aid, "platform": "dy", "kind": "video",
        "url": f"https://www.douyin.com/video/{aid}",
        "title": re.sub(r"\s+", " ", a.get("desc") or "").strip()[:200] or f"Douyin {aid}",
        "thumb": cover[0] if cover else "",
        # Douyin web không công khai lượt xem → dùng lượt thích để xếp hạng
        "views": plays or st.get("digg_count"), "metric": "views" if plays else "likes",
        "likes": st.get("digg_count"), "duration": round(dur / 1000) if dur > 1000 else dur or None,
        "timestamp": a.get("create_time"), "owner": author.get("nickname") or owner_fallback,
        "width": fmts[0]["w"] or None, "height": fmts[0]["h"] or None, "size": fmts[0]["size"] or None,
        "dl": fmts, "status": "ready",
    }


def _wait_verify(page, log, stop_event, secs=180):
    """Nếu Douyin hiện trang xác minh, đợi người dùng tự xử lý trong cửa sổ trình duyệt."""
    def blocked():
        try:
            t = page.title() or ""
        except Exception:
            return False
        return any(w in t for w in VERIFY_WORDS)
    if not blocked():
        return True
    log("Douyin yêu cầu xác minh — hãy tự kéo/nhấn captcha trong cửa sổ trình duyệt (hoặc đăng nhập Douyin trước).")
    end = time.time() + secs
    while time.time() < end and not stop_event.is_set():
        page.wait_for_timeout(1500)
        if not blocked():
            log("Đã qua xác minh, tiếp tục…")
            page.wait_for_timeout(2500)
            return True
    return False


def _session(fn):
    from playwright.sync_api import sync_playwright
    with scanner._browser_lock, sync_playwright() as pw:
        ctx = _launch(pw)  # Douyin: luôn hiện cửa sổ để người dùng tự xác minh khi cần
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.route(re.compile(r".*\.(mp4|m4a|webm|m3u8)(\?.*)?$"), lambda r: r.abort())
            return fn(ctx, page)
        finally:
            try:
                export_cookies(ctx)
            except Exception:
                pass
            try:
                ctx.close()
            except Exception:
                pass


def scan(url, limit, on_items, log, stop_event):
    """Cuộn trang kênh, gom video từ API /aweme/v1/web/aweme/post/ mà trang tự gọi."""
    seen, state = set(), {"n": 0, "more": True, "owner": "", "last": time.time()}

    def handle(resp):
        if "/aweme/v1/web/aweme/post/" not in resp.url:
            return
        try:
            j = resp.json()
        except Exception:
            return
        batch = []
        for a in j.get("aweme_list") or []:
            it = aweme_to_item(a)
            if not it or it["id"] in seen:
                continue
            seen.add(it["id"])
            state["owner"] = state["owner"] or it["owner"]
            batch.append(it)
        if limit:
            batch = batch[: max(0, limit - state["n"])]
        if batch:
            state["n"] += len(batch)
            state["last"] = time.time()
            on_items(batch)
        state["more"] = bool(j.get("has_more"))

    def run(ctx, page):
        page.on("response", handle)
        log(f"Đang mở kênh Douyin: {url}")
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(3000)
        if not _wait_verify(page, log, stop_event):
            log("Chưa qua được bước xác minh Douyin.")
            return
        idle = 0
        while not stop_event.is_set():
            if limit and state["n"] >= limit:
                log(f"Đã đạt giới hạn {limit} video.")
                break
            if not state["more"] and state["n"]:
                break
            before = state["n"]
            page.mouse.wheel(0, 3500)
            page.wait_for_timeout(1600)
            if state["n"] == before:
                idle += 1
                _wait_verify(page, log, stop_event, 120)
            else:
                idle = 0
                log(f"Douyin: đã thấy {state['n']} video...")
            if idle >= 10:
                break
        if state["n"] == 0:
            log("Không đọc được video — hãy Đăng nhập Douyin (Cài đặt) rồi quét lại.")

    _session(run)
    return state["owner"] or "Douyin", state["n"]


def fetch_one(aweme_id, log, stop_event):
    """Mở trang 1 video, lấy dữ liệu từ API chi tiết mà trang tự gọi. Trả item hoặc None."""
    got = {}

    def handle(resp):
        if "/aweme/v1/web/aweme/detail/" in resp.url:
            try:
                d = resp.json().get("aweme_detail")
                if d and str(d.get("aweme_id")) == str(aweme_id):
                    got["a"] = d
            except Exception:
                pass

    def run(ctx, page):
        page.on("response", handle)
        for attempt in range(2):
            page.goto(f"https://www.douyin.com/video/{aweme_id}", wait_until="domcontentloaded", timeout=60000)
            end = time.time() + 20
            while "a" not in got and time.time() < end and not stop_event.is_set():
                page.wait_for_timeout(800)
                if any(w in (page.title() or "") for w in VERIFY_WORDS):
                    _wait_verify(page, log, stop_event)
                    break  # qua xác minh rồi thì mở lại trang video
            if "a" in got or stop_event.is_set():
                return

    _session(run)
    return aweme_to_item(got.get("a"))


# ------------------------------------------------------------------ tải
def pick_format(fmts, quality):
    if not fmts:
        return None
    limit = {"1080": 1080, "720": 720, "480": 480}.get(quality)
    cand = fmts
    if limit:
        cand = [f for f in fmts if f.get("q", f["h"]) <= limit] or [min(fmts, key=lambda f: f.get("q", f["h"]))]
    best = cand[0].get("q", cand[0]["h"])
    same = [f for f in cand if f.get("q", f["h"]) == best]
    return next((f for f in same if not f["h265"]), same[0])  # cùng độ phân giải: ưu tiên H.264 dễ mở


def _opener():
    """urllib (có sẵn trong Python) + cookie Douyin của FDown."""
    jar = http.cookiejar.MozillaCookieJar(str(DY_COOKIE_FILE))
    if DY_COOKIE_FILE.exists():
        try:
            jar.load(ignore_discard=True, ignore_expires=True)
        except Exception:
            pass
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    op.addheaders = [("User-Agent", UA), ("Referer", "https://www.douyin.com/")]
    return op


def download(fmt, path, on_progress, cancelled):
    """Tải 1 file mp4. on_progress(done, total, speed). Trả số byte."""
    op = _opener()
    last_err = None
    for u in fmt["urls"]:
        try:
            with op.open(u, timeout=60) as r:
                ctype = r.headers.get("Content-Type", "")
                if "text/html" in ctype or "json" in ctype:
                    raise RuntimeError("Douyin trả về trang thay vì video (link hết hạn?)")
                total = int(r.headers.get("Content-Length") or fmt.get("size") or 0)
                done, t0, tick = 0, time.time(), 0.0
                tmp = str(path) + ".part"
                with open(tmp, "wb") as f:
                    while True:
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        if cancelled():
                            raise InterruptedError()
                        f.write(chunk)
                        done += len(chunk)
                        now = time.time()
                        if now - tick > 0.4:
                            tick = now
                            on_progress(done, total, done / max(now - t0, 0.001))
                os.replace(tmp, path)
                on_progress(done, done, 0)
                return done
        except InterruptedError:
            raise
        except Exception as e:
            last_err = e
    raise RuntimeError(f"Tải Douyin lỗi: {last_err}")
