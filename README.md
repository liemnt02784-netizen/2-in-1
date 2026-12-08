# Mini KVM

Một bộ bàn phím + chuột (cắm vào PC) điều khiển **cả PC và laptop**, dùng chung **một màn hình**
(PC cắm DisplayPort, laptop cắm HDMI).

**Nhấn `Scroll Lock`** trên bàn phím PC để chuyển qua lại. Màn hình tự đổi input theo (qua DDC/CI).

```
[Bàn phím + chuột] → [PC] ──── LAN/WiFi (mã hóa) ────→ [Laptop]
                       │ DisplayPort                       │ HDMI
                       └────────→ [ Màn hình ] ←───────────┘
```

## Bảo mật

- Mọi gói tin mã hóa **AES-256-GCM**, khóa phiên mới cho mỗi lần kết nối.
- **Bắt tay xác thực 2 chiều**: máy không có khóa bí mật không kết nối được, cũng không giả làm PC được.
- Nonce là bộ đếm tăng dần → gói tin bị **bắt rồi phát lại**, bị **sửa**, hay bị đảo thứ tự đều bị loại.
- Khóa bí mật nằm trong `kvm_config.json` — file này **đã bị `.gitignore`**, không bao giờ lên GitHub.
  Hai máy phải nhập **cùng một khóa**.

## Cài đặt

Cần Python 3.10+ trên cả 2 máy.

```powershell
pip install -r requirements.txt
```

### Laptop (máy tạo khóa trước)

```powershell
python kvm.py init        # Enter để tạo khóa mới, ghi lại khóa in ra
run_laptop.bat
```

Quên khóa thì xem lại bằng `python kvm.py key`.

### PC (máy cắm bàn phím, chuột)

```powershell
python kvm.py init        # gõ khóa bí mật của laptop vào
python kvm.py monitors    # kiểm tra màn hình (xem phần DDC bên dưới)
```

Chuột phải `firewall_pc.bat` → **Run as administrator** (mở cổng 24800, chỉ cho máy trong mạng LAN).

```powershell
run_pc.bat
```

Thấy dòng `Laptop ... đã kết nối` là xong. Nhấn **Scroll Lock** để chuyển.

### Tự chạy khi khởi động Windows (tuỳ chọn)

```powershell
autostart.bat server      # trên PC
autostart.bat client      # trên laptop
```

## Cấu hình (`kvm_config.json`)

| Khóa | Mặc định | Ý nghĩa |
|---|---|---|
| `hotkey_vk` | `145` | Phím chuyển máy (145 = Scroll Lock, 19 = Pause) |
| `pc_input` | `15` | Input của PC trên màn hình (15 = DisplayPort-1) |
| `laptop_input` | `17` | Input của laptop (17 = HDMI-1, 18 = HDMI-2) |
| `monitor_switch` | `true` | Tự đổi input màn hình khi chuyển máy |
| `monitor_index` | `-1` | Màn hình nào để đổi input, -1 = tự chọn |
| `mouse_speed` | `1.0` | Tốc độ chuột trên laptop |
| `server_host` | `""` | IP của PC; để trống = laptop tự dò trong LAN |
| `port` | `24800` | Cổng mạng |

## DDC/CI (tự đổi input màn hình)

`python kvm.py monitors` in ra màn hình và input đang dùng, ví dụ trên laptop:

```
[0] ASUS VG259Q5A: input hiện tại = 17 (HDMI-1)
```

Chạy lệnh này trên PC phải thấy `15 (DisplayPort-1)`. Nếu khác thì sửa `pc_input` / `laptop_input` cho khớp.
Nếu không thấy màn hình nào → bật **DDC/CI** trong menu OSD của màn hình. Nếu vẫn không được, đặt
`"monitor_switch": false` và bấm nút đổi input trên màn hình bằng tay.

## Giới hạn

- Hai máy phải cùng mạng (cùng WiFi/router, hoặc cắm dây LAN thẳng).
- Màn hình đăng nhập Windows và hộp thoại UAC trên laptop **không** nhận phím giả lập (Windows chặn).
  Cửa sổ chạy quyền admin trên laptop (Task Manager...) cũng vậy, trừ khi chạy client bằng *Run as administrator*.
- `Ctrl+Alt+Del` và `Win+L` luôn tác động lên PC.

## Test

```powershell
python test_kvm.py
```
