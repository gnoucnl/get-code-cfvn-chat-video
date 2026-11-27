# Chi Tiết Kỹ Thuật Video OCR Auto ROI Scanner

Tài liệu này cung cấp tài liệu kỹ thuật chuyên sâu về phân hệ **Video OCR Auto ROI Scanner** trong ứng dụng **Tool Auto Code Live CF - GoPLAY v2.0.0**.

---

## 1. Tổng Quan Kiến Trúc Đường Ống (Pipeline Architecture)

Đường ống xử lý video được thiết kế để giải quyết bài toán: **Bắt mã GiftCode xuất hiện trên màn hình livestream YouTube trong thời gian thực với độ trễ thấp nhất và mức tiêu thụ tài nguyên RAM/CPU tối thiểu trên Windows.**

```mermaid
sequenceDiagram
    autonumber
    participant YT as YouTube Livestream
    participant DL as yt-dlp Resolver
    participant FF as FFmpeg (image2pipe)
    participant FB as FrameBuffer (Drop-lag)
    participant VC as VideoScannerController
    participant OC as OCRWorkerClient (Stdio Pipe)
    participant ROI as AutoROIScanner (State Machine)
    participant CD as CodeDispatcher

    VC->>DL: Phân giải URL Livestream
    DL-->>VC: Trả về Direct Stream URL (m3u8/mpd)
    VC->>FF: Khởi chạy FFmpeg đọc luồng (PGM Gray, 4 FPS)
    loop Đọc Khung Hình Liên Tục
        FF->>FB: Gửi frame ảnh xám (PGM)
        FB-->>FB: Ghi đè frame cũ, chỉ giữ 1 frame mới nhất!
    end

    loop Vòng Lặp Quét Video (1.0 FPS Full / 2.5 FPS ROI)
        VC->>FB: Lấy frame mới nhất (get_latest)
        VC->>ROI: Chuẩn bị input (prepare_ocr_input)
        ROI-->>VC: (Ảnh crop ROI hoặc Toàn cảnh, mode)
        VC->>OC: Gửi nhị phân stdin (Header + Raw bytes)
        OC-->>VC: Nhận kết quả OCRResult (Bounding boxes + text)
        VC->>ROI: Xử lý kết quả (process_ocr_result)
        alt Phát hiện GiftCode hợp lệ
            ROI->>CD: submit_code(code, source="VIDEO") NGAY LẬP TỨC!
        end
        ROI-->>ROI: Cập nhật State Machine (Full -> Candidate 2of3 -> Locked -> Track)
        VC-->>VC: Phát telemetry lên EventBus cho UI
    end
```

---

## 2. Các Thành Phần Chi Tiết & Tối Ưu Hóa Kỹ Thuật

### 2.1. Phân Giải Luồng YouTube Trực Tiếp (`YouTubeStreamResolver`)
- **Vấn đề**: Không sử dụng YouTube Data API v3 chính thức (đòi hỏi API Key, giới hạn hạn ngạch quota rất thấp và không trả về luồng video thô).
- **Giải pháp**: Tích hợp thư viện `yt-dlp` trực tiếp vào mã nguồn Python.
  - Thiết lập định dạng tối ưu: `bestvideo[height<=720][vcodec^=avc1]/bestvideo[height<=720]/best[height<=720]`.
  - Trích xuất Direct Stream URL (thường là URL định dạng HLS `.m3u8` hoặc DASH).
  - Tự động kiểm tra thời hạn sống của URL (`stream_info.is_expired()`) và kết nối lại tối đa 4 lần khi phiên phát sóng đổi URL luồng.

### 2.2. Trích Xuất Khung Hình FFmpeg Tiết Kiệm 67% RAM (`FFmpegReader`)
- **Vấn đề**: Việc lấy frame dạng RGB hoặc BGR 3 kênh (24-bit màu) từ video độ phân giải 1280x720 tiêu tốn:
  $$1280 \times 720 \times 3 \text{ bytes} \approx 2.76 \text{ MB / frame}$$
  Việc truyền nhận và xử lý liên tục nhiều frame màu gây áp lực lớn lên Garbage Collector của Python và tăng mức sử dụng RAM.
- **Giải pháp**:
  - Tesseract OCR thực chất chỉ cần ảnh đơn sắc (grayscale 8-bit). Do đó, FFmpeg được cấu hình xuất trực tiếp qua pipe stdout định dạng `image2pipe` với codec `pgm` (Portable Graymap):
    $$1280 \times 720 \times 1 \text{ byte} \approx 0.92 \text{ MB / frame} \quad (\text{Giảm đúng } 66.7\% \text{ RAM})$$
  - Lệnh FFmpeg chuẩn hóa:
    ```bash
    ffmpeg.exe -hide_banner -loglevel error -reconnect 1 -reconnect_streamed 1 \
               -reconnect_delay_max 5 -i "<stream_url>" -vf "fps=4.0,scale=-2:720" \
               -f image2pipe -vcodec pgm -
    ```
  - **Tự nhận diện đổi độ phân giải (Dynamic Resolution Detection)**: Header của file PGM (`P5\n<width> <height>\n255\n`) được đọc động trước mỗi frame. Nếu streamer thay đổi độ phân giải giữa chừng (ví dụ từ 720p sang 1080p), `FFmpegReader` tự động phát hiện và đọc đúng số byte của khung hình mới mà không bị lỗi lệch offset.

### 2.3. Hàng Đợi Bỏ Khung Hình Trễ (`FrameBuffer`)
- **Vấn đề**: Nếu worker OCR xử lý mất 300ms trong khi FFmpeg đẩy vào 4 frame/giây, hàng đợi FIFO truyền thống sẽ bị phình to (tích tụ độ trễ). Sau 10 phút, ứng dụng sẽ quét các frame xuất hiện từ... vài phút trước!
- **Giải pháp**:
  - Triển khai `FrameBuffer` với dung lượng mặc định **chỉ giữ 1 frame mới nhất** (sức chứa tối đa không quá 2 frame).
  - Khi FFmpeg đẩy frame mới vào, frame cũ trong bộ nhớ lập tức bị thay thế (Drop-lag mechanism).
  - Luồng OCR luôn luôn nhận được khung hình sát với thời gian thực nhất của livestream.

### 2.4. Tiến Trình Con Độc Lập Cho OCR (`OCRWorkerClient`)
- **Vấn đề**: Tesseract OCR và các thư viện xử lý ảnh khi nạp vào tiến trình chính của ứng dụng trên Windows thường không trả lại bộ nhớ đã cấp phát cho hệ điều hành ngay cả khi đã dừng quét (do cơ chế memory fragmentation của C-runtime).
- **Giải pháp**:
  - Tách toàn bộ việc nạp `pytesseract` và xử lý OCR sang một tiến trình con riêng biệt chạy cờ:
    ```bash
    Tool_Code_Live_CF.exe --ocr-worker --tesseract-cmd "<path_to_tesseract.exe>"
    ```
  - **Giao thức nhị phân siêu gọn nhẹ (Stdio Binary Protocol)**:
    - *Request (Host -> Worker)*: 4-byte big-endian biểu thị độ dài JSON header + JSON header chứa kích thước/chế độ + Raw image bytes (`image.tobytes()`). Tuyệt đối không ghi file ảnh tạm ra đĩa, không mã hóa base64 gây tốn CPU/RAM.
    - *Response (Worker -> Host)*: 4-byte big-endian biểu thị độ dài JSON + JSON chứa danh sách `OCRWordBox` và thời gian thực thi.
  - Khi người dùng bấm **"Dừng Scan"**, tiến trình con bị đóng hoàn toàn thông qua `process_manager`, **giải phóng 100% RAM OCR về cho Windows**.

### 2.5. Tải Và Xác Minh Mã Băm Tesseract Quản Lý Trong LocalAppData
- **Không nhúng cứng Tesseract binary vào file EXE**: Giúp dung lượng file đóng gói nhẹ nhàng (~25MB thay vì >150MB).
- **Tải khi cần (On-demand)**: Khi người dùng bấm bật Scan lần đầu, hệ thống kiểm tra Tesseract:
  1. Kiểm tra môi trường đã cài sẵn (`PATH`, `%LOCALAPPDATA%/Programs/Tesseract-OCR`, `C:/Program Files/Tesseract-OCR`).
  2. Nếu chưa có, tự động tải bản cài đặt Windows 64-bit chính thức từ GitHub UB-Mannheim (`v5.4.0.20240606`).
  3. **Kiểm tra nghiêm ngặt mã băm SHA256** khớp với manifest chính thức Microsoft WinGet:
     `c885fff6998e0608ba4bb8ab51436e1c6775c2bafc2559a19b423e18678b60c9`
  4. Cài đặt chế độ người dùng hiện tại (Current User, không đòi hỏi quyền Administrator) vào:
     `%LOCALAPPDATA%/ToolAutoCodeLiveCF/runtime/tesseract`
  5. Xóa file cài đặt tạm để tiết kiệm dung lượng ổ cứng.

---

## 3. Cỗ Máy Trạng Thái Tự Động Định Vị Vùng (Auto ROI State Machine)

Auto ROI là trái tim của hệ thống quét video, cho phép tự động chuyển từ quét toàn màn hình sang khóa chặt vùng hiển thị GiftCode để tăng tốc độ quét từ **1.0 FPS lên 2.5+ FPS** đồng thời giảm 80% tải CPU.

```mermaid
stateDiagram-v2
    [*] --> IDLE : Khởi động

    IDLE --> FULL_SCAN : Bấm "Bật Scan" / Reset phiên

    FULL_SCAN --> CANDIDATE : Phát hiện GiftCode hợp lệ lần đầu (Hit 1)
    FULL_SCAN --> FULL_SCAN : Không có code / Chữ thường (Bỏ qua)

    CANDIDATE --> LOCKED : Đạt 2of3 Hits trong 3 frame liên tiếp
    CANDIDATE --> FULL_SCAN : Trượt quá 3 frame không đủ 2 hit

    LOCKED --> TRACK_ROI : Tạo LockedROI (thêm padding 16px)

    TRACK_ROI --> TRACK_ROI : Quét ảnh crop ROI tốc độ cao (2.5 FPS)
    TRACK_ROI --> FULL_SCAN : Watchdog phát hiện đổi tỷ lệ khung hình (>5%) / Lỗi ROI

    FULL_SCAN --> IDLE : Bấm "Dừng Scan"
    TRACK_ROI --> IDLE : Bấm "Dừng Scan"
    CANDIDATE --> IDLE : Bấm "Dừng Scan"
```

### 3.1. Chi Tiết Các Trạng Thái
1. **`IDLE`**:
   - Trạng thái nghỉ. Chưa kích hoạt tiến trình video hoặc OCR.
2. **`FULL_SCAN` (Quét toàn cảnh)**:
   - Tốc độ quét: `1.0 FPS` (được điều tiết bởi `time.sleep` tính toán chính xác để không ăn CPU).
   - Ảnh đưa vào OCR là toàn bộ khung hình video 720p.
   - Chế độ Tesseract: `--oem 1 --psm 11` (Sparse text - tìm văn bản rải rác trên toàn màn hình).
3. **`CANDIDATE` (Xác thực ứng viên 2of3)**:
   - Được kích hoạt ngay khi tìm thấy một chuỗi khớp `CodeMatcher.is_valid_code`.
   - Lưu trữ các quan sát gần nhất trong cửa sổ 3 frame (`candidate_window_frames = 3`).
   - Hai quan sát được coi là khớp vùng nếu thỏa mãn một trong hai điều kiện:
     - Chỉ số IoU (Intersection over Union) giữa 2 bounding box $\ge 0.20$.
     - Khoảng cách giữa 2 tâm chia cho đường chéo khung hình $\le 8\%$.
   - Khi có đủ 2 quan sát hợp lệ cùng chứa một mã trong cửa sổ 3 frame, chuyển sang `LOCKED`.
4. **`LOCKED`**:
   - Tính toán `LockedROI`: Hợp nhất bounding box, cộng thêm khoảng đệm an toàn `roi_padding = 16` pixel mỗi phía.
   - Chuẩn hóa tọa độ về dải `[0.0, 1.0]` tương đối (`norm_x, norm_y, norm_w, norm_h`) để thích ứng nếu khung hình thay đổi độ phân giải.
   - Ngay lập tức chuyển tiếp sang `TRACK_ROI`.
5. **`TRACK_ROI` (Theo dõi vùng hẹp tốc độ cao)**:
   - Tốc độ quét tăng lên: `2.5 FPS`.
   - Chỉ crop đúng vùng `frame[y:y+h, x:x+w]` (sử dụng NumPy slicing/view, không tạo bản sao bộ nhớ thừa).
   - Nếu chiều cao vùng crop $< 64\text{px}$, ảnh được phóng to tự động $2\times$ bằng phép nội suy `cv2.INTER_CUBIC` trước khi đưa vào Tesseract để tăng độ chính xác của các nét chữ nhỏ.
   - Chế độ Tesseract: `--oem 1 --psm 6` (Uniform block of text - đọc khối văn bản đồng nhất).

---

## 4. Các Quy Tắc Sống Còn Của Auto ROI

> [!CAUTION]
> **3 NGUYÊN TẮC BẮT BUỘC KHÔNG ĐƯỢC PHÁ VỠ:**
>
> 1. **KHÔNG BAO GIỜ LÀM CHẬM VIỆC NHẬP CODE**:
>    Cơ chế xác thực `2of3` chỉ dùng cho mục đích duy nhất là **khóa vùng ROI**. Ngay từ lần đầu tiên (Hit 1) phát hiện GiftCode hợp lệ (dù đang ở `FULL_SCAN` hay `CANDIDATE`), mã đó **PHẢI ĐƯỢC GỬI NGAY** sang `CodeDispatcher` để nhập thưởng! Tuyệt đối không chờ đủ 2 lần quét mới gửi mã, tránh đánh mất cơ hội nhập code giới hạn số lượng.
>
> 2. **KHÔNG KHÓA VÙNG BỞI CHỮ THƯỜNG**:
>    Chỉ những văn bản thỏa mãn đúng định dạng Regex GiftCode hiện hành (`CodeMatcher.is_valid_code`) mới được đưa vào danh sách ứng viên khóa ROI. Các chữ thông thường của game (ví dụ: tên nhân vật, số kill, ping, chat game) bị loại bỏ ngay từ đầu.
>
> 3. **WATCHDOG KHÔNG ĐƯỢC RESET CHỈ VÌ THIẾU CODE**:
>    Livestream có thể không xuất hiện GiftCode mới trong suốt 30 phút. Watchdog **tuyệt đối không được hạ trạng thái từ `TRACK_ROI` về `FULL_SCAN`** chỉ vì không có code! Watchdog chỉ reset về Full Scan khi:
>    - Mất luồng video hoặc FFmpeg bị chết.
>    - Livestream thay đổi tỷ lệ khung hình bất thường (aspect ratio lệch $> 5\%$).
>    - Người dùng chủ động đổi link livestream hoặc bấm Reset.
