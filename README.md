# ⚡ TOOL AUTO CODE LIVE CF - GOPLAY (v2.0.0)

> Công cụ tự động hóa toàn diện hỗ trợ game thủ Đột Kích (CrossFire VN) bắt mã GiftCode theo thời gian thực từ Livestream YouTube (cả bình luận Live Chat và nhận diện hình ảnh trực tiếp từ màn hình Video qua OCR) rồi tự động đổi quà siêu tốc qua API GoPLAY.

---

## 1. Giới Thiệu Tổng Quan

**Tool Auto Code Live CF - GoPLAY v2.0.0** là phiên bản nâng cấp toàn diện từ phiên bản v1.0.0 trước đây. Ứng dụng giải quyết triệt để vấn đề "chậm chân" khi streamer phát GiftCode trên livestream bằng cách kết hợp song song:
1. **Quét bình luận Live Chat**: Đọc tin nhắn chat với độ trễ mili-giây.
2. **Quét màn hình Video OCR Auto ROI**: Bắt mã hiển thị trực tiếp trong khung hình video khi streamer giấu mã không đưa vào khung chat.
3. **Đổi quà Direct API**: Tự động gửi yêu cầu đổi mã trực tiếp đến máy chủ CF GoPLAY chỉ trong **0.1 - 0.5 giây**, bỏ qua hoàn toàn thao tác sao chép thủ công.

---

## 2. Các Tính Năng Nổi Bật

- **🎯 Bắt Mã Đa Nguồn Đồng Thời (Dual-Source Scanner)**:
  - Tích hợp đồng thời bộ thu thập từ YouTube Live Chat (`pytchat`) và Video Stream OCR (`yt-dlp` + `FFmpeg` + `Tesseract`).
  - Bộ định tuyến `CodeDispatcher` tập trung, đảm bảo chống xử lý trùng lặp mã giữa các nguồn ngay cả khi nhiều luồng cùng phát hiện 1 mã.
- **🎬 Video OCR Auto ROI State Machine**:
  - Tự động phát hiện vị trí xuất hiện GiftCode và chuyển đổi trạng thái thông minh: `IDLE` -> `FULL_SCAN` (1.0 FPS) -> `CANDIDATE` (xác thực 2of3) -> `LOCKED` -> `TRACK_ROI` (2.5+ FPS).
  - Thuật toán xác thực ứng viên 2of3: Cần ít nhất 2 lần khớp trong 3 khung hình liên tiếp để khóa vùng ROI, không khóa vùng bởi chữ thường.
  - **Nguyên tắc tốc độ**: Gửi mã vào hệ thống nhập thưởng ngay từ lần đầu tiên phát hiện (Hit 1), không chờ khóa ROI mới gửi.
- **⚡ Tối Ưu Hóa RAM & CPU Vượt Trội**:
  - Trích xuất ảnh xám PGM trực tiếp từ `FFmpeg` qua pipe `image2pipe`, giảm **66.7% dung lượng RAM** so với định dạng BGR màu.
  - Bộ đệm `FrameBuffer` nguyên tử chỉ giữ 1 khung hình mới nhất, tự động bỏ frame cũ khi mạng trễ.
  - Tách `pytesseract` sang tiến trình con độc lập (`--ocr-worker`), giải phóng **100% RAM** về cho hệ điều hành khi dừng quét.
- **📦 Tự Động Quản Lý Runtime Tại LocalAppData**:
  - Tự động phát hiện và tải bản cài đặt chính thức của FFmpeg và Tesseract OCR v5.4.0 về `%LOCALAPPDATA%\ToolAutoCodeLiveCF\runtime\`.
  - Kiểm tra đối chiếu mã băm SHA256 chính thức từ Microsoft WinGet manifest, cài đặt cấp người dùng không cần quyền Administrator.
- **📝 Hệ Thống Quản Lý & Tự Động Phân Tích Pattern Regex**:
  - Nạp sẵn các mẫu định dạng GiftCode thông dụng (CFEWC, CFS, Đột Kích Live).
  - Tự động phân tích quy luật Regex khi người dùng nhập từ 3 mã mẫu trở lên.
- **🎨 Giao Diện Catppuccin Macchiato Dark Mode**:
  - Giao diện Tkinter hiện đại, nịnh mắt, tương thích hoàn hảo trên màn hình Windows.
  - Tích hợp bảng giám sát `VideoScannerPanel` hiển thị FPS, ROI, trạng thái stream và log riêng biệt có cơ chế tự tỉa chống tràn RAM (tối đa 300 dòng).

---

## 3. Cài Đặt Môi Trường Phát Triển

### Yêu cầu hệ thống:
- Hệ điều hành: Windows 10 hoặc Windows 11 (64-bit).
- Python: Phiên bản **Python 3.10** trở lên (khuyến nghị Python 3.11 hoặc 3.12 64-bit).
- Google Chrome: Phiên bản mới nhất (để sử dụng tính năng Đăng nhập GoPLAY).

### Cài đặt các bước:
1. Mở PowerShell hoặc Command Prompt tại thư mục dự án:
   ```powershell
   cd e:\Get-Code-CFVN-V2
   ```
2. Khởi tạo và kích hoạt môi trường ảo:
   ```powershell
   python -m venv .venv
   .venv\Scripts\activate
   ```
3. Cài đặt toàn bộ thư viện:
   ```powershell
   python -m pip install --upgrade pip
   pip install -r requirements-dev.txt
   ```

---

## 4. Cách Chạy Ứng Dụng Từ Source Code

Sau khi kích hoạt môi trường ảo `.venv`, khởi chạy ứng dụng bằng lệnh:

```powershell
python src/goplay_tool/main.py
```

Hoặc thiết lập `PYTHONPATH` trỏ vào thư mục `src`:
```powershell
$env:PYTHONPATH="src"
python -m goplay_tool.main
```

---

## 5. Hướng Dẫn Sử Dụng Chat Scanner

1. **Đăng nhập tài khoản GoPLAY**:
   - Nhập `ID` và `Pass` của tài khoản GoPLAY vào khung **Đăng Nhập & YouTube Live**.
   - Bấm nút **"🔑 Login"**. Một cửa sổ trình duyệt Chrome sẽ tự động khởi chạy và điều hướng tới trang đăng nhập CF GoPLAY.
   - *Lưu ý về Profile*: Hệ thống tự động duy trì thư mục `chrome_profile` trong máy để lưu trữ cookie phiên làm việc, giúp các lần đăng nhập tiếp theo diễn ra nhanh chóng và giảm thiểu các bước xác minh.
   - Khi đăng nhập thành công, góc phải trên cùng sẽ chuyển sang trạng thái: `🟢 ID <user_id> (<tên_tài_khoản>)`.
2. **Chọn Pattern Code Quét**:
   - Chọn định dạng Regex phù hợp từ danh sách **Chọn Pattern lưu sẵn** (ví dụ: `⭐ CFS / CFEWC (Chuẩn 11-13 ký tự)`).
   - Bấm **"⚡ Nạp"** để kích hoạt.
3. **Theo dõi YouTube Live Chat**:
   - Dán đường dẫn buổi phát trực tiếp vào ô **URL Live** (ví dụ: `https://www.youtube.com/watch?v=xxxx` hoặc `https://youtube.com/live/xxxx`).
   - Bấm nút **"▶️ Live Chat"**.
   - Toàn bộ tin nhắn chat sẽ được lọc theo thời gian thực. Khi phát hiện mã khớp Regex, mã sẽ lập tức xuất hiện tại cột **🔍 Code Phát Hiện** và tự động được gửi API đổi quà. Kết quả phản hồi từ GoPLAY hiển thị ngay tại cột **🎲 Kết Quả API**.
   - Bấm **"⏹️ Dừng Chat"** khi muốn kết thúc phiên theo dõi.

---

## 6. Hướng Dẫn Sử Dụng Video Scanner

Tính năng Video Scanner cho phép bắt GiftCode xuất hiện trực tiếp trên màn hình video (banner, góc màn hình, màn chiếu giải đấu):

1. Nhập đường dẫn livestream YouTube vào ô **URL Live**.
2. Tại khung **🎬 Video OCR Auto ROI Scanner**:
   - Bấm nút **"▶️ Bật Scan"**.
   - Ứng dụng sẽ tự động phân giải luồng video thông qua `yt-dlp` và khởi chạy bộ giải mã `FFmpeg`.
3. **Theo dõi các chỉ số thời gian thực**:
   - **Luồng Video**: Hiển thị trạng thái kết nối và chất lượng video (ví dụ: `🟢 720p HLS`).
   - **ROI State**:
     - `FULL_SCAN`: Đang quét toàn bộ khung hình với tốc độ 1.0 FPS.
     - `CANDIDATE`: Đang phát hiện ứng viên và thẩm định tính ổn định.
     - `LOCKED`: Đã xác thực thành công vị trí mã và khóa tọa độ.
     - `TRACK_ROI`: Chuyển sang quét vùng hẹp với tốc độ cao (2.5+ FPS) để bắt nhanh các mã tiếp theo xuất hiện tại cùng vị trí.
   - **Tọa độ ROI**: Hiển thị pixel vùng đang khóa (ví dụ: `x=120, y=560, w=200, h=40`).
   - **Frame FPS / OCR FPS**: Tốc độ xử lý khung hình và tốc độ đọc ký tự thực tế của máy.
   - **Code Video**: Tổng số lượng GiftCode quét được từ video.
   - **Log Video Scanner**: Nhật ký riêng hiển thị chi tiết các sự kiện video, tự động cuộn và tỉa gọn gàng.
4. Bấm nút **"⏹️ Dừng Scan"** để ngừng quét. Ứng dụng sẽ đóng luồng video và giải phóng 100% bộ nhớ RAM của tiến trình OCR.

---

## 7. Cơ Chế Tải OCR Lần Đầu (On-Demand Runtime)

Để giữ cho dung lượng ứng dụng nhỏ gọn, bộ công cụ Tesseract OCR và FFmpeg không bị đóng gói sẵn vào mã nguồn:

1. **Tải tự động**:
   - Khi bấm **"▶️ Bật Scan"** lần đầu tiên trên một máy tính mới, hệ thống tự động kiểm tra xem máy đã có Tesseract chưa.
   - Nếu chưa có, ứng dụng sẽ tải bản cài đặt Windows chính thức từ GitHub UB-Mannheim (`v5.4.0.20240606`) về:
     `%LOCALAPPDATA%\ToolAutoCodeLiveCF\runtime\tesseract\`
   - Quá trình tải có kiểm tra mã băm SHA256 chính thức (`c885fff...`), đảm bảo an toàn tuyệt đối, không có mã độc và không đòi hỏi quyền Administrator.
2. **Khắc phục khi mất kết nối mạng**:
   - Nếu quá trình tải bị ngắt quãng do sự cố mạng, nhãn trạng thái Tesseract sẽ hiển thị cảnh báo lỗi màu vàng/đỏ.
   - Nút **"🔄 Thử lại OCR"** sẽ tự động sáng lên. Người dùng chỉ cần bấm vào nút này để ứng dụng thử tải lại mà không cần khởi động lại toàn bộ phần mềm.

---

## 8. Hướng Dẫn Đóng Gói Thành File `.exe` (PyInstaller)

Bạn có thể đóng gói toàn bộ dự án thành một file thực thi duy nhất `Tool_Code_Live_CF.exe` để chia sẻ cho người dùng khác:

### Cách 1: Sử dụng file `build.bat` (Khuyên dùng)
Nhấp đúp chuột vào file `build.bat` tại thư mục gốc dự án. Script sẽ tự động:
1. Nâng cấp `pip` và cài đặt dependencies từ `requirements-dev.txt`.
2. Dọn dẹp thư mục `build/` và `dist/` cũ.
3. Chạy PyInstaller với cấu hình chuẩn.

### Cách 2: Sử dụng dòng lệnh PyInstaller
```powershell
pyinstaller Tool_Code_Live_CF.spec --clean --noconfirm
```

Sau khi hoàn tất, file chạy duy nhất sẽ nằm tại:
`dist\Tool_Code_Live_CF.exe`

> [!TIP]
> File `.exe` tạo ra hoàn toàn độc lập với thư mục làm việc (CWD Independence). Người dùng có thể sao chép file ra Desktop hoặc bất kỳ thư mục nào để chạy mà không bị lỗi thiếu đường dẫn icon hoặc cấu hình.

---

## 9. Khắc Phục Lỗi Thường Gặp (Troubleshooting)

| Sự cố | Nguyên nhân khả dĩ | Hướng khắc phục |
|---|---|---|
| **Trình duyệt Chrome không mở được khi Login** | Phiên bản ChromeDriver không tương thích với Chrome trên máy. | Cập nhật Google Chrome lên bản mới nhất. Đóng mọi tiến trình Chrome chạy ngầm trong Task Manager rồi thử lại. |
| **Gặp Cloudflare Turnstile Captcha** | Hệ thống bảo vệ bot của Cloudflare yêu cầu xác minh thủ công. | Trình duyệt Chrome sẽ hiển thị hộp kiểm xác minh. Người dùng chỉ cần nhấp chuột xác nhận trực tiếp trên trình duyệt, phiên đăng nhập sẽ được lưu trữ an toàn vào `chrome_profile` cho các lần sau. |
| **Báo lỗi URL YouTube Live không hợp lệ** | Nhập sai định dạng URL hoặc livestream đã kết thúc. | Kiểm tra URL trên trình duyệt xem video có đang phát trực tiếp không. Sử dụng định dạng `https://www.youtube.com/watch?v=...` hoặc `https://youtube.com/live/...`. |
| **Báo lỗi Tesseract OCR không tìm thấy** | Lỗi kết nối mạng trong lần tải đầu hoặc tường lửa chặn tải file. | Kiểm tra lại kết nối Internet, bấm nút **"🔄 Thử lại OCR"**. Nếu vẫn lỗi, tải thủ công Tesseract OCR Windows và gán đường dẫn vào biến môi trường `TESSERACT_CMD`. |
| **Video Scanner bị đứng hình (0.0 FPS)** | Livestream bị gián đoạn mạng hoặc kết nối YouTube bị timeout. | Bấm **"⏹️ Dừng Scan"**, chờ 2 giây rồi bấm **"▶️ Bật Scan"** lại. Watchdog tích hợp sẽ tự động phát hiện và kết nối lại luồng tối đa 4 lần. |
| **Xem file Log chi tiết ở đâu?** | Cần theo dõi chi tiết lỗi hệ thống. | Truy cập thư mục nhật ký chuẩn Windows tại `%LOCALAPPDATA%\ToolAutoCodeLiveCF\logs\goplay_tool.log`. Mọi mật khẩu và token đều được ẩn tự động vì lý do bảo mật. |

---

## 📄 Giấy Phép & Tuyên Bố Miễn Trừ Trách Nhiệm

- Dự án được phát triển nhằm mục đích phục vụ cộng đồng game thủ Đột Kích và nghiên cứu kỹ thuật xử lý ảnh/nhận diện ký tự quang học thời gian thực trên Windows.
- Người dùng tự chịu trách nhiệm về việc bảo mật thông tin tài khoản cá nhân khi sử dụng. Công cụ cam kết không thu thập, truyền tải bất kỳ thông tin tài khoản nào ra ngoài máy tính cá nhân của người dùng.
