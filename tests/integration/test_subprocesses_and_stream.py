"""Kiểm thử tích hợp cho FrameBuffer, luồng PGM nhị phân và dọn sạch tiến trình con."""

from __future__ import annotations

import io
import time
import numpy as np
import pytest
from goplay_tool.services.ocr.ocr_worker import OCRWorkerClient
from goplay_tool.services.video.ffmpeg_reader import read_pgm_frame
from goplay_tool.services.video.frame_buffer import FrameBuffer
from goplay_tool.utils.process_manager import process_manager


class TestFrameBuffer:
    """Kiểm thử bộ đệm khung hình tối ưu RAM (Latest-Frame-Only)."""

    def test_drop_old_frames_when_full(self) -> None:
        """Đảm bảo chỉ giữ duy nhất frame mới nhất khi đẩy nhiều frame liên tiếp."""
        buffer = FrameBuffer(max_size=1)
        assert buffer.max_size == 1

        # Đẩy 5 frame liên tục
        for i in range(5):
            fake_frame = np.full((10, 10), fill_value=i, dtype=np.uint8)
            buffer.put(fake_frame)

        # Đã loại bỏ 4 frame cũ
        assert buffer.dropped_frames == 4

        # Frame lấy ra phải là frame cuối cùng (fill_value = 4)
        latest = buffer.get_latest()
        assert latest is not None
        assert latest.frame[0, 0] == 4

    def test_get_latest_after_frame_id(self) -> None:
        """Không lấy lại frame cũ nếu đã đọc qua ID đó."""
        buffer = FrameBuffer(max_size=1)
        pkt1 = buffer.put(np.zeros((10, 10), dtype=np.uint8))
        read1 = buffer.get_latest(after_frame_id=0)
        assert read1 is not None and read1.frame_id == pkt1.frame_id

        # Đọc lại với after_frame_id = pkt1.frame_id mà chưa có frame mới -> None
        read2 = buffer.get_latest(after_frame_id=pkt1.frame_id, timeout=0.01)
        assert read2 is None


class TestPGMStreamDecoding:
    """Kiểm thử giải mã luồng PGM nhị phân từ FFmpeg image2pipe."""

    def test_read_single_pgm_frame(self) -> None:
        """Giải mã thành công một frame PGM tiêu chuẩn P5."""
        w, h = 64, 32
        header = f"P5\n{w} {h}\n255\n".encode("ascii")
        raw_pixels = bytes(range(256)) * (w * h // 256)
        raw_pixels = raw_pixels[: w * h]

        stream = io.BytesIO(header + raw_pixels)
        frame = read_pgm_frame(stream)
        assert frame is not None
        assert frame.shape == (h, w)
        assert frame.dtype == np.uint8

    def test_read_pgm_with_resolution_switch(self) -> None:
        """Tự động xử lý chính xác khi luồng đổi độ phân giải giữa các frame."""
        # Frame 1: 30x20
        f1_data = b"P5\n30 20\n255\n" + (b"\x10" * (30 * 20))
        # Frame 2: 50x40
        f2_data = b"P5\n50 40\n255\n" + (b"\x20" * (50 * 40))

        stream = io.BytesIO(f1_data + f2_data)
        out1 = read_pgm_frame(stream)
        out2 = read_pgm_frame(stream)

        assert out1 is not None and out1.shape == (20, 30)
        assert out2 is not None and out2.shape == (40, 50)


class TestSubprocessLifecycleAndZeroOrphans:
    """Kiểm thử quản lý tiến trình con đảm bảo 0 tiến trình mồ côi sau khi dừng."""

    def test_ocr_worker_client_clean_shutdown(self) -> None:
        """Khởi động và dừng OCRWorkerClient sạch sẽ không để lại tiến trình mồ côi."""
        initial_active = process_manager.active_count()

        client = OCRWorkerClient(tesseract_cmd="dummy_tess")
        started = client.start()
        assert started is True
        assert client.is_alive() is True
        assert process_manager.active_count() >= initial_active + 1

        # Dừng tiến trình con
        client.stop()
        time.sleep(0.3)
        assert client.is_alive() is False
        assert process_manager.active_count() == initial_active


class TestSyntheticVideoFrameFlow:
    """Kiểm thử luồng xử lý khung hình tổng hợp vẽ chữ bằng OpenCV."""

    def test_synthetic_frame_code_detection(
        self,
        app_state,
        code_matcher,
        code_dispatcher,
    ) -> None:
        """Tạo khung hình giả lập bằng cv2.putText và quét trích xuất GiftCode."""
        import cv2
        from goplay_tool.core.config import ScannerConfig
        from goplay_tool.services.ocr.ocr_protocol import OCRResult, OCRWordBox
        from goplay_tool.services.video.roi_scanner import AutoROIScanner

        scanner = AutoROIScanner(
            config=ScannerConfig(),
            app_state=app_state,
            code_matcher=code_matcher,
            code_dispatcher=code_dispatcher,
        )
        scanner.start_session()

        # Tạo khung hình 720x1280 nền đen vẽ chữ trắng CFEWCABCDEF
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        cv2.putText(
            frame,
            "CFEWCABCDEF",
            (200, 300),
            cv2.FONT_HERSHEY_SIMPLEX,
            1.5,
            (255, 255, 255),
            3,
        )

        # Mô phỏng kết quả OCR bóc tách từ khung hình
        fake_ocr = OCRResult(
            words=[
                OCRWordBox(
                    text="CFEWCABCDEF",
                    confidence=98.0,
                    x=195,
                    y=260,
                    width=280,
                    height=50,
                )
            ],
            full_text="CFEWCABCDEF",
            elapsed_ms=12.0,
        )

        detected = scanner.process_ocr_result(fake_ocr, frame=frame, frame_seq=1)
        assert "CFEWCABCDEF" in detected
        assert "CFEWCABCDEF" in app_state.processed_codes

