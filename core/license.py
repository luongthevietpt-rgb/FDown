"""Bản quyền FDown — tương thích hệ thống key của bot bán hàng @mmoappstore_bot.

- Key dạng  FDWN.<payload base64url>.<chữ ký Ed25519 base64url>, payload có "p":"fdown"
  -> key của tool khác không mở được FDown.
- Xác minh OFFLINE bằng khoá CÔNG KHAI (an toàn khi để công khai); chỉ người bán giữ khoá bí mật mới tạo được key.
- Khoá theo máy (Mã máy 16 ký tự), có hạn dùng, chống chỉnh lùi đồng hồ, dùng thử 3 ngày.
"""
import base64
import hashlib
import json
import os
import sys
import time

from .paths import DATA_DIR

PUBLIC_KEY_HEX = "0a61f4da78fa1a3802e455c377f880b9974fa2bffb9aa9024160c926868d8291"
PREFIX = "FDWN"
PRODUCT = "fdown"
SALT = "FDWN-MID-v1|"
SELLER_BOT = "mmoappstore_bot"
LIFETIME_DAYS = 36500
TRIAL_DAYS = 3
ROLLBACK_SLACK = 2 * 86400

LIC_FILE = DATA_DIR / "license.key"
STATE_FILE = DATA_DIR / ".fd_state"
REG_PATH = r"Software\FDown"


# ---------------------------------------------------------------- mã máy (giống các tool khác của shop)
def _reg_machine_guid():
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                           winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
        val, _ = winreg.QueryValueEx(k, "MachineGuid")
        winreg.CloseKey(k)
        return str(val or "")
    except Exception:
        return ""


def _volume_serial():
    if sys.platform != "win32":
        return ""
    try:
        import ctypes
        vol = ctypes.c_uint(0)
        ctypes.windll.kernel32.GetVolumeInformationW(ctypes.c_wchar_p("C:\\"), None, 0,
                                                     ctypes.byref(vol), None, None, None, 0)
        return str(vol.value)
    except Exception:
        return ""


def raw_fingerprint():
    parts = []
    if sys.platform == "win32":
        parts = [_reg_machine_guid(), _volume_serial(), os.environ.get("PROCESSOR_IDENTIFIER", "")]
    if not any(parts):
        import platform
        import uuid
        parts = [str(uuid.getnode()), platform.node(), platform.machine()]
    return "|".join(parts)


_MID = None


def machine_id():
    global _MID
    if _MID is None:
        _MID = hashlib.sha256((SALT + raw_fingerprint()).encode()).hexdigest().upper()[:16]
    return _MID


def machine_id_display(mid=None):
    mid = mid or machine_id()
    return "-".join(mid[i:i + 4] for i in range(0, 16, 4))


# ---------------------------------------------------------------- trạng thái lưu (file + registry)
def _reg_get(name):
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH)
        v, _ = winreg.QueryValueEx(k, name)
        winreg.CloseKey(k)
        return str(v)
    except Exception:
        return ""


def _reg_set(name, val):
    try:
        import winreg
        k = winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG_PATH)
        winreg.SetValueEx(k, name, 0, winreg.REG_SZ, str(val))
        winreg.CloseKey(k)
    except Exception:
        pass


def _state():
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_state(d):
    try:
        STATE_FILE.write_text(json.dumps(d), encoding="utf-8")
    except Exception:
        pass


def _read_last_seen():
    vals = [0]
    for v in (_state().get("ls", 0), _reg_get("s")):
        try:
            vals.append(int(v or 0))
        except ValueError:
            pass
    return max(vals)


def _write_last_seen(ts):
    ts = max(int(ts), _read_last_seen())
    d = _state()
    d["ls"] = ts
    _save_state(d)
    _reg_set("s", ts)


def trial_start():
    """Ngày bắt đầu dùng thử: lấy mốc SỚM NHẤT giữa file và registry (xoá 1 nơi không reset được)."""
    vals = []
    for v in (_state().get("t0"), _reg_get("t")):
        try:
            if v:
                vals.append(int(v))
        except ValueError:
            pass
    if vals:
        t0 = min(vals)
    else:
        t0 = int(time.time())
    d = _state()
    if d.get("t0") != t0:
        d["t0"] = t0
        _save_state(d)
    if _reg_get("t") != str(t0):
        _reg_set("t", t0)
    return t0


# ---------------------------------------------------------------- key
def _b64d(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _public_key_hex():
    if not getattr(sys, "frozen", False) and os.environ.get("FDOWN_TEST_PUB"):
        return os.environ["FDOWN_TEST_PUB"]  # chỉ để kiểm thử khi chạy mã nguồn
    return PUBLIC_KEY_HEX


def _verify(sig, msg):
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(_public_key_hex())).verify(sig, msg)
        return True
    except Exception:
        return False


def parse_key(key):
    try:
        key = "".join((key or "").split())
        parts = key.split(".")
        if len(parts) != 3 or parts[0] != PREFIX:
            return None
        raw, sig = _b64d(parts[1]), _b64d(parts[2])
        if len(sig) != 64 or not _verify(sig, raw):
            return None
        p = json.loads(raw.decode("utf-8"))
        if p.get("p") != PRODUCT:
            return None
        return p
    except Exception:
        return None


def _days_left(exp, now):
    return max(0, (exp - now + 86399) // 86400)


def _check_key(p):
    now = int(time.time())
    exp = int(p.get("e", 0))
    st = {"ok": False, "mode": "key", "name": p.get("n", ""), "exp": exp, "days": _days_left(exp, now),
          "lifetime": int(p.get("d", 0)) >= LIFETIME_DAYS - 1, "msg": ""}
    if p.get("m") != machine_id():
        st["msg"] = "Key này không dùng cho máy hiện tại (sai Mã máy)."
    elif now < _read_last_seen() - ROLLBACK_SLACK:
        st["msg"] = "Đồng hồ máy bị chỉnh lùi. Hãy chỉnh đúng ngày giờ rồi mở lại FDown."
    elif now > exp:
        st["msg"] = f"Key đã hết hạn. Gia hạn tại bot @{SELLER_BOT}."
    else:
        st["ok"] = True
    return st


def load_key():
    try:
        return LIC_FILE.read_text(encoding="utf-8").strip()
    except Exception:
        return ""


def status():
    """Trả dict: ok, mode (key|trial|none), days, lifetime, exp, msg, mid, bot."""
    base = {"mid": machine_id_display(), "bot": SELLER_BOT, "trial_days": TRIAL_DAYS}
    now = int(time.time())
    key = load_key()
    if key:
        p = parse_key(key)
        if p:
            st = _check_key(p)
            if st["ok"]:
                _write_last_seen(now)
                return {**base, **st}
            key_msg = st["msg"]
        else:
            key_msg = "Key đã lưu không hợp lệ."
    else:
        key_msg = ""
    # dùng thử
    t0 = trial_start()
    exp = t0 + TRIAL_DAYS * 86400
    if now < _read_last_seen() - ROLLBACK_SLACK:
        return {**base, "ok": False, "mode": "none", "days": 0, "lifetime": False, "exp": exp,
                "msg": "Đồng hồ máy bị chỉnh lùi. Hãy chỉnh đúng ngày giờ."}
    if now <= exp:
        _write_last_seen(now)
        return {**base, "ok": True, "mode": "trial", "days": _days_left(exp, now), "lifetime": False, "exp": exp,
                "msg": key_msg}
    return {**base, "ok": False, "mode": "none", "days": 0, "lifetime": False, "exp": exp,
            "msg": key_msg or f"Hết {TRIAL_DAYS} ngày dùng thử. Mua key tại bot @{SELLER_BOT} để tiếp tục."}


def activate(key):
    key = "".join((key or "").split())
    p = parse_key(key)
    if not p:
        return {**status(), "ok_activate": False,
                "error": "Key không hợp lệ (sai, bị sửa, hoặc là key của tool khác)."}
    st = _check_key(p)
    if not st["ok"]:
        return {**status(), "ok_activate": False, "error": st["msg"]}
    LIC_FILE.write_text(key, encoding="utf-8")
    _write_last_seen(int(time.time()))
    return {**status(), "ok_activate": True}


def deactivate():
    try:
        LIC_FILE.unlink()
    except OSError:
        pass
