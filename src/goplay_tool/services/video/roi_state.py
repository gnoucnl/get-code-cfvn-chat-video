"""Định nghĩa trạng thái Auto ROI, Bounding Box và bộ xác thực ứng viên 2of3.

Tuân thủ nghiêm ngặt các quy tắc:
- Tọa độ BoundingBox và chuẩn hóa `[0.0, 1.0]`.
- Tính toán IoU và tỷ lệ khoảng cách tâm `center_distance_ratio`.
- Cơ chế 2of3 lọc nhiễu trước khi khóa ROI nhưng không làm trễ việc nạp mã.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from enum import Enum


class ROIState(str, Enum):
    """Các trạng thái của máy trạng thái Auto ROI."""

    IDLE = "IDLE"  # Chưa khởi chạy hoặc đã reset
    FULL_SCAN = "FULL_SCAN"  # Quét toàn bộ khung hình để tìm vùng GiftCode
    CANDIDATE = "CANDIDATE"  # Đã phát hiện 1 quan sát GiftCode tiềm năng, đang chờ xác thực 2of3
    LOCKED = "LOCKED"  # Đã xác thực đủ 2of3, đang chuyển tiếp để khóa ROI
    TRACK_ROI = "TRACK_ROI"  # Đã khóa vùng ROI, chỉ cắt và quét đúng vùng ROI để tiết kiệm tối đa CPU/RAM
    STOPPED = "STOPPED"  # Đã dừng quét


@dataclass(slots=True)
class BoundingBox:
    """Hộp giới hạn pixel tọa độ nguyên trên khung hình."""

    x: int
    y: int
    width: int
    height: int

    def area(self) -> int:
        """Diện tích pixel của hộp giới hạn."""
        return max(0, int(self.width)) * max(0, int(self.height))

    def center(self) -> tuple[float, float]:
        """Tọa độ tâm (center_x, center_y) dạng số thực."""
        return (
            float(self.x) + float(self.width) / 2.0,
            float(self.y) + float(self.height) / 2.0,
        )

    def iou(self, other: BoundingBox) -> float:
        """Tính chỉ số Intersection over Union (IoU) giữa 2 hộp giới hạn."""
        x1 = max(self.x, other.x)
        y1 = max(self.y, other.y)
        x2 = min(self.x + self.width, other.x + other.width)
        y2 = min(self.y + self.height, other.y + other.height)

        w = max(0, x2 - x1)
        h = max(0, y2 - y1)
        intersection = w * h
        if intersection <= 0:
            return 0.0

        union = self.area() + other.area() - intersection
        return float(intersection) / float(union) if union > 0 else 0.0

    def center_distance_ratio(self, other: BoundingBox, frame_w: int, frame_h: int) -> float:
        """Khoảng cách Euclid giữa 2 tâm chia cho đường chéo khung hình `hypot(frame_w, frame_h)`."""
        cx1, cy1 = self.center()
        cx2, cy2 = other.center()
        dist = math.hypot(cx1 - cx2, cy1 - cy2)
        diag = math.hypot(float(frame_w), float(frame_h))
        return float(dist / diag) if diag > 0 else 0.0

    def with_padding(self, padding: int, frame_w: int, frame_h: int) -> BoundingBox:
        """Mở rộng hộp giới hạn bằng padding và cắt giới hạn an toàn trong `[0, frame_w]` và `[0, frame_h]`."""
        pad = max(0, int(padding))
        nx = max(0, min(self.x - pad, frame_w))
        ny = max(0, min(self.y - pad, frame_h))
        rx = max(0, min(self.x + self.width + pad, frame_w))
        ry = max(0, min(self.y + self.height + pad, frame_h))
        return BoundingBox(x=nx, y=ny, width=max(0, rx - nx), height=max(0, ry - ny))

    def is_valid_within(self, frame_w: int, frame_h: int, min_size: int = 8) -> bool:
        """Kiểm tra hộp giới hạn có nằm trọn trong khung hình và đạt kích thước tối thiểu hay không."""
        return (
            self.width >= min_size
            and self.height >= min_size
            and self.x >= 0
            and self.y >= 0
            and (self.x + self.width) <= frame_w
            and (self.y + self.height) <= frame_h
        )

    def to_tuple(self) -> tuple[int, int, int, int]:
        """Chuyển thành tuple (x, y, width, height)."""
        return (self.x, self.y, self.width, self.height)


@dataclass
class LockedROI:
    """Thông tin vùng ROI đã được xác thực và khóa thành công."""

    bbox: BoundingBox  # Tọa độ pixel đã bao gồm padding
    raw_bbox: BoundingBox  # Tọa độ pixel gốc trước khi thêm padding
    frame_width: int  # Chiều rộng khung hình tại thời điểm khóa
    frame_height: int  # Chiều cao khung hình tại thời điểm khóa
    norm_x: float  # Tọa độ X chuẩn hóa [0.0, 1.0]
    norm_y: float  # Tọa độ Y chuẩn hóa [0.0, 1.0]
    norm_w: float  # Chiều rộng chuẩn hóa [0.0, 1.0]
    norm_h: float  # Chiều cao chuẩn hóa [0.0, 1.0]
    locked_code: str  # Mã GiftCode kích hoạt việc khóa
    locked_at: float  # Thời điểm khóa (timestamp)

    @classmethod
    def from_bbox(
        cls,
        raw_bbox: BoundingBox,
        padding: int,
        frame_w: int,
        frame_h: int,
        code: str,
    ) -> LockedROI:
        """Khởi tạo LockedROI từ hộp giới hạn ban đầu kèm padding an toàn."""
        padded = raw_bbox.with_padding(padding, frame_w, frame_h)
        fw = float(frame_w) if frame_w > 0 else 1.0
        fh = float(frame_h) if frame_h > 0 else 1.0

        nx = float(padded.x) / fw
        ny = float(padded.y) / fh
        nw = float(padded.width) / fw
        nh = float(padded.height) / fh

        return cls(
            bbox=padded,
            raw_bbox=raw_bbox,
            frame_width=frame_w,
            frame_height=frame_h,
            norm_x=max(0.0, min(nx, 1.0)),
            norm_y=max(0.0, min(ny, 1.0)),
            norm_w=max(0.0, min(nw, 1.0)),
            norm_h=max(0.0, min(nh, 1.0)),
            locked_code=code,
            locked_at=time.time(),
        )

    def project_to_frame(self, frame_w: int, frame_h: int) -> BoundingBox:
        """Quy đổi từ tọa độ chuẩn hóa sang kích thước khung hình mới."""
        px = max(0, min(int(round(self.norm_x * frame_w)), frame_w - 1))
        py = max(0, min(int(round(self.norm_y * frame_h)), frame_h - 1))
        pw = max(1, min(int(round(self.norm_w * frame_w)), frame_w - px))
        ph = max(1, min(int(round(self.norm_h * frame_h)), frame_h - py))
        return BoundingBox(x=px, y=py, width=pw, height=ph)


@dataclass(slots=True)
class CandidateObservation:
    """Quan sát một GiftCode hợp lệ trong một khung hình quét."""

    frame_seq: int
    code: str
    bbox: BoundingBox
    confidence: float
    timestamp: float = field(default_factory=time.time)


class CandidateValidator:
    """Bộ xác thực ứng viên 2of3: Yêu cầu ít nhất 2 lần khớp cùng vị trí và mã trong cửa sổ 3 frame."""

    def __init__(
        self,
        required_hits: int = 2,
        window_frames: int = 3,
        iou_threshold: float = 0.20,
        center_dist_ratio: float = 0.08,
        confidence_threshold: float = 55.0,
    ) -> None:
        self.required_hits = max(2, int(required_hits))
        self.window_frames = max(self.required_hits, int(window_frames))
        self.iou_threshold = max(0.01, float(iou_threshold))
        self.center_dist_ratio = max(0.01, float(center_dist_ratio))
        self.confidence_threshold = max(0.0, float(confidence_threshold))

        self.observations: list[CandidateObservation] = []

    def reset(self) -> None:
        """Xóa toàn bộ lịch sử quan sát ứng viên."""
        self.observations.clear()

    def prune_outdated(self, current_frame_seq: int) -> None:
        """Loại bỏ các quan sát nằm ngoài cửa sổ `window_frames` gần nhất."""
        min_seq = current_frame_seq - self.window_frames + 1
        self.observations = [obs for obs in self.observations if obs.frame_seq >= min_seq]

    def add_observation(
        self,
        obs: CandidateObservation,
        frame_w: int,
        frame_h: int,
    ) -> BoundingBox | None:
        """Ghi nhận một quan sát mới và kiểm tra điều kiện 2of3 để khóa ROI.

        Trả về `BoundingBox` hợp nhất nếu đạt đủ điều kiện khóa ROI, ngược lại trả về `None`.
        """
        if obs.confidence < self.confidence_threshold or not obs.code:
            return None

        # Loại bỏ các quan sát quá hạn so với frame hiện tại
        self.prune_outdated(obs.frame_seq)

        # Thêm quan sát mới vào danh sách
        self.observations.append(obs)

        # Tìm các quan sát khớp với quan sát mới nhất:
        # Cùng chuỗi code sau chuẩn hóa VÀ (IoU >= threshold HOẶC khoảng cách tâm <= threshold)
        norm_code = obs.code.strip().upper()
        matching_obs: list[CandidateObservation] = []

        for candidate in self.observations:
            if candidate.code.strip().upper() != norm_code:
                continue

            # So khớp vị trí với quan sát hiện tại
            iou_val = obs.bbox.iou(candidate.bbox)
            dist_ratio = obs.bbox.center_distance_ratio(candidate.bbox, frame_w, frame_h)

            if iou_val >= self.iou_threshold or dist_ratio <= self.center_dist_ratio:
                matching_obs.append(candidate)

        if len(matching_obs) >= self.required_hits:
            # Hợp nhất bounding box của tất cả các lần quan sát khớp nhau để bao trọn vùng chữ
            min_x = min(m.bbox.x for m in matching_obs)
            min_y = min(m.bbox.y for m in matching_obs)
            max_x = max(m.bbox.x + m.bbox.width for m in matching_obs)
            max_y = max(m.bbox.y + m.bbox.height for m in matching_obs)

            merged_bbox = BoundingBox(
                x=min_x,
                y=min_y,
                width=max(1, max_x - min_x),
                height=max(1, max_y - min_y),
            )
            return merged_bbox

        return None
