# ⚡ TOOL AUTO CODE LIVE CF - GOPLAY (NO API)

Dự án tự động phát hiện GiftCode từ YouTube Live Stream và gửi API nhập trực tiếp vào hệ thống CF GoPLAY.

## 🌟 Các Tính Năng Nổi Bật

1. **Auto Detection (Nhận diện tự động)**:
   - Theo dõi YouTube Live Stream Chat theo thời gian thực (Real-time).
   - Tự động nhận diện chuỗi Giftcode dựa trên Regex Pattern tùy biến.

2. **Auto Redeem Direct API (Tự động nhập ngầm)**:
   - Nhập giftcode ngầm qua API của GoPLAY chỉ trong 0.1 - 0.5s.
   - Bỏ qua thao tác Copy Clipboard rườm rà.
   - Cơ chế xử lý 1 luồng chuẩn mực, chống gửi trùng lặp request hoặc lặp log.

3. **Cloudflare Turnstile Auto-Bypass**:
   - Tự động lưu Chrome User Profile để tích lũy Trust Score với Cloudflare.
   - Tự động phát hiện iFrame Cloudflare Turnstile Captcha và tick ô xác minh chính xác, tuyệt đối không bị dính lầm vào các checkbox khác trên trang web.

4. **Giao Diện Hiện Đại & Nhỏ Gọn (Dark Mode Compact UI)**:
   - Thiết kế chuẩn Catppuccin Macchiato Dark Theme nịnh mắt.
   - Co giãn linh hoạt (Responsive Grid), kích thước tối ưu `860x640` dễ dàng treo song song bên cạnh tab duyệt web.

---

## 📁 Cấu Trúc Dự Án Tinh Gọn (`Clean_Project`)

```
Clean_Project/
├── codecfnoAPI.py           # Mã nguồn Python chính (Đã tối ưu & làm sạch)
├── icon.ico                 # Icon ứng dụng
├── README.md                # Tài liệu hướng dẫn sử dụng
├── build.bat                # Script đóng gói tự động thành file .exe
└── patterns/
    └── active_pattern.json  # File cấu hình Pattern mặc định
```

---

## 🚀 Hướng Dẫn Chạy Dự Án

### 1. Cài đặt thư viện phụ thuộc:
```bash
pip install pyperclip pytchat selenium requests undetected-chromedriver
```

### 2. Khởi chạy ứng dụng:
```bash
python codecfnoAPI.py
```

### 3. Đóng gói thành file `.exe` (PyInstaller):
Chạy file `build.bat` hoặc gõ lệnh:
```bash
pyinstaller --name "Tool_Code_Live_CF" --icon="icon.ico" --noconsole --onefile codecfnoAPI.py
```
File thực thi sau khi đóng gói sẽ nằm trong thư mục `dist/Tool_Code_Live_CF.exe`.
