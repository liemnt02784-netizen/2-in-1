# Hướng dẫn cho AI: cài Mini KVM trên PC

Người dùng có 1 bàn phím + chuột USB cắm vào **PC**, 1 **laptop**, và 1 màn hình chung
(ASUS VG259Q5A: PC cắm **DisplayPort**, laptop cắm **HDMI-1**). Tool này (`kvm.py`) cho bàn phím/chuột
của PC điều khiển laptop qua mạng LAN (mã hóa AES-256-GCM), chuyển bằng phím **Scroll Lock**,
và tự đổi input màn hình qua DDC/CI.

- **PC = server** (`python kvm.py server`), **laptop = client** (`python kvm.py client`).
- Laptop đã được cài sẵn và đã có `kvm_config.json` chứa khóa bí mật.
- Trên laptop đã kiểm tra: màn hình trả lời DDC, laptop ở input `17` (HDMI-1); test `test_kvm.py` qua hết.
- Người dùng nói tiếng Việt, hãy trả lời tiếng Việt, giải thích ngắn gọn từng bước "bước này để làm gì".

## Việc cần làm trên PC (theo thứ tự)

1. **Xác nhận đây là PC** (máy cắm bàn phím/chuột, nối màn hình bằng DisplayPort). Nếu đây lại là laptop
   thì dừng và hỏi người dùng.
2. **Python ≥ 3.10**: kiểm tra `python --version` (hoặc `py --version`). Chưa có thì hỏi người dùng
   trước khi cài (ví dụ `winget install Python.Python.3.12`).
3. **Cài thư viện**: `python -m pip install -r requirements.txt` (chỉ cần `cryptography`).
4. **Chạy test**: `python test_kvm.py` → phải thấy `TẤT CẢ TEST ĐỀU QUA`.
   Test chỉ dùng 127.0.0.1, không đụng bàn phím/chuột thật.
5. **Khóa bí mật**: người dùng xem khóa trên laptop bằng `python kvm.py key`.
   - Bảo người dùng **tự gõ** `python kvm.py init` trong terminal rồi nhập khóa
     (đừng yêu cầu họ dán khóa vào chat).
   - **Không bao giờ commit `kvm_config.json`** (đã có trong `.gitignore`).
   - Không chạy `init` khi chưa có khóa từ laptop: nó sẽ tạo khóa mới, không khớp với laptop.
6. **Kiểm tra màn hình**: `python kvm.py monitors`. Kỳ vọng thấy ASUS VG259Q5A với input `15 (DisplayPort-1)`.
   - Số khác 15 → sửa `pc_input` trong `kvm_config.json` thành số đó.
   - Không thấy màn hình nào → bảo người dùng bật **DDC/CI** trong menu OSD (nút trên màn hình).
   - Có nhiều màn hình hỗ trợ DDC → đặt `monitor_index` thành số thứ tự của ASUS.
7. **Tường lửa**: bảo người dùng chuột phải `firewall_pc.bat` → *Run as administrator*
   (mở TCP+UDP 24800 chỉ cho mạng LAN). Không tự tắt tường lửa.
8. **Chạy**: `run_pc.bat` (hoặc `python kvm.py server`) — đây là tiến trình chạy mãi, chạy nền.
   Bên laptop chạy `run_laptop.bat`. Log PC phải hiện `Laptop <ip> đã kết nối`.
9. **Thử**: nhấn Scroll Lock → màn hình chuyển sang HDMI, bàn phím/chuột điều khiển laptop.
   Nhấn lại → về PC.
10. (Tuỳ chọn) Tự chạy khi khởi động: `autostart.bat server`.

## Xử lý sự cố

| Hiện tượng | Cách xử lý |
|---|---|
| Laptop báo `Đang tìm PC...` mãi | Hai máy khác mạng, hoặc tường lửa PC chặn → chạy `firewall_pc.bat` bằng admin; hoặc đặt `server_host` = IP của PC trong config **của laptop** (`ipconfig` trên PC để xem IP). |
| PC log `Từ chối kết nối ... sai khóa` | Khóa 2 máy khác nhau → xoá `kvm_config.json` trên PC, chạy lại `init` với khóa của laptop. |
| Nhấn Scroll Lock kêu "bíp" trầm, không chuyển | Laptop chưa kết nối. |
| Bàn phím chuyển nhưng màn hình không đổi | DDC chưa bật / sai số input → xem bước 6. Có thể đặt `monitor_switch: false` và bấm nút màn hình bằng tay. |
| Chuyển về PC nhưng màn hình vẫn ở laptop | Laptop cũng gửi lệnh đổi về; nếu vẫn không được, kiểm tra `pc_input` trên **cả hai** config. |
| Chuột quá nhanh/chậm trên laptop | Chỉnh `mouse_speed` trong config của laptop. |

## Cấu trúc code (`kvm.py`)

- `Channel`, `client_handshake`, `server_handshake`: kênh TCP mã hóa AES-GCM, nonce bộ đếm, bắt tay 2 chiều.
- `Server`: hook bàn phím/chuột cấp thấp (`SetWindowsHookEx` LL), nuốt sự kiện khi đang ở laptop, gửi đi;
  tự về PC khi mất kết nối. Discovery UDP trả lời có HMAC.
- `Client` + `Injector`: nhận sự kiện, giả lập bằng `SendInput` (chuột dùng tọa độ tuyệt đối).
- `ddc_*`: đổi input màn hình bằng VCP 0x60 qua `dxva2.dll`.
- Chỉ phụ thuộc `cryptography`; phần Windows dùng `ctypes`.
