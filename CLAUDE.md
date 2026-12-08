# Hướng dẫn cho AI: cài 2 in 1 trên PC

Người dùng có 1 bàn phím + chuột USB cắm vào **PC**, 1 **laptop**, và 1 màn hình chung
(ASUS VG259Q5A: PC cắm **DisplayPort**, laptop cắm **HDMI-1**). Tool này cho bàn phím/chuột
của PC điều khiển laptop qua mạng LAN (mã hóa AES-256-GCM), chuyển bằng phím **Scroll Lock**,
và tự đổi input màn hình qua DDC/CI.

- **PC = server**, **laptop = client**. Có 2 cách chạy:
  - **App khay hệ thống** (`kvm_tray.pyw`, cách dùng chính): chạy ngầm bằng `pythonw`, tự chạy khi mở máy,
    click biểu tượng bàn phím để bật/tắt. Log ghi vào `kvm.log`.
  - **Bản terminal** (`python kvm.py server|client`): để gỡ lỗi. Không chạy cùng lúc với app khay hệ thống.
- Laptop đã cài xong app khay hệ thống (tự chạy khi mở máy) và đã có `kvm_config.json` chứa khóa bí mật.
- Đã kiểm tra trên laptop: màn hình trả lời DDC, laptop ở input `17` (HDMI-1); `test_kvm.py` qua hết;
  đã kết nối thật với PC (192.168.1.175) và chuyển máy bằng Scroll Lock được.
- Người dùng nói tiếng Việt, hãy trả lời tiếng Việt, ngắn gọn, mỗi bước nói rõ "bước này để làm gì".

Repo GitHub: https://github.com/liemnt02784-netizen/2-in-1 (tên cũ `mini-kvm`, GitHub tự chuyển hướng;
nếu `git remote -v` còn tên cũ thì chạy `git remote set-url origin https://github.com/liemnt02784-netizen/2-in-1.git`).

## Nếu PC đã cài bản terminal trước đó (cập nhật lên app khay hệ thống)

1. Dừng `python kvm.py server` đang chạy (Ctrl+C trong cửa sổ của nó, hoặc dừng tiến trình python đó).
   Nếu trước đó đã chạy `autostart.bat server` thì không cần làm gì, `cai_dat.bat` sẽ tự xoá file cũ.
2. `git pull`
3. `cai_dat.bat server` — `kvm_config.json` đã có nên sẽ không hỏi lại khóa.
4. Kiểm tra: `kvm.log` có dòng `Laptop ... đã kết nối`; biểu tượng bàn phím ở khay hệ thống màu xanh lá.

## Cài mới từ đầu trên PC (theo thứ tự)

1. **Xác nhận đây là PC** (máy cắm bàn phím/chuột, nối màn hình bằng DisplayPort). Nếu đây là laptop thì dừng và hỏi.
2. **Python ≥ 3.10**: `python --version`. Chưa có thì hỏi người dùng trước khi cài (`winget install Python.Python.3.12`).
3. **Chạy test**: `python -m pip install -r requirements.txt` rồi `python test_kvm.py` → `TẤT CẢ TEST ĐỀU QUA`.
   Test chỉ dùng 127.0.0.1, không đụng bàn phím/chuột thật.
4. **Khóa bí mật**: người dùng xem khóa trên laptop bằng `python kvm.py key`.
   - Bảo người dùng **tự gõ** `python kvm.py init` trong terminal rồi nhập khóa (đừng bảo họ dán khóa vào chat).
   - **Không bao giờ commit `kvm_config.json`** (đã có trong `.gitignore`).
   - Không chạy `init` khi chưa có khóa từ laptop: nó sẽ tạo khóa mới, không khớp với laptop.
5. **Kiểm tra màn hình**: `python kvm.py monitors`. Kỳ vọng thấy ASUS VG259Q5A với input `15 (DisplayPort-1)`.
   - Số khác 15 → sửa `pc_input` trong `kvm_config.json`.
   - Không thấy màn hình nào → bảo người dùng bật **DDC/CI** trong menu OSD của màn hình.
   - Nhiều màn hình hỗ trợ DDC → đặt `monitor_index` thành số thứ tự của ASUS.
6. **Tường lửa**: bảo người dùng chuột phải `firewall_pc.bat` → *Run as administrator*. Không tự tắt tường lửa.
7. **Cài app**: `cai_dat.bat server` (hoặc `python kvm_tray.pyw --install server`): bật tự chạy khi mở máy
   (registry `HKCU\...\Run\2in1`), tạo shortcut Desktop, mở app.
8. **Thử**: nhấn Scroll Lock → màn hình chuyển sang HDMI, bàn phím/chuột điều khiển laptop. Nhấn lại → về PC.

## Xử lý sự cố

| Hiện tượng | Cách xử lý |
|---|---|
| Biểu tượng vàng mãi (chờ kết nối) | Hai máy khác mạng, hoặc tường lửa PC chặn → `firewall_pc.bat` bằng admin; hoặc đặt `server_host` = IP của PC trong config **của laptop**. |
| App báo "Không mở được cổng 24800" | Đang có bản `kvm.py server` chạy trong terminal → tắt nó. |
| `kvm.log` trên PC: `Từ chối kết nối ... sai khóa` | Khóa 2 máy khác nhau → xoá `kvm_config.json` trên PC, chạy lại `init` với khóa của laptop. |
| Nhấn Scroll Lock kêu "bíp" trầm, không chuyển | Laptop chưa kết nối, hoặc app đang TẮT (biểu tượng xám). |
| Bàn phím chuyển nhưng màn hình không đổi | DDC chưa bật / sai số input → xem bước 5. Hoặc `monitor_switch: false` và bấm nút màn hình bằng tay. |
| Đang dùng laptop thì tự nhảy về PC, log laptop ghi `Mất kết nối PC: timed out` | Đã thấy vài lần khi PC chạy bản terminal. Gửi `kvm.log` của **cả hai** máy cho người dùng xem lúc đó PC ghi gì. |
| Chuột quá nhanh/chậm trên laptop | Chỉnh `mouse_speed` trong config của laptop, rồi Thoát + mở lại app. |

## Cấu trúc code

- `kvm.py`
  - `Channel`, `client_handshake`, `server_handshake`: kênh TCP mã hóa AES-GCM, nonce bộ đếm, bắt tay 2 chiều.
  - `Server`: hook bàn phím/chuột cấp thấp (`SetWindowsHookEx` LL), nuốt sự kiện khi đang ở laptop, gửi đi;
    tự về PC khi mất kết nối; `set_enabled()` gỡ/cài lại hook; `state` + `on_status` cho app khay.
  - `Client` + `Injector`: nhận sự kiện, giả lập bằng `SendInput` (chuột dùng tọa độ tuyệt đối).
  - `ddc_*`: đổi input màn hình bằng VCP 0x60 qua `dxva2.dll`.
- `kvm_tray.pyw`: app khay hệ thống (pystray), tự chạy qua registry, chỉ cho chạy 1 bản (mutex).
- Phụ thuộc: `cryptography`, `pystray`, `pillow`; phần Windows dùng `ctypes`.
