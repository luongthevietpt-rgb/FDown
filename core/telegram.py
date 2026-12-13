"""Điều khiển FDown qua Telegram (bot riêng của mỗi người, tạo bằng @BotFather).

- Ghép nối an toàn: FDown hiện mã 6 số, gửi "/start <mã>" cho bot -> chat đó thành CHỦ, bot chỉ nghe lệnh chủ.
- Bảng điều khiển được GHIM trong chat, tự cập nhật tiến độ (đang quét, đang tải, tốc độ...).
- Gửi link kênh / link video vào chat -> FDown (đang mở trên máy) tự quét / tự tải.
"""
import json
import mimetypes
import os
import platform
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

URL_RE = re.compile(r"(https?://\S+|(?:www\.)?(?:facebook|fb|tiktok|youtube|youtu)\.\S+|@[\w.\-]{2,})", re.I)
PLAT = {"fb": "Facebook", "tt": "TikTok", "yt": "YouTube", "dy": "Douyin"}
QUAL = ["best", "1080", "720", "480", "audio"]
QUAL_LABEL = {"best": "Cao nhất", "1080": "1080p", "720": "720p", "480": "480p", "audio": "MP3"}


def _fmt_num(n):
    if n is None:
        return "?"
    for d, s in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= d:
            return f"{n / d:.1f}".rstrip("0").rstrip(".") + s
    return str(n)


def _fmt_size(b):
    if not b:
        return "0 MB"
    return f"{b / 1073741824:.2f} GB" if b > 1073741824 else f"{b / 1048576:.1f} MB"


def _esc(t):
    return str(t or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class TelegramControl:
    def __init__(self, engine):
        self.e = engine
        self.thread = None
        self.stop_ev = threading.Event()
        self.state = {"running": False, "bot": "", "error": "", "pair_code": "", "owner_name": ""}
        self.offset = 0
        self._panel_text = ""
        self._panel_at = 0
        self._watch = {}           # theo dõi lượt quét / tải bắt đầu từ Telegram
        self._last_dl = False
        self._lock = threading.Lock()

    # ------------------------------------------------------------ cấu hình
    @property
    def s(self):
        return self.e.settings

    @property
    def token(self):
        return (self.s.get("tg_token") or "").strip()

    @property
    def owner(self):
        return str(self.s.get("tg_owner") or "").strip()

    def public_state(self):
        st = dict(self.state)
        st["enabled"] = bool(self.s.get("tg_enabled"))
        st["has_token"] = bool(self.token)
        st["owner"] = bool(self.owner)
        return st

    # ------------------------------------------------------------ API
    def api(self, method, _t=30, **payload):
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(f"https://api.telegram.org/bot{self.token}/{method}", data=data,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=_t) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as ex:
            try:
                return json.loads(ex.read().decode("utf-8"))
            except Exception:
                return {"ok": False, "description": str(ex)}
        except Exception as ex:
            return {"ok": False, "description": str(ex)}

    def send(self, chat, text, kb=None, silent=False):
        p = {"chat_id": chat, "text": text[:4000], "parse_mode": "HTML", "disable_web_page_preview": True,
             "disable_notification": silent}
        if kb:
            p["reply_markup"] = {"inline_keyboard": kb}
        return self.api("sendMessage", **p)

    def send_file(self, chat, path, caption=""):
        boundary = uuid.uuid4().hex
        name = os.path.basename(path)
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        field = "video" if mime.startswith("video") else ("audio" if mime.startswith("audio") else "document")
        method = {"video": "sendVideo", "audio": "sendAudio"}.get(field, "sendDocument")
        parts = []
        for k, v in (("chat_id", str(chat)), ("caption", caption[:1000]), ("supports_streaming", "true")):
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        head = (f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; '
                f'filename="{urllib.parse.quote(name)}"\r\nContent-Type: {mime}\r\n\r\n').encode()
        with open(path, "rb") as f:
            body = b"".join(parts) + head + f.read() + f"\r\n--{boundary}--\r\n".encode()
        req = urllib.request.Request(f"https://api.telegram.org/bot{self.token}/{method}", data=body,
                                     headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as ex:
            return {"ok": False, "description": str(ex)}

    # ------------------------------------------------------------ bật / tắt
    def apply(self):
        """Gọi khi lưu cài đặt: bật/tắt/khởi động lại theo cấu hình."""
        want = bool(self.s.get("tg_enabled")) and bool(self.token)
        if self.thread and self.thread.is_alive():
            self.stop()
        if want:
            self.start()
        else:
            self.state.update(running=False, bot="", error="")

    def start(self):
        self.stop_ev.clear()
        if not self.owner:
            self.state["pair_code"] = f"{random.randint(0, 999999):06d}"
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_ev.set()
        if self.thread:
            self.thread.join(timeout=3)
        self.state["running"] = False

    def unpair(self):
        self.e.save_settings({"tg_owner": "", "tg_panel_id": 0})
        self.state["pair_code"] = f"{random.randint(0, 999999):06d}"
        self.state["owner_name"] = ""

    # ------------------------------------------------------------ vòng lặp chính
    def _run(self):
        me = self.api("getMe", _t=20)
        if not me.get("ok"):
            self.state.update(running=False, error="Token sai hoặc không có mạng: " + str(me.get("description", "")))
            self.e.log("Telegram: " + self.state["error"])
            return
        self.state.update(running=True, error="", bot=me["result"].get("username", ""))
        self.e.log(f"Telegram: đã kết nối bot @{self.state['bot']}.")
        self.api("setMyCommands", commands=[
            {"command": "panel", "description": "🟠 Ghim bảng điều khiển"},
            {"command": "status", "description": "📊 Tình trạng FDown"},
            {"command": "stop", "description": "⏹ Dừng tải"},
            {"command": "help", "description": "❓ Hướng dẫn"},
        ])
        if self.owner:
            self.send(self.owner, f"🟢 <b>FDown đã mở</b> trên máy <b>{_esc(platform.node())}</b>.\n"
                                  "Gửi link kênh hoặc link video vào đây để tải.", silent=True)
            self.pin_panel(new=True)
        ticker = threading.Thread(target=self._ticker, daemon=True)
        ticker.start()
        while not self.stop_ev.is_set():
            r = self.api("getUpdates", _t=40, offset=self.offset, timeout=25,
                         allowed_updates=["message", "callback_query"])
            if not r.get("ok"):
                desc = str(r.get("description", ""))
                if "Conflict" in desc:
                    self.state["error"] = "Bot này đang được dùng ở nơi khác (2 máy cùng 1 token)."
                time.sleep(3)
                continue
            for u in r.get("result", []):
                self.offset = u["update_id"] + 1
                try:
                    if "message" in u:
                        self._on_message(u["message"])
                    elif "callback_query" in u:
                        self._on_callback(u["callback_query"])
                except Exception as ex:
                    self.e.log(f"Telegram lỗi xử lý: {ex}")
        if self.owner:
            self.send(self.owner, "🔴 FDown đã tắt trên máy tính.", silent=True)
            self._edit_panel("🔴 <b>FDown đang tắt</b>\nMở FDown trên máy tính để điều khiển tiếp.", kb=[])
        self.state["running"] = False

    def _ticker(self):
        """Cập nhật bảng ghim + gửi thông báo khi quét xong / tải xong."""
        while not self.stop_ev.is_set() and self.state["running"]:
            time.sleep(3)
            if not self.owner:
                continue
            try:
                self._check_events()
                self._edit_panel(self.panel_text(), self.panel_kb())
            except Exception as ex:
                self.e.log(f"Telegram cập nhật lỗi: {ex}")

    # ------------------------------------------------------------ xử lý tin nhắn
    def _on_message(self, m):
        chat = str(m["chat"]["id"])
        text = (m.get("text") or m.get("caption") or "").strip()
        name = (m["chat"].get("first_name", "") + " " + m["chat"].get("last_name", "")).strip()
        if not self.owner:
            code = self.state.get("pair_code")
            if code and code in text:
                self.e.save_settings({"tg_owner": chat})
                self.state.update(pair_code="", owner_name=name)
                self.e.log(f"Telegram: đã ghép nối với {name or chat}.")
                self.send(chat, "✅ <b>Đã kết nối FDown!</b>\nTừ giờ chỉ bạn điều khiển được FDown qua bot này.")
                self.pin_panel(new=True)
            else:
                self.send(chat, "🔒 Bot đang chờ ghép nối.\nMở FDown → Cài đặt → Telegram, gửi <b>mã 6 số</b> hiện ở đó vào đây.")
            return
        if chat != self.owner:
            self.send(chat, "⛔ Bot riêng của chủ máy, bạn không có quyền dùng.")
            return
        low = text.lower().split("@")[0]
        if low.startswith("/start") or low == "/panel":
            self.pin_panel(new=True)
            return
        if low == "/status":
            self.send(chat, self.panel_text(), self.panel_kb())
            return
        if low == "/stop":
            self.e.cancel_download()
            self.send(chat, "⏹ Đã dừng tải.")
            return
        if low == "/help":
            self.send(chat, self.help_text())
            return
        urls = URL_RE.findall(text)
        if urls:
            for u in urls[:5]:
                self._handle_url(u.rstrip(").,>"))
            return
        self.send(chat, "Gửi <b>link kênh</b> (Facebook / TikTok / YouTube) hoặc <b>link video</b> để tải.\n/help để xem hướng dẫn.")

    def help_text(self):
        return ("🟠 <b>FDown – điều khiển từ xa</b>\n\n"
                "• Gửi <b>link 1 video</b> → FDown tải ngay về máy tính.\n"
                "• Gửi <b>link kênh</b> (facebook.com/page, tiktok.com/@kenh, youtube.com/@kenh) → FDown quét "
                "rồi hỏi bạn tải tất cả, top view hay mới nhất.\n"
                "• Bảng điều khiển được ghim ở đầu chat, tự cập nhật tiến độ.\n\n"
                "/panel – ghim lại bảng điều khiển\n/status – tình trạng\n/stop – dừng tải\n\n"
                "<i>FDown phải đang mở trên máy tính thì mới nhận lệnh.</i>")

    def _handle_url(self, url):
        from . import license as LIC
        lic = self.e.license_status()
        if not lic.get("ok"):
            self.send(self.owner, "🔒 FDown chưa có bản quyền hoặc đã hết hạn dùng thử.\n"
                                  f"Mua key tại @{LIC.SELLER_BOT}, rồi kích hoạt trên máy tính.")
            return
        from . import platforms, scanner
        p, _, single = platforms.resolve(url)
        is_single = bool(single) or (p == "fb" and scanner.detect_single(url))
        try:
            if is_single:
                vid = self.e.start_scan(url, clear=False)
                if vid:
                    self.e.start_download([vid])
                    self._watch[vid] = {"kind": "single", "at": time.time(), "notified": False}
                self.send(self.owner, f"⬇ Đang tải video {PLAT.get(p, '')}…\n<code>{_esc(url[:200])}</code>", silent=True)
            else:
                if self.e.scan_state["running"]:
                    self.send(self.owner, "⏳ FDown đang quét kênh khác, đợi xong rồi gửi lại nhé.")
                    return
                self.e.start_scan(url)
                self._watch["scan"] = {"url": url, "platform": p, "at": time.time()}
                self.send(self.owner, f"🔎 Đang quét kênh {PLAT.get(p, '')}…\n<code>{_esc(url[:200])}</code>\n"
                                      "Quét xong mình sẽ hỏi bạn muốn tải video nào.", silent=True)
        except Exception as ex:
            self.send(self.owner, f"❌ Không xử lý được link: {_esc(ex)}")

    # ------------------------------------------------------------ nút bấm
    def _on_callback(self, cq):
        chat = str(cq.get("message", {}).get("chat", {}).get("id", ""))
        data = cq.get("data", "")

        def answer(t=""):
            self.api("answerCallbackQuery", callback_query_id=cq["id"], text=t[:190])

        if chat != self.owner:
            answer("Không có quyền")
            return
        e = self.e
        if data.startswith("dl:"):
            mode = data[3:]
            ids = self.pick(mode)
            n = e.start_download(ids) if ids else 0
            answer(f"Đã thêm {n} video vào hàng tải" if n else "Không có video nào để tải")
        elif data == "stop":
            e.cancel_download()
            answer("Đã dừng tải")
        elif data == "q":
            cur = e.settings.get("quality", "best")
            nxt = QUAL[(QUAL.index(cur) + 1) % len(QUAL)] if cur in QUAL else "best"
            e.save_settings({"quality": nxt})
            answer("Chất lượng: " + QUAL_LABEL[nxt])
        elif data == "send":
            e.save_settings({"tg_send_file": not e.settings.get("tg_send_file")})
            answer("Gửi file về Telegram: " + ("BẬT" if e.settings.get("tg_send_file") else "TẮT"))
        elif data == "stopscan":
            e.stop_scan()
            answer("Đã dừng quét")
        elif data == "list":
            answer()
            self.send(self.owner, self.list_text(), silent=True)
        else:
            answer()
        self._panel_at = 0
        self._edit_panel(self.panel_text(), self.panel_kb())

    def pick(self, mode):
        """Chọn video theo nút: all | top10 | top20 | new10 | new20 | errors."""
        items = [self.e.items[i] for i in list(self.e.order) if i in self.e.items]
        ready = [it for it in items if it["status"] in ("ready", "error", "info")]
        if mode == "all":
            sel = ready
        elif mode.startswith("top"):
            sel = sorted(ready, key=lambda it: it.get("views") or -1, reverse=True)[:int(mode[3:] or 10)]
        elif mode.startswith("new"):
            sel = sorted(ready, key=lambda it: (-(it.get("timestamp") or 0), it["idx"]))[:int(mode[3:] or 10)]
        else:
            sel = []
        return [it["id"] for it in sel]

    def list_text(self):
        items = [self.e.items[i] for i in list(self.e.order) if i in self.e.items]
        if not items:
            return "Danh sách trống. Gửi link kênh để quét."
        top = sorted(items, key=lambda it: it.get("views") or -1, reverse=True)[:15]
        lines = [f"📋 <b>Top {len(top)} theo lượt xem</b> (trên tổng {len(items)} video)\n"]
        icon = {"done": "✅", "downloading": "⬇", "queued": "⏳", "error": "❌"}
        for n, it in enumerate(top, 1):
            lines.append(f"{n}. {icon.get(it['status'], '▫️')} {_esc((it.get('title') or it['id'])[:60])} "
                         f"· 👁 {_fmt_num(it.get('views'))}")
        return "\n".join(lines)

    # ------------------------------------------------------------ bảng điều khiển ghim
    def panel_text(self):
        e = self.e
        items = [e.items[i] for i in list(e.order) if i in e.items]
        dl = [i for i in items if i["status"] == "downloading"]
        q = [i for i in items if i["status"] == "queued"]
        done = [i for i in items if i["status"] == "done"]
        err = [i for i in items if i["status"] == "error"]
        speed = sum(i.get("speed") or 0 for i in dl)
        sc = e.scan_state
        lic = e.license_status()
        lic_txt = ("✅ Vĩnh viễn" if lic.get("lifetime") else
                   (f"🎁 Dùng thử còn {lic.get('days')} ngày" if lic.get("mode") == "trial" else
                    (f"✅ Còn {lic.get('days')} ngày" if lic.get("ok") else "🔒 Chưa kích hoạt")))
        lines = [
            "🟠 <b>FDOWN · BẢNG ĐIỀU KHIỂN</b>",
            f"💻 {_esc(platform.node())} · 🟢 Đang mở · {lic_txt}",
            f"⚙️ Chất lượng: <b>{QUAL_LABEL.get(e.settings.get('quality'), 'Cao nhất')}</b> · "
            f"song song {e.settings.get('parallel')} · gửi file về Tele: {'BẬT' if e.settings.get('tg_send_file') else 'TẮT'}",
            "",
        ]
        if sc.get("running"):
            lines.append(f"🔎 <b>Đang quét</b> {PLAT.get(sc.get('platform'), '')}: thấy {sc.get('found', 0)} video")
            lines.append(f"<i>{_esc(str(sc.get('phase', ''))[:90])}</i>")
        lines.append(f"📋 Danh sách: <b>{len(items)}</b> video · ✅ {len(done)} · ❌ {len(err)}")
        if dl or q:
            batch = [i for i in items if i["status"] in ("downloading", "queued", "done")]
            pct = sum(100 if i["status"] == "done" else (i.get("progress") or 0) for i in batch) / max(1, len(batch))
            bar = "▰" * int(pct / 10) + "▱" * (10 - int(pct / 10))
            lines.append(f"⬇ Đang tải {len(dl)} · chờ {len(q)} · ⚡ {_fmt_size(speed)}/s")
            lines.append(f"{bar} {pct:.0f}%")
            for i in dl[:3]:
                lines.append(f"  • {_esc((i.get('title') or i['id'])[:45])} — {i.get('progress', 0):.0f}%")
        else:
            lines.append("💤 Không có video đang tải")
        lines += ["", f"🕒 Cập nhật {time.strftime('%H:%M:%S')}", "<i>Gửi link kênh / video vào chat để tải.</i>"]
        return "\n".join(lines)

    def panel_kb(self):
        e = self.e
        items = [e.items[i] for i in list(e.order) if i in e.items]
        kb = []
        if any(it["status"] in ("ready", "error") for it in items):
            kb.append([{"text": "📥 Tải tất cả", "callback_data": "dl:all"},
                       {"text": "🔥 Top 10 view", "callback_data": "dl:top10"},
                       {"text": "🆕 10 mới nhất", "callback_data": "dl:new10"}])
        row = []
        if e.scan_state.get("running"):
            row.append({"text": "⏹ Dừng quét", "callback_data": "stopscan"})
        if e.dl_pool is not None:
            row.append({"text": "⏹ Dừng tải", "callback_data": "stop"})
        row.append({"text": "🔄 Làm mới", "callback_data": "refresh"})
        kb.append(row)
        kb.append([{"text": f"🎚 {QUAL_LABEL.get(e.settings.get('quality'), 'Cao nhất')}", "callback_data": "q"},
                   {"text": "📤 Gửi file: " + ("BẬT" if e.settings.get("tg_send_file") else "TẮT"), "callback_data": "send"},
                   {"text": "📋 Danh sách", "callback_data": "list"}])
        return kb

    def pin_panel(self, new=False):
        if not self.owner:
            return
        old = int(self.s.get("tg_panel_id") or 0)
        r = self.send(self.owner, self.panel_text(), self.panel_kb(), silent=True)
        if r.get("ok"):
            mid = r["result"]["message_id"]
            if old and old != mid:
                self.api("unpinChatMessage", chat_id=self.owner, message_id=old)
                self.api("deleteMessage", chat_id=self.owner, message_id=old)
            self.api("pinChatMessage", chat_id=self.owner, message_id=mid, disable_notification=True)
            self.e.save_settings({"tg_panel_id": mid})
            self._panel_text = self.panel_text()
            self._panel_at = time.time()

    def _edit_panel(self, text, kb):
        pid = int(self.s.get("tg_panel_id") or 0)
        if not pid or not self.owner:
            return
        key = re.sub(r"🕒 Cập nhật [\d:]+", "", text) + json.dumps(kb)
        busy = self.e.dl_pool is not None or self.e.scan_state.get("running")
        if key == self._panel_text or (time.time() - self._panel_at < (4 if busy else 1)):
            return
        r = self.api("editMessageText", chat_id=self.owner, message_id=pid, text=text, parse_mode="HTML",
                     reply_markup={"inline_keyboard": kb})
        if r.get("ok") or "not modified" in str(r.get("description", "")):
            self._panel_text, self._panel_at = key, time.time()
        elif "not found" in str(r.get("description", "")).lower():
            self.pin_panel(new=True)

    # ------------------------------------------------------------ thông báo sự kiện
    def _check_events(self):
        e = self.e
        sc = self._watch.get("scan")
        if sc and not e.scan_state.get("running") and time.time() - sc["at"] > 3:
            self._watch.pop("scan", None)
            items = [e.items[i] for i in list(e.order) if i in e.items]
            n = len(items)
            if n:
                views = sum(i.get("views") or 0 for i in items)
                self.send(self.owner, f"✅ <b>Quét xong</b> {PLAT.get(sc['platform'], '')}: <b>{n}</b> video · "
                                      f"tổng {_fmt_num(views)} view\nBạn muốn tải những video nào?",
                          [[{"text": f"📥 Tất cả ({n})", "callback_data": "dl:all"}],
                           [{"text": "🔥 Top 10 view", "callback_data": "dl:top10"},
                            {"text": "🔥 Top 20 view", "callback_data": "dl:top20"}],
                           [{"text": "🆕 10 mới nhất", "callback_data": "dl:new10"},
                            {"text": "🆕 20 mới nhất", "callback_data": "dl:new20"}],
                           [{"text": "📋 Xem danh sách", "callback_data": "list"}]])
            else:
                self.send(self.owner, "⚠ Quét xong nhưng không thấy video nào. Kiểm tra lại link "
                                      "(Facebook cần đăng nhập trong FDown).")
        # video lẻ gửi từ Telegram: báo xong + gửi file nếu bật
        for vid, w in list(self._watch.items()):
            if vid == "scan" or vid not in e.items:
                continue
            it = e.items[vid]
            if it["status"] == "done" and not w["notified"]:
                w["notified"] = True
                self._watch.pop(vid, None)
                cap = f"✅ {it.get('title', '')[:200]}\n💾 {_fmt_size(it.get('size'))}"
                if e.settings.get("tg_send_file") and it.get("file") and os.path.exists(it["file"]) \
                        and os.path.getsize(it["file"]) < 49 * 1048576:
                    threading.Thread(target=self.send_file, args=(self.owner, it["file"], cap), daemon=True).start()
                else:
                    self.send(self.owner, _esc(cap) + "\n📁 Đã lưu trên máy tính.", silent=True)
            elif it["status"] == "error":
                self._watch.pop(vid, None)
                self.send(self.owner, f"❌ Tải lỗi: {_esc(it.get('error', '')[:300])}")
        # cả lượt tải kết thúc
        dl = e.dl_pool is not None
        if self._last_dl and not dl:
            done = [i for i in e.items.values() if i["status"] == "done"]
            err = [i for i in e.items.values() if i["status"] == "error"]
            size = sum(i.get("size") or 0 for i in done)
            self.send(self.owner, f"🎉 <b>Tải xong!</b> ✅ {len(done)} video ({_fmt_size(size)})"
                                  + (f" · ❌ {len(err)} lỗi" if err else ""))
        self._last_dl = dl
