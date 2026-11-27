"""Quản lý trạng thái dùng chung của ứng dụng với khóa đồng bộ Thread-safe.

Bảo toàn đầy đủ các cấu trúc dữ liệu cốt lõi của bản gốc:
- `processed_codes` (set)
- `processing_codes` (set)
- `code_queue` (queue.Queue)
- Snapshot Pattern hiện hành (`current_pattern`, `pattern_regex`, `current_prefix`)
"""

from __future__ import annotations

import queue
import re
import threading
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class PatternSnapshot:
    """Bản chụp bất biến (immutable snapshot) của Pattern đang kích hoạt để đọc an toàn từ nhiều thread."""

    name: str
    regex_str: str
    compiled_regex: re.Pattern[str]
    strict_regex: re.Pattern[str]
    prefix: str
    description: str
    raw_dict: dict[str, Any]


def build_pattern_snapshot(pattern_dict: dict[str, Any]) -> PatternSnapshot:
    """Biên dịch và đóng gói Pattern thành snapshot bất biến cho Chat & Video OCR."""
    regex_str = pattern_dict["regex"]
    compiled = re.compile(regex_str)

    cleaned = regex_str
    if cleaned.startswith(r"\b"):
        cleaned = cleaned[2:]
    if cleaned.endswith(r"\b"):
        cleaned = cleaned[:-2]
    strict_compiled = re.compile(f"^{cleaned}$")

    if (
        "structure" in pattern_dict
        and isinstance(pattern_dict["structure"], dict)
        and "prefix" in pattern_dict["structure"]
    ):
        prefix = str(pattern_dict["structure"]["prefix"] or "")
    else:
        prefix = str(pattern_dict.get("prefix", "") or "")

    name = str(pattern_dict.get("name", "Pattern"))
    description = str(pattern_dict.get("description", name))
    return PatternSnapshot(
        name=name,
        regex_str=regex_str,
        compiled_regex=compiled,
        strict_regex=strict_compiled,
        prefix=prefix,
        description=description,
        raw_dict=dict(pattern_dict),
    )


class AppState:
    """Trạng thái trung tâm được chia sẻ an toàn giữa GUI, YouTube Chat, Video OCR và GoPLAY API."""

    def __init__(self, initial_pattern: dict[str, Any]) -> None:
        self._lock = threading.RLock()

        # Bộ chống trùng dùng chung cho mọi nguồn phát hiện (Chat, Video OCR, Thủ công)
        self.processed_codes: set[str] = set()
        self.processing_codes: set[str] = set()
        self.code_queue: queue.Queue[Any] = queue.Queue()

        # Thống kê
        self.video_detected_count: int = 0
        self.chat_detected_count: int = 0

        # Trạng thái đăng nhập GoPLAY
        self.driver: Any = None
        self.user_id: str | None = None
        self.username: str | None = None
        self.user_agent: str | None = None

        # Trạng thái chạy các luồng
        self.chat_running: bool = False
        self.video_running: bool = False
        self.input_running: bool = False

        # Snapshot Pattern hiện hành
        self._pattern_snapshot: PatternSnapshot = build_pattern_snapshot(initial_pattern)

    @property
    def lock(self) -> threading.RLock:
        """Khóa đồng bộ dùng chung khi kiểm tra và cập nhật tập code."""
        return self._lock

    def get_pattern_snapshot(self) -> PatternSnapshot:
        """Lấy bản chụp Pattern hiện tại một cách an toàn từ bất kỳ worker thread nào."""
        with self._lock:
            return self._pattern_snapshot

    def update_pattern(self, pattern_dict: dict[str, Any]) -> PatternSnapshot:
        """Cập nhật Pattern mới an toàn ngay cả khi đang quét Live."""
        snapshot = build_pattern_snapshot(pattern_dict)
        with self._lock:
            self._pattern_snapshot = snapshot
        return snapshot

    def clear_codes(self) -> None:
        """Xóa toàn bộ tập code đã xử lý, đang xử lý và làm rỗng hàng đợi chờ."""
        with self._lock:
            self.processed_codes.clear()
            self.processing_codes.clear()
            self.video_detected_count = 0
            self.chat_detected_count = 0
            while not self.code_queue.empty():
                try:
                    self.code_queue.get_nowait()
                except queue.Empty:
                    break

    def is_authenticated(self) -> bool:
        """Kiểm tra người dùng đã đăng nhập CF GoPLAY thành công hay chưa."""
        with self._lock:
            return bool(self.driver is not None and self.user_id)
