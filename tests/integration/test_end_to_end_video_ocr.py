"""Kiểm thử tích hợp End-to-End thực tế: Stream Video -> FFmpeg -> OCRWorker -> AutoROIScanner.

Tự động skip nếu môi trường chưa cài đặt binary thực tế của FFmpeg hoặc Tesseract.
Khi có đủ binary, tạo một video test 1280x720 cục bộ:
- Frame 1-3: Vẽ chữ rõ nét 'CFEWCABCDEF' ở vị trí cố định (300, 200).
- Frame 4-10: Vẽ chữ 'CFEWCXYZPQR' ở cùng vị trí đó.
Xác nhận:
- Hit 1 bắt 'CFEWCABCDEF' ngay từ Full Scan.
- Hit 2 khóa ROI và chuyển sang TRACK_ROI.
- Các frame sau bắt tiếp 'CFEWCXYZPQR' trong vùng TRACK_ROI.
"""

from __future__ import annotations

import tempfile
import time
from pathlib import Path
import cv2
import numpy as np
import pytest

from goplay_tool.core.app_state import AppState
from goplay_tool.core.config import ScannerConfig
from goplay_tool.repositories.pattern_repository import load_bundled_default_pattern
from goplay_tool.services.codes.code_dispatcher import CodeDispatcher
from goplay_tool.services.codes.code_matcher import CodeMatcher
from goplay_tool.services.goplay.giftcode_client import GoPlayGiftCodeClient
from goplay_tool.services.ocr.ocr_worker import OCRWorkerClient
from goplay_tool.services.ocr.tesseract_manager import TesseractManager
from goplay_tool.services.video.ffmpeg_manager import FFmpegManager
from goplay_tool.services.video.ffmpeg_reader import FFmpegReader
from goplay_tool.services.video.frame_buffer import FrameBuffer
from goplay_tool.services.video.roi_scanner import AutoROIScanner
from goplay_tool.services.video.roi_state import ROIState
from goplay_tool.services.video.youtube_stream import StreamInfo
from goplay_tool.utils.logger import CategorizedLogger


def test_end_to_end_video_ocr_lifecycle(tmp_path: Path) -> None:
    """Kiểm thử chu trình hoàn chỉnh từ video -> FFmpegReader -> OCRWorker -> AutoROIScanner."""
    import os
    ffmpeg_bin = FFmpegManager().find_ffmpeg_binary()
    if not ffmpeg_bin:
        std_ff = Path(os.environ.get("LOCALAPPDATA", "")) / "ToolAutoCodeLiveCF" / "runtime" / "ffmpeg" / "ffmpeg.exe"
        if std_ff.exists():
            ffmpeg_bin = str(std_ff)

    tess_bin = TesseractManager().find_tesseract_binary()

    if not ffmpeg_bin or not tess_bin:
        pytest.skip("Bỏ qua E2E test do máy chưa có binary FFmpeg hoặc Tesseract thực tế.")

    # 1. Tạo video test 1280x720 với 40 frame (fps=10)
    video_path = tmp_path / "test_stream.avi"
    fourcc = cv2.VideoWriter_fourcc(*"MJPG")
    out = cv2.VideoWriter(str(video_path), fourcc, 10.0, (1280, 720))

    for idx in range(40):
        frame = np.full((720, 1280, 3), 255, dtype=np.uint8)
        code_text = "CFEWCABCDEF" if idx < 25 else "CFEWCXYZPQR"
        cv2.putText(
            frame,
            code_text,
            (300, 250),
            cv2.FONT_HERSHEY_SIMPLEX,
            2.0,
            (0, 0, 0),
            4,
            cv2.LINE_AA,
        )
        out.write(frame)
    out.release()

    # 2. Khởi tạo toàn bộ pipeline
    from goplay_tool.core.event_bus import EventBus
    app_state = AppState(initial_pattern=load_bundled_default_pattern())
    event_bus = EventBus()
    code_matcher = CodeMatcher(app_state)
    giftcode_client = GoPlayGiftCodeClient(app_state)
    logger = CategorizedLogger(log_dir=tmp_path / "logs")
    code_dispatcher = CodeDispatcher(
        app_state=app_state,
        code_matcher=code_matcher,
        giftcode_client=giftcode_client,
        event_bus=event_bus,
        logger=logger,
    )

    scanner = AutoROIScanner(
        config=ScannerConfig(),
        app_state=app_state,
        code_matcher=code_matcher,
        code_dispatcher=code_dispatcher,
        logger=logger,
    )
    scanner.start_session()

    ocr_client = OCRWorkerClient(tesseract_cmd=tess_bin, logger=logger)
    assert ocr_client.start()

    frame_buffer = FrameBuffer(max_size=2)
    stream_info = StreamInfo(
        source_url=str(video_path),
        stream_url=str(video_path),
        title="Local Test Video",
        is_live=False,
        is_local_file=True,
    )

    # 3. Kiểm chứng FFmpegReader đọc được khung hình PGM từ video test
    reader = FFmpegReader(
        ffmpeg_binary=ffmpeg_bin,
        frame_buffer=frame_buffer,
        logger=logger,
    )
    assert reader.start(stream_info=stream_info, target_fps=10.0)
    sample_pkt = frame_buffer.get_latest(timeout=3.0)
    assert sample_pkt is not None, "FFmpegReader không đọc được khung hình từ video"
    reader.stop()

    try:
        # 4. Quét chuỗi khung hình qua Auto ROI Scanner và OCR Worker
        cap = cv2.VideoCapture(str(video_path))
        detected_history: list[str] = []
        frame_seq = 0

        while cap.isOpened():
            ret, frame = cap.read()
            if not ret:
                break

            frame_seq += 1
            crop_img, mode = scanner.prepare_ocr_input(frame)
            ocr_res = ocr_client.scan_image(crop_img, mode=mode, timeout=3.0)

            found = scanner.process_ocr_result(ocr_res, frame=frame, frame_seq=frame_seq)
            for f in found:
                if f not in detected_history:
                    detected_history.append(f)

            if len(detected_history) >= 2 and scanner.state == ROIState.TRACK_ROI:
                break

        cap.release()

        # Kiểm tra kết quả
        assert "CFEWCABCDEF" in detected_history, "Không bắt được mã đầu tiên 'CFEWCABCDEF'"
        assert "CFEWCXYZPQR" in detected_history, "Không bắt được mã thứ hai 'CFEWCXYZPQR'"
        assert scanner.state in (ROIState.LOCKED, ROIState.TRACK_ROI), "Không khóa được vùng ROI sau 2of3"
        assert "CFEWCABCDEF" in app_state.processed_codes
        assert "CFEWCXYZPQR" in app_state.processed_codes

    finally:
        reader.stop()
        ocr_client.stop()
