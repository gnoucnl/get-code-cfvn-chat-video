"""Hệ thống ghi nhật ký (Logging) phân loại và bảo mật thông tin nhạy cảm.

Hỗ trợ đầy đủ các phân loại bắt buộc:
- APP
- YOUTUBE_CHAT
- VIDEO
- FFMPEG
- OCR
- ROI
- GIFTCODE
- GOPLAY
- ERROR

Tuyệt đối không ghi mật khẩu, cookie, token xác thực vào file log hoặc giao diện.
"""

from __future__ import annotations

import logging
import re
import threading
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable

from goplay_tool.utils.app_paths import get_logs_dir

LOG_CATEGORIES = (
    "APP",
    "YOUTUBE_CHAT",
    "VIDEO",
    "FFMPEG",
    "OCR",
    "ROI",
    "GIFTCODE",
    "GOPLAY",
    "ERROR",
)

VIDEO_RELATED_CATEGORIES = frozenset({"VIDEO", "FFMPEG", "OCR", "ROI"})

# Các mẫu regex để che dữ liệu nhạy cảm nếu vô tình xuất hiện trong chuỗi log
_SENSITIVE_PATTERNS = [
    re.compile(r"(?i)(password|passwd|pwd|pass)\s*[:=]\s*(['\"]?)[^'\"\s,&]+(\2)"),
    re.compile(r"(?i)(cookie|set-cookie|authorization|usertoken|captchatoken|token)\s*[:=]\s*(['\"]?)[^'\"\n]+(\2)"),
]


def redact_sensitive(text: str) -> str:
    """Ẩn toàn bộ mật khẩu, cookie hoặc dữ liệu xác thực khỏi nội dung log."""
    if not text:
        return ""
    sanitized = str(text)
    for pattern in _SENSITIVE_PATTERNS:
        sanitized = pattern.sub(r"\1=***REDACTED***", sanitized)
    return sanitized


LogListener = Callable[[str, str, str, str], None]
# Signature: (timestamp_hms, category, level, message)


class CategorizedLogger:
    """Bộ quản lý log tập trung, an toàn đa luồng, ghi đồng thời ra file và đẩy sự kiện lên UI."""

    def __init__(self, log_dir: Path | None = None) -> None:
        self._lock = threading.RLock()
        self._listeners: list[LogListener] = []
        self._file_logger = logging.getLogger("goplay_tool")
        self._file_logger.setLevel(logging.DEBUG)
        self._file_logger.propagate = False

        if not self._file_logger.handlers:
            try:
                target_dir = log_dir or get_logs_dir()
                target_dir.mkdir(parents=True, exist_ok=True)
                log_file = target_dir / "goplay_tool.log"
                handler = RotatingFileHandler(
                    log_file,
                    maxBytes=2 * 1024 * 1024,  # Tối đa 2MB/file để tiết kiệm ổ cứng
                    backupCount=3,
                    encoding="utf-8",
                )
                formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
                handler.setFormatter(formatter)
                self._file_logger.addHandler(handler)
            except Exception:
                # Nếu môi trường sandbox/test hạn chế ghi đĩa, vẫn hoạt động bình thường trên bộ nhớ
                self._file_logger.addHandler(logging.NullHandler())

    def add_listener(self, listener: LogListener) -> None:
        """Đăng ký hàm callback nhận log (ví dụ: đẩy qua EventBus về main thread của GUI)."""
        with self._lock:
            if listener not in self._listeners:
                self._listeners.append(listener)

    def remove_listener(self, listener: LogListener) -> None:
        """Hủy đăng ký hàm callback nhận log."""
        with self._lock:
            if listener in self._listeners:
                self._listeners.remove(listener)

    def log(self, category: str, message: str, level: str = "info") -> None:
        """Ghi nhận một bản ghi log có phân loại, timestamp và lọc dữ liệu nhạy cảm."""
        norm_category = category.upper().strip() if category else "APP"
        if norm_category not in LOG_CATEGORIES:
            norm_category = "APP"

        norm_level = level.lower().strip() if level else "info"
        safe_msg = redact_sensitive(message)
        timestamp_hms = datetime.now().strftime("%H:%M:%S")

        file_line = f"[{norm_category}] {safe_msg}"
        if norm_level == "error" or norm_category == "ERROR":
            self._file_logger.error(file_line)
        elif norm_level == "warning":
            self._file_logger.warning(file_line)
        else:
            self._file_logger.info(file_line)

        with self._lock:
            listeners_snapshot = list(self._listeners)

        for listener in listeners_snapshot:
            try:
                listener(timestamp_hms, norm_category, norm_level, safe_msg)
            except Exception:
                pass

    def info(self, category: str, message: str) -> None:
        self.log(category, message, "info")

    def success(self, category: str, message: str) -> None:
        self.log(category, message, "success")

    def warning(self, category: str, message: str) -> None:
        self.log(category, message, "warning")

    def error(self, category: str, message: str) -> None:
        self.log(category, message, "error")


# Singleton mặc định cho toàn ứng dụng
app_logger = CategorizedLogger()
