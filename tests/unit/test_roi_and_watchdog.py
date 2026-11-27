"""Kiểm thử đơn vị cho Auto ROI State Machine, BoundingBox và Watchdog."""

from __future__ import annotations

import time
import numpy as np
from goplay_tool.core.app_state import AppState
from goplay_tool.core.config import ScannerConfig
from goplay_tool.services.codes.code_dispatcher import CodeDispatcher
from goplay_tool.services.codes.code_matcher import CodeMatcher
from goplay_tool.services.ocr.ocr_protocol import OCRResult, OCRWordBox
from goplay_tool.services.video.roi_scanner import AutoROIScanner
from goplay_tool.services.video.roi_state import (
    BoundingBox,
    CandidateObservation,
    CandidateValidator,
    LockedROI,
    ROIState,
)


class TestBoundingBoxAndLockedROI:
    """Kiểm thử hình học BoundingBox và ánh xạ chuẩn hóa LockedROI."""

    def test_bounding_box_area_and_center(self) -> None:
        """Tính diện tích và tọa độ tâm chính xác."""
        box = BoundingBox(x=10, y=20, width=100, height=50)
        assert box.area() == 5000
        assert box.center() == (60.0, 45.0)

    def test_bounding_box_iou(self) -> None:
        """Tính toán chỉ số IoU giữa các hộp giới hạn."""
        box1 = BoundingBox(x=0, y=0, width=100, height=100)
        box2 = BoundingBox(x=0, y=0, width=100, height=100)
        assert box1.iou(box2) == 1.0

        box3 = BoundingBox(x=200, y=200, width=50, height=50)
        assert box1.iou(box3) == 0.0

        box4 = BoundingBox(x=50, y=0, width=100, height=100)
        # Giao: 50x100 = 5000; Hợp: 10000 + 10000 - 5000 = 15000 -> 1/3
        assert abs(box1.iou(box4) - (1.0 / 3.0)) < 1e-4

    def test_bounding_box_with_padding_bounds(self) -> None:
        """Đảm bảo padding không bao giờ vượt quá biên khung hình."""
        box = BoundingBox(x=5, y=5, width=50, height=20)
        padded = box.with_padding(padding=10, frame_w=100, frame_h=50)
        assert padded.x == 0  # Bị chặn bởi 0
        assert padded.y == 0
        assert padded.x + padded.width <= 100
        assert padded.y + padded.height <= 50

    def test_locked_roi_projection(self) -> None:
        """Chiếu chuẩn hóa LockedROI sang độ phân giải mới chính xác."""
        raw_box = BoundingBox(x=100, y=100, width=200, height=50)
        locked = LockedROI.from_bbox(
            raw_bbox=raw_box,
            padding=10,
            frame_w=1280,
            frame_h=720,
            code="CFEWCABCDEF",
        )
        assert 0.0 <= locked.norm_x <= 1.0
        assert 0.0 <= locked.norm_y <= 1.0

        # Chiếu sang độ phân giải 854x480 (cùng tỷ lệ 16:9)
        proj = locked.project_to_frame(854, 480)
        assert proj.x >= 0 and proj.y >= 0
        assert proj.x + proj.width <= 854
        assert proj.y + proj.height <= 480


class TestCandidateValidator2of3:
    """Kiểm thử cơ chế xác thực ứng viên 2of3 trước khi khóa ROI."""

    def test_candidate_validator_sequence(self) -> None:
        """Cần 2 quan sát đạt chuẩn trong cửa sổ 3 frame để khóa ROI."""
        validator = CandidateValidator(
            required_hits=2,
            window_frames=3,
            iou_threshold=0.20,
            confidence_threshold=60.0,
        )

        box1 = BoundingBox(x=100, y=100, width=150, height=40)
        obs1 = CandidateObservation(frame_seq=1, code="CFEWCABCDEF", bbox=box1, confidence=85.0)

        # Hit 1: Chưa khóa ROI
        merged1 = validator.add_observation(obs1, frame_w=1280, frame_h=720)
        assert merged1 is None

        # Hit 2 (cùng frame hoặc frame kế tiếp, cùng vị trí): Khóa ROI thành công!
        box2 = BoundingBox(x=102, y=98, width=150, height=40)
        obs2 = CandidateObservation(frame_seq=2, code="CFEWCABCDEF", bbox=box2, confidence=90.0)
        merged2 = validator.add_observation(obs2, frame_w=1280, frame_h=720)
        assert merged2 is not None
        assert merged2.width >= 150

    def test_candidate_validator_rejects_low_confidence(self) -> None:
        """Bỏ qua quan sát có độ tin cậy thấp dưới ngưỡng."""
        validator = CandidateValidator(confidence_threshold=70.0)
        obs = CandidateObservation(
            frame_seq=1,
            code="CFEWCABCDEF",
            bbox=BoundingBox(10, 10, 50, 20),
            confidence=50.0,
        )
        assert validator.add_observation(obs, 1280, 720) is None


class TestAutoROIScannerLifecycle:
    """Kiểm thử máy trạng thái Auto ROI và gửi code tức thì."""

    def test_immediate_code_dispatch_on_hit_one(
        self,
        app_state: AppState,
        code_matcher: CodeMatcher,
        code_dispatcher: CodeDispatcher,
    ) -> None:
        """Quy tắc sống còn: Hit 1 chưa khóa ROI nhưng mã PHẢI được gửi ngay lập tức!"""
        scanner = AutoROIScanner(
            config=ScannerConfig(),
            app_state=app_state,
            code_matcher=code_matcher,
            code_dispatcher=code_dispatcher,
        )
        scanner.start_session()
        assert scanner.state == ROIState.FULL_SCAN

        # Tạo kết quả OCR giả lập phát hiện 1 mã hợp lệ
        word = OCRWordBox(text="CFEWCABCDEF", confidence=95.0, x=50, y=50, width=120, height=30)
        result = OCRResult(words=[word], full_text="CFEWCABCDEF", elapsed_ms=10.0)
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)

        detected = scanner.process_ocr_result(result, frame=frame, frame_seq=1)
        assert "CFEWCABCDEF" in detected
        # Kiểm tra code_dispatcher đã tiếp nhận ngay từ frame đầu tiên!
        assert "CFEWCABCDEF" in app_state.processed_codes
        # Máy trạng thái chuyển sang CANDIDATE vì mới có 1 hit
        assert scanner.state == ROIState.CANDIDATE

    def test_lock_roi_on_hit_two(
        self,
        app_state: AppState,
        code_matcher: CodeMatcher,
        code_dispatcher: CodeDispatcher,
    ) -> None:
        """Hit thứ 2 khóa ROI và chuyển máy trạng thái sang TRACK_ROI."""
        scanner = AutoROIScanner(
            config=ScannerConfig(),
            app_state=app_state,
            code_matcher=code_matcher,
            code_dispatcher=code_dispatcher,
        )
        scanner.start_session()
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        word = OCRWordBox(text="CFEWCABCDEF", confidence=95.0, x=50, y=50, width=120, height=30)
        res = OCRResult(words=[word], full_text="CFEWCABCDEF", elapsed_ms=10.0)

        scanner.process_ocr_result(res, frame=frame, frame_seq=1)
        assert scanner.state == ROIState.CANDIDATE

        # Hit 2
        scanner.process_ocr_result(res, frame=frame, frame_seq=2)
        assert scanner.state == ROIState.TRACK_ROI
        assert scanner.locked_roi is not None

    def test_watchdog_does_not_reset_on_idle_stream(
        self,
        app_state: AppState,
        code_matcher: CodeMatcher,
        code_dispatcher: CodeDispatcher,
    ) -> None:
        """Watchdog tuyệt đối KHÔNG hạ về FULL_SCAN chỉ vì lâu không có GiftCode."""
        scanner = AutoROIScanner(
            config=ScannerConfig(),
            app_state=app_state,
            code_matcher=code_matcher,
            code_dispatcher=code_dispatcher,
        )
        scanner.state = ROIState.TRACK_ROI
        scanner.locked_roi = LockedROI.from_bbox(
            raw_bbox=BoundingBox(50, 50, 100, 30),
            padding=10,
            frame_w=1280,
            frame_h=720,
            code="CFEWCABCDEF",
        )

        now = time.time()
        # Khung hình vẫn đến bình thường (last_frame_ts cách 0.5s), chỉ là không có mã
        healthy, msg = scanner.check_watchdog(
            now=now,
            last_frame_ts=now - 0.5,
            ffmpeg_alive=True,
            ocr_alive=True,
            frame_shape=(720, 1280),
        )
        assert healthy is True
        assert scanner.state == ROIState.TRACK_ROI

    def test_watchdog_detects_crashed_subprocesses(
        self,
        app_state: AppState,
        code_matcher: CodeMatcher,
        code_dispatcher: CodeDispatcher,
    ) -> None:
        """Watchdog phát hiện ngay khi tiến trình FFmpeg hoặc OCR Worker bị crash."""
        scanner = AutoROIScanner(
            config=ScannerConfig(),
            app_state=app_state,
            code_matcher=code_matcher,
            code_dispatcher=code_dispatcher,
        )
        healthy, err = scanner.check_watchdog(
            now=time.time(),
            last_frame_ts=time.time(),
            ffmpeg_alive=False,
            ocr_alive=True,
            frame_shape=(720, 1280),
        )
        assert healthy is False
        assert "FFmpeg" in err

    def test_watchdog_aspect_ratio_shift_drops_to_full_scan(
        self,
        app_state: AppState,
        code_matcher: CodeMatcher,
        code_dispatcher: CodeDispatcher,
    ) -> None:
        """Khi tỷ lệ khung hình thay đổi bất thường (từ 16:9 sang 1:1), Watchdog đưa về FULL_SCAN."""
        scanner = AutoROIScanner(
            config=ScannerConfig(),
            app_state=app_state,
            code_matcher=code_matcher,
            code_dispatcher=code_dispatcher,
        )
        scanner.state = ROIState.TRACK_ROI
        scanner.locked_roi = LockedROI.from_bbox(
            raw_bbox=BoundingBox(50, 50, 100, 30),
            padding=10,
            frame_w=1280,
            frame_h=720,
            code="CFEWCABCDEF",
        )

        now = time.time()
        # Đổi độ phân giải sang vuông 720x720 (tỷ lệ lệch lớn hơn 5%)
        healthy, msg = scanner.check_watchdog(
            now=now,
            last_frame_ts=now,
            ffmpeg_alive=True,
            ocr_alive=True,
            frame_shape=(720, 720),
        )
        assert scanner.state == ROIState.FULL_SCAN
        assert scanner.locked_roi is None
