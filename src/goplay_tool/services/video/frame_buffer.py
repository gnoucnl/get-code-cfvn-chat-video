"""Bộ đệm khung hình tối ưu RAM (Latest-Frame-Only Ring Buffer).

Tuân thủ nghiêm ngặt yêu cầu tối ưu bộ nhớ:
- Mặc định chỉ lưu duy nhất 1 frame mới nhất trong RAM (`capacity = 1`).
- Nếu OCR chưa xử lý xong frame cũ, ghi đè ngay bằng frame mới nhất và giải phóng tham chiếu frame cũ.
- Tuyệt đối không tạo hàng đợi tích trữ hàng trăm frame.
- Không sao chép mảng ảnh nếu không cần thiết.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass

import numpy as np


@dataclass(slots=True)
class FramePacket:
    """Gói dữ liệu một khung hình đã giải mã kèm siêu dữ liệu kích thước và thời gian."""

    frame_id: int
    timestamp: float
    frame: np.ndarray
    width: int
    height: int


class FrameBuffer:
    """Bộ đệm giữ khung hình mới nhất với cơ chế bỏ qua frame trễ (drop-old-frame)."""

    def __init__(self, max_size: int = 1) -> None:
        # Khóa cứng kích thước tối đa <= 2 để bảo vệ RAM tuyệt đối
        self._max_size = max(1, min(int(max_size), 2))
        self._lock = threading.Condition()
        self._buffer: deque[FramePacket] = deque(maxlen=self._max_size)
        self._seq: int = 0
        self._dropped_frames: int = 0
        self._last_put_time: float = 0.0
        self._fps_timestamps: deque[float] = deque(maxlen=20)

    @property
    def max_size(self) -> int:
        return self._max_size

    @property
    def dropped_frames(self) -> int:
        with self._lock:
            return self._dropped_frames

    def put(self, frame: np.ndarray, timestamp: float | None = None) -> FramePacket:
        """Đẩy frame mới vào bộ đệm; nếu đầy thì loại bỏ ngay frame cũ chưa kịp đọc."""
        if frame is None or frame.size == 0:
            raise ValueError("Frame rỗng không hợp lệ")

        h, w = frame.shape[:2]
        now = time.monotonic() if timestamp is None else timestamp

        with self._lock:
            if len(self._buffer) >= self._max_size:
                self._dropped_frames += 1
                self._buffer.popleft()

            self._seq += 1
            packet = FramePacket(
                frame_id=self._seq,
                timestamp=now,
                frame=frame,
                width=int(w),
                height=int(h),
            )
            self._buffer.append(packet)
            self._last_put_time = now
            self._fps_timestamps.append(now)
            self._lock.notify_all()
            return packet

    def get_latest(self, after_frame_id: int = 0, timeout: float = 0.0) -> FramePacket | None:
        """Lấy frame mới nhất có `frame_id > after_frame_id` mà không tạo bản sao ảnh thừa."""
        deadline = time.monotonic() + max(0.0, timeout)
        with self._lock:
            while True:
                if self._buffer and self._buffer[-1].frame_id > after_frame_id:
                    # Luôn lấy phần tử cuối cùng (frame mới nhất) và giải phóng phần tử cũ hơn nếu có
                    latest = self._buffer[-1]
                    while len(self._buffer) > 1:
                        self._buffer.popleft()
                        self._dropped_frames += 1
                    return latest

                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._lock.wait(timeout=remaining)

    def peek_latest_timestamp(self) -> float:
        """Trả về thời điểm monotonic nhận được frame gần nhất (phục vụ Watchdog)."""
        with self._lock:
            return self._last_put_time

    def size(self) -> int:
        """Số lượng frame hiện đang giữ trong RAM (0, 1 hoặc tối đa 2)."""
        with self._lock:
            return len(self._buffer)

    def get_capture_fps(self) -> float:
        """Ước tính FPS đầu vào dựa trên cửa sổ thời gian ngắn gần nhất."""
        with self._lock:
            if len(self._fps_timestamps) < 2:
                return 0.0
            elapsed = self._fps_timestamps[-1] - self._fps_timestamps[0]
            if elapsed <= 0:
                return 0.0
            return (len(self._fps_timestamps) - 1) / elapsed

    def clear(self) -> None:
        """Xóa toàn bộ tham chiếu frame để giải phóng bộ nhớ ngay lập tức."""
        with self._lock:
            self._buffer.clear()
            self._fps_timestamps.clear()
            self._last_put_time = 0.0
            self._lock.notify_all()
