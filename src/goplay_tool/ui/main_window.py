"""Cửa sổ chính của ứng dụng Tool Auto Code Live CF - GoPLAY.

Bảo toàn 100% bố cục, Dark Theme, hệ thống nút bấm, danh sách mã phát hiện,
danh sách kết quả API, quản lý Pattern và cơ chế cập nhật giao diện Thread-safe.
"""

from __future__ import annotations

import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, scrolledtext, ttk
from typing import Any

import pyperclip

from goplay_tool.core.app_state import AppState
from goplay_tool.core.config import ConfigManager, ScannerConfig
from goplay_tool.core.event_bus import EventBus
from goplay_tool.repositories.pattern_repository import PatternRepository, analyze_samples
from goplay_tool.services.codes.code_dispatcher import CodeDispatcher
from goplay_tool.services.codes.code_matcher import CodeMatcher
from goplay_tool.services.goplay.auth_controller import GoPlayAuthController
from goplay_tool.services.goplay.giftcode_client import GoPlayGiftCodeClient
from goplay_tool.services.video.video_controller import VideoScannerController
from goplay_tool.services.youtube_chat.chat_service import YouTubeChatService
from goplay_tool.ui.components.theme import COLORS, apply_dark_theme
from goplay_tool.ui.video_panel import VideoScannerPanel
from goplay_tool.utils.app_paths import get_asset_path
from goplay_tool.utils.logger import VIDEO_RELATED_CATEGORIES, CategorizedLogger, app_logger
from goplay_tool.utils.process_manager import process_manager


class MainWindow:
    """Điều phối toàn bộ giao diện Tkinter và kết nối an toàn với các dịch vụ nền."""

    def __init__(
        self,
        root: tk.Tk,
        config_manager: ConfigManager | None = None,
        pattern_repo: PatternRepository | None = None,
        logger: CategorizedLogger | None = None,
    ) -> None:
        self.root = root
        self.root.title("⚡ Tool Auto Code Live CF - GoPLAY (No API)")
        self.root.geometry("960x780")
        self.root.minsize(780, 640)

        icon_path = get_asset_path("assets/icon.ico")
        if icon_path.exists():
            try:
                self.root.iconbitmap(str(icon_path))
            except Exception:
                pass

        self.logger = logger or app_logger
        self.config_manager = config_manager or ConfigManager()
        self.scanner_config: ScannerConfig = self.config_manager.load()
        self.pattern_repo = pattern_repo or PatternRepository()
        self.event_bus = EventBus()

        # Khởi tạo Pattern ban đầu và AppState dùng chung
        startup_pattern = self.pattern_repo.load_startup_pattern()
        self.patterns: list[dict[str, Any]] = []
        self.current_pattern: dict[str, Any] = dict(startup_pattern)
        self.app_state = AppState(self.current_pattern)

        # Khởi tạo các dịch vụ nền tảng
        self.auth_controller = GoPlayAuthController(
            app_state=self.app_state,
            patterns_dir=str(self.pattern_repo.patterns_dir),
            logger=self.logger,
            on_login_success_cb=lambda uid, uname: self.event_bus.publish(
                "login_success", {"user_id": uid, "username": uname}
            ),
        )
        self.giftcode_client = GoPlayGiftCodeClient(self.app_state)
        self.chat_service = YouTubeChatService(
            app_state=self.app_state,
            logger=self.logger,
            on_text_received=self._on_chat_message,
            on_disconnected=lambda: self.event_bus.publish("chat_disconnected", None),
        )

        # Các thành phần điều phối GiftCode tập trung và mở rộng Video Scanner
        self.code_matcher = CodeMatcher(self.app_state)
        self.code_dispatcher = CodeDispatcher(
            app_state=self.app_state,
            code_matcher=self.code_matcher,
            giftcode_client=self.giftcode_client,
            event_bus=self.event_bus,
            logger=self.logger,
        )
        self.video_controller = VideoScannerController(
            app_state=self.app_state,
            event_bus=self.event_bus,
            code_dispatcher=self.code_dispatcher,
            config=self.scanner_config,
            logger=self.logger,
        )
        self.video_panel: VideoScannerPanel | None = None
        self.input_thread: threading.Thread | None = None
        self._closed = False

        # Đăng ký các sự kiện nội bộ chạy trên Main Thread
        self._register_events()
        self._log_listener = lambda ts, cat, lvl, msg: self.event_bus.publish(
            "log_entry",
            {"timestamp": ts, "category": cat, "level": lvl, "message": msg},
        )
        self.logger.add_listener(self._log_listener)

        # Thiết lập giao diện
        self.setup_gui()

        # Nạp danh sách Pattern lưu trữ
        self.load_patterns()
        self.set_active_pattern(self.current_pattern, save_as_default=False, log=False)

        # Bắt đầu vòng lặp rút sự kiện GUI và queue code trên Main Thread
        self.root.after(25, self._pump_events)
        self.root.after(
            200,
            lambda: self.logger.success(
                "APP",
                f"🚀 Tự động nạp Pattern khởi động: {self.current_pattern.get('name', 'Pattern')} "
                f"(Regex: {self.current_pattern['regex']})",
            ),
        )

    # ------------------------------------------------------------------
    # ĐĂNG KÝ SỰ KIỆN AN TOÀN LUỒNG (MAIN THREAD)
    # ------------------------------------------------------------------
    def _register_events(self) -> None:
        self.event_bus.subscribe("log_entry", self._handle_log_entry_ui)
        self.event_bus.subscribe("login_success", self._handle_login_success_ui)
        self.event_bus.subscribe("chat_disconnected", self._handle_chat_disconnected_ui)
        self.event_bus.subscribe("code_detected", self._handle_code_detected_ui)
        self.event_bus.subscribe("code_result", self._handle_code_result_ui)
        self.event_bus.subscribe("video_telemetry", self._handle_video_telemetry_ui)

    def _pump_events(self) -> None:
        if self._closed:
            return
        self.event_bus.drain(max_events=100)
        self._poll_legacy_code_queue()
        self.root.after(25, self._pump_events)

    # ------------------------------------------------------------------
    # XÂY DỰNG GIAO DIỆN TKINTER DARK MODE
    # ------------------------------------------------------------------
    def setup_gui(self) -> None:
        apply_dark_theme(self.root)
        c = COLORS

        self.main_container = ttk.Frame(self.root, padding="8")
        self.main_container.grid(row=0, column=0, sticky="nsew")

        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)

        self.main_container.columnconfigure(0, weight=1)
        self.main_container.rowconfigure(0, weight=0)  # Header
        self.main_container.rowconfigure(1, weight=6)  # Khu vực chức năng chính 2 cột
        self.main_container.rowconfigure(2, weight=0)  # Khe cắm mở rộng cho Video Scanner Panel
        self.main_container.rowconfigure(3, weight=2)  # Nhật ký hệ thống

        # --- Header ---
        header_frame = ttk.Frame(self.main_container)
        header_frame.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        header_frame.columnconfigure(0, weight=1)

        title_lbl = ttk.Label(header_frame, text="⚡ TOOL AUTO CODE LIVE CF", style="Header.TLabel")
        title_lbl.grid(row=0, column=0, sticky="w")

        self.account_status_var = tk.StringVar(value="🔴 Chưa đăng nhập")
        status_bar = ttk.Label(header_frame, textvariable=self.account_status_var, style="SubHeader.TLabel")
        status_bar.grid(row=0, column=1, sticky="e")

        # --- Lưới 2 cột trung tâm ---
        middle_grid = ttk.Frame(self.main_container)
        middle_grid.grid(row=1, column=0, sticky="nsew", pady=(0, 4))
        middle_grid.columnconfigure(0, weight=1)
        middle_grid.columnconfigure(1, weight=1)
        middle_grid.rowconfigure(0, weight=1)

        # ---------------- CỘT TRÁI ----------------
        left_col = ttk.Frame(middle_grid)
        left_col.grid(row=0, column=0, sticky="nsew", padx=(0, 3))
        left_col.columnconfigure(0, weight=1)
        left_col.rowconfigure(1, weight=1)

        login_frame = ttk.LabelFrame(left_col, text="🔐 Đăng Nhập & YouTube Live", padding="6")
        login_frame.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        login_frame.columnconfigure(1, weight=1)

        ttk.Label(login_frame, text="ID:").grid(row=0, column=0, sticky="w", pady=1)
        self.id_var = tk.StringVar()
        ttk.Entry(login_frame, textvariable=self.id_var).grid(row=0, column=1, sticky="ew", padx=(4, 0), pady=1)

        ttk.Label(login_frame, text="Pass:").grid(row=1, column=0, sticky="w", pady=1)
        self.password_var = tk.StringVar()
        ttk.Entry(login_frame, textvariable=self.password_var, show="*").grid(
            row=1, column=1, sticky="ew", padx=(4, 0), pady=1
        )

        ttk.Label(login_frame, text="URL Live:").grid(row=2, column=0, sticky="w", pady=1)
        self.url_var = tk.StringVar()
        ttk.Entry(login_frame, textvariable=self.url_var).grid(row=2, column=1, sticky="ew", padx=(4, 0), pady=1)

        btn_frame = ttk.Frame(login_frame)
        btn_frame.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        btn_frame.columnconfigure(0, weight=1)
        btn_frame.columnconfigure(1, weight=1)
        btn_frame.columnconfigure(2, weight=1)

        ttk.Button(btn_frame, text="🔑 Login", style="Primary.TButton", command=self.login).grid(
            row=0, column=0, sticky="ew", padx=1
        )
        self.start_btn = ttk.Button(
            btn_frame, text="▶️ Live Chat", style="Success.TButton", command=self.start_tracker
        )
        self.start_btn.grid(row=0, column=1, sticky="ew", padx=1)
        self.stop_btn = ttk.Button(
            btn_frame, text="⏹️ Dừng Chat", style="Danger.TButton", command=self.stop_tracker, state=tk.DISABLED
        )
        self.stop_btn.grid(row=0, column=2, sticky="ew", padx=1)

        # Khung Pattern
        pattern_frame = ttk.LabelFrame(left_col, text="📝 Pattern Code Quét", padding="6")
        pattern_frame.grid(row=1, column=0, sticky="nsew")
        pattern_frame.columnconfigure(0, weight=1)

        ttk.Label(pattern_frame, text="📂 Chọn Pattern lưu sẵn:").pack(anchor="w", pady=(0, 1))
        self.pattern_combo = ttk.Combobox(pattern_frame, state="readonly", font=("Segoe UI", 8))
        self.pattern_combo.pack(fill="x", pady=(0, 3))
        self.pattern_combo.bind("<<ComboboxSelected>>", self.on_pattern_selected)

        pat_btn_row = ttk.Frame(pattern_frame)
        pat_btn_row.pack(fill="x", pady=(0, 3))
        ttk.Button(pat_btn_row, text="⚡ Nạp", command=self.apply_and_set_default_pattern).pack(
            side="left", fill="x", expand=True, padx=1
        )
        ttk.Button(pat_btn_row, text="🔄 Tải lại", command=self.load_patterns).pack(
            side="left", fill="x", expand=True, padx=1
        )
        ttk.Button(pat_btn_row, text="🗑️ Xóa", command=self.delete_saved_pattern).pack(
            side="left", fill="x", expand=True, padx=1
        )

        ttk.Label(pattern_frame, text="Mã mẫu (≥3 mã):", font=("Segoe UI", 8, "italic")).pack(
            anchor="w", pady=(2, 1)
        )
        sample_input_frame = ttk.Frame(pattern_frame)
        sample_input_frame.pack(fill="x", pady=(0, 3))
        self.pattern_var = tk.StringVar()
        ttk.Entry(sample_input_frame, textvariable=self.pattern_var).pack(
            side="left", fill="x", expand=True, padx=(0, 2)
        )
        ttk.Button(sample_input_frame, text="➕ Thêm", command=self.add_sample).pack(side="right")

        sample_list_frame = ttk.Frame(pattern_frame)
        sample_list_frame.pack(fill="both", expand=True, pady=(0, 3))
        self.samples_listbox = tk.Listbox(
            sample_list_frame,
            height=2,
            bg=c["bg_input"],
            fg=c["fg_white"],
            selectbackground="#494d64",
            selectforeground=c["fg_white"],
            bd=0,
            highlightthickness=1,
            highlightbackground=c["bg_card_border"],
            font=("Consolas", 8),
        )
        self.samples_listbox.pack(side="left", fill="both", expand=True)
        samp_scroll = ttk.Scrollbar(sample_list_frame, orient="vertical", command=self.samples_listbox.yview)
        samp_scroll.pack(side="right", fill="y")
        self.samples_listbox.config(yscrollcommand=samp_scroll.set)

        pat_action_row = ttk.Frame(pattern_frame)
        pat_action_row.pack(fill="x", pady=(1, 0))
        ttk.Button(pat_action_row, text="❌ Xóa mẫu", command=self.remove_sample).pack(
            side="left", fill="x", expand=True, padx=1
        )
        ttk.Button(pat_action_row, text="🔍 Phân tích", style="Primary.TButton", command=self.analyze_pattern).pack(
            side="left", fill="x", expand=True, padx=1
        )
        ttk.Button(pat_action_row, text="💾 Lưu", style="Success.TButton", command=self.save_pattern).pack(
            side="left", fill="x", expand=True, padx=1
        )

        self.pattern_result_var = tk.StringVar(value="Đang tải Pattern...")
        ttk.Label(
            pattern_frame,
            textvariable=self.pattern_result_var,
            font=("Segoe UI", 8, "bold"),
            foreground=c["accent_yellow"],
            wraplength=360,
        ).pack(anchor="w", pady=(2, 0))

        # ---------------- CỘT PHẢI ----------------
        right_col = ttk.Frame(middle_grid)
        right_col.grid(row=0, column=1, sticky="nsew", padx=(3, 0))
        right_col.columnconfigure(0, weight=1)
        right_col.rowconfigure(1, weight=1)

        code_mgmt_frame = ttk.LabelFrame(right_col, text="🎯 Nhập Code & Auto API", padding="6")
        code_mgmt_frame.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        code_mgmt_frame.columnconfigure(1, weight=1)

        ttk.Label(code_mgmt_frame, text="Mã thủ công:").grid(row=0, column=0, sticky="w", padx=(0, 2))
        self.manual_code_var = tk.StringVar()
        ttk.Entry(code_mgmt_frame, textvariable=self.manual_code_var).grid(row=0, column=1, sticky="ew", padx=2)
        ttk.Button(code_mgmt_frame, text="⚡ Nhập", style="Primary.TButton", command=self.add_manual_code).grid(
            row=0, column=2, padx=1
        )

        input_ctrl_frame = ttk.Frame(code_mgmt_frame)
        input_ctrl_frame.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(4, 0))
        self.start_input_btn = ttk.Button(
            input_ctrl_frame, text="▶️ Auto Nhập", style="Success.TButton", command=self.start_input_codes
        )
        self.start_input_btn.pack(side="left", fill="x", expand=True, padx=1)
        self.stop_input_btn = ttk.Button(
            input_ctrl_frame,
            text="⏹️ Dừng",
            style="Danger.TButton",
            command=self.stop_input_codes,
            state=tk.DISABLED,
        )
        self.stop_input_btn.pack(side="left", fill="x", expand=True, padx=1)
        ttk.Button(input_ctrl_frame, text="🧹 Xóa danh sách", command=self.clear_all_codes).pack(
            side="left", fill="x", expand=True, padx=1
        )

        lists_frame = ttk.Frame(right_col)
        lists_frame.grid(row=1, column=0, sticky="nsew")
        lists_frame.columnconfigure(0, weight=1)
        lists_frame.columnconfigure(1, weight=1)
        lists_frame.rowconfigure(0, weight=1)

        codes_box_frame = ttk.LabelFrame(lists_frame, text="🔍 Code Phát Hiện", padding="4")
        codes_box_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 2))
        codes_box_frame.columnconfigure(0, weight=1)
        codes_box_frame.rowconfigure(0, weight=1)

        self.codes_listbox = tk.Listbox(
            codes_box_frame,
            bg=c["bg_input"],
            fg=c["fg_white"],
            selectbackground="#494d64",
            selectforeground=c["fg_white"],
            bd=0,
            highlightthickness=1,
            highlightbackground=c["bg_card_border"],
            font=("Consolas", 9, "bold"),
        )
        self.codes_listbox.grid(row=0, column=0, sticky="nsew")
        codes_scroll = ttk.Scrollbar(codes_box_frame, orient="vertical", command=self.codes_listbox.yview)
        codes_scroll.grid(row=0, column=1, sticky="ns")
        self.codes_listbox.config(yscrollcommand=codes_scroll.set)
        self.codes_listbox.bind("<Double-1>", self.on_code_double_click)

        results_box_frame = ttk.LabelFrame(lists_frame, text="🎲 Kết Quả API", padding="4")
        results_box_frame.grid(row=0, column=1, sticky="nsew", padx=(2, 0))
        results_box_frame.columnconfigure(0, weight=1)
        results_box_frame.rowconfigure(0, weight=1)

        self.results_listbox = tk.Listbox(
            results_box_frame,
            bg=c["bg_input"],
            fg=c["accent_green"],
            selectbackground="#494d64",
            selectforeground=c["fg_white"],
            bd=0,
            highlightthickness=1,
            highlightbackground=c["bg_card_border"],
            font=("Consolas", 8),
        )
        self.results_listbox.grid(row=0, column=0, sticky="nsew")
        res_scroll = ttk.Scrollbar(results_box_frame, orient="vertical", command=self.results_listbox.yview)
        res_scroll.grid(row=0, column=1, sticky="ns")
        self.results_listbox.config(yscrollcommand=res_scroll.set)

        stats_frame = ttk.Frame(right_col)
        stats_frame.grid(row=2, column=0, sticky="ew", pady=(2, 0))
        stats_frame.columnconfigure(0, weight=1)

        self.status_var = tk.StringVar(value="🔴 Chưa chạy")
        self.total_var = tk.StringVar(value="0")
        self.success_var = tk.StringVar(value="0")

        ttk.Label(
            stats_frame,
            textvariable=self.status_var,
            font=("Segoe UI", 8, "bold"),
            foreground=c["accent_yellow"],
            style="MainBg.TLabel",
        ).grid(row=0, column=0, sticky="w")

        stat_text_frame = ttk.Frame(stats_frame)
        stat_text_frame.grid(row=0, column=1, sticky="e")
        ttk.Label(stat_text_frame, text="Phát hiện: ", style="MainBg.TLabel").pack(side="left")
        ttk.Label(
            stat_text_frame,
            textvariable=self.total_var,
            font=("Segoe UI", 8, "bold"),
            foreground=c["accent_blue"],
            style="MainBg.TLabel",
        ).pack(side="left", padx=(0, 6))
        ttk.Label(stat_text_frame, text="Thành công: ", style="MainBg.TLabel").pack(side="left")
        ttk.Label(
            stat_text_frame,
            textvariable=self.success_var,
            font=("Segoe UI", 8, "bold"),
            foreground=c["accent_green"],
            style="MainBg.TLabel",
        ).pack(side="left")

        # --- Khung chứa Video Scanner Panel ---
        self.video_slot_frame = ttk.Frame(self.main_container)
        self.video_slot_frame.grid(row=2, column=0, sticky="nsew", pady=(0, 4))
        self.video_slot_frame.columnconfigure(0, weight=1)
        self.video_slot_frame.rowconfigure(0, weight=1)

        self.video_panel = VideoScannerPanel(
            self.video_slot_frame,
            on_start_scan=self.start_video_scanner,
            on_stop_scan=self.stop_video_scanner,
            on_retry_ocr=self.retry_video_ocr,
        )
        self.video_panel.grid(row=0, column=0, sticky="nsew")

        # --- Nhật ký hệ thống ---
        log_section = ttk.LabelFrame(self.main_container, text="📜 Nhật Ký Hệ Thống", padding="4")
        log_section.grid(row=3, column=0, sticky="nsew")
        log_section.columnconfigure(0, weight=1)
        log_section.rowconfigure(0, weight=1)

        self.log_text = scrolledtext.ScrolledText(
            log_section,
            height=5,
            font=("Consolas", 8),
            wrap=tk.WORD,
            bg=c["bg_console"],
            fg=c["fg_console"],
            insertbackground=c["fg_console"],
            bd=0,
            highlightthickness=1,
            highlightbackground=c["bg_card_border"],
        )
        self.log_text.grid(row=0, column=0, sticky="nsew")
        self.log_text.tag_config("info", foreground=c["log_info"])
        self.log_text.tag_config("success", foreground=c["log_success"])
        self.log_text.tag_config("warning", foreground=c["log_warning"])
        self.log_text.tag_config("error", foreground=c["log_error"])

    # ------------------------------------------------------------------
    # XỬ LÝ LOG & CẬP NHẬT GIAO DIỆN TRÊN MAIN THREAD
    # ------------------------------------------------------------------
    def log_message(self, message: str, level: str = "info", category: str = "APP") -> None:
        """Ghi log tương thích ngược qua bộ Logger phân loại trung tâm."""
        self.logger.log(category, message, level)

    def _handle_log_entry_ui(self, payload: dict[str, str]) -> None:
        if self._closed or not hasattr(self, "log_text"):
            return
        ts = payload["timestamp"]
        cat = payload["category"]
        level = payload["level"]
        msg = payload["message"]

        prefix_icon = {"error": "❌", "success": "✅", "warning": "⚠️"}.get(level, "ℹ️")
        tag = level if level in ("error", "success", "warning") else "info"
        formatted = f"[{ts}] [{cat}] {prefix_icon} {msg}\n"
        self.log_text.insert(tk.END, formatted, tag)
        self.log_text.see(tk.END)

        if self.video_panel is not None and cat in VIDEO_RELATED_CATEGORIES:
            self.video_panel.append_log(formatted, tag)

    def _handle_login_success_ui(self, payload: dict[str, str]) -> None:
        uid = payload["user_id"]
        uname = payload["username"]
        self.account_status_var.set(f"🟢 ID {uid} ({uname})")
        self.start_input_btn.config(state=tk.NORMAL)

    def _handle_chat_disconnected_ui(self, _payload: Any) -> None:
        self.status_var.set("🔴 Đã ngắt")
        self.start_btn.config(state=tk.NORMAL)
        self.stop_btn.config(state=tk.DISABLED)

    def _handle_code_detected_ui(self, payload: dict[str, Any]) -> None:
        code = payload["code"]
        source = payload.get("source", "CHAT")
        self.codes_listbox.insert(0, code)
        self.update_stats()
        if self.video_panel is not None:
            self.video_panel.set_video_code_count(self.app_state.video_detected_count)
        self.logger.success("GIFTCODE", f"🔍 Phát hiện code mới ({source}): {code}")

    def _handle_code_result_ui(self, payload: dict[str, Any]) -> None:
        code = payload["code"]
        message = payload["message"]
        result_code = payload["result_code"]

        self.results_listbox.insert(0, f"{code}: {message}")
        for i in range(self.codes_listbox.size()):
            if self.codes_listbox.get(i) == code:
                self.codes_listbox.delete(i)
                break

        if result_code == 0:
            level = "success"
        elif result_code == -1:
            level = "warning"
        else:
            level = "error"

        self.logger.log("GIFTCODE", f"Kết quả nhập Code {code}: {message}", level)
        self.update_stats()

    def _handle_video_telemetry_ui(self, payload: dict[str, Any]) -> None:
        """Cập nhật dữ liệu đo lường Video Scanner từ luồng nền lên giao diện."""
        if self._closed or self.video_panel is None:
            return
        data = dict(payload)
        if not data.get("roi_coords"):
            data["roi_coords"] = "Chưa khóa"
        self.video_panel.update_telemetry(data)

    # ------------------------------------------------------------------
    # XỬ LÝ CODE & PIPELINE TƯƠNG THÍCH NGƯỢC
    # ------------------------------------------------------------------
    def _on_chat_message(self, message: str) -> None:
        """Nhận tin nhắn từ YouTubeChatService và chuyển cho CodeDispatcher (hoặc fallback queue)."""
        if self.code_dispatcher is not None:
            self.code_dispatcher.submit_text(message, source="CHAT")
            return

        snapshot = self.app_state.get_pattern_snapshot()
        msg_upper = message.upper()
        prefix = snapshot.prefix.upper() if snapshot.prefix else ""
        if not prefix or prefix in msg_upper:
            for code in snapshot.compiled_regex.findall(msg_upper):
                with self.app_state.lock:
                    if (
                        code not in self.app_state.processed_codes
                        and code not in self.app_state.processing_codes
                    ):
                        self.app_state.code_queue.put((time.time(), code))

    def _poll_legacy_code_queue(self) -> None:
        """Rút `code_queue` nếu chưa gắn `CodeDispatcher` chuyên biệt."""
        if self.code_dispatcher is not None:
            return
        while not self.app_state.code_queue.empty():
            try:
                item = self.app_state.code_queue.get_nowait()
            except queue.Empty:
                break
            code = item[1] if isinstance(item, tuple) else str(item)
            with self.app_state.lock:
                if code in self.app_state.processed_codes:
                    continue
                self.app_state.processed_codes.add(code)
                should_redeem = (
                    not self.app_state.input_running
                    and self.app_state.is_authenticated()
                    and code not in self.app_state.processing_codes
                )
                if should_redeem:
                    self.app_state.processing_codes.add(code)

            self._handle_code_detected_ui({"code": code, "source": "CHAT"})
            if should_redeem:
                threading.Thread(target=self.process_single_code, args=(code,), daemon=True).start()

    def process_single_code(self, code: str) -> None:
        """Gửi API nhập 1 mã duy nhất lên CF GoPLAY."""
        try:
            self.logger.info("GIFTCODE", f"⚡ Đang gửi API nhập Code: {code}")
            result_message, result_code = self.giftcode_client.check_giftcode(code)
            self.event_bus.publish(
                "code_result",
                {"code": code, "message": result_message, "result_code": result_code},
            )
        except Exception as e:
            self.logger.error("ERROR", f"Lỗi xử lý code {code}: {str(e)}")
        finally:
            with self.app_state.lock:
                self.app_state.processing_codes.discard(code)

    def add_manual_code(self) -> None:
        """Nhập GiftCode thủ công, kiểm tra đúng Regex hiện hành và đẩy vào hệ thống xử lý chung."""
        code = self.manual_code_var.get().strip().upper()
        if not code:
            messagebox.showwarning("Cảnh báo", "Vui lòng nhập Code!")
            return

        snapshot = self.app_state.get_pattern_snapshot()
        if not snapshot.strict_regex.match(code):
            messagebox.showwarning(
                "Cảnh báo",
                f"Code không đúng định dạng!\nĐịnh dạng hiện hành: {snapshot.description}",
            )
            return

        if self.code_dispatcher is not None:
            accepted = self.code_dispatcher.submit_code(code, source="MANUAL")
            if not accepted:
                messagebox.showwarning("Cảnh báo", "Code này đã có trong danh sách!")
                return
            self.manual_code_var.set("")
            if not self.app_state.is_authenticated():
                self.logger.warning("GOPLAY", "⚠️ Chưa đăng nhập! Bấm 'Login' để tự động nhập code")
            return

        with self.app_state.lock:
            if code in self.app_state.processed_codes:
                messagebox.showwarning("Cảnh báo", "Code này đã có trong danh sách!")
                return
            self.app_state.processed_codes.add(code)
            should_redeem = (
                self.app_state.is_authenticated()
                and not self.app_state.input_running
                and code not in self.app_state.processing_codes
            )
            if should_redeem:
                self.app_state.processing_codes.add(code)

        self.codes_listbox.insert(0, code)
        self.logger.info("GIFTCODE", f"➕ Thêm Code thủ công: {code}")
        self.update_stats()
        self.manual_code_var.set("")

        if should_redeem:
            threading.Thread(target=self.process_single_code, args=(code,), daemon=True).start()
        elif not self.app_state.is_authenticated():
            self.logger.warning("GOPLAY", "⚠️ Chưa đăng nhập! Bấm 'Login' để tự động nhập code")

    def start_input_codes(self) -> None:
        """Bật worker tự động nhập tuần tự các mã đang chờ trong danh sách phát hiện."""
        if not self.app_state.is_authenticated():
            messagebox.showerror("Lỗi", "Vui lòng đăng nhập trước khi bật tự động nhập code!")
            return

        with self.app_state.lock:
            self.app_state.input_running = True
        self.start_input_btn.config(state=tk.DISABLED)
        self.stop_input_btn.config(state=tk.NORMAL)
        self.input_thread = threading.Thread(
            target=self._input_code_worker,
            daemon=True,
            name="AutoInputWorker",
        )
        self.input_thread.start()
        self.logger.success("GIFTCODE", "🚀 Bắt đầu tự động nhập code trực tiếp")

    def stop_input_codes(self) -> None:
        with self.app_state.lock:
            self.app_state.input_running = False
        self.start_input_btn.config(state=tk.NORMAL)
        self.stop_input_btn.config(state=tk.DISABLED)
        self.logger.info("GIFTCODE", "⏹️ Đã dừng tự động nhập code")

    def _input_code_worker(self) -> None:
        """Worker lấy mã chờ trên giao diện một cách Thread-safe thông qua sự kiện đồng bộ."""
        while self.app_state.input_running and not self._closed:
            try:
                fetched_event = threading.Event()
                holder: list[str | None] = [None]

                def fetch_top_code() -> None:
                    try:
                        if not self._closed and self.codes_listbox.size() > 0:
                            holder[0] = self.codes_listbox.get(0)
                    finally:
                        fetched_event.set()

                self.root.after(0, fetch_top_code)
                fetched_event.wait(timeout=1.0)
                code_to_process = holder[0]

                if code_to_process:
                    should_run = False
                    with self.app_state.lock:
                        if code_to_process not in self.app_state.processing_codes:
                            self.app_state.processing_codes.add(code_to_process)
                            should_run = True
                    if should_run:
                        self.process_single_code(code_to_process)
                    time.sleep(0.4)
                else:
                    time.sleep(0.5)
            except Exception as e:
                self.logger.error("ERROR", f"Lỗi khi tự động nhập: {str(e)}")
                time.sleep(1.0)

    # ------------------------------------------------------------------
    # TIỆN ÍCH CLIPBOARD, THỐNG KÊ & XÓA DANH SÁCH
    # ------------------------------------------------------------------
    def on_code_double_click(self, _event: Any = None) -> None:
        selection = self.codes_listbox.curselection()
        if selection:
            code = self.codes_listbox.get(selection[0])
            pyperclip.copy(code)
            self.logger.info("APP", f"📋 Đã copy code: {code}")

    def copy_all_codes(self) -> None:
        with self.app_state.lock:
            codes_sorted = sorted(self.app_state.processed_codes)
        if not codes_sorted:
            messagebox.showinfo("Thông báo", "Chưa có Code nào để copy!")
            return
        try:
            pyperclip.copy("\n".join(codes_sorted))
            self.logger.success("APP", "✅ Đã copy tất cả Code vào clipboard")
            messagebox.showinfo("Thành công", f"Đã copy {len(codes_sorted)} Code vào clipboard!")
        except Exception as e:
            self.logger.error("ERROR", f"Lỗi khi copy tất cả code: {str(e)}")

    def clear_all_codes(self) -> None:
        if messagebox.askyesno("Xác nhận", "Bạn có chắc muốn xóa tất cả danh sách code hiện tại?"):
            self.app_state.clear_codes()
            self.codes_listbox.delete(0, tk.END)
            self.results_listbox.delete(0, tk.END)
            if self.video_panel is not None:
                self.video_panel.set_video_code_count(0)
            self.logger.info("APP", "🧹 Đã xóa tất cả danh sách code")
            self.update_stats()

    def update_stats(self) -> None:
        try:
            with self.app_state.lock:
                total_detected = len(self.app_state.processed_codes)
            success_count = 0
            for i in range(self.results_listbox.size()):
                item_text = self.results_listbox.get(i).lower()
                if "thành công" in item_text or "chúc mừng" in item_text:
                    success_count += 1
            self.total_var.set(str(total_detected))
            self.success_var.set(str(success_count))
        except Exception:
            pass

    # ------------------------------------------------------------------
    # ĐIỀU KHIỂN ĐĂNG NHẬP & YOUTUBE CHAT SCANNER
    # ------------------------------------------------------------------
    def login(self) -> None:
        account_id = self.id_var.get().strip()
        password = self.password_var.get().strip()
        if not account_id or not password:
            messagebox.showerror("Lỗi", "Vui lòng nhập ID và Password")
            return
        self.auth_controller.start_login_async(account_id, password)

    def start_tracker(self) -> None:
        youtube_url = self.url_var.get().strip()
        if not youtube_url:
            messagebox.showerror("Lỗi", "Vui lòng nhập URL YouTube Live")
            return
        try:
            # Nếu Video Scanner không đang chạy thì làm sạch tập code cho phiên Live mới;
            # nếu Video Scanner đang chạy cùng phiên thì giữ nguyên bộ chống trùng dùng chung!
            with self.app_state.lock:
                if not self.app_state.video_running:
                    self.app_state.processed_codes.clear()
                    self.app_state.processing_codes.clear()

            self.chat_service.start(youtube_url)
            self.status_var.set("🟢 Đang theo dõi Chat...")
            self.start_btn.config(state=tk.DISABLED)
            self.stop_btn.config(state=tk.NORMAL)

            snapshot = self.app_state.get_pattern_snapshot()
            self.logger.success("YOUTUBE_CHAT", f"✅ Bắt đầu theo dõi Live Chat | Pattern: {snapshot.name}")
            self.logger.info("YOUTUBE_CHAT", "⚡ Code mới sẽ tự động được nhập trực tiếp!")
        except ValueError as ve:
            messagebox.showerror("Lỗi", str(ve))
        except Exception as e:
            self.status_var.set("🔴 Lỗi kết nối")
            self.start_btn.config(state=tk.NORMAL)
            self.stop_btn.config(state=tk.DISABLED)
            self.logger.error("YOUTUBE_CHAT", f"❌ Lỗi khởi tạo Live Chat: {str(e)}")

    def stop_tracker(self) -> None:
        self.chat_service.stop(silent=False)
        self.status_var.set("🔴 Đã dừng")
        self.start_btn.config(state=tk.NORMAL)
        self.stop_btn.config(state=tk.DISABLED)

    # ------------------------------------------------------------------
    # ĐIỀU KHIỂN VIDEO OCR AUTO ROI SCANNER
    # ------------------------------------------------------------------
    def start_video_scanner(self) -> None:
        """Khởi chạy quét GiftCode từ luồng livestream qua Video OCR Auto ROI Scanner."""
        youtube_url = self.url_var.get().strip()
        if not youtube_url:
            messagebox.showerror("Lỗi", "Vui lòng nhập URL YouTube Live để quét Video!")
            return
        try:
            with self.app_state.lock:
                if not self.app_state.chat_running:
                    self.app_state.processed_codes.clear()
                    self.app_state.processing_codes.clear()

            if self.video_controller is not None:
                self.video_controller.start(youtube_url)
        except Exception as e:
            self.logger.error("VIDEO", f"Lỗi khởi chạy Video Scanner: {str(e)}")
            messagebox.showerror("Lỗi", f"Không thể bật Video Scanner:\n{str(e)}")

    def stop_video_scanner(self) -> None:
        """Dừng quét Video OCR và giải phóng toàn bộ tài nguyên."""
        if self.video_controller is not None:
            self.video_controller.stop()

    def retry_video_ocr(self) -> None:
        """Thử lại thiết lập Tesseract OCR khi mạng hoặc môi trường vừa được khắc phục."""
        if self.video_controller is not None:
            if hasattr(self.video_controller, "retry_ocr_setup"):
                self.video_controller.retry_ocr_setup()
            else:
                youtube_url = self.url_var.get().strip()
                if youtube_url:
                    self.start_video_scanner()

    # ------------------------------------------------------------------
    # QUẢN LÝ PATTERN REGEX
    # ------------------------------------------------------------------
    def set_active_pattern(
        self,
        pattern_dict: dict[str, Any],
        save_as_default: bool = False,
        log: bool = True,
    ) -> None:
        try:
            snapshot = self.app_state.update_pattern(pattern_dict)
            self.current_pattern = dict(pattern_dict)
            self.pattern_result_var.set(f"🎯 Đang dùng: {snapshot.description}")

            if save_as_default:
                self.pattern_repo.save_active_pattern(pattern_dict)
                if log:
                    self.logger.success(
                        "APP",
                        f"⭐ Kích hoạt & lưu MẶC ĐỊNH: {snapshot.name} (Regex: {snapshot.regex_str})",
                    )
            elif log:
                self.logger.success(
                    "APP",
                    f"🎯 Kích hoạt Pattern: {snapshot.name} (Regex: {snapshot.regex_str})",
                )
        except Exception as e:
            self.logger.error("ERROR", f"Lỗi khi áp dụng pattern: {str(e)}")

    def on_pattern_selected(self, _event: Any = None) -> None:
        self.apply_and_set_default_pattern()

    def apply_and_set_default_pattern(self) -> None:
        if not self.patterns:
            return
        idx = self.pattern_combo.current()
        if 0 <= idx < len(self.patterns):
            selected = self.patterns[idx]
            self.set_active_pattern(selected, save_as_default=True, log=True)
            if selected.get("samples"):
                self.samples_listbox.delete(0, tk.END)
                for sample in selected["samples"]:
                    self.samples_listbox.insert(tk.END, sample)

    def load_patterns(self) -> None:
        try:
            active_regex = self.current_pattern.get("regex", "")
            patterns, active_idx, warnings = self.pattern_repo.list_patterns(active_regex=active_regex)
            self.patterns = patterns
            for warn in warnings:
                self.logger.warning("APP", warn)

            pattern_names = [f"⭐ {self.patterns[0]['name']}"]
            for p in self.patterns[1:]:
                pattern_names.append(f"📁 {p.get('name', p.get('file_name', 'Pattern'))}")
            self.pattern_combo["values"] = pattern_names
            self.pattern_combo.current(active_idx)

            if len(self.patterns) > 1:
                self.logger.info("APP", f"✅ Đã nạp {len(self.patterns) - 1} pattern lưu trữ")
        except Exception as e:
            self.logger.error("ERROR", f"Lỗi khi tải patterns: {str(e)}")

    def delete_saved_pattern(self) -> None:
        if not self.patterns:
            return
        idx = self.pattern_combo.current()
        if idx == 0:
            messagebox.showinfo("Thông báo", "Không thể xóa Pattern mặc định hệ thống!")
            return
        if 0 < idx < len(self.patterns):
            target = self.patterns[idx]
            file_name = target.get("file_name")
            if file_name and messagebox.askyesno(
                "Xác nhận", f"Bạn có chắc muốn xóa file pattern '{file_name}'?"
            ):
                try:
                    self.pattern_repo.delete_pattern_file(file_name)
                    self.logger.info("APP", f"🗑️ Đã xóa pattern {file_name}")
                    self.load_patterns()
                    self.set_active_pattern(self.patterns[0], save_as_default=True, log=True)
                except Exception as e:
                    self.logger.error("ERROR", f"Không thể xóa file pattern: {str(e)}")

    def add_sample(self) -> None:
        sample = self.pattern_var.get().strip().upper()
        if not sample:
            messagebox.showwarning("Cảnh báo", "Vui lòng nhập Code mẫu!")
            return
        existing = [self.samples_listbox.get(i) for i in range(self.samples_listbox.size())]
        if sample not in existing:
            self.samples_listbox.insert(tk.END, sample)
            self.pattern_var.set("")
            self.logger.info("APP", f"✅ Thêm Code mẫu: {sample}")
        else:
            messagebox.showwarning("Cảnh báo", "Code mẫu này đã tồn tại!")

    def remove_sample(self) -> None:
        selection = self.samples_listbox.curselection()
        if not selection:
            messagebox.showwarning("Cảnh báo", "Vui lòng chọn Code mẫu cần xóa!")
            return
        sample = self.samples_listbox.get(selection[0])
        self.samples_listbox.delete(selection[0])
        self.logger.info("APP", f"❌ Đã xóa Code mẫu: {sample}")

    def analyze_pattern(self) -> None:
        samples = [
            self.samples_listbox.get(i).strip().upper()
            for i in range(self.samples_listbox.size())
            if self.samples_listbox.get(i).strip()
        ]
        if len(samples) < 3:
            messagebox.showwarning("Cảnh báo", "Cần ít nhất 3 Code mẫu để phân tích chính xác!")
            return
        try:
            analyzed = analyze_samples(samples)
            self.set_active_pattern(analyzed, save_as_default=False, log=False)
            self.logger.success("APP", f"✅ Phân tích tạm thời cho {len(samples)} Code mẫu")
            self.logger.info("APP", f"⚡ Regex: {analyzed['regex']} | Mô tả: {analyzed['description']}")
            messagebox.showinfo(
                "Thành công",
                f"Đã phân tích xong!\nRegex: {analyzed['regex']}\n"
                f"Mô tả: {analyzed['description']}\n\n👉 Bấm 'Lưu' để ghi nhớ!",
            )
        except Exception as e:
            self.logger.error("ERROR", f"Lỗi phân tích Code mẫu: {str(e)}")
            messagebox.showerror("Lỗi", f"Không thể phân tích Code mẫu:\n{str(e)}")

    def save_pattern(self) -> None:
        if not self.current_pattern:
            messagebox.showwarning("Cảnh báo", "Vui lòng phân tích mã mẫu trước khi lưu!")
            return
        try:
            snapshot = self.app_state.get_pattern_snapshot()
            file_name, saved_dict = self.pattern_repo.save_custom_pattern(
                self.current_pattern, prefix=snapshot.prefix
            )
            self.logger.success("APP", f"✅ Đã lưu Pattern '{saved_dict['name']}'!")
            self.load_patterns()
            for idx, p in enumerate(self.patterns):
                if p.get("file_name") == file_name:
                    self.pattern_combo.current(idx)
                    self.set_active_pattern(p, save_as_default=False, log=False)
                    break
            messagebox.showinfo("Thành công", f"Đã lưu thành công Pattern:\n{file_name}")
        except Exception as e:
            self.logger.error("ERROR", f"Lỗi khi lưu pattern: {str(e)}")
            messagebox.showerror("Lỗi", f"Không thể lưu pattern:\n{str(e)}")

    # ------------------------------------------------------------------
    # ĐÓNG ỨNG DỤNG & DỌN DẸP TÀI NGUYÊN
    # ------------------------------------------------------------------
    def on_closing(self) -> None:
        self._closed = True
        self.logger.remove_listener(self._log_listener)
        with self.app_state.lock:
            self.app_state.input_running = False
        try:
            self.chat_service.stop(silent=True)
        except Exception:
            pass
        if self.video_controller is not None:
            try:
                self.video_controller.stop()
            except Exception:
                pass
        try:
            self.auth_controller.close()
        except Exception:
            pass
        try:
            process_manager.cleanup_all()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass
