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


DOM_IDS_JS = r"""() => { let l = document.querySelectorAll('[data-e2e="user-post-list"] a[href*="/video/"]');
  if (!l.length) l = document.querySelectorAll('main a[href*="/video/"]');
  return [...new Set([...l].map(a => (a.href.match(/\/video\/(\d{8,})/) || [])[1]).filter(Boolean))]; }"""

# Bookmarklet chạy trong trình duyệt THƯỜNG của người dùng: tự cuộn hết trang kênh rồi copy mọi link video.
BOOKMARKLET = ("javascript:(async()=>{const q=()=>{let l=document.querySelectorAll('[data-e2e=\"user-post-list\"] a[href*=\"/video/\"]');"
               "return l.length?l:document.querySelectorAll('a[href*=\"/video/\"]')};const g=()=>new Set([...q()]"
               ".map(a=>(a.href.match(/video\\/(\\d{8,})/)||[])[1]).filter(Boolean));let n=-1,s=0;"
               "while(s<6){const l=[...q()].pop();if(l)l.scrollIntoView();"
               "window.scrollTo(0,document.body.scrollHeight);await new Promise(r=>setTimeout(r,1500));"
               "const c=g().size;s=c===n?s+1:0;n=c;document.title='FDown: '+c+' video...';}"
               "const t=[...g()].map(i=>'https://www.douyin.com/video/'+i).join(' ');"
               "try{await navigator.clipboard.writeText(t);alert('FDown: da copy '+n+' link video. Dan vao FDown roi bam Quet.')}"
               "catch(e){prompt('FDown: copy dong nay roi dan vao FDown',t)}})()")


TABS = 3   # số thẻ mở song song khi lấy dữ liệu nhiều video


def _detail_loop(ctx, page, ids, on_item, log, stop_event):
    """Mở các trang video (tối đa TABS thẻ cùng lúc) trong CÙNG 1 cửa sổ, lấy dữ liệu từ API chi tiết
    mà chính trang Douyin gọi. on_item(aweme_id, item|None) cho từng video."""
    got = {}

    def handle(resp):
        if "/aweme/v1/web/aweme/detail/" in resp.url:
            try:
                d = resp.json().get("aweme_detail")
                if d:
                    got[str(d.get("aweme_id"))] = d
            except Exception:
                pass

    ids = [str(i) for i in dict.fromkeys(ids)]
    if not ids:
        return 0
    ctx.on("response", handle)
    pages = [page] + [ctx.new_page() for _ in range(min(TABS, len(ids)) - 1)]
    queue = [(v, 0) for v in ids]
    slots, done, ok = {}, 0, 0

    def finish(vid, it):
        nonlocal done, ok
        done += 1
        ok += bool(it)
        on_item(vid, it)
        if len(ids) > 1 and (done % 5 == 0 or done == len(ids)):
            log(f"Douyin: đã lấy {done}/{len(ids)} video...")

    try:
        while (queue or slots) and not stop_event.is_set():
            for i, pg in enumerate(pages):
                cur = slots.get(i)
                if cur:
                    vid, deadline, att = cur
                    if vid in got:
                        slots.pop(i)
                        finish(vid, aweme_to_item(got[vid]))
                    elif time.time() > deadline:
                        slots.pop(i)
                        if att == 0:
                            queue.append((vid, 1))
                        else:
                            finish(vid, None)
                    else:
                        try:
                            title = pg.title() or ""
                        except Exception:
                            title = ""
                        if any(w in title for w in VERIFY_WORDS):
                            _wait_verify(pg, log, stop_event)
                            slots.pop(i)
                            queue.insert(0, (vid, att))
                if i not in slots and queue:
                    vid, att = queue.pop(0)
                    if vid in got:
                        finish(vid, aweme_to_item(got[vid]))
                        continue
                    try:
                        pg.goto(f"https://www.douyin.com/video/{vid}", wait_until="commit", timeout=45000)
                    except Exception:
                        pass
                    slots[i] = (vid, time.time() + 15, att)
            pages[0].wait_for_timeout(300)
    finally:
        try:
            ctx.remove_listener("response", handle)
        except Exception:
            pass
        for pg in pages[1:]:
            try:
                pg.close()
            except Exception:
                pass
    return ok


def fetch_many(ids, on_item, log, stop_event):
    """on_item(aweme_id, item|None) cho từng video. Dùng 1 cửa sổ trình duyệt cho cả danh sách."""
    res = {"n": 0}

    def run(ctx, page):
        res["n"] = _detail_loop(ctx, page, ids, on_item, log, stop_event)

    _session(run)
    return res["n"]


def fetch_one(aweme_id, log, stop_event):
    out = {}
    fetch_many([aweme_id], lambda v, it: out.setdefault("it", it), log, stop_event)
    return out.get("it")


def scan(url, limit, on_items, log, stop_event):
    """Quét kênh: đọc danh sách trang tự tải (API /aweme/post/). Douyin thường chặn API này với trình duyệt
    do phần mềm điều khiển (403 'Sign Invalid') -> khi đó lấy các video đang hiện trên trang rồi báo cách lấy cả kênh."""
    seen, state = set(), {"n": 0, "more": True, "owner": "", "blocked": False}

    def add(batch):
        batch = [it for it in batch if it and it["id"] not in seen]
        if limit:
            batch = batch[: max(0, limit - state["n"])]
        for it in batch:
            seen.add(it["id"])
            state["owner"] = state["owner"] or it["owner"]
        if batch:
            state["n"] += len(batch)
            on_items(batch)

    def handle(resp):
        if "/aweme/v1/web/aweme/post/" not in resp.url:
            return
        if resp.status == 403:
            state["blocked"] = True
            return
        try:
            j = resp.json()
        except Exception:
            state["blocked"] = True
            return
        add([aweme_to_item(a) for a in j.get("aweme_list") or []])
        state["more"] = bool(j.get("has_more"))

    def run(ctx, page):
        page.on("response", handle)
        log(f"Đang mở kênh Douyin: {url}")
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(3500)
        if not _wait_verify(page, log, stop_event):
            log("Chưa qua được bước xác minh Douyin.")
            return
        try:
            state["owner"] = (page.title() or "").split("的抖音")[0].strip() or ""
        except Exception:
            pass
        idle = 0
        while not stop_event.is_set() and not state["blocked"]:
            if limit and state["n"] >= limit:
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
            if idle >= 6:
                break
        page.remove_listener("response", handle)
        if state["n"] == 0 or state["blocked"]:
            try:  # đợi khung danh sách video của kênh hiện ra
                page.wait_for_selector('[data-e2e="user-post-list"] a[href*="/video/"]', timeout=20000)
                page.wait_for_timeout(1500)
            except Exception:
                pass
            ids = [i for i in page.evaluate(DOM_IDS_JS) if f"dy_{i}" not in seen]
            if limit:
                ids = ids[: max(0, limit - state["n"])]
            if state["blocked"]:
                log("Douyin chặn danh sách video của kênh khi trình duyệt do phần mềm điều khiển"
                    + (f" — lấy {len(ids)} video đang hiện trên trang." if ids else "."))
            owner = state["owner"]
            _detail_loop(ctx, page, ids, lambda v, it: add([dict(it, owner=it["owner"] or owner)] if it else []),
                         log, stop_event)
            if state["blocked"]:
                log("👉 Muốn lấy CẢ kênh: ⚙ Cài đặt → Douyin → kéo nút 'Lấy link Douyin' lên thanh dấu trang, "
                    "mở kênh trong trình duyệt thường, bấm nút đó, rồi dán vào FDown.")
        if state["n"] == 0 and not state["blocked"]:
            log("Không đọc được video — hãy Đăng nhập Douyin (⚙ Cài đặt) rồi quét lại.")

    _session(run)
    return state["owner"] or "Douyin", state["n"]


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
