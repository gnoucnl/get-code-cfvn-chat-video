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
        assert scanner.locked_rois == []


class TestMultiROILockingAndDiscovery:
    """Kiểm thử khóa đa vùng ROI (2-3 giftcode cùng khung hoặc tách rời) và thăm dò mở rộng."""

    def test_same_frame_duplicate_does_not_trigger_2of3(self) -> None:
        """Hai quan sát trùng nhau trong CÙNG 1 frame_seq không được tính là đủ 2of3."""
        validator = CandidateValidator(required_hits=2, window_frames=3, confidence_threshold=55.0)
        box = BoundingBox(x=100, y=100, width=180, height=32)
        obs1 = CandidateObservation(frame_seq=1, code="CFEWCABCDEF", bbox=box, confidence=85.0)
        obs2 = CandidateObservation(frame_seq=1, code="CFEWCABCDEF", bbox=box, confidence=90.0)

        assert validator.add_observation(obs1, 1280, 720) is None
        assert validator.add_observation(obs2, 1280, 720) is None

    def test_three_stacked_codes_in_one_frame_lock_all_three_as_cluster(
        self,
        app_state: AppState,
        code_matcher: CodeMatcher,
        code_dispatcher: CodeDispatcher,
    ) -> None:
        """3 giftcode xếp dọc trong cùng 1 khung được khóa trọn cả 3 dòng thành 1 cụm ROI."""
        scanner = AutoROIScanner(
            config=ScannerConfig(roi_padding=16, roi_discovery_interval_sec=5.0),
            app_state=app_state,
            code_matcher=code_matcher,
            code_dispatcher=code_dispatcher,
        )
        scanner.start_session()
        frame = np.zeros((720, 1280), dtype=np.uint8)

        words = [
            OCRWordBox(text="CFEWCAAAAAA", confidence=92.0, x=300, y=200, width=220, height=30, line_num=1),
            OCRWordBox(text="CFEWCBBBBBB", confidence=90.0, x=300, y=245, width=220, height=30, line_num=2),
            OCRWordBox(text="CFEWCCCCCCC", confidence=88.0, x=300, y=290, width=220, height=30, line_num=3),
        ]
        ocr_res = OCRResult(
            words=words,
            full_text="CFEWCAAAAAA\nCFEWCBBBBBB\nCFEWCCCCCCC",
            elapsed_ms=25.0,
        )

        # Frame 1: gửi nạp ngay cả 3 mã và chuyển sang CANDIDATE
        t1 = scanner.prepare_ocr_tasks(frame, now=10.0)
        found1 = scanner.process_ocr_results([(t1[0], ocr_res)], frame=frame, frame_seq=1, now=10.0)
        assert set(found1) == {"CFEWCAAAAAA", "CFEWCBBBBBB", "CFEWCCCCCCC"}
        assert scanner.state == ROIState.CANDIDATE

        # Frame 2: cả 3 dòng đều đạt 2of3 -> gom thành 1 cụm ROI bao trọn từ dòng 1 đến dòng 3!
        t2 = scanner.prepare_ocr_tasks(frame, now=11.0)
        scanner.process_ocr_results([(t2[0], ocr_res)], frame=frame, frame_seq=2, now=11.0)
        assert scanner.state == ROIState.TRACK_ROI
        assert len(scanner.locked_rois) == 1
        assert scanner.total_region_count() == 3

        cluster_bbox = scanner.locked_rois[0].bbox
        assert cluster_bbox.x <= 300
        assert cluster_bbox.y <= 200
        assert cluster_bbox.x + cluster_bbox.width >= 300 + 220
        assert cluster_bbox.y + cluster_bbox.height >= 290 + 30
        assert "3 mã" in scanner.get_roi_summary()

        # Frame 3 (TRACK_ROI): prepare_ocr_tasks chỉ tạo 1 crop duy nhất kèm gợi ý upscale 2x cho chữ nhỏ (30px < 36px)
        t3 = scanner.prepare_ocr_tasks(frame, now=11.5)
        assert len(t3) == 1
        assert t3[0].mode == "roi"
        assert t3[0].is_discovery is False
        assert t3[0].upscale == 2.0

        # Đợt giftcode mới gồm 3 mã trong cùng khung đều được bắt trọn!
        next_words = [
            OCRWordBox(text="CFEWCDDDDDD", confidence=91.0, x=16, y=16, width=220, height=30, line_num=1),
            OCRWordBox(text="CFEWCEEEEEE", confidence=91.0, x=16, y=61, width=220, height=30, line_num=2),
            OCRWordBox(text="CFEWCFFFFFF", confidence=91.0, x=16, y=106, width=220, height=30, line_num=3),
        ]
        next_res = OCRResult(words=next_words, full_text="CFEWCDDDDDD\nCFEWCEEEEEE\nCFEWCFFFFFF")
        found3 = scanner.process_ocr_results([(t3[0], next_res)], frame=frame, frame_seq=3, now=11.5)
        assert set(found3) == {"CFEWCDDDDDD", "CFEWCEEEEEE", "CFEWCFFFFFF"}

    def test_three_separate_regions_lock_as_three_independent_rois(
        self,
        app_state: AppState,
        code_matcher: CodeMatcher,
        code_dispatcher: CodeDispatcher,
    ) -> None:
        """3 giftcode hiển thị ở 3 góc tách biệt được khóa thành 3 vùng ROI độc lập."""
        scanner = AutoROIScanner(
            config=ScannerConfig(roi_padding=12, roi_discovery_interval_sec=5.0),
            app_state=app_state,
            code_matcher=code_matcher,
            code_dispatcher=code_dispatcher,
        )
        scanner.start_session()
        frame = np.zeros((720, 1280), dtype=np.uint8)

        words = [
            OCRWordBox(text="CFEWCAAAONE", confidence=93.0, x=40, y=50, width=200, height=30),
            OCRWordBox(text="CFEWCBBBTWO", confidence=91.0, x=980, y=60, width=200, height=30),
            OCRWordBox(text="CFEWCCCCHEE", confidence=89.0, x=520, y=600, width=200, height=30),
        ]
        ocr_res = OCRResult(words=words, full_text="CFEWCAAAONE CFEWCBBBTWO CFEWCCCCHEE")

        t1 = scanner.prepare_ocr_tasks(frame, now=1.0)
        scanner.process_ocr_results([(t1[0], ocr_res)], frame=frame, frame_seq=1, now=1.0)
        assert scanner.state == ROIState.CANDIDATE

        t2 = scanner.prepare_ocr_tasks(frame, now=2.0)
        scanner.process_ocr_results([(t2[0], ocr_res)], frame=frame, frame_seq=2, now=2.0)
        assert scanner.state == ROIState.TRACK_ROI
        assert len(scanner.locked_rois) == 3
        assert scanner.total_region_count() == 3
        assert "3 vùng (3 mã)" in scanner.get_roi_summary()

        # Frame 3: prepare_ocr_tasks cắt đủ 3 vùng độc lập và bắt được 3 mã mới trên cả 3 vùng
        t3 = scanner.prepare_ocr_tasks(frame, now=2.5)
        assert len(t3) == 3
        assert all(task.mode == "roi" for task in t3)

        batch_results = [
            (t3[0], OCRResult(words=[OCRWordBox("CFEWCDDDONE", 92.0, 12, 12, 200, 30)], full_text="CFEWCDDDONE")),
            (t3[1], OCRResult(words=[OCRWordBox("CFEWCEEETWO", 92.0, 12, 12, 200, 30)], full_text="CFEWCEEETWO")),
            (t3[2], OCRResult(words=[OCRWordBox("CFEWCFFFSIX", 92.0, 12, 12, 200, 30)], full_text="CFEWCFFFSIX")),
        ]
        found3 = scanner.process_ocr_results(batch_results, frame=frame, frame_seq=3, now=2.5)
        assert set(found3) == {"CFEWCDDDONE", "CFEWCEEETWO", "CFEWCFFFSIX"}

    def test_mixed_layout_two_stacked_plus_one_separate(
        self,
        app_state: AppState,
        code_matcher: CodeMatcher,
        code_dispatcher: CodeDispatcher,
    ) -> None:
        """2 mã xếp dọc cạnh nhau + 1 mã ở góc khác -> 2 cụm ROI (1 cụm 2 dòng + 1 vùng riêng)."""
        scanner = AutoROIScanner(
            config=ScannerConfig(roi_padding=14),
            app_state=app_state,
            code_matcher=code_matcher,
            code_dispatcher=code_dispatcher,
        )
        scanner.start_session()
        frame = np.zeros((720, 1280), dtype=np.uint8)

        words = [
            OCRWordBox(text="CFEWCAAAONE", confidence=90.0, x=100, y=100, width=210, height=30),
            OCRWordBox(text="CFEWCBBBTWO", confidence=90.0, x=100, y=145, width=210, height=30),
            OCRWordBox(text="CFEWCCCCTHR", confidence=90.0, x=900, y=560, width=210, height=30),
        ]
        ocr_res = OCRResult(words=words, full_text="CFEWCAAAONE\nCFEWCBBBTWO\nCFEWCCCCTHR")

        t1 = scanner.prepare_ocr_tasks(frame, now=1.0)
        scanner.process_ocr_results([(t1[0], ocr_res)], frame=frame, frame_seq=1, now=1.0)
        t2 = scanner.prepare_ocr_tasks(frame, now=2.0)
        scanner.process_ocr_results([(t2[0], ocr_res)], frame=frame, frame_seq=2, now=2.0)

        assert scanner.state == ROIState.TRACK_ROI
        assert len(scanner.locked_rois) == 2
        assert scanner.total_region_count() == 3
        assert sorted(r.region_count for r in scanner.locked_rois) == [1, 2]

    def test_staggered_sibling_line_included_immediately_on_frame_two(
        self,
        app_state: AppState,
        code_matcher: CodeMatcher,
        code_dispatcher: CodeDispatcher,
    ) -> None:
        """Frame 1 chỉ đọc được dòng 1-2, Frame 2 đọc đủ cả 3 dòng trong khung -> khóa luôn cả 3 dòng."""
        scanner = AutoROIScanner(
            config=ScannerConfig(roi_padding=16),
            app_state=app_state,
            code_matcher=code_matcher,
            code_dispatcher=code_dispatcher,
        )
        scanner.start_session()
        frame = np.zeros((720, 1280), dtype=np.uint8)

        res1 = OCRResult(
            words=[
                OCRWordBox("CFEWCAAAAAA", 92.0, 300, 200, 220, 30),
                OCRWordBox("CFEWCBBBBBB", 90.0, 300, 245, 220, 30),
            ],
            full_text="CFEWCAAAAAA\nCFEWCBBBBBB",
        )
        res2 = OCRResult(
            words=[
                OCRWordBox("CFEWCAAAAAA", 93.0, 300, 200, 220, 30),
                OCRWordBox("CFEWCBBBBBB", 91.0, 300, 245, 220, 30),
                OCRWordBox("CFEWCCCCCCC", 89.0, 300, 290, 220, 30),
            ],
            full_text="CFEWCAAAAAA\nCFEWCBBBBBB\nCFEWCCCCCCC",
        )

        t1 = scanner.prepare_ocr_tasks(frame, now=1.0)
        scanner.process_ocr_results([(t1[0], res1)], frame=frame, frame_seq=1, now=1.0)
        t2 = scanner.prepare_ocr_tasks(frame, now=2.0)
        scanner.process_ocr_results([(t2[0], res2)], frame=frame, frame_seq=2, now=2.0)

        assert scanner.state == ROIState.TRACK_ROI
        assert len(scanner.locked_rois) == 1
        assert scanner.total_region_count() == 3
        assert scanner.locked_rois[0].bbox.y + scanner.locked_rois[0].bbox.height >= 320

    def test_dynamic_discovery_probe_expands_and_adds_new_regions_in_track_roi(
        self,
        app_state: AppState,
        code_matcher: CodeMatcher,
        code_dispatcher: CodeDispatcher,
    ) -> None:
        """Ban đầu chỉ khóa 1 vùng; khi livestream hiện thêm dòng 2 và vùng 3, Discovery Probe tự động mở rộng mà không hạ TRACK_ROI."""
        scanner = AutoROIScanner(
            config=ScannerConfig(roi_padding=16, roi_discovery_interval_sec=5.0),
            app_state=app_state,
            code_matcher=code_matcher,
            code_dispatcher=code_dispatcher,
        )
        scanner.start_session()
        frame = np.zeros((720, 1280), dtype=np.uint8)

        # Khóa ban đầu với 1 mã duy nhất tại (300, 200)
        initial_res = OCRResult(
            words=[OCRWordBox("CFEWCINITAA", 95.0, 300, 200, 220, 30)],
            full_text="CFEWCINITAA",
        )
        t1 = scanner.prepare_ocr_tasks(frame, now=10.0)
        scanner.process_ocr_results([(t1[0], initial_res)], frame=frame, frame_seq=1, now=10.0)
        t2 = scanner.prepare_ocr_tasks(frame, now=11.0)
        scanner.process_ocr_results([(t2[0], initial_res)], frame=frame, frame_seq=2, now=11.0)

        assert scanner.state == ROIState.TRACK_ROI
        assert len(scanner.locked_rois) == 1
        assert scanner.total_region_count() == 1

        # Trước 5 giây (t=13s): chỉ quét vùng ROI đã khóa
        t_normal = scanner.prepare_ocr_tasks(frame, now=13.0)
        assert len(t_normal) == 1 and t_normal[0].mode == "roi" and t_normal[0].is_discovery is False

        # Đúng chu kỳ thăm dò (t=16.5s >= 11.0 + 5.0): tự động chạy 1 nhịp discovery full-frame
        t_disc1 = scanner.prepare_ocr_tasks(frame, now=16.5)
        assert len(t_disc1) == 1 and t_disc1[0].mode == "full" and t_disc1[0].is_discovery is True
        assert scanner.state == ROIState.TRACK_ROI

        # Phát hiện thêm dòng 2 ngay dưới (300, 245) và 1 vùng tách biệt tại (900, 560)
        expanded_res = OCRResult(
            words=[
                OCRWordBox("CFEWCNEWAAA", 92.0, 300, 200, 220, 30),
                OCRWordBox("CFEWCNEWBBB", 91.0, 300, 245, 220, 30),
                OCRWordBox("CFEWCNEWCCC", 90.0, 900, 560, 220, 30),
            ],
            full_text="CFEWCNEWAAA\nCFEWCNEWBBB\nCFEWCNEWCCC",
        )
        found_d1 = scanner.process_ocr_results([(t_disc1[0], expanded_res)], frame=frame, frame_seq=3, now=16.5)
        # Cả 3 mã mới được gửi nạp NGAY ở nhịp thăm dò đầu tiên
        assert set(found_d1) == {"CFEWCNEWAAA", "CFEWCNEWBBB", "CFEWCNEWCCC"}
        assert scanner.state == ROIState.TRACK_ROI

        # Do vừa thấy vùng mới (hit 1), nhịp kế tiếp (t=16.9s) lập tức thăm dò xác thực 2of3 không cần chờ 5s!
        t_disc2 = scanner.prepare_ocr_tasks(frame, now=16.9)
        assert len(t_disc2) == 1 and t_disc2[0].is_discovery is True
        scanner.process_ocr_results([(t_disc2[0], expanded_res)], frame=frame, frame_seq=4, now=16.9)

        # Kết quả: ROI #1 đã mở rộng bao trọn dòng 1 + dòng 2, đồng thời khóa thêm ROI #2 ở (900, 560)!
        assert scanner.state == ROIState.TRACK_ROI
        assert len(scanner.locked_rois) == 2
        assert scanner.total_region_count() == 3

        # Nhịp sau (t=17.3s) quay lại chế độ cắt đúng 2 vùng ROI siêu nhanh
        t_after = scanner.prepare_ocr_tasks(frame, now=17.3)
        assert len(t_after) == 2
        assert all(task.mode == "roi" and not task.is_discovery for task in t_after)

    def test_video_controller_telemetry_reports_multi_roi(
        self,
        app_state: AppState,
        code_matcher: CodeMatcher,
        code_dispatcher: CodeDispatcher,
    ) -> None:
        """VideoScannerController phát Telemetry đầy đủ số cụm ROI và số dòng mã đã khóa."""
        from goplay_tool.core.event_bus import EventBus
        from goplay_tool.services.video.video_controller import VideoScannerController

        bus = EventBus()
        events: list[dict] = []
        bus.subscribe("video_telemetry", lambda payload: events.append(payload))

        ctrl = VideoScannerController(
            app_state=app_state,
            event_bus=bus,
            code_dispatcher=code_dispatcher,
            config=ScannerConfig(roi_padding=16),
        )
        ctrl.roi_scanner.start_session()
        frame = np.zeros((720, 1280), dtype=np.uint8)
        words = [
            OCRWordBox("CFEWCAAAONE", 94.0, 200, 180, 220, 30),
            OCRWordBox("CFEWCBBBTWO", 92.0, 200, 225, 220, 30),
            OCRWordBox("CFEWCCCCTHR", 91.0, 200, 270, 220, 30),
        ]
        res = OCRResult(words=words, full_text="CFEWCAAAONE\nCFEWCBBBTWO\nCFEWCCCCTHR")

        t1 = ctrl.roi_scanner.prepare_ocr_tasks(frame, now=1.0)
        ctrl.roi_scanner.process_ocr_results([(t1[0], res)], frame=frame, frame_seq=1, now=1.0)
        t2 = ctrl.roi_scanner.prepare_ocr_tasks(frame, now=2.0)
        ctrl.roi_scanner.process_ocr_results([(t2[0], res)], frame=frame, frame_seq=2, now=2.0)

        ctrl.publish_telemetry()
        bus.drain(max_events=10)

        assert events
        last = events[-1]
        assert last["roi_state"] == "TRACK_ROI"
        assert last["roi_count"] == 1
        assert last["roi_region_count"] == 3
        assert "3 mã" in last["roi_coords"]
