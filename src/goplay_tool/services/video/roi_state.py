"""Định nghĩa trạng thái Auto ROI, Bounding Box, Multi-ROI Clustering và bộ xác thực ứng viên 2of3.

Tuân thủ nghiêm ngặt các quy tắc:
- Tọa độ BoundingBox và chuẩn hóa `[0.0, 1.0]`.
- Tính toán IoU, tỷ lệ khoảng cách tâm `center_distance_ratio` và gom cụm không gian (Spatial Clustering).
- Hỗ trợ khóa đa vùng ROI (2, 3 hoặc nhiều vùng GiftCode hiển thị đồng thời trên livestream):
  + Nhiều dòng GiftCode nằm gần nhau trong cùng 1 khung -> tự động gộp thành 1 cụm ROI bao trọn tất cả dòng.
  + Nhiều GiftCode nằm tách rời ở các vị trí khác nhau -> khóa song song nhiều vùng ROI độc lập.
- Cơ chế 2of3 lọc nhiễu trước khi khóa ROI nhưng không làm trễ việc nạp mã.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Sequence


class ROIState(str, Enum):
    """Các trạng thái của máy trạng thái Auto ROI."""

    IDLE = "IDLE"  # Chưa khởi chạy hoặc đã reset
    FULL_SCAN = "FULL_SCAN"  # Quét toàn bộ khung hình để tìm vùng GiftCode
    CANDIDATE = "CANDIDATE"  # Đã phát hiện 1 quan sát GiftCode tiềm năng, đang chờ xác thực 2of3
    LOCKED = "LOCKED"  # Đã xác thực đủ 2of3, đang chuyển tiếp để khóa ROI
    TRACK_ROI = "TRACK_ROI"  # Đã khóa vùng ROI (1 hoặc nhiều cụm), chỉ cắt và quét đúng vùng ROI để tối ưu CPU/RAM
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

    def intersection_area(self, other: BoundingBox) -> int:
        """Diện tích phần giao nhau giữa 2 hộp giới hạn."""
        x1 = max(self.x, other.x)
        y1 = max(self.y, other.y)
        x2 = min(self.x + self.width, other.x + other.width)
        y2 = min(self.y + self.height, other.y + other.height)
        w = max(0, x2 - x1)
        h = max(0, y2 - y1)
        return w * h

    def iou(self, other: BoundingBox) -> float:
        """Tính chỉ số Intersection over Union (IoU) giữa 2 hộp giới hạn."""
        intersection = self.intersection_area(other)
        if intersection <= 0:
            return 0.0

        union = self.area() + other.area() - intersection
        return float(intersection) / float(union) if union > 0 else 0.0

    def overlap_ratio_with(self, container: BoundingBox) -> float:
        """Tỷ lệ diện tích của hộp hiện tại nằm lọt bên trong hộp `container` `[0.0, 1.0]`."""
        self_area = self.area()
        if self_area <= 0:
            return 0.0
        return float(self.intersection_area(container)) / float(self_area)

    def union(self, other: BoundingBox) -> BoundingBox:
        """Trả về hộp giới hạn nhỏ nhất bao trọn cả 2 hộp."""
        min_x = min(self.x, other.x)
        min_y = min(self.y, other.y)
        max_x = max(self.x + self.width, other.x + other.width)
        max_y = max(self.y + self.height, other.y + other.height)
        return BoundingBox(
            x=min_x,
            y=min_y,
            width=max(1, max_x - min_x),
            height=max(1, max_y - min_y),
        )

    @classmethod
    def merge_all(cls, boxes: Sequence[BoundingBox]) -> BoundingBox:
        """Hợp nhất một danh sách hộp giới hạn thành hộp bao chung."""
        if not boxes:
            raise ValueError("Danh sách BoundingBox không được rỗng")
        min_x = min(b.x for b in boxes)
        min_y = min(b.y for b in boxes)
        max_x = max(b.x + b.width for b in boxes)
        max_y = max(b.y + b.height for b in boxes)
        return cls(
            x=min_x,
            y=min_y,
            width=max(1, max_x - min_x),
            height=max(1, max_y - min_y),
        )

    def center_distance_ratio(self, other: BoundingBox, frame_w: int, frame_h: int) -> float:
        """Khoảng cách Euclid giữa 2 tâm chia cho đường chéo khung hình `hypot(frame_w, frame_h)`."""
        cx1, cy1 = self.center()
        cx2, cy2 = other.center()
        dist = math.hypot(cx1 - cx2, cy1 - cy2)
        diag = math.hypot(float(frame_w), float(frame_h))
        return float(dist / diag) if diag > 0 else 0.0

    def should_cluster_with(
        self,
        other: BoundingBox,
        frame_w: int,
        frame_h: int,
        max_area_ratio: float = 0.25,
    ) -> bool:
        """Kiểm tra 2 hộp GiftCode có nằm đủ gần nhau để gộp thành 1 cụm ROI chung hay không.

        Hỗ trợ 2 bố cục phổ biến trên livestream:
        - Xếp dọc nhiều dòng trong cùng 1 khung bảng mã (gap_y <= 3.0 * ref_h và gap_x <= 0.5 * ref_w).
        - Xếp ngang cạnh nhau trong cùng 1 thanh banner (gap_y <= 1.2 * ref_h và gap_x <= 0.6 * ref_w).
        Đồng thời chặn gộp nếu hộp hợp nhất vượt quá `max_area_ratio` diện tích khung hình.
        """
        gap_x = max(0, max(self.x, other.x) - min(self.x + self.width, other.x + other.width))
        gap_y = max(0, max(self.y, other.y) - min(self.y + self.height, other.y + other.height))

        ref_h = float(max(min(self.height, other.height), 16))
        ref_w = float(max(self.width, other.width, 60))

        vertical_stack = (gap_y <= ref_h * 3.0) and (gap_x <= ref_w * 0.5)
        horizontal_banner = (gap_y <= ref_h * 1.2) and (gap_x <= ref_w * 0.6)

        if not (vertical_stack or horizontal_banner):
            return False

        frame_area = max(1, int(frame_w) * int(frame_h))
        merged = self.union(other)
        return (float(merged.area()) / float(frame_area)) <= max_area_ratio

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
    """Thông tin một vùng (hoặc cụm) ROI đã được xác thực và khóa thành công."""

    bbox: BoundingBox  # Tọa độ pixel đã bao gồm padding
    raw_bbox: BoundingBox  # Tọa độ pixel gốc trước khi thêm padding
    frame_width: int  # Chiều rộng khung hình tại thời điểm khóa
    frame_height: int  # Chiều cao khung hình tại thời điểm khóa
    norm_x: float  # Tọa độ X chuẩn hóa [0.0, 1.0]
    norm_y: float  # Tọa độ Y chuẩn hóa [0.0, 1.0]
    norm_w: float  # Chiều rộng chuẩn hóa [0.0, 1.0]
    norm_h: float  # Chiều cao chuẩn hóa [0.0, 1.0]
    locked_code: str  # Mã GiftCode đầu tiên kích hoạt việc khóa
    locked_at: float  # Thời điểm khóa (timestamp)
    locked_codes: list[str] = field(default_factory=list)  # Danh sách tất cả mã thuộc cụm ROI này
    region_count: int = 1  # Số dòng/vùng GiftCode thành phần đã gom trong cụm ROI này
    member_raw_bboxes: list[BoundingBox] = field(default_factory=list)  # Các bbox gốc thành phần

    def __post_init__(self) -> None:
        if not self.locked_codes and self.locked_code:
            self.locked_codes = [self.locked_code]
        if not self.member_raw_bboxes:
            self.member_raw_bboxes = [self.raw_bbox]
        self.region_count = max(1, int(self.region_count), len(self.member_raw_bboxes))

    @classmethod
    def from_bbox(
        cls,
        raw_bbox: BoundingBox,
        padding: int,
        frame_w: int,
        frame_h: int,
        code: str,
    ) -> LockedROI:
        """Khởi tạo LockedROI từ một hộp giới hạn ban đầu kèm padding an toàn."""
        return cls.from_bboxes(
            raw_bboxes=[raw_bbox],
            padding=padding,
            frame_w=frame_w,
            frame_h=frame_h,
            codes=[code] if code else [],
        )

    @classmethod
    def from_bboxes(
        cls,
        raw_bboxes: Sequence[BoundingBox],
        padding: int,
        frame_w: int,
        frame_h: int,
        codes: Sequence[str] = (),
    ) -> LockedROI:
        """Khởi tạo LockedROI từ một hoặc nhiều hộp giới hạn thành phần trong cùng một cụm."""
        if not raw_bboxes:
            raise ValueError("Cần ít nhất một BoundingBox để tạo LockedROI")

        merged_raw = BoundingBox.merge_all(raw_bboxes)
        padded = merged_raw.with_padding(padding, frame_w, frame_h)
        fw = float(frame_w) if frame_w > 0 else 1.0
        fh = float(frame_h) if frame_h > 0 else 1.0

        nx = float(padded.x) / fw
        ny = float(padded.y) / fh
        nw = float(padded.width) / fw
        nh = float(padded.height) / fh

        dedup_codes: list[str] = []
        for c in codes:
            norm_c = c.strip().upper()
            if norm_c and norm_c not in dedup_codes:
                dedup_codes.append(norm_c)

        primary_code = dedup_codes[0] if dedup_codes else ""
        members = list(raw_bboxes)

        return cls(
            bbox=padded,
            raw_bbox=merged_raw,
            frame_width=frame_w,
            frame_height=frame_h,
            norm_x=max(0.0, min(nx, 1.0)),
            norm_y=max(0.0, min(ny, 1.0)),
            norm_w=max(0.0, min(nw, 1.0)),
            norm_h=max(0.0, min(nh, 1.0)),
            locked_code=primary_code,
            locked_at=time.time(),
            locked_codes=dedup_codes,
            region_count=len(members),
            member_raw_bboxes=members,
        )

    def project_to_frame(self, frame_w: int, frame_h: int) -> BoundingBox:
        """Quy đổi từ tọa độ chuẩn hóa sang kích thước khung hình mới."""
        px = max(0, min(int(round(self.norm_x * frame_w)), frame_w - 1))
        py = max(0, min(int(round(self.norm_y * frame_h)), frame_h - 1))
        pw = max(1, min(int(round(self.norm_w * frame_w)), frame_w - px))
        ph = max(1, min(int(round(self.norm_h * frame_h)), frame_h - py))
        return BoundingBox(x=px, y=py, width=pw, height=ph)

    def _project_raw_members(self, frame_w: int, frame_h: int) -> list[BoundingBox]:
        """Quy đổi danh sách bbox thành phần sang kích thước khung hình hiện tại."""
        if self.frame_width == frame_w and self.frame_height == frame_h:
            return list(self.member_raw_bboxes)
        sx = float(frame_w) / float(self.frame_width) if self.frame_width > 0 else 1.0
        sy = float(frame_h) / float(self.frame_height) if self.frame_height > 0 else 1.0
        projected: list[BoundingBox] = []
        for mb in self.member_raw_bboxes:
            projected.append(
                BoundingBox(
                    x=max(0, min(int(round(mb.x * sx)), frame_w - 1)),
                    y=max(0, min(int(round(mb.y * sy)), frame_h - 1)),
                    width=max(1, int(round(mb.width * sx))),
                    height=max(1, int(round(mb.height * sy))),
                )
            )
        return projected

    def avg_line_height(self, frame_h: int | None = None) -> float:
        """Chiều cao trung bình của từng dòng GiftCode trong cụm (dùng tối ưu hệ số upscale OCR)."""
        if not self.member_raw_bboxes:
            base_h = float(self.raw_bbox.height)
        else:
            base_h = sum(float(b.height) for b in self.member_raw_bboxes) / float(len(self.member_raw_bboxes))
        if frame_h and self.frame_height > 0 and frame_h != self.frame_height:
            base_h *= float(frame_h) / float(self.frame_height)
        return base_h

    def covers_bbox(
        self,
        raw_bbox: BoundingBox,
        frame_w: int,
        frame_h: int,
        overlap_threshold: float = 0.65,
    ) -> bool:
        """Kiểm tra hộp `raw_bbox` đã nằm gọn trong vùng ROI hiện tại hay chưa."""
        proj_bbox = self.project_to_frame(frame_w, frame_h)
        return raw_bbox.overlap_ratio_with(proj_bbox) >= overlap_threshold

    @staticmethod
    def _is_same_slot(box_a: BoundingBox, box_b: BoundingBox, iou_threshold: float = 0.25) -> bool:
        """Kiểm tra 2 hộp có cùng là 1 dòng/ô GiftCode (tránh nhầm 2 dòng xếp sát nhau là 1)."""
        if box_a.iou(box_b) >= iou_threshold:
            return True
        cx1, cy1 = box_a.center()
        cx2, cy2 = box_b.center()
        min_h = float(max(1, min(box_a.height, box_b.height)))
        min_w = float(max(1, min(box_a.width, box_b.width)))
        return abs(cy1 - cy2) <= min_h * 0.45 and abs(cx1 - cx2) <= min_w * 0.45

    def has_similar_member(
        self,
        raw_bbox: BoundingBox,
        frame_w: int,
        frame_h: int,
        iou_threshold: float = 0.25,
    ) -> bool:
        """Kiểm tra `raw_bbox` có trùng vị trí với một dòng thành phần đã ghi nhận trước đó hay không."""
        for mb in self._project_raw_members(frame_w, frame_h):
            if self._is_same_slot(mb, raw_bbox, iou_threshold=iou_threshold):
                return True
        return False

    def can_cluster_with_bbox(
        self,
        raw_bbox: BoundingBox,
        frame_w: int,
        frame_h: int,
        max_area_ratio: float = 0.25,
    ) -> bool:
        """Kiểm tra `raw_bbox` có nằm gần một dòng thành phần trong cụm này để gộp chung hay không."""
        members = self._project_raw_members(frame_w, frame_h)
        near_any = any(
            mb.should_cluster_with(raw_bbox, frame_w, frame_h, max_area_ratio=1.0)
            for mb in members
        )
        if not near_any:
            return False

        merged_raw = BoundingBox.merge_all([*members, raw_bbox])
        frame_area = max(1, int(frame_w) * int(frame_h))
        return (float(merged_raw.area()) / float(frame_area)) <= max_area_ratio

    def expanded_with(
        self,
        raw_bbox: BoundingBox,
        code: str,
        padding: int,
        frame_w: int,
        frame_h: int,
    ) -> LockedROI:
        """Mở rộng cụm ROI hiện tại để bao trọn thêm `raw_bbox` mới."""
        members = self._project_raw_members(frame_w, frame_h)
        if not self.has_similar_member(raw_bbox, frame_w, frame_h):
            members.append(raw_bbox)
        else:
            # Cập nhật bao rộng nếu hơi lệch biên so với member tương ứng
            updated_members: list[BoundingBox] = []
            merged_into_existing = False
            for mb in members:
                if not merged_into_existing and self._is_same_slot(mb, raw_bbox):
                    updated_members.append(mb.union(raw_bbox))
                    merged_into_existing = True
                else:
                    updated_members.append(mb)
            members = updated_members

        codes = list(self.locked_codes)
        if code:
            codes.append(code)
        return LockedROI.from_bboxes(
            raw_bboxes=members,
            padding=padding,
            frame_w=frame_w,
            frame_h=frame_h,
            codes=codes,
        )

    def merge_with(
        self,
        other: LockedROI,
        padding: int,
        frame_w: int,
        frame_h: int,
    ) -> LockedROI:
        """Gộp 2 cụm LockedROI gần nhau thành một cụm thống nhất."""
        members = self._project_raw_members(frame_w, frame_h)
        for omb in other._project_raw_members(frame_w, frame_h):
            if not any(self._is_same_slot(mb, omb) for mb in members):
                members.append(omb)
        codes = [*self.locked_codes, *other.locked_codes]
        return LockedROI.from_bboxes(
            raw_bboxes=members,
            padding=padding,
            frame_w=frame_w,
            frame_h=frame_h,
            codes=codes,
        )


@dataclass(slots=True)
class CandidateObservation:
    """Quan sát một GiftCode hợp lệ trong một khung hình quét."""

    frame_seq: int
    code: str
    bbox: BoundingBox
    confidence: float
    timestamp: float = field(default_factory=time.time)


class CandidateValidator:
    """Bộ xác thực ứng viên 2of3: Yêu cầu ít nhất 2 frame khác nhau khớp cùng vị trí và mã trong cửa sổ 3 frame.

    Hỗ trợ theo dõi và xác thực ĐỒNG THỜI nhiều vùng GiftCode khác nhau trong cùng một khung hình.
    """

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

    def has_pending_observations(self) -> bool:
        """Kiểm tra còn ứng viên đang chờ đủ 2of3 hay không."""
        return bool(self.observations)

    def prune_outdated(self, current_frame_seq: int) -> None:
        """Loại bỏ các quan sát nằm ngoài cửa sổ `window_frames` gần nhất."""
        min_seq = current_frame_seq - self.window_frames + 1
        self.observations = [obs for obs in self.observations if obs.frame_seq >= min_seq]

    def _matches(
        self,
        obs_a: CandidateObservation,
        obs_b: CandidateObservation,
        frame_w: int,
        frame_h: int,
    ) -> bool:
        """Kiểm tra 2 quan sát có khớp nhau về mã và vị trí không gian hay không."""
        if obs_a.code.strip().upper() != obs_b.code.strip().upper():
            return False
        iou_val = obs_a.bbox.iou(obs_b.bbox)
        dist_ratio = obs_a.bbox.center_distance_ratio(obs_b.bbox, frame_w, frame_h)
        return iou_val >= self.iou_threshold or dist_ratio <= self.center_dist_ratio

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

        # Tránh ghi trùng cùng mã + vị trí trong cùng một frame_seq
        for idx, existing in enumerate(self.observations):
            if existing.frame_seq == obs.frame_seq and self._matches(obs, existing, frame_w, frame_h):
                if obs.confidence > existing.confidence:
                    self.observations[idx] = obs
                break
        else:
            self.observations.append(obs)

        matching_obs = [
            candidate
            for candidate in self.observations
            if self._matches(obs, candidate, frame_w, frame_h)
        ]

        distinct_frames = {m.frame_seq for m in matching_obs}
        if len(distinct_frames) >= self.required_hits:
            return BoundingBox.merge_all([m.bbox for m in matching_obs])

        return None

    def add_frame_observations(
        self,
        observations: Sequence[CandidateObservation],
        frame_w: int,
        frame_h: int,
    ) -> list[tuple[str, BoundingBox]]:
        """Ghi nhận TẤT CẢ các quan sát GiftCode trong cùng một frame và trả về danh sách các vùng đạt 2of3.

        Các quan sát đã đạt 2of3 sẽ được dọn khỏi bộ đệm chờ, trong khi các quan sát mới 1 hit
        (ví dụ dòng code thứ 3 vừa hiện trễ) vẫn được giữ lại để tiếp tục xác thực ở frame kế tiếp.
        """
        valid_obs = [
            obs
            for obs in observations
            if obs.confidence >= self.confidence_threshold and obs.code
        ]
        if not valid_obs:
            return []

        current_seq = max(obs.frame_seq for obs in valid_obs)
        self.prune_outdated(current_seq)

        confirmed: list[tuple[str, BoundingBox]] = []
        consumed_ids: set[int] = set()

        for obs in valid_obs:
            # Ghi nhận hoặc cập nhật nếu trùng trong cùng frame
            replaced = False
            for idx, existing in enumerate(self.observations):
                if existing.frame_seq == obs.frame_seq and self._matches(obs, existing, frame_w, frame_h):
                    if obs.confidence > existing.confidence:
                        self.observations[idx] = obs
                    replaced = True
                    break
            if not replaced:
                self.observations.append(obs)

        # Kiểm tra xác thực 2of3 cho từng quan sát của frame hiện tại
        for obs in valid_obs:
            matching_obs = [
                candidate
                for candidate in self.observations
                if id(candidate) not in consumed_ids and self._matches(obs, candidate, frame_w, frame_h)
            ]
            distinct_frames = {m.frame_seq for m in matching_obs}
            if len(distinct_frames) >= self.required_hits:
                merged_bbox = BoundingBox.merge_all([m.bbox for m in matching_obs])
                confirmed.append((obs.code.strip().upper(), merged_bbox))
                for m in matching_obs:
                    consumed_ids.add(id(m))

        if consumed_ids:
            self.observations = [obs for obs in self.observations if id(obs) not in consumed_ids]

        return confirmed


def cluster_and_merge_rois(
    existing_rois: Sequence[LockedROI],
    confirmed_items: Sequence[tuple[str, BoundingBox]],
    padding: int,
    frame_w: int,
    frame_h: int,
    max_rois: int = 6,
    max_area_ratio: float = 0.25,
) -> tuple[list[LockedROI], bool]:
    """Hợp nhất các vùng GiftCode vừa xác thực vào danh sách `LockedROI` đang khóa.

    Quy tắc thông minh:
    1. Nếu vùng mới nằm gọn trong một ROI đã có -> giữ nguyên khung ngoài (chỉ cập nhật metadata nếu là dòng mới).
    2. Nếu vùng mới nằm gần một ROI đã có (ví dụ 2-3 dòng xếp dọc trong cùng 1 khung) và diện tích sau gộp
       không vượt quá `max_area_ratio` -> mở rộng cụm ROI đó để bao trọn tất cả dòng.
    3. Nếu vùng mới ở vị trí tách biệt -> tạo thêm 1 ROI độc lập mới (tối đa `max_rois`).
    4. Sau cùng chạy vòng gom cụm nối cầu phòng trường hợp dòng ở giữa nối liền 2 cụm trên và dưới.
    """
    rois: list[LockedROI] = list(existing_rois)
    changed = False

    for code, raw_bbox in confirmed_items:
        norm_code = code.strip().upper()

        # 1. Kiểm tra đã nằm trọn trong ROI nào chưa
        covered_idx: int | None = None
        for idx, roi in enumerate(rois):
            if roi.covers_bbox(raw_bbox, frame_w, frame_h):
                covered_idx = idx
                break

        if covered_idx is not None:
            target = rois[covered_idx]
            if not target.has_similar_member(raw_bbox, frame_w, frame_h):
                rois[covered_idx] = target.expanded_with(
                    raw_bbox=raw_bbox,
                    code=norm_code,
                    padding=padding,
                    frame_w=frame_w,
                    frame_h=frame_h,
                )
                changed = True
            elif norm_code and norm_code not in target.locked_codes:
                target.locked_codes.append(norm_code)
            continue

        # 2. Kiểm tra có thể gom cụm vào ROI nào ở gần không
        cluster_idx: int | None = None
        for idx, roi in enumerate(rois):
            if roi.can_cluster_with_bbox(raw_bbox, frame_w, frame_h, max_area_ratio=max_area_ratio):
                cluster_idx = idx
                break

        if cluster_idx is not None:
            rois[cluster_idx] = rois[cluster_idx].expanded_with(
                raw_bbox=raw_bbox,
                code=norm_code,
                padding=padding,
                frame_w=frame_w,
                frame_h=frame_h,
            )
            changed = True
            continue

        # 3. Tạo vùng ROI độc lập mới nếu chưa chạm giới hạn max_rois
        if len(rois) < max(1, int(max_rois)):
            rois.append(
                LockedROI.from_bbox(
                    raw_bbox=raw_bbox,
                    padding=padding,
                    frame_w=frame_w,
                    frame_h=frame_h,
                    code=norm_code,
                )
            )
            changed = True

    # 4. Vòng gom cụm nối cầu (nếu có 2 cụm hiện tại đủ gần để hợp nhất sau khi mở rộng)
    merged_any = True
    while merged_any and len(rois) > 1:
        merged_any = False
        for i in range(len(rois)):
            for j in range(i + 1, len(rois)):
                a = rois[i]
                b = rois[j]
                b_members = b._project_raw_members(frame_w, frame_h)
                can_join = any(
                    a.can_cluster_with_bbox(mb, frame_w, frame_h, max_area_ratio=max_area_ratio)
                    for mb in b_members
                )
                if can_join:
                    combined = a.merge_with(b, padding=padding, frame_w=frame_w, frame_h=frame_h)
                    frame_area = max(1, int(frame_w) * int(frame_h))
                    if (float(combined.raw_bbox.area()) / float(frame_area)) <= max_area_ratio:
                        rois[i] = combined
                        rois.pop(j)
                        merged_any = True
                        changed = True
                        break
            if merged_any:
                break

    # Sắp xếp thứ tự cố định từ trên xuống dưới, trái sang phải
    rois.sort(key=lambda r: (round(r.norm_y, 3), round(r.norm_x, 3)))
    return rois, changed
