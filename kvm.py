#!/usr/bin/env python3
"""
2 in 1 - 1 bộ bàn phím + chuột (cắm vào PC) điều khiển cả PC và laptop,
dùng chung 1 màn hình (PC cắm DisplayPort, laptop cắm HDMI).

  Nhấn SCROLL LOCK để chuyển qua lại giữa PC <-> laptop.
  Màn hình cũng tự đổi input theo (qua DDC/CI).

Cách chạy:
  python kvm.py server     -> chạy trên PC (máy cắm bàn phím/chuột)
  python kvm.py client     -> chạy trên laptop
  python kvm.py monitors   -> liệt kê màn hình + input đang dùng (DDC/CI)
  python kvm.py init       -> tạo kvm_config.json (nhập khóa hoặc tạo khóa mới)

Bảo mật:
  - Khóa bí mật nằm trong kvm_config.json (đã .gitignore), 2 máy phải dùng CÙNG khóa.
  - Mọi gói tin mã hóa AES-256-GCM, khóa phiên mới cho mỗi lần kết nối.
  - Bắt tay xác thực 2 chiều: máy không có khóa không kết nối/giả mạo được.
  - Nonce là bộ đếm tăng dần -> gói tin bị phát lại / sửa / đảo thứ tự bị loại.
"""
import ctypes
import ctypes.wintypes as wt
import hashlib
import hmac
import json
import os
import queue
import secrets
import socket
import struct
import sys
import threading
import time
import winsound

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

# in tiếng Việt không lỗi khi output bị chuyển vào file/pipe (Windows mặc định cp1252)
for _stream in (sys.stdout, sys.stderr):
    if _stream and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

# ───────────────────────────── config ─────────────────────────────

APP_DIR = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
CONFIG_PATH = os.path.join(APP_DIR, "kvm_config.json")

DEFAULTS = {
    "port": 24800,
    "server_host": "",       # để trống = laptop tự dò PC trong mạng LAN
    "hotkey_vk": 145,        # 145 = Scroll Lock
    "mouse_speed": 1.0,
    "monitor_switch": True,  # tự đổi input màn hình qua DDC/CI
    "monitor_index": -1,     # -1 = tự chọn; xem số thứ tự bằng lệnh "monitors"
    "pc_input": 15,          # 15 = DisplayPort-1
    "laptop_input": 17,      # 17 = HDMI-1, 18 = HDMI-2
}

INPUT_NAMES = {1: "VGA-1", 3: "DVI-1", 4: "DVI-2", 15: "DisplayPort-1", 16: "DisplayPort-2",
               17: "HDMI-1", 18: "HDMI-2", 27: "USB-C"}


LOG_FILE = None   # app khay hệ thống đặt đường dẫn file log ở đây


def log(*a):
    line = time.strftime("[%H:%M:%S] ") + " ".join(str(x) for x in a)
    if sys.stdout:
        try:
            print(line, flush=True)
        except Exception:
            pass
    if LOG_FILE:
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d ") + line + "\n")
        except OSError:
            pass


SECRET_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"   # bỏ ký tự dễ nhầm (i, l, o, 0, 1)


def new_secret():
    """25 ký tự ngẫu nhiên ≈ 124 bit, chia nhóm cho dễ gõ tay: xxxxx-xxxxx-xxxxx-xxxxx-xxxxx"""
    return "-".join("".join(secrets.choice(SECRET_ALPHABET) for _ in range(5)) for _ in range(5))


def write_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


def load_config(secret=None):
    if not os.path.exists(CONFIG_PATH):
        if secret is None:
            print("Chưa có kvm_config.json (file chứa khóa bí mật, KHÔNG đưa lên GitHub).")
            secret = input("Nhập KHÓA BÍ MẬT của máy kia (bấm Enter để tạo khóa mới): ")
        secret = secret.strip().lower()
        if not secret:
            secret = new_secret()
            print(f"\n  Khóa bí mật mới:  {secret}\n  => Gõ đúng khóa này ở máy còn lại.\n")
        write_config({"secret": secret, **DEFAULTS})
        log("Đã lưu kvm_config.json.")
    with open(CONFIG_PATH, encoding="utf-8") as f:
        cfg = {**DEFAULTS, **json.load(f)}
    if len(cfg.get("secret", "")) < 16:
        sys.exit("secret trong kvm_config.json quá ngắn (cần >= 16 ký tự).")
    return cfg

# ───────────────────────────── crypto ─────────────────────────────

MAGIC = b"MKVM1"
SALT = b"mini-kvm-v1"   # giữ nguyên: đổi là khóa 2 máy không khớp nữa


def master_key(secret: str) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", secret.encode(), SALT, 200_000)


def session_key(master, cn, sn):
    return hmac.new(master, b"session" + cn + sn, hashlib.sha256).digest()


def recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("mất kết nối")
        buf += chunk
    return bytes(buf)


class Channel:
    """Kênh TCP mã hóa AES-256-GCM. Nonce = hướng (1 byte) + bộ đếm (11 byte).
    Bên nhận tự tính nonce mong đợi -> gói bị phát lại/sửa/mất đều làm decrypt lỗi."""

    def __init__(self, sock, key, is_server):
        self.sock = sock
        self.aead = AESGCM(key)
        self.send_dir, self.recv_dir = (b"S", b"C") if is_server else (b"C", b"S")
        self.send_ctr = 0
        self.recv_ctr = 0
        self.lock = threading.Lock()

    def send(self, payload: bytes):
        with self.lock:
            nonce = self.send_dir + self.send_ctr.to_bytes(11, "big")
            self.send_ctr += 1
            ct = self.aead.encrypt(nonce, payload, None)
            self.sock.sendall(struct.pack(">H", len(ct)) + ct)

    def recv(self) -> bytes:
        n = struct.unpack(">H", recv_exact(self.sock, 2))[0]
        ct = recv_exact(self.sock, n)
        nonce = self.recv_dir + self.recv_ctr.to_bytes(11, "big")
        self.recv_ctr += 1
        return self.aead.decrypt(nonce, ct, None)   # InvalidTag nếu sai khóa / bị sửa / phát lại

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def client_handshake(sock, master):
    cn = secrets.token_bytes(16)
    sock.sendall(MAGIC + cn)
    sn = recv_exact(sock, 16)
    ch = Channel(sock, session_key(master, cn, sn), is_server=False)
    ch.send(b"HELLO-C")
    if ch.recv() != b"HELLO-S":
        raise ConnectionError("PC trả lời sai")
    return ch


def server_handshake(sock, master):
    hello = recv_exact(sock, len(MAGIC) + 16)
    if not hello.startswith(MAGIC):
        raise ConnectionError("không phải app 2 in 1")
    cn = hello[len(MAGIC):]
    sn = secrets.token_bytes(16)
    sock.sendall(sn)
    ch = Channel(sock, session_key(master, cn, sn), is_server=True)
    if ch.recv() != b"HELLO-C":
        raise ConnectionError("sai khóa")
    ch.send(b"HELLO-S")
    return ch


def discover_tag(master, cn):
    return hmac.new(master, b"discover" + cn, hashlib.sha256).digest()[:16]

# ───────────────────────────── Win32 ─────────────────────────────

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
dxva2 = ctypes.WinDLL("dxva2", use_last_error=True)

ULONG_PTR = ctypes.c_size_t
LRESULT = ctypes.c_ssize_t

WH_KEYBOARD_LL, WH_MOUSE_LL = 13, 14
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x100, 0x101, 0x104, 0x105
WM_MOUSEMOVE, WM_MOUSEWHEEL, WM_XBUTTONDOWN, WM_XBUTTONUP, WM_MOUSEHWHEEL = 0x200, 0x20A, 0x20B, 0x20C, 0x20E
LLKHF_EXTENDED, LLKHF_INJECTED = 0x01, 0x10
LLMHF_INJECTED = 0x01

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP = 0x1, 0x2
MOUSEEVENTF_MOVE, MOUSEEVENTF_WHEEL, MOUSEEVENTF_HWHEEL = 0x1, 0x800, 0x1000
MOUSEEVENTF_ABSOLUTE, MOUSEEVENTF_VIRTUALDESK = 0x8000, 0x4000
MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP = 0x80, 0x100
BTN_FLAGS = {0: (0x2, 0x4, 0), 1: (0x8, 0x10, 0), 2: (0x20, 0x40, 0),
             3: (MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, 1), 4: (MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, 2)}
# wParam chuột -> (nút, down)
MOUSE_BTN_MSG = {0x201: (0, 1), 0x202: (0, 0), 0x204: (1, 1), 0x205: (1, 0), 0x207: (2, 1), 0x208: (2, 0)}


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wt.POINT), ("mouseData", wt.DWORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]


class PHYSICAL_MONITOR(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("hPhysicalMonitor", wt.HANDLE), ("szPhysicalMonitorDescription", wt.WCHAR * 128)]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)
MONITORENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HMONITOR, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM)

user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD]
user32.SetWindowsHookExW.restype = wt.HHOOK
user32.CallNextHookEx.argtypes = [wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.UnhookWindowsHookEx.argtypes = [wt.HHOOK]
user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.EnumDisplayMonitors.argtypes = [wt.HDC, ctypes.POINTER(wt.RECT), MONITORENUMPROC, wt.LPARAM]
kernel32.GetModuleHandleW.restype = wt.HMODULE
dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR.argtypes = [wt.HMONITOR, ctypes.POINTER(wt.DWORD)]
dxva2.GetPhysicalMonitorsFromHMONITOR.argtypes = [wt.HMONITOR, wt.DWORD, ctypes.POINTER(PHYSICAL_MONITOR)]
dxva2.GetVCPFeatureAndVCPFeatureReply.argtypes = [wt.HANDLE, wt.BYTE, ctypes.c_void_p,
                                                  ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD)]
dxva2.SetVCPFeature.argtypes = [wt.HANDLE, wt.BYTE, wt.DWORD]
dxva2.DestroyPhysicalMonitor.argtypes = [wt.HANDLE]


def set_dpi_aware():
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))   # per-monitor v2
    except Exception:
        pass


def cursor_pos():
    pt = wt.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def virtual_screen():
    return tuple(user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))   # x, y, w, h


def primary_center():
    return user32.GetSystemMetrics(0) // 2, user32.GetSystemMetrics(1) // 2


def send_inputs(*inputs):
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def key_input(vk, scan, up, ext):
    i = INPUT(type=INPUT_KEYBOARD)
    i.u.ki = KEYBDINPUT(vk, scan, (KEYEVENTF_KEYUP if up else 0) | (KEYEVENTF_EXTENDEDKEY if ext else 0), 0, 0)
    return i


def mouse_input(flags, dx=0, dy=0, data=0):
    i = INPUT(type=INPUT_MOUSE)
    i.u.mi = MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)
    return i


def set_title(text):
    try:
        kernel32.SetConsoleTitleW(text)
    except Exception:
        pass


def beep(freq, ms=70):
    try:
        winsound.Beep(freq, ms)
    except Exception:
        pass

# ───────────────────────── DDC/CI (đổi input màn hình) ─────────────────────────

VCP_INPUT = 0x60


def ddc_monitors():
    """Trả về list (index, mô tả, handle, input hiện tại hoặc None). Nhớ ddc_close()."""
    hmons = []
    cb = MONITORENUMPROC(lambda h, hdc, r, lp: hmons.append(h) or True)
    user32.EnumDisplayMonitors(None, None, cb, 0)
    out = []
    for hm in hmons:
        n = wt.DWORD()
        if not dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR(hm, ctypes.byref(n)) or not n.value:
            continue
        arr = (PHYSICAL_MONITOR * n.value)()
        if not dxva2.GetPhysicalMonitorsFromHMONITOR(hm, n.value, arr):
            continue
        for pm in arr:
            cur, mx = wt.DWORD(), wt.DWORD()
            ok = dxva2.GetVCPFeatureAndVCPFeatureReply(pm.hPhysicalMonitor, VCP_INPUT, None,
                                                       ctypes.byref(cur), ctypes.byref(mx))
            out.append((len(out), pm.szPhysicalMonitorDescription, pm.hPhysicalMonitor,
                        (cur.value & 0xFF) if ok else None))
    return out


def ddc_close(mons):
    for m in mons:
        dxva2.DestroyPhysicalMonitor(m[2])


def ddc_switch(cfg, target):
    """Đổi input màn hình sang `target`. Trả về True nếu gửi lệnh được."""
    mons = ddc_monitors()
    try:
        if cfg["monitor_index"] >= 0:
            cands = [m for m in mons if m[0] == cfg["monitor_index"]]
        else:
            known = {cfg["pc_input"], cfg["laptop_input"]}
            cands = [m for m in mons if m[3] in known] or [m for m in mons if m[3] is not None]
            if len(cands) > 1:
                log("Có nhiều màn hình hỗ trợ DDC -> đặt monitor_index trong kvm_config.json (xem lệnh 'monitors').")
                return False
        ok = False
        for m in cands:
            ok = (m[3] == target or bool(dxva2.SetVCPFeature(m[2], VCP_INPUT, target))) or ok
        return ok
    finally:
        ddc_close(mons)


def ddc_switch_async(cfg, target):
    threading.Thread(target=ddc_switch, args=(cfg, target), daemon=True).start()


def cmd_monitors():
    set_dpi_aware()
    mons = ddc_monitors()
    try:
        if not mons:
            print("Không thấy màn hình nào trả lời DDC/CI (bật DDC/CI trong menu OSD của màn hình).")
        for idx, desc, _, cur in mons:
            if cur is None:
                state = "không hỗ trợ DDC (màn hình laptop thường vậy)"
            else:
                state = f"input hiện tại = {cur} ({INPUT_NAMES.get(cur, '?')})"
            print(f"  [{idx}] {desc}: {state}")
    finally:
        ddc_close(mons)

# ───────────────────────────── hooks ─────────────────────────────


class Hooks:
    """Bắt phím + chuột toàn hệ thống. Callback trả True = nuốt sự kiện (máy này không nhận)."""

    def __init__(self, on_key, on_mouse):
        self.on_key, self.on_mouse = on_key, on_mouse
        self.thread_id = None

    def stop(self):
        if self.thread_id:
            user32.PostThreadMessageW(self.thread_id, 0x0012, 0, 0)   # WM_QUIT -> gỡ hook

    def _kb(self, n, wp, lp):
        if n == 0:
            try:
                if self.on_key(wp, KBDLLHOOKSTRUCT.from_address(lp)):
                    return 1
            except Exception as e:
                log("Lỗi hook phím:", e)
        return user32.CallNextHookEx(None, n, wp, lp)

    def _ms(self, n, wp, lp):
        if n == 0:
            try:
                if self.on_mouse(wp, MSLLHOOKSTRUCT.from_address(lp)):
                    return 1
            except Exception as e:
                log("Lỗi hook chuột:", e)
        return user32.CallNextHookEx(None, n, wp, lp)

    def run(self):
        self.thread_id = kernel32.GetCurrentThreadId()
        self._kbp, self._msp = HOOKPROC(self._kb), HOOKPROC(self._ms)   # giữ tham chiếu
        hmod = kernel32.GetModuleHandleW(None)
        hk = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._kbp, hmod, 0)
        hm = user32.SetWindowsHookExW(WH_MOUSE_LL, self._msp, hmod, 0)
        if not hk or not hm:
            log(f"Không cài được hook bàn phím/chuột (lỗi {ctypes.get_last_error()})")
            return
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        user32.UnhookWindowsHookEx(hk)
        user32.UnhookWindowsHookEx(hm)

# ───────────────────────────── server (PC) ─────────────────────────────


MOVE_INTERVAL = 0.004   # gửi di chuột tối đa 250 lần/giây


def clamp16(v):
    return max(-32768, min(32767, v))


class Server:
    def __init__(self, cfg, bind_host="0.0.0.0", use_hooks=True, use_ddc=True):
        self.cfg = cfg
        self.master = master_key(cfg["secret"])
        self.bind_host = bind_host
        self.use_hooks = use_hooks
        self.use_ddc = use_ddc and cfg["monitor_switch"]
        self.hotkey = cfg["hotkey_vk"]
        self.remote = False
        self.chan = None
        self.chan_lock = threading.Lock()
        self.out = queue.SimpleQueue()       # sự kiện chờ gửi sang laptop
        self.actions = queue.SimpleQueue()   # việc chậm: chuyển máy, đổi màn hình...
        self.local_down, self.remote_down = set(), set()
        self.hotkey_held = False
        self.recenter_pending = False
        self.enabled = True
        self.hooks = None
        self.state = "waiting"        # off | waiting | connected | remote
        self.on_status = None         # callback(state) cho app khay hệ thống

    def _update_state(self):
        s = "off" if not self.enabled else "remote" if self.remote else "connected" if self.chan else "waiting"
        if s != self.state:
            self.state = s
            if self.on_status:
                try:
                    self.on_status(s)
                except Exception as e:
                    log("Lỗi cập nhật trạng thái:", e)

    def set_enabled(self, on):
        self.actions.put("enable" if on else "disable")

    def _start_hooks(self):
        if self.use_hooks and not self.hooks:
            self.hooks = Hooks(self.on_key, self.on_mouse)
            threading.Thread(target=self.hooks.run, daemon=True).start()

    # ---- hook callbacks (phải chạy thật nhanh) ----
    def on_key(self, wp, k):
        if k.flags & LLKHF_INJECTED:
            return False
        up = wp in (WM_KEYUP, WM_SYSKEYUP)
        vk = k.vkCode
        if vk == self.hotkey:
            if not up and not self.hotkey_held:
                self.actions.put("toggle")
            self.hotkey_held = not up
            return True
        if up:
            # phím nhấn ở máy nào thì nhả ở máy đó -> không bị kẹt phím khi chuyển máy
            if vk in self.remote_down:
                self.remote_down.discard(vk)
                self._send_key(k, True)
                return True
            if vk in self.local_down:
                self.local_down.discard(vk)
                return False
        if self.remote:
            if not up:
                self.remote_down.add(vk)
            self._send_key(k, up)
            return True
        if not up:
            self.local_down.add(vk)
        return False

    def _send_key(self, k, up):
        flags = (1 if up else 0) | (2 if k.flags & LLKHF_EXTENDED else 0)
        self.out.put(("raw", b"K" + struct.pack(">HHB", k.vkCode & 0xFFFF, k.scanCode & 0xFFFF, flags)))

    def on_mouse(self, wp, m):
        if not self.remote or (m.flags & LLMHF_INJECTED):
            return False
        if wp == WM_MOUSEMOVE:
            cx, cy = cursor_pos()             # chuột PC bị giữ đứng yên -> delta = vị trí mới - vị trí hiện tại
            dx, dy = m.pt.x - cx, m.pt.y - cy
            if dx or dy:
                self.out.put(("M", dx, dy))
            if self.use_hooks and not self.recenter_pending:
                vx, vy, vw, vh = virtual_screen()
                if cx - vx < 100 or cy - vy < 100 or vx + vw - cx < 100 or vy + vh - cy < 100:
                    self.recenter_pending = True
                    self.actions.put("recenter")
        elif wp in MOUSE_BTN_MSG:
            b, d = MOUSE_BTN_MSG[wp]
            self.out.put(("raw", b"B" + bytes([b, d])))
        elif wp in (WM_XBUTTONDOWN, WM_XBUTTONUP):
            b = 3 if (m.mouseData >> 16) == 1 else 4
            self.out.put(("raw", b"B" + bytes([b, 1 if wp == WM_XBUTTONDOWN else 0])))
        elif wp in (WM_MOUSEWHEEL, WM_MOUSEHWHEEL):
            delta = ctypes.c_short(m.mouseData >> 16).value
            self.out.put(("raw", b"W" + struct.pack(">hB", delta, 1 if wp == WM_MOUSEHWHEEL else 0)))
        return True

    # ---- chuyển máy ----
    def set_remote(self, on):
        if on == self.remote or (on and not self.enabled):
            return
        try:
            self._set_remote(on)
        finally:
            self._update_state()

    def _set_remote(self, on):
        if on:
            if not self.chan:
                log("Chưa có laptop kết nối -> vẫn ở PC.")
                beep(300, 120)
                return
            if self.use_hooks:
                user32.SetCursorPos(*primary_center())
            self.remote = True
            self.out.put(("raw", b"E"))
            log(">>> Đang điều khiển LAPTOP   (Scroll Lock để quay lại)")
            set_title("2 in 1 [PC] - đang điều khiển LAPTOP")
            beep(988)
            if self.use_ddc:
                ddc_switch_async(self.cfg, self.cfg["laptop_input"])
        else:
            self.remote = False
            self.out.put(("raw", b"L"))   # laptop nhả hết phím/chuột đang giữ
            if self.use_ddc:
                # PC thử đổi; laptop cũng đổi (vì cổng HDMI đang hiển thị nên chắc ăn hơn)
                self.out.put(("raw", b"I" + bytes([self.cfg["pc_input"]])))
                ddc_switch_async(self.cfg, self.cfg["pc_input"])
            log("<<< Đang điều khiển PC")
            set_title("2 in 1 [PC] - đang điều khiển PC")
            beep(523)

    def action_loop(self):
        while True:
            a = self.actions.get()
            try:
                if a == "toggle":
                    self.set_remote(not self.remote)
                elif a == "lost" and self.remote:
                    log("Mất kết nối laptop -> tự quay về PC.")
                    self.set_remote(False)
                elif a == "recenter":
                    if self.remote:
                        user32.SetCursorPos(*primary_center())
                    self.recenter_pending = False
                elif a == "enable" and not self.enabled:
                    self.enabled = True
                    self._start_hooks()
                    log("2 in 1: BẬT")
                elif a == "disable" and self.enabled:
                    self.set_remote(False)
                    self.enabled = False
                    if self.hooks:
                        self.hooks.stop()
                        self.hooks = None
                    self.local_down.clear()
                    self.remote_down.clear()
                    self.hotkey_held = False
                    if self.chan:
                        self._drop(self.chan)
                    log("2 in 1: TẮT (bàn phím/chuột chỉ dùng cho PC)")
                self._update_state()
            except Exception as e:
                log("Lỗi:", e)

    # ---- mạng ----
    def _drain(self, batch):
        while True:
            try:
                batch.append(self.out.get_nowait())
            except queue.Empty:
                return batch

    def sender_loop(self):
        last_move = 0.0
        while True:
            batch = self._drain([self.out.get()])
            # chuột gaming báo 500-1000 lần/giây -> gộp lại, tối đa 250 gói di chuột/giây cho WiFi đỡ nghẽn
            if any(ev[0] == "M" for ev in batch):
                wait = last_move + MOVE_INTERVAL - time.perf_counter()
                if wait > 0:
                    time.sleep(wait)
                    self._drain(batch)
                last_move = time.perf_counter()
            msgs = []
            for ev in batch:   # gộp các lần di chuột liên tiếp cho đỡ tốn gói
                if ev[0] == "M" and msgs and msgs[-1][0] == "M":
                    msgs[-1] = ("M", msgs[-1][1] + ev[1], msgs[-1][2] + ev[2])
                else:
                    msgs.append(ev)
            ch = self.chan
            if not ch:
                continue
            try:
                for ev in msgs:
                    data = ev[1] if ev[0] == "raw" else b"M" + struct.pack(">hh", clamp16(ev[1]), clamp16(ev[2]))
                    ch.send(data)
            except OSError:
                self._drop(ch)

    def _drop(self, ch):
        with self.chan_lock:
            if self.chan is ch:
                self.chan = None
                self.actions.put("lost")
        ch.close()
        self._update_state()

    def pinger(self):
        while True:
            time.sleep(2)
            self.out.put(("raw", b"P"))

    def accept_loop(self):
        while True:
            conn, addr = self.tcp.accept()
            threading.Thread(target=self.handle_conn, args=(conn, addr), daemon=True).start()

    def handle_conn(self, conn, addr):
        if not self.enabled:
            conn.close()
            return
        try:
            conn.settimeout(5)
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            ch = server_handshake(conn, self.master)
        except (OSError, ConnectionError, InvalidTag, struct.error):
            log(f"Từ chối kết nối từ {addr[0]} (sai khóa bí mật hoặc không phải app 2 in 1).")
            conn.close()
            return
        conn.settimeout(8)
        if not self.enabled:
            ch.close()
            return
        with self.chan_lock:
            old, self.chan = self.chan, ch
        if old:
            old.close()
        self._update_state()
        log(f"Laptop {addr[0]} đã kết nối (mã hóa AES-256-GCM). Nhấn Scroll Lock để chuyển.")
        beep(784, 50)
        try:
            while True:
                msg = ch.recv()   # ping (phát hiện mất kết nối) + đo độ trễ
                if msg[:1] == b"T":
                    self.out.put(("raw", msg))   # trả lại y nguyên, đi chung hàng đợi với phím/chuột
        except (OSError, ConnectionError, InvalidTag, struct.error):
            pass
        if self.chan is ch:
            log(f"Laptop {addr[0]} đã ngắt kết nối.")
        self._drop(ch)

    def discovery_loop(self):
        while True:
            try:
                data, addr = self.udp.recvfrom(64)
                if self.enabled and len(data) == 21 and data[:5] == b"MKVM?":
                    self.udp.sendto(b"MKVM!" + discover_tag(self.master, data[5:]), addr)
            except OSError:
                pass

    def start(self):
        # mở cổng trước, nếu cổng đang bị chiếm (2 in 1 chạy 2 lần) thì báo lỗi ngay
        self.tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.tcp.bind((self.bind_host, self.cfg["port"]))
        self.tcp.listen(4)
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.bind((self.bind_host, self.cfg["port"]))
        for fn in (self.accept_loop, self.discovery_loop, self.sender_loop, self.action_loop, self.pinger):
            threading.Thread(target=fn, daemon=True).start()
        self._start_hooks()

# ───────────────────────────── client (laptop) ─────────────────────────────


class Injector:
    """Giả lập phím/chuột trên laptop."""

    def __init__(self, speed=1.0):
        self.speed = speed
        self.fx = self.fy = 0.0
        self.keys = {}        # vk -> (scan, ext) đang giữ
        self.buttons = set()

    def key(self, vk, scan, up, ext):
        if up:
            self.keys.pop(vk, None)
        else:
            self.keys[vk] = (scan, ext)
        send_inputs(key_input(vk, scan, up, ext))

    def move(self, dx, dy):
        self.fx += dx * self.speed
        self.fy += dy * self.speed
        ix, iy = int(self.fx), int(self.fy)
        self.fx -= ix
        self.fy -= iy
        if not (ix or iy):
            return
        # dùng tọa độ tuyệt đối để laptop không "tăng tốc chuột" lần 2
        x, y = cursor_pos()
        vx, vy, vw, vh = virtual_screen()
        x = min(max(x + ix, vx), vx + vw - 1)
        y = min(max(y + iy, vy), vy + vh - 1)
        nx = min(65535, ((x - vx) * 65536 + vw - 1) // vw)
        ny = min(65535, ((y - vy) * 65536 + vh - 1) // vh)
        send_inputs(mouse_input(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, nx, ny))

    def button(self, b, down):
        if b not in BTN_FLAGS:
            return
        fdown, fup, xdata = BTN_FLAGS[b]
        (self.buttons.add if down else self.buttons.discard)(b)
        send_inputs(mouse_input(fdown if down else fup, data=xdata))

    def wheel(self, delta, horizontal):
        send_inputs(mouse_input(MOUSEEVENTF_HWHEEL if horizontal else MOUSEEVENTF_WHEEL, data=delta))

    def release_all(self):
        for vk, (scan, ext) in list(self.keys.items()):
            self.key(vk, scan, True, ext)
        for b in list(self.buttons):
            self.button(b, False)


def local_ips():
    try:
        return {ai[4][0] for ai in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        return set()


class Client:
    def __init__(self, cfg, injector=None, use_ddc=True):
        self.cfg = cfg
        self.master = master_key(cfg["secret"])
        self.inj = injector or Injector(cfg["mouse_speed"])
        self.use_ddc = use_ddc and cfg["monitor_switch"]
        self.connected = threading.Event()
        self._searching_logged = False
        self.enabled = threading.Event()
        self.enabled.set()
        self.chan = None
        self.being_controlled = False
        self.state = "waiting"        # off | waiting | connected | remote
        self.on_status = None
        self.rtts = []
        self.last_rtt = None

    def _update_state(self):
        s = ("off" if not self.enabled.is_set() else "remote" if self.being_controlled
             else "connected" if self.connected.is_set() else "waiting")
        if s != self.state:
            self.state = s
            if self.on_status:
                try:
                    self.on_status(s)
                except Exception as e:
                    log("Lỗi cập nhật trạng thái:", e)

    def set_enabled(self, on):
        if on:
            self.enabled.set()
            log("2 in 1: BẬT")
        else:
            self.enabled.clear()
            ch = self.chan
            if ch:
                ch.close()
            log("2 in 1: TẮT")
        self._update_state()

    def discover(self, extra_targets=()):
        cn = secrets.token_bytes(16)
        expect = discover_tag(self.master, cn)
        targets = {"255.255.255.255", *extra_targets}
        targets |= {ip.rsplit(".", 1)[0] + ".255" for ip in local_ips() if not ip.startswith("127.")}
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.settimeout(0.5)
        try:
            for t in targets:
                try:
                    s.sendto(b"MKVM?" + cn, (t, self.cfg["port"]))
                except OSError:
                    pass
            deadline = time.time() + 1.5
            while time.time() < deadline:
                try:
                    data, addr = s.recvfrom(64)
                except OSError:      # timeout, hoặc Windows báo "cổng không mở" (WSAECONNRESET)
                    continue
                # chỉ tin PC nào chứng minh được là có khóa bí mật
                if data[:5] == b"MKVM!" and hmac.compare_digest(data[5:21], expect):
                    return addr[0]
        finally:
            s.close()
        return None

    def handle(self, msg):
        t = msg[:1]
        if t == b"K":
            vk, scan, fl = struct.unpack(">HHB", msg[1:6])
            self.inj.key(vk, scan, bool(fl & 1), bool(fl & 2))
        elif t == b"M":
            self.inj.move(*struct.unpack(">hh", msg[1:5]))
        elif t == b"B":
            self.inj.button(msg[1], bool(msg[2]))
        elif t == b"W":
            delta, h = struct.unpack(">hB", msg[1:4])
            self.inj.wheel(delta, bool(h))
        elif t == b"T" and len(msg) == 9:
            rtt = (time.perf_counter() - struct.unpack(">d", msg[1:9])[0]) * 1000
            self.last_rtt = rtt
            if self.being_controlled:
                self.rtts.append(rtt)
        elif t == b"E":
            log(">>> PC chuyển sang điều khiển LAPTOP")
            set_title("2 in 1 [LAPTOP] - đang được điều khiển")
            self.being_controlled = True
            self.rtts = []
            self._update_state()
        elif t == b"L":
            self.inj.release_all()
            log("<<< PC lấy lại bàn phím/chuột")
            self._log_latency()
            set_title("2 in 1 [LAPTOP] - đã kết nối")
            self.being_controlled = False
            self._update_state()
        elif t == b"I" and self.use_ddc:
            ddc_switch_async(self.cfg, msg[1])

    def _log_latency(self):
        r = sorted(self.rtts)
        if r:
            slow = sum(1 for x in r if x > 50)
            log(f"    Độ trễ mạng lúc dùng laptop: trung bình {sum(r) / len(r):.1f} ms, "
                f"95% dưới {r[int(len(r) * 0.95) - 1 if len(r) > 1 else 0]:.0f} ms, cao nhất {r[-1]:.0f} ms, "
                f"{slow}/{len(r)} lần > 50 ms")
        self.rtts = []

    def _pinger(self, ch, stop):
        """Gửi ping kèm thời gian; PC trả lại -> đo được độ trễ khứ hồi.
        Đang được điều khiển thì đo dày (5 lần/giây) để bắt được lúc giật."""
        while not stop.wait(0.2 if self.being_controlled else 2):
            try:
                ch.send(b"T" + struct.pack(">d", time.perf_counter()))
            except OSError:
                return

    def connect_once(self, host):
        sock = socket.create_connection((host, self.cfg["port"]), timeout=5)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        try:
            ch = client_handshake(sock, self.master)
        except Exception:
            sock.close()
            raise
        sock.settimeout(8)
        return ch

    def run(self, stop_event=None):
        stop_event = stop_event or threading.Event()
        last_err = None
        while not stop_event.is_set():
            if not self.enabled.wait(0.5):       # đang TẮT -> đứng chờ
                continue
            try:
                host = self.cfg["server_host"]
                if not host:
                    if not self._searching_logged:
                        log("Đang tìm PC trong mạng LAN...")
                        self._searching_logged = True
                    host = self.discover()
                    if not host:
                        continue
                try:
                    ch = self.connect_once(host)
                except InvalidTag:
                    log("SAI KHÓA BÍ MẬT! Hai máy phải dùng cùng khóa trong kvm_config.json.")
                    time.sleep(5)
                    continue
                except (OSError, ConnectionError, struct.error) as e:
                    if str(e) != last_err:
                        log(f"Không kết nối được PC {host}: {e}")
                        last_err = str(e)
                    time.sleep(2)
                    continue
                if not self.enabled.is_set():
                    ch.close()
                    continue
                last_err = None
                self._searching_logged = False
                self.chan = ch
                log(f"Đã kết nối PC {host} (mã hóa AES-256-GCM). Nhấn Scroll Lock trên bàn phím PC để chuyển.")
                set_title("2 in 1 [LAPTOP] - đã kết nối")
                self.connected.set()
                self._update_state()
                stop = threading.Event()
                threading.Thread(target=self._pinger, args=(ch, stop), daemon=True).start()
                try:
                    while not stop_event.is_set():
                        self.handle(ch.recv())
                except (OSError, ConnectionError, InvalidTag, struct.error) as e:
                    log("Mất kết nối PC:", e or type(e).__name__)
                finally:
                    stop.set()
                    self.chan = None
                    ch.close()
                    self.inj.release_all()
                    self.connected.clear()
                    if self.being_controlled:
                        self._log_latency()
                    self.being_controlled = False
                    self._update_state()
                    set_title("2 in 1 [LAPTOP] - mất kết nối")
            except Exception as e:                # không để luồng chết vì lỗi lạ
                log("Lỗi không mong đợi:", repr(e))
                time.sleep(2)

# ───────────────────────────── main ─────────────────────────────

USAGE = """Cách dùng:
  python kvm.py server          chạy trên PC (máy cắm bàn phím/chuột)
  python kvm.py client          chạy trên laptop
  python kvm.py monitors        xem màn hình + input hiện tại (DDC/CI)
  python kvm.py init [khóa]     tạo kvm_config.json (không có khóa thì hỏi / tạo mới)
  python kvm.py key             in khóa bí mật đang dùng"""


def wait_forever():
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass


def main():
    role = sys.argv[1].lower() if len(sys.argv) > 1 else ""
    if role == "monitors":
        cmd_monitors()
        return
    if role == "init":
        load_config(sys.argv[2] if len(sys.argv) > 2 else None)
        return
    if role == "key":
        print(load_config()["secret"])
        return
    if role not in ("server", "client"):
        print(USAGE)
        return
    set_dpi_aware()
    cfg = load_config()
    if role == "server":
        set_title("2 in 1 [PC] - đang điều khiển PC")
        Server(cfg).start()
        log(f"2 in 1 chạy trên PC, cổng {cfg['port']}. Đợi laptop kết nối... (Ctrl+C để thoát)")
        wait_forever()
    else:
        set_title("2 in 1 [LAPTOP]")
        threading.Thread(target=Client(cfg).run, daemon=True).start()
        wait_forever()


if __name__ == "__main__":
    main()
