# Lịch Sử Thay Đổi (Changelog) - Tool Auto Code Live CF - GoPLAY

Toàn bộ lịch sử nâng cấp và thay đổi quan trọng của dự án qua các phiên bản.

---

## [2.0.0] - 2026-11-27

### 🌟 Tính Năng Mới Đột Phá
- **Video OCR Auto ROI Scanner**:
  - Tích hợp khả năng bắt GiftCode trực tiếp từ màn hình video livestream YouTube theo thời gian thực mà không cần API key thông qua `yt-dlp`.
  - Cỗ máy trạng thái tự động định vị vùng thông minh (**Auto ROI State Machine**): Chuyển đổi linh hoạt giữa các trạng thái `IDLE` -> `FULL_SCAN` (1.0 FPS) -> `CANDIDATE` (xác thực 2of3) -> `LOCKED` (cộng đệm padding 16px) -> `TRACK_ROI` (quét vùng hẹp 2.5+ FPS).
  - Thuật toán xác thực ứng viên 2of3: Yêu cầu 2 quan sát khớp nhau trong cửa sổ 3 frame liên tiếp (IoU $\ge 0.20$ hoặc khoảng cách tâm $\le 8\%$) trước khi khóa vùng.
  - Tự động nhận diện thay đổi độ phân giải video (Dynamic Resolution Detection) và thích ứng vùng ROI theo tỷ lệ chuẩn hóa.
- **Tiến trình con OCR Worker độc lập (`OCRWorkerClient`)**:
  - Tách Tesseract OCR sang tiến trình con chạy cờ `--ocr-worker` với giao thức truyền thông nhị phân siêu tốc qua Stdio Pipe (4-byte length + JSON header + raw uint8 image bytes).
  - Giải phóng 100% bộ nhớ RAM về cho hệ điều hành ngay khi người dùng dừng tính năng quét video.
- **Tối ưu hóa bộ đệm và bộ nhớ RAM**:
  - Trích xuất khung hình qua `FFmpeg` ở định dạng ảnh xám PGM (Portable Graymap) trực tiếp qua pipe `image2pipe`, giảm **66.7% dung lượng RAM** so với ảnh màu BGR truyền thống.
  - Bộ đệm `FrameBuffer` nguyên tử chỉ lưu 1 khung hình mới nhất, tự động hủy bỏ khung hình cũ (Drop-lag) để đảm bảo không tích tụ độ trễ.
- **Quản lý tự động Runtime trong `LocalAppData`**:
  - Tự động phát hiện hoặc tải Tesseract OCR v5.4.0 và FFmpeg vào thư mục `%LOCALAPPDATA%\ToolAutoCodeLiveCF\runtime\`.
  - Xác minh nghiêm ngặt mã băm SHA256 chính thức từ Microsoft WinGet manifest và checksum release GitHub, không đòi hỏi quyền Administrator.
- **Giao diện Giám sát Chuyên dụng (`VideoScannerPanel`)**:
  - Bảng điều khiển riêng biệt tích hợp hài hòa vào bố cục chính với bảng màu chuẩn Catppuccin Macchiato Dark Mode.
  - Hiển thị trực quan trạng thái luồng video, Tesseract OCR, trạng thái State Machine, tọa độ ROI, tốc độ Frame FPS, OCR FPS và số lượng mã phát hiện từ video.
  - Khung nhật ký log riêng biệt tự động giới hạn tối đa 300 dòng để chống tràn bộ nhớ khi treo máy liên tục.

### 🏗️ Tái Cấu Trúc Kiến Trúc (Architecture Refactoring)
- Chuyển đổi toàn diện từ mã nguồn đơn khối v1.0.0 (`codecfnoAPI.py`) sang mô hình phân tầng hướng module chuẩn công nghiệp:
  - `goplay_tool.core`: Quản lý trạng thái chia sẻ `AppState`, cấu hình có thể tinh chỉnh `ScannerConfig` và hàng đợi sự kiện thread-safe `EventBus`.
  - `goplay_tool.services.codes`: Bộ so khớp `CodeMatcher` và bộ định tuyến đa kênh `CodeDispatcher` đảm bảo chống trùng lặp tuyệt đối giữa Chat, Video và Nhập thủ công.
  - `goplay_tool.services.video`: Đường ống xử lý luồng YouTube, FFmpeg và Auto ROI.
  - `goplay_tool.services.ocr`: Quản lý runtime và giao tiếp IPC với tiến trình OCR con.
  - `goplay_tool.utils`: Tiện ích đường dẫn độc lập CWD `app_paths.py`, logger phân loại `logger.py` và quản lý dọn dẹp tiến trình con Windows `process_manager.py`.

### 🛡️ Bảo Toàn & An Toàn Ứng Dụng
- **Bảo toàn 100% Vùng Đóng Băng**: Toàn bộ luồng đăng nhập trình duyệt GoPLAY (`auth_controller.py`) và API đổi quà (`giftcode_client.py`) được giữ nguyên vẹn logic gốc đã được chứng minh hiệu quả trong v1.0.0.
- **Bảo mật dữ liệu nhạy cảm**: Tự động che toàn bộ mật khẩu, cookie và token trong nhật ký hệ thống.
- **Ngăn chặn tiến trình ma (Orphan Processes)**: Tự động đăng ký và dọn dẹp sạch sẽ toàn bộ các tiến trình con FFmpeg, Chrome và Python Worker khi thoát ứng dụng.

---

## [1.0.0] - 2026-08-18

### 🚀 Phiên Bản Khởi Đầu (Legacy)
- Triển khai nguyên bản trong một file kịch bản đơn khối `codecfnoAPI.py`.
- Tự động đăng nhập cổng GoPLAY thông qua trình duyệt Chrome điều khiển bởi `undetected-chromedriver`.
- Quét tin nhắn bình luận YouTube Live Chat qua thư viện `pytchat`.
- Nhận diện GiftCode dựa trên phân tích biểu thức chính quy (Regex Pattern).
- Tự động gửi API HTTP đổi quà trực tiếp lên hệ thống CF GoPLAY.
- Giao diện Tkinter Dark Mode cơ bản hiển thị danh sách mã phát hiện và kết quả API.
