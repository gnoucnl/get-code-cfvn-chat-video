"""Khung giao diện điều khiển và giám sát Video OCR Auto ROI Scanner.

Được thiết kế đồng bộ theo phong cách Compact Dark Mode Catppuccin Macchiato.
Hiển thị trực quan trạng thái luồng video, Tesseract OCR, State Machine ROI,
thông số FPS, số lượng GiftCode quét được từ video và khung nhật ký độc lập.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import scrolledtext, ttk
from typing import Any, Callable

from goplay_tool.ui.components.theme import COLORS


class VideoScannerPanel(ttk.LabelFrame):
    """Bảng điều khiển và theo dõi trạng thái quét Video OCR Auto ROI Scanner."""

    def __init__(
        self,
        parent: tk.Misc,
        on_start_scan: Callable[[], None] | None = None,
        on_stop_scan: Callable[[], None] | None = None,
        on_retry_ocr: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent, text="🎬 Video OCR Auto ROI Scanner", padding="6")

        self._on_start_scan = on_start_scan
        self._on_stop_scan = on_stop_scan
        self._on_retry_ocr = on_retry_ocr

        # Các biến trạng thái hiển thị
        self.scanner_status_var = tk.StringVar(value="🔴 Đang tắt")
        self.tesseract_status_var = tk.StringVar(value="⏳ Chưa kiểm tra (Tải khi bật)")
        self.stream_status_var = tk.StringVar(value="⚪ Chưa kết nối")
        self.roi_state_var = tk.StringVar(value="IDLE")
        self.roi_coords_var = tk.StringVar(value="Chưa khóa")
        self.capture_fps_var = tk.StringVar(value="0.0 FPS")
        self.ocr_fps_var = tk.StringVar(value="0.0 FPS")
        self.video_codes_var = tk.StringVar(value="0")

        self._build_ui()

    def _build_ui(self) -> None:
        """Khởi tạo bố cục 2 cột: Cột trái (Thông số & Điều khiển) | Cột phải (Log Video)."""
        c = COLORS

        self.columnconfigure(0, weight=3)
        self.columnconfigure(1, weight=2)
        self.rowconfigure(0, weight=1)

        # ==============================================================
        # CỘT TRÁI: ĐIỀU KHIỂN & CÁC BIẾN VIỄN TRẮC (TELEMETRY)
        # ==============================================================
        left_box = ttk.Frame(self)
        left_box.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        left_box.columnconfigure(0, weight=1)

        # --- Hàng 0: Nút điều khiển & Trạng thái chính ---
        ctrl_row = ttk.Frame(left_box)
        ctrl_row.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        ctrl_row.columnconfigure(0, weight=1)

        status_box = ttk.Frame(ctrl_row)
        status_box.pack(side="left", fill="x", expand=True)

        ttk.Label(status_box, text="Trạng thái:", font=("Segoe UI", 8)).pack(side="left")
        self.status_label = ttk.Label(
            status_box,
            textvariable=self.scanner_status_var,
            font=("Segoe UI", 8, "bold"),
            foreground=c["accent_yellow"],
        )
        self.status_label.pack(side="left", padx=(3, 6))

        btn_box = ttk.Frame(ctrl_row)
        btn_box.pack(side="right")

        self.start_scan_btn = ttk.Button(
            btn_box,
            text="▶️ Bật Scan",
            style="Success.TButton",
            command=self._handle_start_scan,
        )
        self.start_scan_btn.pack(side="left", padx=1)

        self.stop_scan_btn = ttk.Button(
            btn_box,
            text="⏹️ Dừng Scan",
            style="Danger.TButton",
            command=self._handle_stop_scan,
            state=tk.DISABLED,
        )
        self.stop_scan_btn.pack(side="left", padx=1)

        self.retry_ocr_btn = ttk.Button(
            btn_box,
            text="🔄 Thử lại OCR",
            style="Primary.TButton",
            command=self._handle_retry_ocr,
            state=tk.DISABLED,
        )
        self.retry_ocr_btn.pack(side="left", padx=1)

        # --- Lưới hiển thị chi tiết telemetry ---
        tele_grid = ttk.Frame(left_box)
        tele_grid.grid(row=1, column=0, sticky="nsew")
        tele_grid.columnconfigure(1, weight=1)
        tele_grid.columnconfigure(3, weight=1)

        # Dòng 1: Luồng stream & Tesseract
        ttk.Label(tele_grid, text="Luồng Video:", font=("Segoe UI", 8)).grid(row=0, column=0, sticky="w", pady=1)
        self.stream_lbl = ttk.Label(
            tele_grid,
            textvariable=self.stream_status_var,
            font=("Segoe UI", 8, "bold"),
            foreground=c["accent_blue"],
        )
        self.stream_lbl.grid(row=0, column=1, sticky="w", padx=(3, 8), pady=1)

        ttk.Label(tele_grid, text="Tesseract OCR:", font=("Segoe UI", 8)).grid(row=0, column=2, sticky="w", pady=1)
        self.tess_lbl = ttk.Label(
            tele_grid,
            textvariable=self.tesseract_status_var,
            font=("Segoe UI", 8, "bold"),
            foreground=c["accent_purple"],
        )
        self.tess_lbl.grid(row=0, column=3, sticky="w", padx=(3, 0), pady=1)

        # Dòng 2: ROI State & Tọa độ ROI
        ttk.Label(tele_grid, text="ROI State:", font=("Segoe UI", 8)).grid(row=1, column=0, sticky="w", pady=1)
        self.roi_lbl = ttk.Label(
            tele_grid,
            textvariable=self.roi_state_var,
            font=("Segoe UI", 8, "bold"),
            foreground=c["accent_green"],
        )
        self.roi_lbl.grid(row=1, column=1, sticky="w", padx=(3, 8), pady=1)

        ttk.Label(tele_grid, text="Tọa độ ROI:", font=("Segoe UI", 8)).grid(row=1, column=2, sticky="w", pady=1)
        self.coords_lbl = ttk.Label(
            tele_grid,
            textvariable=self.roi_coords_var,
            font=("Consolas", 8),
            foreground=c["fg_white"],
        )
        self.coords_lbl.grid(row=1, column=3, sticky="w", padx=(3, 0), pady=1)

        # Dòng 3: FPS lấy frame & FPS OCR & Mã từ Video
        metrics_row = ttk.Frame(left_box)
        metrics_row.grid(row=2, column=0, sticky="ew", pady=(3, 0))

        ttk.Label(metrics_row, text="Frame FPS: ", font=("Segoe UI", 8)).pack(side="left")
        ttk.Label(
            metrics_row,
            textvariable=self.capture_fps_var,
            font=("Consolas", 8, "bold"),
            foreground=c["accent_blue"],
        ).pack(side="left", padx=(0, 8))

        ttk.Label(metrics_row, text="OCR FPS: ", font=("Segoe UI", 8)).pack(side="left")
        ttk.Label(
            metrics_row,
            textvariable=self.ocr_fps_var,
            font=("Consolas", 8, "bold"),
            foreground=c["accent_yellow"],
        ).pack(side="left", padx=(0, 8))

        ttk.Label(metrics_row, text="Code Video: ", font=("Segoe UI", 8)).pack(side="left")
        ttk.Label(
            metrics_row,
            textvariable=self.video_codes_var,
            font=("Segoe UI", 8, "bold"),
            foreground=c["accent_green"],
        ).pack(side="left")

        # ==============================================================
        # CỘT PHẢI: LOG RIÊNG DÀNH CHO VIDEO SCANNER (CÁO 4 DÒNG)
        # ==============================================================
        right_box = ttk.Frame(self)
        right_box.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        right_box.columnconfigure(0, weight=1)
        right_box.rowconfigure(1, weight=1)

        header_log = ttk.Frame(right_box)
        header_log.grid(row=0, column=0, sticky="ew", pady=(0, 2))
        ttk.Label(
            header_log,
            text="📜 Log Video Scanner:",
            font=("Segoe UI", 8, "bold"),
            foreground=c["accent_purple"],
        ).pack(side="left")

        ttk.Button(
            header_log,
            text="🧹",
            width=3,
            command=self.clear_log,
        ).pack(side="right")

        self.video_log_text = scrolledtext.ScrolledText(
            right_box,
            height=4,
            font=("Consolas", 8),
            wrap=tk.WORD,
            bg=c["bg_console"],
            fg=c["fg_console"],
            insertbackground=c["fg_console"],
            bd=0,
            highlightthickness=1,
            highlightbackground=c["bg_card_border"],
        )
        self.video_log_text.grid(row=1, column=0, sticky="nsew")

        # Thiết lập các thẻ màu chuẩn Catppuccin cho log
        self.video_log_text.tag_config("info", foreground=c["log_info"])
        self.video_log_text.tag_config("success", foreground=c["log_success"])
        self.video_log_text.tag_config("warning", foreground=c["log_warning"])
        self.video_log_text.tag_config("error", foreground=c["log_error"])

    # ------------------------------------------------------------------
    # SỰ KIỆN NÚT BẤM NỘI BỘ
    # ------------------------------------------------------------------
    def _handle_start_scan(self) -> None:
        if callable(self._on_start_scan):
            self._on_start_scan()

    def _handle_stop_scan(self) -> None:
        if callable(self._on_stop_scan):
            self._on_stop_scan()

    def _handle_retry_ocr(self) -> None:
        if callable(self._on_retry_ocr):
            self._on_retry_ocr()

    # ------------------------------------------------------------------
    # CÁC PHƯƠNG THỨC CÔNG KHAI (CHỈ GỌI TRÊN MAIN THREAD)
    # ------------------------------------------------------------------
    def update_telemetry(self, data: dict[str, Any]) -> None:
        """Cập nhật dữ liệu đo lường thời gian thực và trạng thái các nút bấm.

        Chỉ gọi phương thức này trên Main Thread của Tkinter.
        """
        if not isinstance(data, dict):
            return

        if "scanner_status" in data:
            self.scanner_status_var.set(str(data["scanner_status"]))
        if "tesseract_status" in data:
            self.tesseract_status_var.set(str(data["tesseract_status"]))
        if "stream_status" in data:
            self.stream_status_var.set(str(data["stream_status"]))
        if "roi_state" in data:
            self.roi_state_var.set(str(data["roi_state"]))
        if "roi_coords" in data:
            self.roi_coords_var.set(str(data["roi_coords"]))
        if "capture_fps" in data:
            val = data["capture_fps"]
            self.capture_fps_var.set(f"{float(val):.1f} FPS" if isinstance(val, (int, float)) else str(val))
        if "ocr_fps" in data:
            val = data["ocr_fps"]
            self.ocr_fps_var.set(f"{float(val):.1f} FPS" if isinstance(val, (int, float)) else str(val))
        if "video_codes" in data:
            self.video_codes_var.set(str(data["video_codes"]))

        # Bật/tắt nút điều khiển tương ứng với cờ is_running
        is_running = bool(data.get("is_running", False))
        if is_running:
            self.start_scan_btn.config(state=tk.DISABLED)
            self.stop_scan_btn.config(state=tk.NORMAL)
        else:
            self.start_scan_btn.config(state=tk.NORMAL)
            self.stop_scan_btn.config(state=tk.DISABLED)

        # Điều khiển nút Thử lại OCR khi phát hiện tải/khởi tạo OCR thất bại
        tess_text = str(data.get("tesseract_status", "")).lower()
        has_ocr_error = (
            bool(data.get("ocr_error", False))
            or ("lỗi" in tess_text)
            or ("error" in tess_text)
            or ("thất bại" in tess_text)
        )
        if has_ocr_error and not is_running:
            self.retry_ocr_btn.config(state=tk.NORMAL)
        else:
            self.retry_ocr_btn.config(state=tk.DISABLED)

    def set_video_code_count(self, count: int) -> None:
        """Cập nhật số lượng GiftCode nhận diện thành công từ Video."""
        self.video_codes_var.set(str(count))

    def append_log(self, formatted_message: str, tag: str = "info") -> None:
        """Thêm dòng thông báo vào khung log chuyên biệt của Video Scanner.

        Tự động giới hạn tối đa 300 dòng để tiết kiệm bộ nhớ RAM khi ứng dụng
        hoạt động liên tục trong nhiều giờ.
        """
        if not hasattr(self, "video_log_text"):
            return

        chosen_tag = tag if tag in ("info", "success", "warning", "error") else "info"
        self.video_log_text.insert(tk.END, formatted_message, chosen_tag)

        # Kiểm tra và tỉa bớt log nếu vượt quá giới hạn 300 dòng
        try:
            line_count = int(self.video_log_text.index("end-1c").split(".")[0])
            if line_count > 300:
                lines_to_remove = line_count - 300
                self.video_log_text.delete("1.0", f"{lines_to_remove + 1}.0")
        except Exception:
            pass

        self.video_log_text.see(tk.END)

    def clear_log(self) -> None:
        """Xóa sạch toàn bộ nội dung trong khung nhật ký Video Scanner."""
        if hasattr(self, "video_log_text"):
            self.video_log_text.delete("1.0", tk.END)
