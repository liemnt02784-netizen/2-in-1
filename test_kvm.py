"""Test mạng + mã hóa + logic chuyển máy, không đụng tới bàn phím/chuột/màn hình thật.
Chạy:  python test_kvm.py
"""
import socket
import threading
import time

import kvm
from cryptography.exceptions import InvalidTag

PORT = 24899
CFG = {**kvm.DEFAULTS, "secret": kvm.new_secret(), "port": PORT, "server_host": "127.0.0.1",
       "monitor_switch": False}


class FakeInjector:
    def __init__(self):
        self.events = []
        self.released = 0

    def key(self, vk, scan, up, ext): self.events.append(("key", vk, up, ext))
    def move(self, dx, dy): self.events.append(("move", dx, dy))
    def button(self, b, down): self.events.append(("btn", b, down))
    def wheel(self, d, h): self.events.append(("wheel", d, h))
    def release_all(self): self.released += 1


def key(vk, flags=0):
    k = kvm.KBDLLHOOKSTRUCT()
    k.vkCode, k.scanCode, k.flags = vk, 0x1E, flags
    return k


def mouse(dx, dy, data=0):
    m = kvm.MSLLHOOKSTRUCT()
    cx, cy = kvm.cursor_pos()
    m.pt.x, m.pt.y, m.mouseData = cx + dx, cy + dy, data
    return m


def wait(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def check(name, ok):
    print(("  OK   " if ok else "  FAIL ") + name)
    if not ok:
        raise SystemExit(1)


def main():
    print("Khởi động server + client trên 127.0.0.1 ...")
    srv = kvm.Server(CFG, bind_host="127.0.0.1", use_hooks=False, use_ddc=False)
    srv.start()
    time.sleep(0.2)

    # 1. tự dò server (discovery có xác thực HMAC)
    inj = FakeInjector()
    cli = kvm.Client(CFG, injector=inj, use_ddc=False)
    check("discovery tìm thấy PC", cli.discover(extra_targets=["127.0.0.1"]) == "127.0.0.1")
    bad = kvm.Client({**CFG, "secret": kvm.new_secret()}, injector=FakeInjector())
    check("discovery bỏ qua PC sai khóa", bad.discover(extra_targets=["127.0.0.1"]) is None)

    # 2. kết nối có bắt tay
    stop = threading.Event()
    threading.Thread(target=cli.run, args=(stop,), daemon=True).start()
    check("client kết nối được", wait(lambda: srv.chan is not None and cli.connected.is_set()))

    # 3. client sai khóa bị từ chối, kết nối cũ không bị ảnh hưởng
    good_chan = srv.chan
    try:
        bad.connect_once("127.0.0.1")
        rejected = False
    except (InvalidTag, OSError, ConnectionError):
        rejected = True
    check("client sai khóa bị từ chối", rejected)
    time.sleep(0.2)
    check("kết nối đúng vẫn giữ nguyên", srv.chan is good_chan)

    # 4. chưa chuyển: phím ở lại PC
    check("phím thường ở chế độ PC không bị nuốt", srv.on_key(kvm.WM_KEYDOWN, key(0x41)) is False)
    srv.on_key(kvm.WM_KEYUP, key(0x41))

    # 5. Scroll Lock -> chuyển sang laptop
    check("Scroll Lock bị nuốt", srv.on_key(kvm.WM_KEYDOWN, key(0x91)) is True)
    srv.on_key(kvm.WM_KEYUP, key(0x91))
    check("đã chuyển sang LAPTOP", wait(lambda: srv.remote))

    # giữ Shift ở chế độ laptop
    check("phím bị nuốt ở chế độ laptop", srv.on_key(kvm.WM_KEYDOWN, key(0xA0)) is True)
    srv.on_key(kvm.WM_KEYDOWN, key(0x42))
    srv.on_key(kvm.WM_KEYUP, key(0x42))
    srv.on_key(kvm.WM_KEYDOWN, key(0x25, kvm.LLKHF_EXTENDED))   # mũi tên trái (extended)
    srv.on_key(kvm.WM_KEYUP, key(0x25, kvm.LLKHF_EXTENDED))
    check("chuột bị nuốt", srv.on_mouse(kvm.WM_MOUSEMOVE, mouse(5, -3)) is True)
    srv.on_mouse(kvm.WM_MOUSEMOVE, mouse(2, 1))
    srv.on_mouse(0x201, mouse(0, 0))
    srv.on_mouse(0x202, mouse(0, 0))
    srv.on_mouse(kvm.WM_MOUSEWHEEL, mouse(0, 0, data=(-120 & 0xFFFF) << 16))
    check("phím injected (do tool giả lập) không bị bắt lại",
          srv.on_key(kvm.WM_KEYDOWN, key(0x43, kvm.LLKHF_INJECTED)) is False)

    def got(ev):
        return ev in inj.events
    check("laptop nhận phím B", wait(lambda: got(("key", 0x42, False, False)) and got(("key", 0x42, True, False))))
    check("laptop nhận phím mũi tên (extended)", wait(lambda: got(("key", 0x25, False, True))))
    moves = [e for e in inj.events if e[0] == "move"]
    check("laptop nhận di chuột (tổng 7,-2)", wait(lambda: sum(e[1] for e in inj.events if e[0] == "move") == 7
                                                     and sum(e[2] for e in inj.events if e[0] == "move") == -2))
    check("laptop nhận click trái", wait(lambda: got(("btn", 0, True)) and got(("btn", 0, False))))
    check("laptop nhận cuộn chuột", wait(lambda: got(("wheel", -120, False))))
    check("không nhận phím injected", not got(("key", 0x43, False, False)))

    # 6. quay về PC trong lúc vẫn giữ Shift -> nhả Shift phải đi sang laptop
    srv.on_key(kvm.WM_KEYDOWN, key(0x91))
    srv.on_key(kvm.WM_KEYUP, key(0x91))
    check("đã quay về PC", wait(lambda: not srv.remote))
    check("laptop được báo nhả hết phím", wait(lambda: inj.released >= 1))
    check("nhả Shift được gửi sang laptop (không kẹt phím)", srv.on_key(kvm.WM_KEYUP, key(0xA0)) is True)
    check("laptop nhận nhả Shift", wait(lambda: got(("key", 0xA0, True, False))))
    check("chuột về lại PC", srv.on_mouse(kvm.WM_MOUSEMOVE, mouse(1, 1)) is False)

    # 7. bảo mật kênh: gói phát lại / bị sửa bị loại
    a, b = socket.socketpair()
    key32 = b"k" * 32
    tx = kvm.Channel(a, key32, is_server=True)
    rx = kvm.Channel(b, key32, is_server=False)
    tx.send(b"Khello")
    raw = b.recv(1000)                         # kẻ gian bắt được gói
    check("gói tin trên mạng không lộ nội dung", b"hello" not in raw)
    rx.sock = _Replay(raw)
    check("giải mã gói gốc OK", rx.recv() == b"Khello")
    rx.sock = _Replay(raw)                     # phát lại y chang
    try:
        rx.recv()
        replay_ok = False
    except InvalidTag:
        replay_ok = True
    check("gói phát lại bị loại", replay_ok)
    tampered = bytearray(raw)
    tampered[-1] ^= 1
    rx2 = kvm.Channel(_Replay(bytes(tampered)), key32, is_server=False)
    try:
        rx2.recv()
        tamper_ok = False
    except InvalidTag:
        tamper_ok = True
    check("gói bị sửa bị loại", tamper_ok)

    # 8. mất kết nối khi đang ở laptop -> tự về PC
    srv.on_key(kvm.WM_KEYDOWN, key(0x91))
    srv.on_key(kvm.WM_KEYUP, key(0x91))
    wait(lambda: srv.remote)
    stop.set()
    cli_chan = srv.chan
    srv._drop(cli_chan)
    check("mất kết nối -> tự quay về PC", wait(lambda: not srv.remote))

    # 9. bật / tắt (nút trên app khay hệ thống)
    states = []
    srv.on_status = states.append
    inj2 = FakeInjector()
    cli2 = kvm.Client(CFG, injector=inj2, use_ddc=False)
    cstates = []
    cli2.on_status = cstates.append
    threading.Thread(target=cli2.run, daemon=True).start()
    check("client mới kết nối, trạng thái 'connected'",
          wait(lambda: srv.state == "connected" and cli2.state == "connected"))

    srv.set_enabled(False)
    check("TẮT ở PC -> trạng thái 'off'", wait(lambda: srv.state == "off"))
    check("TẮT ở PC -> laptop bị ngắt", wait(lambda: cli2.state == "waiting"))
    srv.on_key(kvm.WM_KEYDOWN, key(0x91))
    srv.on_key(kvm.WM_KEYUP, key(0x91))
    time.sleep(0.3)
    check("đang TẮT thì Scroll Lock không chuyển máy", not srv.remote)
    time.sleep(2.5)
    check("đang TẮT thì laptop không kết nối lại được", srv.chan is None and srv.state == "off")
    srv.set_enabled(True)
    check("BẬT lại ở PC -> laptop tự kết nối lại", wait(lambda: srv.state == "connected", timeout=6))

    cli2.set_enabled(False)
    check("TẮT ở laptop -> laptop 'off'", cli2.state == "off")
    check("TẮT ở laptop -> PC về 'waiting'", wait(lambda: srv.state == "waiting"))
    time.sleep(1)
    check("đang TẮT thì laptop không tự kết nối", srv.state == "waiting")
    cli2.set_enabled(True)
    check("BẬT lại ở laptop -> kết nối lại", wait(lambda: srv.state == "connected" and cli2.state == "connected",
                                                    timeout=6))

    srv.on_key(kvm.WM_KEYDOWN, key(0x91))
    srv.on_key(kvm.WM_KEYUP, key(0x91))
    check("trạng thái 'remote' ở cả 2 bên", wait(lambda: srv.state == "remote" and cli2.state == "remote"))
    srv.set_enabled(False)
    check("TẮT khi đang dùng laptop -> về PC, laptop nhả phím",
          wait(lambda: srv.state == "off" and not srv.remote and inj2.released >= 1))
    check("callback trạng thái được gọi", "off" in states and "remote" in cstates)

    # 10. giới hạn gói di chuột + đo độ trễ
    srv.set_enabled(True)
    check("bật lại để test chuột", wait(lambda: srv.state == "connected", timeout=6))
    srv.on_key(kvm.WM_KEYDOWN, key(0x91))
    srv.on_key(kvm.WM_KEYUP, key(0x91))
    check("chuyển sang laptop", wait(lambda: srv.state == "remote" and cli2.state == "remote"))
    inj2.events.clear()
    t0 = time.perf_counter()
    for _ in range(500):                          # giả lập chuột 1000Hz trong 0.5 giây
        srv.on_mouse(kvm.WM_MOUSEMOVE, mouse(1, 0))
        time.sleep(0.001)
    elapsed = time.perf_counter() - t0
    check("không mất quãng đường chuột (500px)",
          wait(lambda: sum(e[1] for e in inj2.events if e[0] == "move") == 500))
    n_moves = sum(1 for e in inj2.events if e[0] == "move")
    print(f"       500 sự kiện chuột trong {elapsed:.2f}s -> gửi {n_moves} gói")
    check("số gói di chuột ≤ 250/giây", n_moves <= elapsed / kvm.MOVE_INTERVAL + 5)
    check("đo được độ trễ khứ hồi", wait(lambda: cli2.last_rtt is not None and len(cli2.rtts) > 0, timeout=3))
    print(f"       độ trễ localhost: {cli2.last_rtt:.2f} ms")

    print("\nTẤT CẢ TEST ĐỀU QUA.")


class _Replay:
    def __init__(self, data): self.data = data
    def recv(self, n):
        out, self.data = self.data[:n], self.data[n:]
        return out


if __name__ == "__main__":
    main()
