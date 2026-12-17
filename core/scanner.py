"""Quét danh sách video/reels của một Page hoặc nick Facebook bằng trình duyệt (Playwright + Edge)."""
import contextlib
import re
import threading
import time
from urllib.parse import urlparse, parse_qs

from .paths import PROFILE_DIR, COOKIE_FILE

_browser_lock = threading.Lock()

VIDEO_PATTERNS = [
    ("reel", re.compile(r"/reel/(\d{6,})")),
    ("video", re.compile(r"/videos/(?:[^/?#]+/)?(\d{6,})")),
    ("video", re.compile(r"[?&]v=(\d{6,})")),
]


def canonical_url(kind, vid):
    if kind == "reel":
        return f"https://www.facebook.com/reel/{vid}"
    return f"https://www.facebook.com/watch/?v={vid}"


def detect_single(url):
    for kind, pat in VIDEO_PATTERNS:
        m = pat.search(url)
        if m:
            return kind, m.group(1)
    return None


def normalize_target(raw):
    """Trả về (tên hiển thị, {kind: tab_url}) từ link page/nick người dùng dán vào."""
    raw = raw.strip()
    if not raw:
        raise ValueError("Bạn chưa nhập link")
    if not re.match(r"^https?://", raw, re.I):
        if "facebook.com" in raw or "fb.com" in raw:
            raw = "https://" + raw
        else:  # chỉ nhập username
            raw = "https://www.facebook.com/" + raw.lstrip("@/")
    u = urlparse(raw)
    host = u.netloc.lower()
    if not any(h in host for h in ("facebook.com", "fb.com", "fb.watch")):
        raise ValueError("Link không phải Facebook")
    qs = parse_qs(u.query)
    path = [p for p in u.path.split("/") if p]

    if (path and path[0] == "profile.php") or (not path and "id" in qs):
        pid = (qs.get("id") or [""])[0]
        if not pid:
            raise ValueError("Không đọc được id trong link profile.php")
        base = f"https://www.facebook.com/profile.php?id={pid}"
        return pid, {"video": base + "&sk=videos", "reel": base + "&sk=reels_tab"}

    if path and path[0] in ("people",) and len(path) >= 3:
        pid = path[2]
        base = f"https://www.facebook.com/profile.php?id={pid}"
        return pid, {"video": base + "&sk=videos", "reel": base + "&sk=reels_tab"}

    if path and path[0] == "pg" and len(path) >= 2:
        path = path[1:]

    if not path:
        raise ValueError("Link thiếu tên page/nick")
    name = path[0]
    base = f"https://www.facebook.com/{name}"
    return name, {"video": base + "/videos", "reel": base + "/reels"}


COLLECT_JS = r"""
() => {
  const pats = [[/\/reel\/(\d{6,})/, 'reel'], [/\/videos\/(?:[^\/?#]+\/)?(\d{6,})/, 'video'], [/[?&]v=(\d{6,})/, 'video']];
  const viewRe = /([\d][\d.,]*)\s*(K|M|B|N|nghìn|Tr|triệu|tỷ)?\s*(lượt xem|views?|lượt phát|plays?)/i;
  const bareRe = /^\s*([\d][\d.,]*)\s*(K|M|B|N|Tr|triệu|nghìn)?\s*$/i;
  const durRe = /\b(\d{1,2}:\d{2}(?::\d{2})?)\b/;
  const out = [];
  for (const a of document.querySelectorAll('a[href]')) {
    const h = a.href; let id = null, kind = null;
    for (const [re, k] of pats) { const m = h.match(re); if (m) { id = m[1]; kind = k; break; } }
    if (!id) continue;
    const img = a.querySelector('img') || (a.parentElement && a.parentElement.querySelector('img'));
    let views = '', dur = '', title = '';
    const own = (a.innerText || '').trim();
    for (const line of own.split('\n')) {
      if (bareRe.test(line) && !views) views = line.trim();
      const d = line.match(durRe); if (d && !dur) dur = d[1];
    }
    // leo lên thẻ cha để tìm tiêu đề / lượt xem
    let el = a;
    for (let i = 0; i < 7 && el; i++) {
      el = el.parentElement; if (!el) break;
      const t = (el.innerText || '').trim();
      if (t.length > 1200) break;
      const v = t.match(viewRe); if (v && !views) views = v[0];
      const d = t.match(durRe); if (d && !dur) dur = d[1];
      if (!title) {
        const lines = t.split('\n').map(s => s.trim()).filter(s => s.length > 8 && !viewRe.test(s) && !durRe.test(s));
        if (lines.length) title = lines[0];
      }
      if (views && title) break;
    }
    out.push({id, kind, href: h, thumb: img ? img.src : '', views, dur, title: (title || a.getAttribute('aria-label') || '').slice(0, 200)});
  }
  return out;
}
"""

SKIP_TITLES = {"Phổ biến nhất", "Tất cả video", "Most popular", "All videos", "Popular videos", "Video", "Videos", "Reels"}

MULT = {"k": 1e3, "n": 1e3, "nghìn": 1e3, "m": 1e6, "tr": 1e6, "triệu": 1e6, "b": 1e9, "tỷ": 1e9}


def parse_count(text):
    if not text:
        return None
    m = re.search(r"([\d][\d.,]*)\s*(K|M|B|N|nghìn|Tr|triệu|tỷ)?", text, re.I)
    if not m:
        return None
    num, unit = m.group(1), (m.group(2) or "").lower()
    if unit:
        num = num.replace(",", ".")
        try:
            return int(float(num) * MULT.get(unit, 1))
        except ValueError:
            return None
    try:
        return int(re.sub(r"[.,\s]", "", num))
    except ValueError:
        return None


def parse_dur(text):
    if not text:
        return None
    parts = [int(p) for p in text.split(":")]
    s = 0
    for p in parts:
        s = s * 60 + p
    return s


def _launch(pw, headless, profile=None):
    args = dict(
        user_data_dir=str(profile or PROFILE_DIR),
        headless=headless,
        viewport={"width": 1280, "height": 900},
        locale="vi-VN",
        args=["--disable-blink-features=AutomationControlled"],
    )
    last = None
    for channel in ("msedge", "chrome", None):
        try:
            if channel:
                return pw.chromium.launch_persistent_context(channel=channel, **args)
            return pw.chromium.launch_persistent_context(**args)
        except Exception as e:  # thử trình duyệt tiếp theo
            last = e
    raise RuntimeError(f"Không mở được trình duyệt: {last}")


def export_cookies(ctx):
    cookies = ctx.cookies(["https://www.facebook.com", "https://m.facebook.com"])
    lines = ["# Netscape HTTP Cookie File", "# Xuất bởi FDown", ""]
    for c in cookies:
        domain = c["domain"]
        sub = "TRUE" if domain.startswith(".") else "FALSE"
        exp = int(c.get("expires") or 0)
        if exp < 0:
            exp = 0
        lines.append("\t".join([domain, sub, c.get("path", "/"), "TRUE" if c.get("secure") else "FALSE",
                                str(exp), c["name"], c["value"]]))
    COOKIE_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return any(c["name"] == "c_user" for c in cookies)


def is_logged_in_file():
    if not COOKIE_FILE.exists():
        return False
    try:
        return "\tc_user\t" in COOKIE_FILE.read_text(encoding="utf-8")
    except OSError:
        return False


def login_flow(log):
    """Mở cửa sổ trình duyệt để người dùng tự đăng nhập. Đóng cửa sổ là xong."""
    from playwright.sync_api import sync_playwright
    with _browser_lock, sync_playwright() as pw:
        ctx = _launch(pw, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://www.facebook.com/login", wait_until="domcontentloaded")
        log("Hãy đăng nhập Facebook trong cửa sổ vừa mở, xong thì đóng cửa sổ đó.")
        ok = False
        while True:
            try:
                if not ctx.pages:
                    break
                now = export_cookies(ctx)
                if now and not ok:
                    log("Đã đăng nhập thành công! Có thể đóng cửa sổ trình duyệt.")
                ok = now or ok
                time.sleep(1.5)
            except Exception:
                break
        try:
            ctx.close()
        except Exception:
            pass
        return ok or is_logged_in_file()


def scan(target, kinds, limit, headless, on_items, log, stop_event, guest=False):
    """Cuộn tab Video/Reels và gọi on_items(list) mỗi khi tìm được video mới.
    guest=True: dùng hồ sơ trình duyệt tạm, KHÔNG đăng nhập (xem như khách)."""
    if guest:
        import shutil, tempfile
        tmp = tempfile.mkdtemp(prefix="fdown_guest_")
        try:
            return _scan(target, kinds, limit, headless, on_items, log, stop_event, tmp, contextlib.nullcontext())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return _scan(target, kinds, limit, headless, on_items, log, stop_event, None, _browser_lock)


def _scan(target, kinds, limit, headless, on_items, log, stop_event, profile, lock):
    from playwright.sync_api import sync_playwright
    name, tabs = normalize_target(target)
    seen = set()
    emitted = 0
    with lock, sync_playwright() as pw:
        ctx = _launch(pw, headless=headless, profile=profile)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.route(re.compile(r".*\.(mp4|m4a|webm)(\?.*)?$"), lambda r: r.abort())
            for kind in kinds:
                if stop_event.is_set():
                    break
                url = tabs[kind]
                label = "Reels" if kind == "reel" else "Video"
                log(f"Đang mở tab {label}: {url}")
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(3500)
                # đóng popup đăng nhập nếu có
                for sel in ('div[aria-label="Đóng"]', 'div[aria-label="Close"]'):
                    try:
                        page.locator(sel).first.click(timeout=800)
                    except Exception:
                        pass
                idle, last_h, before = 0, 0, emitted
                while not stop_event.is_set():
                    found = page.evaluate(COLLECT_JS)
                    new = []
                    for f in found:
                        if f["id"] in seen:
                            continue
                        # tab reels chỉ lấy reel, tab video lấy video (tránh lẫn link gợi ý)
                        if f["kind"] != kind and not (kind == "video" and f["kind"] == "reel"):
                            continue
                        seen.add(f["id"])
                        if f["title"] in SKIP_TITLES:
                            f["title"] = ""
                        new.append({
                            "id": f["id"], "kind": f["kind"], "url": canonical_url(f["kind"], f["id"]),
                            "thumb": f["thumb"], "title": f["title"], "views": parse_count(f["views"]),
                            "duration": parse_dur(f["dur"]), "owner": name,
                        })
                    if limit:
                        new = new[: max(0, limit - emitted)]
                    if new:
                        on_items(new)
                        emitted += len(new)
                        idle = 0
                    else:
                        idle += 1
                    if limit and emitted >= limit:
                        log(f"Đã đạt giới hạn {limit} video.")
                        stop_event.set()
                        break
                    h = page.evaluate("document.body.scrollHeight")
                    if idle >= 8 and h == last_h:
                        break
                    last_h = h
                    page.mouse.wheel(0, 4000)
                    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    page.wait_for_timeout(1300 + min(idle, 4) * 400)
                if emitted == before:
                    try:
                        wall = page.locator('input[name="email"], form[action*="login"]').count() > 0 or "/login" in page.url
                    except Exception:
                        wall = False
                    if wall and not profile:
                        log(f"Tab {label}: Facebook yêu cầu đăng nhập — bấm 'Đăng nhập Facebook' để quét được tab này.")
                log(f"Tab {label}: xong, tổng {emitted} video.")
            if not profile:
                export_cookies(ctx)
        finally:
            try:
                ctx.close()
            except Exception:
                pass
    return name, emitted
