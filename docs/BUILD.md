# Hướng Dẫn Cài Đặt Môi Trường, Kiểm Thử & Đóng Gói (Windows)

Tài liệu này hướng dẫn chi tiết cách thiết lập môi trường phát triển, chạy kiểm thử và đóng gói ứng dụng **Tool Auto Code Live CF - GoPLAY v2.0.0** thành file thực thi độc lập duy nhất (`.exe`) trên hệ điều hành Windows.

---

## 1. Yêu Cầu Hệ Thống & Môi Trường

- **Hệ điều hành**: Microsoft Windows 10 hoặc Windows 11 (bản 64-bit bắt buộc).
- **Python**: Phiên bản `Python 3.10` trở lên (Khuyến nghị `Python 3.11` hoặc `3.12` 64-bit).
- **Quyền hạn**: Quyền người dùng thông thường (Standard User), **không bắt buộc quyền Administrator**.
- **Kết nối mạng**: Cần kết nối Internet trong lần đầu khởi chạy để tự động tải các runtime (FFmpeg, Tesseract) và kiểm tra bản quyền.

---

## 2. Thiết Lập Môi Trường Phát Triển

### Bước 1: Khởi tạo Virtual Environment (Khuyến nghị)
Mở PowerShell hoặc Command Prompt tại thư mục gốc dự án:
```powershell
python -m venv .venv
.venv\Scripts\activate
```

### Bước 2: Cài đặt các thư viện phụ thuộc
Nâng cấp `pip` và cài đặt danh sách thư viện từ file `requirements.txt` và `requirements-dev.txt`:
```powershell
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
```

> [!NOTE]
> File `requirements-dev.txt` đã bao gồm `-r requirements.txt` kèm theo các công cụ kiểm thử `pytest` và công cụ đóng gói `pyinstaller`.

---

## 3. Quản Lý Runtime Tự Động Trong LocalAppData

Ứng dụng **Tool Auto Code Live CF v2.0.0** áp dụng mô hình phân tách runtime:
- **File thực thi `.exe`**: Chỉ đóng gói mã nguồn Python và giao diện Tkinter (~25MB - 35MB).
- **Tesseract OCR & FFmpeg**: Tuyệt đối không nhúng cứng vào file EXE. Thay vào đó, hệ thống sẽ tự động phát hiện hoặc tải bản chính thức từ GitHub và lưu trữ tại thư mục cấp người dùng:
  ```
  %LOCALAPPDATA%\ToolAutoCodeLiveCF\runtime\
  ├── ffmpeg\
  │   └── ffmpeg.exe
  └── tesseract\
      ├── tesseract.exe
      └── tessdata\
          └── eng.traineddata
  ```

### Cơ Chế Bảo Mật & Xác Minh Mã Băm:
- **Tesseract**: Tải từ bản cài đặt Windows UB-Mannheim và đối chiếu với mã SHA256 chính thức từ Microsoft WinGet manifest:
  `c885fff6998e0608ba4bb8ab51436e1c6775c2bafc2559a19b423e18678b60c9`
- **FFmpeg**: Tải từ bản dựng Windows chính thức `BtbN/FFmpeg-Builds` và đối chiếu mã SHA256 từ `checksums.sha256`.

---

## 4. Chạy Kiểm Thử Tự Động (Testing)

Trước khi đóng gói, chạy bộ kiểm thử để đảm bảo mọi module hoạt động chính xác:

### Kiểm thử toàn bộ với PyTest:
```powershell
$env:PYTHONPATH="src"
pytest tests/ -v
```

### Kiểm thử nhanh thành phần Video Scanner Panel:
```powershell
python -c "import sys; sys.path.insert(0, 'src'); import tkinter as tk; from goplay_tool.ui.video_panel import VideoScannerPanel; r = tk.Tk(); r.withdraw(); p = VideoScannerPanel(r); p.update_telemetry({'is_running': False, 'scanner_status': '🔴 Sẵn sàng'}); print('Kiểm tra Panel thành công!'); r.destroy()"
```

---

## 5. Đóng Gói Ứng Dụng Thành File `.exe` Duy Nhất

### Cách 1: Sử dụng script `build.bat` tự động
Tại thư mục gốc dự án, nhấp đúp chuột vào file `build.bat` hoặc chạy từ dòng lệnh:
```cmd
build.bat
```

### Cách 2: Sử dụng lệnh PyInstaller với file Spec
File cấu hình `Tool_Code_Live_CF.spec` đã được thiết lập tối ưu:
```powershell
pyinstaller Tool_Code_Live_CF.spec --clean --noconfirm
```

Hoặc chạy lệnh trực tiếp từ CLI:
```powershell
pyinstaller --name "Tool_Code_Live_CF" \
            --icon="icon.ico" \
            --noconsole \
            --onefile \
            --add-data "src/goplay_tool/patterns;patterns" \
            --add-data "icon.ico;assets" \
            src/goplay_tool/main.py
```

Sau khi đóng gói hoàn tất, file thực thi duy nhất sẽ xuất hiện tại thư mục:
`e:\Get-Code-CFVN-V2\dist\Tool_Code_Live_CF.exe`

---

## 6. Hướng Dẫn Kiểm Thử File Thực Thi Độc Lập

Để đảm bảo file `.exe` hoạt động hoàn hảo trên mọi máy người dùng cuối:

1. **Kiểm tra tính độc lập với thư mục làm việc (Current Working Directory - CWD)**:
   - Mở cửa sổ dòng lệnh tại một ổ đĩa bất kỳ (ví dụ `C:\` hoặc Desktop):
     ```cmd
     cd /d C:\
     "E:\Get-Code-CFVN-V2\dist\Tool_Code_Live_CF.exe"
     ```
   - Xác nhận: Ứng dụng phải mở lên bình thường, đọc được icon và nạp đầy đủ các mẫu pattern mặc định từ `LocalAppData` hoặc thư mục tạm PyInstaller `sys._MEIPASS`.

2. **Kiểm tra tiến trình con OCR Worker (`--ocr-worker`)**:
   - Chạy lệnh kiểm tra chế độ worker không giao diện:
     ```cmd
     "E:\Get-Code-CFVN-V2\dist\Tool_Code_Live_CF.exe" --ocr-worker --tesseract-cmd "tesseract"
     ```
   - Tiến trình phải chờ đọc dữ liệu nhị phân từ `stdin` mà không hiển thị cửa sổ Tkinter.

3. **Kiểm tra giải phóng tiến trình khi đóng ứng dụng**:
   - Mở Task Manager trên Windows (`Ctrl + Shift + Esc`).
   - Khởi động ứng dụng, bấm **"Bật Scan"** video, sau đó đóng cửa sổ chính bằng nút `X`.
   - Xác nhận: Không còn bất kỳ tiến trình `Tool_Code_Live_CF.exe`, `ffmpeg.exe` hay `chromedriver.exe` nào bị kẹt lại chạy ngầm.
