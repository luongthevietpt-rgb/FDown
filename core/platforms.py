"""Nhận diện nền tảng và quét kênh YouTube / TikTok bằng yt-dlp (không cần trình duyệt)."""
import re
from urllib.parse import urlparse, parse_qs

import yt_dlp

YT_HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com")
TT_HOSTS = ("tiktok.com",)


def detect(raw):
    s = raw.strip().lower()
    if "douyin.com" in s:
        return "dy"
    if any(h in s for h in YT_HOSTS):
        return "yt"
    if any(h in s for h in TT_HOSTS):
        return "tt"
    if s.startswith("@") and not s.startswith("@@"):
        return "tt"  # @username mặc định là TikTok
    return "fb"


def _fix_url(raw):
    raw = raw.strip()
    if raw.startswith("@"):
        return "https://www.tiktok.com/" + raw
    if not re.match(r"^https?://", raw, re.I):
        raw = "https://" + raw
    return raw


def yt_single(url):
    u = urlparse(url)
    if "youtu.be" in u.netloc:
        vid = u.path.strip("/").split("/")[0]
        return ("video", vid) if vid else None
    qs = parse_qs(u.query)
    if u.path.startswith("/watch") and qs.get("v"):
        return "video", qs["v"][0]
    m = re.match(r"^/(shorts|live|embed)/([\w-]{6,})", u.path)
    if m:
        return ("reel" if m.group(1) == "shorts" else "video"), m.group(2)
    return None


def tt_single(url):
    m = re.search(r"/video/(\d{8,})", url) or re.search(r"/v/(\d{8,})", url)
    if m:
        return "video", m.group(1)
    if "vm.tiktok.com" in url or "vt.tiktok.com" in url:
        return "video", None  # link rút gọn: để yt-dlp tự giải
    return None


def yt_tabs(url):
    """Trả về (tên, {kind: url}) cho kênh/playlist YouTube."""
    u = urlparse(url)
    qs = parse_qs(u.query)
    if qs.get("list"):
        return "Playlist", {"video": f"https://www.youtube.com/playlist?list={qs['list'][0]}"}
    parts = [p for p in u.path.split("/") if p]
    if not parts:
        raise ValueError("Link YouTube thiếu tên kênh")
    if parts[0].startswith("@"):
        base, name = parts[0], parts[0]
    elif parts[0] in ("channel", "c", "user") and len(parts) > 1:
        base, name = f"{parts[0]}/{parts[1]}", parts[1]
    else:
        base, name = parts[0], parts[0]
    root = "https://www.youtube.com/" + base
    return name, {"video": root + "/videos", "reel": root + "/shorts"}


def tt_user(url):
    m = re.search(r"tiktok\.com/(@[\w.\-]+)", url)
    if not m:
        raise ValueError("Link TikTok cần dạng tiktok.com/@tenkenh")
    return m.group(1), {"video": f"https://www.tiktok.com/{m.group(1)}"}


def resolve(raw):
    """-> (platform, url, single) với single=(kind, id) nếu là link 1 video."""
    p = detect(raw)
    if p == "fb":
        return p, raw, None
    if p == "dy":
        from . import douyin
        url, single = douyin.resolve(raw)
        return p, url, single
    url = _fix_url(raw)
    single = yt_single(url) if p == "yt" else tt_single(url)
    return p, url, single


def _thumb(e):
    if e.get("thumbnail"):
        return e["thumbnail"]
    th = e.get("thumbnails") or []
    if th:
        best = max(th, key=lambda t: (t.get("width") or 0) * (t.get("height") or 0) or t.get("preference") or 0)
        return best.get("url", "")
    return ""


def single_url(platform, kind, vid, url):
    if platform == "yt" and vid:
        return f"https://www.youtube.com/shorts/{vid}" if kind == "reel" else f"https://www.youtube.com/watch?v={vid}"
    return url


def scan(platform, url, kinds, limit, on_items, log, stop_event):
    """Liệt kê video của kênh bằng yt-dlp, gọi on_items theo từng đợt."""
    if platform == "yt":
        name, tabs = yt_tabs(url)
        if "Playlist" == name:
            kinds = ["video"]
    else:
        name, tabs = tt_user(url)
        kinds = ["video"]
    emitted = 0
    opts = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist", "skip_download": True,
            "ignoreerrors": True, "lazy_playlist": True}
    for kind in kinds:
        if stop_event.is_set() or kind not in tabs:
            continue
        label = {"yt": {"video": "Video", "reel": "Shorts"}, "tt": {"video": "TikTok"}}[platform][kind]
        log(f"Đang quét {label}: {tabs[kind]}")
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(tabs[kind], download=False, process=False)
                if not info:
                    log(f"{label}: không lấy được danh sách.")
                    continue
                owner = info.get("channel") or info.get("uploader") or name
                batch = []
                for e in info.get("entries") or []:
                    if stop_event.is_set():
                        break
                    if not e or not e.get("id"):
                        continue
                    vurl = e.get("url") or e.get("webpage_url") or ""
                    if platform == "tt" and not vurl.startswith("http"):
                        vurl = f"https://www.tiktok.com/{name}/video/{e['id']}"
                    batch.append({
                        "id": f"{platform}_{e['id']}", "vid": e["id"], "platform": platform, "kind": kind,
                        "url": single_url(platform, kind, e["id"], vurl), "title": e.get("title") or "",
                        "thumb": _thumb(e), "views": e.get("view_count"), "duration": e.get("duration"),
                        "timestamp": e.get("timestamp") or e.get("release_timestamp"), "owner": e.get("uploader") or owner,
                    })
                    emitted += 1
                    if len(batch) >= 30:
                        on_items(batch)
                        batch = []
                        log(f"{label}: đã thấy {emitted} video...")
                    if limit and emitted >= limit:
                        stop_event.set()
                        break
                if batch:
                    on_items(batch)
        except Exception as ex:
            msg = str(ex).replace("ERROR: ", "")[:200]
            if "does not have a" in msg or "This channel does not" in msg:
                log(f"{label}: kênh không có mục này.")
            else:
                log(f"{label}: lỗi {msg}")
        log(f"{label}: xong, tổng {emitted} video.")
    return name, emitted
