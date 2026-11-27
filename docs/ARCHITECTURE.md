# Kiến Trúc Hệ Thống Tool Auto Code Live CF - GoPLAY v2.0.0

Tài liệu này mô tả chi tiết kiến trúc tổng thể, mô hình dữ liệu, sự phân tách trách nhiệm giữa các module và luồng vận hành của ứng dụng **Tool Auto Code Live CF - GoPLAY (v2.0.0)**.

---

## 1. Mục Tiêu Thiết Kế & Nguyên Tắc Cốt Lõi

1. **Bảo toàn 100% cơ chế nghiệp vụ gốc (Vùng Đóng Băng)**:
   - Các module tương tác trực tiếp với cổng GoPLAY bao gồm xác thực phiên qua trình duyệt (`auth_controller.py`) và gửi yêu cầu nhập GiftCode qua API HTTP (`giftcode_client.py`) được bảo toàn tuyệt đối, kế thừa từ mã nguồn v1.0.0 (`codecfnoAPI.py`).
2. **Kiến trúc hướng Module hóa (Modular Clean Architecture)**:
   - Tách biệt rõ ràng giữa tầng hiển thị giao diện (UI), điều phối luồng (Core/EventBus), dịch vụ thu thập mã (YouTube Chat, Video OCR), phân loại mã (Codes Matcher/Dispatcher) và tiện ích hệ thống (Utils).
3. **An toàn đa luồng tuyệt đối (Thread Safety)**:
   - Mọi tương tác giao diện Tkinter đều chỉ diễn ra trên Main Thread thông qua `EventBus` và `root.after()`.
   - Các tác vụ nặng (kết nối mạng, giải mã video, OCR, gọi API) chạy trên background threads hoặc tiến trình con riêng biệt.
4. **Tối ưu hóa tài nguyên RAM & CPU trên Windows**:
   - Sử dụng định dạng ảnh xám PGM trực tiếp qua pipe `FFmpeg`, bộ đệm khung hình `FrameBuffer` tự động loại bỏ frame cũ và tiến trình con `OCRWorkerClient` trả 100% RAM về cho hệ điều hành khi dừng quét.

---

## 2. Cấu Trúc Thư Mục Toàn Dự Án

```
e:\Get-Code-CFVN-V2\
├── docs/                               # Tài liệu kỹ thuật chi tiết
│   ├── ARCHITECTURE.md                 # Kiến trúc tổng thể hệ thống
│   ├── VIDEO_SCANNER.md                # Chi tiết kỹ thuật Video OCR Auto ROI
│   ├── BUILD.md                        # Hướng dẫn môi trường & đóng gói EXE
│   └── CHANGELOG.md                    # Lịch sử phiên bản
├── src/                                # Toàn bộ mã nguồn ứng dụng
│   └── goplay_tool/
│       ├── main.py                     # Entry point chính và worker con (--ocr-worker)
│       ├── core/                       # Quản lý trạng thái và cấu hình
│       │   ├── app_state.py            # AppState dùng chung, thread-lock, PatternSnapshot
│       │   ├── config.py               # ScannerConfig dataclass và ConfigManager
│       │   └── event_bus.py            # EventBus hàng đợi sự kiện thread-safe
│       ├── ui/                         # Giao diện người dùng Tkinter
│       │   ├── main_window.py          # Cửa sổ chính điều phối giao diện
│       │   ├── video_panel.py          # VideoScannerPanel giám sát Video & OCR
│       │   └── components/
│       │       └── theme.py            # Bảng màu chuẩn Catppuccin Macchiato
│       ├── services/                   # Các dịch vụ nghiệp vụ độc lập
│       │   ├── goplay/                 # VÙNG ĐÓNG BĂNG: Xác thực và đổi quà GoPLAY
│       │   │   ├── auth_controller.py  # Điều khiển Selenium / Chrome đăng nhập
│       │   │   └── giftcode_client.py  # Gọi API HTTP nhập mã GiftCode
│       │   ├── youtube_chat/           # Thu thập tin nhắn Live Chat
│       │   │   └── chat_service.py     # YouTubeChatService qua thư viện pytchat
│       │   ├── codes/                  # Lọc và điều phối GiftCode tập trung
│       │   │   ├── code_matcher.py     # Kiểm tra Regex và tiền tố GiftCode
│       │   │   └── code_dispatcher.py  # Bộ định tuyến chống trùng lặp đa nguồn
│       │   ├── video/                  # Xử lý video stream và Auto ROI
│       │   │   ├── youtube_stream.py   # Lấy Direct Stream URL qua yt-dlp
│       │   │   ├── ffmpeg_manager.py   # Quản lý runtime FFmpeg trong LocalAppData
│       │   │   ├── ffmpeg_reader.py    # Đọc frame PGM grayscale qua pipe image2pipe
│       │   │   ├── frame_buffer.py     # Ring-buffer lưu 1 frame mới nhất
│       │   │   ├── roi_state.py        # Định nghĩa BoundingBox, LockedROI, ROIState
│       │   │   ├── roi_scanner.py      # State Machine Auto ROI (Full Scan / Candidate / Locked / Track)
│       │   │   └── video_controller.py # Điều phối vòng đời quét video nền
│       │   └── ocr/                    # Công cụ nhận dạng ký tự quang học
│       │       ├── ocr_protocol.py     # Giao thức truyền dữ liệu nhị phân stdio
│       │       ├── tesseract_manager.py# Quản lý runtime Tesseract trong LocalAppData
│       │       └── ocr_worker.py       # OCRWorkerClient & tiến trình worker con
│       ├── repositories/               # Lưu trữ dữ liệu cấu hình
│       │   └── pattern_repository.py   # Quản lý file JSON Regex mẫu code
│       └── utils/                      # Tiện ích bổ trợ dùng chung
│           ├── app_paths.py            # Đường dẫn LocalAppData, assets, thư mục runtime
│           ├── logger.py               # Logger phân loại danh mục, ẩn mật khẩu
│           └── process_manager.py      # Quản lý và dọn dẹp sạch tiến trình con Windows
├── requirements.txt                    # Thư viện runtime bắt buộc
├── requirements-dev.txt                # Thư viện cho kiểm thử và build
├── Tool_Code_Live_CF.spec              # Cấu hình PyInstaller đóng gói
├── build.bat                           # Script đóng gói EXE Windows
├── CHANGELOG.md                        # Nhật ký thay đổi tại thư mục gốc
└── README.md                           # Giới thiệu tổng quan dự án
```

---

## 3. Sơ Đồ Luồng Dữ Liệu Hội Tụ (Data Flow)

Hệ thống cho phép thu thập GiftCode từ 3 nguồn độc lập:
1. **YouTube Live Chat**: Đọc tin nhắn bình luận thời gian thực qua `pytchat`.
2. **Video OCR Auto ROI Scanner**: Bắt hình ảnh trực tiếp từ video stream qua `FFmpeg` + `Tesseract`.
3. **Nhập thủ công (Manual Input)**: Người dùng gõ trực tiếp trên giao diện.

Tất cả các nguồn đều hội tụ về `CodeMatcher` để xác thực cú pháp và được đưa vào `CodeDispatcher` nhằm đảm bảo:
- Loại bỏ tuyệt đối trùng lặp giữa các nguồn.
- Đẩy mã vào hàng đợi `code_queue` và tự động gửi API nhập thưởng nếu tài khoản đã đăng nhập.

```mermaid
flowchart TD
    subgraph Sources ["Các Nguồn Thu Thập GiftCode"]
        Chat["YouTube Live Chat\n(YouTubeChatService)"]
        Video["Video Livestream\n(VideoScannerController)"]
        Manual["Nhập Thủ Công\n(Giao diện GUI)"]
    end

    subgraph VideoPipeline ["Đường Ống Xử Lý Video"]
        YTDLP["yt-dlp\n(Direct Stream URL)"] --> FFmpeg["FFmpeg Reader\n(image2pipe PGM xám)"]
        FFmpeg --> Buffer["FrameBuffer\n(Chỉ giữ 1 frame mới nhất)"]
        Buffer --> Worker["OCRWorkerClient\n(Tiến trình con Stdio)"]
        Worker --> ROIScanner["AutoROIScanner\n(State Machine 2of3)"]
    end

    Video --> YTDLP
    ROIScanner -->|"Mã OCR phát hiện"| Matcher

    Chat -->|"Chuỗi tin nhắn"| Matcher["CodeMatcher\n(Regex Snapshot hiện hành)"]
    Manual -->|"Mã người dùng"| Matcher

    Matcher --> Dispatcher["CodeDispatcher\n(Chống trùng lặp đa nguồn)"]

    Dispatcher -->|"Bắn sự kiện code_detected"| EventBus["EventBus\n(Hàng đợi luồng)"]
    Dispatcher -->|"Tự động nhập nếu có phiên"| API["GoPlayGiftCodeClient\n(API HTTP CF GoPLAY)"]

    API -->|"Bắn sự kiện code_result"| EventBus
    EventBus -->|"Rút sự kiện định kỳ 25ms"| GUI["Tkinter MainWindow\n(Main Thread UI)"]
```

---

## 4. Chi Tiết Các Module Thành Phần

### 4.1. Core Module (`src/goplay_tool/core/`)
- **`app_state.py`**:
  - `AppState`: Đối tượng lưu trữ trạng thái chia sẻ duy nhất của ứng dụng. Được bảo vệ bởi khóa `threading.RLock`.
  - `PatternSnapshot`: Bản chụp bất biến của cấu hình Regex hiện tại, cho phép các luồng chạy ngầm truy cập khớp mẫu cực nhanh mà không bị tranh chấp khi người dùng chuyển đổi Pattern trên giao diện.
- **`config.py`**:
  - `ScannerConfig`: Dataclass chứa các tham số: FPS Full Scan (`1.0`), FPS ROI (`2.5`), ngưỡng tin cậy OCR (`55.0%`), kích thước bộ đệm frame (`1`), v.v. Có phương thức `validate()` tự cân chỉnh thông số trong giới hạn an toàn.
  - `ConfigManager`: Đọc/ghi cấu hình người dùng tại `%LOCALAPPDATA%/ToolAutoCodeLiveCF/config/scanner_config.json`.
- **`event_bus.py`**:
  - `EventBus`: Triển khai mô hình Publish-Subscribe an toàn đa luồng dựa trên `queue.Queue`. Cho phép các worker thread đẩy sự kiện (`log_entry`, `code_detected`, `code_result`, `video_telemetry`) về Main Thread mà không bao giờ gọi trực tiếp widget Tkinter.

### 4.2. UI Module (`src/goplay_tool/ui/`)
- **`components/theme.py`**:
  - Bảng màu `COLORS` chuẩn **Catppuccin Macchiato Dark Mode**: Nền chính `#1e1e2e`, thẻ card `#24273a`, console `#11111b`, tím `#c6a0f6`, xanh lục `#a6da95`, xanh dương `#8aadf4`, đỏ `#ed8796`.
- **`video_panel.py`**:
  - `VideoScannerPanel`: Kế thừa `ttk.LabelFrame`. Hiển thị trạng thái luồng video, Tesseract OCR, State Machine ROI, FPS, số GiftCode video và nhật ký riêng có cơ chế giới hạn 300 dòng chống tràn RAM.
- **`main_window.py`**:
  - `MainWindow`: Lớp điều phối giao diện gốc, duy trì bố cục 2 cột trung tâm, bảng danh sách mã phát hiện, kết quả API, quản lý Pattern và kết nối khe cắm `video_slot_frame`.

### 4.3. Services Module (`src/goplay_tool/services/`)
- **`goplay/` (Vùng đóng băng)**:
  - `auth_controller.py`: Tự động khởi tạo trình duyệt Chrome với `undetected-chromedriver`, điều hướng đến trang đăng nhập GoPLAY, lấy User ID và Username.
  - `giftcode_client.py`: Gửi yêu cầu HTTP POST xác thực GiftCode trực tiếp tới máy chủ CF GoPLAY và phân tích mã phản hồi.
- **`youtube_chat/`**:
  - `chat_service.py`: Lắng nghe tin nhắn Live Chat YouTube qua luồng nền bằng thư viện `pytchat`, tự động phục hồi kết nối khi gián đoạn.
- **`codes/`**:
  - `code_matcher.py`: So khớp chuỗi ký tự với Regex hiện hành (`PatternSnapshot`).
  - `code_dispatcher.py`: Bộ điều phối trung tâm đảm bảo mỗi mã chỉ được đưa vào danh sách xử lý một lần duy nhất trên toàn bộ các kênh nhập.
- **`video/`**:
  - `youtube_stream.py`: Sử dụng `yt-dlp` để lấy Direct Stream URL m3u8 có độ phân giải tối ưu (mặc định 720p).
  - `ffmpeg_manager.py`: Kiểm tra và tải tự động runtime `ffmpeg.exe` chính thức vào LocalAppData nếu hệ thống chưa có.
  - `ffmpeg_reader.py`: Chạy tiến trình FFmpeg đọc luồng video và đẩy dữ liệu qua pipe stdout dưới dạng ảnh xám PGM (Portable Graymap).
  - `frame_buffer.py`: Hàng đợi khung hình nguyên tử chỉ giữ 1 frame mới nhất, lập tức bỏ frame cũ khi chưa kịp xử lý.
  - `roi_state.py`: Định nghĩa cấu trúc dữ liệu `BoundingBox`, `LockedROI` và thuật toán xác thực ứng viên `CandidateValidator` (2of3).
  - `roi_scanner.py`: Cỗ máy trạng thái Auto ROI (`FULL_SCAN` -> `CANDIDATE` -> `LOCKED` -> `TRACK_ROI`).
  - `video_controller.py`: Quản lý vòng đời chạy ngầm của toàn bộ hệ thống quét video.
- **`ocr/`**:
  - `ocr_protocol.py`: Định nghĩa giao thức nhị phân trao đổi dữ liệu với tiến trình con qua stdin/stdout (4-byte length + JSON header + raw uint8 image bytes).
  - `tesseract_manager.py`: Phát hiện hoặc tự động tải Tesseract OCR v5.4.0 chính thức kèm kiểm tra mã băm SHA256.
  - `ocr_worker.py`: Lớp client `OCRWorkerClient` và hàm thực thi worker stdio `run_ocr_worker_stdio`.

### 4.4. Repositories & Utils Module
- **`pattern_repository.py`**: Quản lý mẫu Regex nhận diện GiftCode lưu tại thư mục `patterns/`. Hỗ trợ phân tích tự động từ 3 mã mẫu trở lên.
- **`app_paths.py`**: Xác định đường dẫn chuẩn hóa cho ứng dụng khi chạy từ mã nguồn hoặc khi đã đóng gói thành file thực thi duy nhất (`sys.frozen`).
- **`logger.py`**: Bộ ghi log phân loại danh mục, có cơ chế tự động che các thông tin nhạy cảm (mật khẩu, token, cookie).
- **`process_manager.py`**: Đăng ký và dọn dẹp sạch sẽ toàn bộ các tiến trình con (FFmpeg, Chrome, OCR Worker) bằng cờ `CREATE_NO_WINDOW` khi ứng dụng thoát, ngăn chặn hoàn toàn hiện tượng tiến trình ma chạy ngầm trên Windows.

---

## 5. Quy Tắc Đóng Băng & An Toàn Ứng Dụng

> [!IMPORTANT]
> **Quy tắc đóng băng vùng Login CF GoPLAY**:
> 1. Mã nguồn xác thực tài khoản (`auth_controller.py`) và đổi quà tặng (`giftcode_client.py`) thuộc nghiệp vụ nhạy cảm, tuyệt đối không được tái cấu trúc gây lệch logic ban đầu.
> 2. Mọi tính năng mở rộng (như Video Scanner) chỉ được tiếp cận luồng GiftCode thông qua phương thức chuẩn `code_dispatcher.submit_code(code, source="VIDEO")`.
> 3. Không lưu trữ mật khẩu của người dùng ra file cấu hình hay xuất hiện trong bất kỳ dòng log nào.
