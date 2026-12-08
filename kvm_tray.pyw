"""
Mini KVM - app ở khay hệ thống (góc phải dưới, cạnh đồng hồ).

  pythonw kvm_tray.pyw server             PC
  pythonw kvm_tray.pyw client             laptop
  python  kvm_tray.pyw --install server   cài: tự chạy khi mở máy + shortcut Desktop, rồi mở app

Click trái vào biểu tượng bàn phím = BẬT / TẮT.  Click phải = menu.
Màu biểu tượng:  xám = tắt · vàng = đang chờ kết nối · xanh lá = đã kết nối · xanh dương = đang dùng laptop
"""
import ctypes
import os
import subprocess
import sys
import threading
import time
import winreg

import kvm

try:
    import pystray
    from PIL import Image, ImageDraw
except ImportError:
    ctypes.windll.user32.MessageBoxW(None, "Thiếu thư viện. Chạy:  pip install -r requirements.txt",
                                     "Mini KVM", 0x10)
    sys.exit(1)

SCRIPT = os.path.abspath(__file__)
ICO_PATH = os.path.join(kvm.APP_DIR, "mini-kvm.ico")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "MiniKVM"
OLD_STARTUP_BAT = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup\mini-kvm.bat")

COLORS = {"off": (150, 150, 150), "waiting": (235, 170, 30), "connected": (40, 165, 85), "remote": (45, 115, 230)}
LABELS = {
    "server": {"off": "Đang TẮT (bàn phím chỉ dùng cho PC)", "waiting": "Đang chờ laptop kết nối...",
               "connected": "Laptop đã kết nối · Scroll Lock để chuyển", "remote": "Đang điều khiển LAPTOP"},
    "client": {"off": "Đang TẮT", "waiting": "Đang tìm PC...",
               "connected": "Đã kết nối PC · chờ Scroll Lock", "remote": "PC đang điều khiển laptop này"},
}


def message_box(text, icon=0x40):
    ctypes.windll.user32.MessageBoxW(None, text, "Mini KVM", icon)


def pythonw():
    cand = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return cand if os.path.exists(cand) else sys.executable


def make_icon(color):
    """Biểu tượng bàn phím nhỏ, màu theo trạng thái."""
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((1, 12, 63, 54), radius=9, fill=color)
    for y in (19, 29):
        for i in range(5):
            x = 8 + i * 10
            d.rectangle((x, y, x + 7, y + 6), fill="white")
    d.rectangle((16, 40, 48, 46), fill="white")
    return img

# ───────────── tự khởi động cùng Windows (registry HKCU\...\Run) ─────────────


def autostart_command(role):
    return f'"{pythonw()}" "{SCRIPT}" {role}'


def autostart_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_NAME)
            return True
    except OSError:
        return False


def set_autostart(role, on):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, autostart_command(role))
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except OSError:
                pass
    # bản cũ dùng file .bat trong thư mục Startup -> xoá để không chạy 2 lần
    if os.path.exists(OLD_STARTUP_BAT):
        os.remove(OLD_STARTUP_BAT)


def install(role):
    make_icon(COLORS["connected"]).save(ICO_PATH, sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
    set_autostart(role, True)
    print("  [x] Tự chạy khi mở máy")
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut("
          "[Environment]::GetFolderPath('Desktop')+'\\Mini KVM.lnk');"
          f"$s.TargetPath='{pythonw()}';"
          f"$s.Arguments='\"{SCRIPT}\" {role}';"
          f"$s.WorkingDirectory='{kvm.APP_DIR}';"
          f"$s.IconLocation='{ICO_PATH}';"
          "$s.Description='Mini KVM - 1 bàn phím chuột cho PC + laptop';$s.Save()")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True)
    print("  [x] Shortcut 'Mini KVM' ngoài Desktop" if r.returncode == 0 else f"  [ ] Không tạo được shortcut: {r.stderr}")
    subprocess.Popen([pythonw(), SCRIPT, role], cwd=kvm.APP_DIR,
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    print("  [x] Đã mở app (biểu tượng bàn phím ở góc phải dưới, cạnh đồng hồ)")

# ───────────────────────────── app ─────────────────────────────


def main():
    args = [a.lower() for a in sys.argv[1:]]
    role = next((a for a in args if a in ("server", "client")), None)
    if not role:
        message_box("Cách chạy:  kvm_tray.pyw server  (PC)   hoặc   kvm_tray.pyw client  (laptop)", 0x10)
        return
    if "--install" in args:
        install(role)
        return

    # chỉ cho chạy 1 bản
    kvm.kernel32.CreateMutexW.restype = ctypes.c_void_p
    global _mutex
    _mutex = kvm.kernel32.CreateMutexW(None, False, "Local\\MiniKVM-tray")
    if ctypes.get_last_error() == 183:   # ERROR_ALREADY_EXISTS
        message_box("Mini KVM đang chạy rồi.\nXem biểu tượng bàn phím ở góc phải dưới (có thể nằm trong mũi tên ^).")
        return

    kvm.LOG_FILE = os.path.join(kvm.APP_DIR, "kvm.log")
    try:
        if os.path.getsize(kvm.LOG_FILE) > 1_000_000:
            os.remove(kvm.LOG_FILE)
    except OSError:
        pass
    if not os.path.exists(kvm.CONFIG_PATH):
        message_box("Chưa có khóa bí mật.\nMở terminal trong thư mục mini-kvm và chạy:  python kvm.py init", 0x10)
        return

    kvm.set_dpi_aware()
    cfg = kvm.load_config()
    labels = LABELS[role]
    icons = {s: make_icon(c) for s, c in COLORS.items()}
    who = "PC" if role == "server" else "Laptop"

    if role == "server":
        engine = kvm.Server(cfg)
        try:
            engine.start()
        except OSError as e:
            message_box(f"Không mở được cổng {cfg['port']} ({e}).\n"
                        "Có thể Mini KVM đang chạy trong một cửa sổ terminal khác, hãy tắt nó trước.", 0x10)
            return
    else:
        engine = kvm.Client(cfg)
        threading.Thread(target=engine.run, daemon=True).start()

    icon = pystray.Icon("MiniKVM", icons[engine.state], f"Mini KVM ({who}): {labels[engine.state]}")
    last = {"state": engine.state}

    def on_status(state):
        icon.icon = icons[state]
        icon.title = f"Mini KVM ({who}): {labels[state]}"
        icon.update_menu()
        prev, last["state"] = last["state"], state
        if prev == "waiting" and state == "connected":
            icon.notify("Đã kết nối " + ("laptop" if role == "server" else "PC") + ". Nhấn Scroll Lock để chuyển máy.",
                        "Mini KVM")
        elif prev in ("connected", "remote") and state == "waiting":
            icon.notify("Mất kết nối " + ("laptop" if role == "server" else "PC") + ", đang tự kết nối lại...",
                        "Mini KVM")

    engine.on_status = on_status

    def toggle_enabled():
        engine.set_enabled(engine.state == "off")

    def quit_app(ic):
        engine.set_enabled(False)
        time.sleep(0.3)
        ic.stop()

    items = [
        pystray.MenuItem(lambda item: labels[engine.state], None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Bật", toggle_enabled, checked=lambda item: engine.state != "off", default=True),
    ]
    if role == "server":
        items.append(pystray.MenuItem("Chuyển máy (Scroll Lock)", lambda: engine.actions.put("toggle"),
                                      enabled=lambda item: engine.state in ("connected", "remote")))
    items += [
        pystray.MenuItem("Tự chạy khi mở máy", lambda: set_autostart(role, not autostart_enabled()),
                         checked=lambda item: autostart_enabled()),
        pystray.MenuItem("Xem log", lambda: os.startfile(kvm.LOG_FILE) if os.path.exists(kvm.LOG_FILE) else None),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Thoát", quit_app),
    ]
    icon.menu = pystray.Menu(*items)
    log_start = f"Mini KVM ({who}) khởi động"
    kvm.log(log_start)
    icon.run()
    os._exit(0)


_mutex = None

if __name__ == "__main__":
    main()
