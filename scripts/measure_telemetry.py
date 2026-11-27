"""Script đo lường thực tế mức tiêu thụ RAM (RSS) và CPU qua 4 trạng thái hoạt động."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

# Thêm src vào sys.path
_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import cv2
import numpy as np
import psutil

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
from goplay_tool.utils.app_paths import get_runtime_dir
from goplay_tool.utils.logger import app_logger


def get_process_tree_memory(pid: int) -> float:
    """Tính tổng dung lượng RAM (RSS theo MB) của tiến trình cha cùng toàn bộ tiến trình con."""
    try:
        parent = psutil.Process(pid)
        total_rss = parent.memory_info().rss
        for child in parent.children(recursive=True):
            try:
                total_rss += child.memory_info().rss
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        return total_rss / (1024 * 1024)
    except Exception:
        return 0.0


def get_dir_size_mb(path: Path) -> float:
    """Tính tổng dung lượng thư mục theo MB."""
    if not path.exists():
        return 0.0
    total = sum(f.stat().st_size for f in path.glob("**/*") if f.is_file())
    return total / (1024 * 1024)


def main() -> None:
    current_pid = os.getpid()
    proc = psutil.Process(current_pid)

    print("=" * 60)
    print(" BẮT ĐẦU ĐO LƯỜNG TÀI NGUYÊN RAM / CPU THỰC TẾ (4 TRẠNG THÁI)")
    print("=" * 60)

    # ---------------------------------------------------------
    # Trạng thái A: Chỉ chạy Giao diện + Chat Scanner (OCR chưa bật)
    # ---------------------------------------------------------
    app_state = AppState(initial_pattern=load_bundled_default_pattern())
    code_matcher = CodeMatcher(app_state)
    giftcode_client = GoPlayGiftCodeClient(app_state)
    code_dispatcher = CodeDispatcher(
        app_state=app_state,
        code_matcher=code_matcher,
        giftcode_client=giftcode_client,
        event_bus=app_state.event_bus if hasattr(app_state, "event_bus") else None,  # type: ignore
    )

    # Khởi động mô phỏng nhận chat
    for i in range(10):
        code_dispatcher.submit_text(f"Admin: CFEWCSAMPLE{i:02d} nhập nhanh!", source="CHAT")

    time.sleep(1.0)
    proc.cpu_percent(interval=None)
    time.sleep(0.5)
    cpu_a = proc.cpu_percent(interval=None)
    ram_a = get_process_tree_memory(current_pid)

    print(f"\n[Trạng thái A] Giao diện + Chat Scanner:")
    print(f"  - RAM RSS: {ram_a:.2f} MB")
    print(f"  - CPU:     {cpu_a:.1f}%")

    # ---------------------------------------------------------
    # Chuẩn bị Video test để quét
    # ---------------------------------------------------------
    video_path = Path("test_stream_bench.avi")
    fourcc = cv2.VideoWriter_fourcc(*"MJPG")
    out = cv2.VideoWriter(str(video_path), fourcc, 5.0, (1280, 720))
    for idx in range(30):
        frame = np.full((720, 1280, 3), fill_value=40, dtype=np.uint8)
        cv2.rectangle(frame, (280, 160), (750, 240), (240, 240, 240), -1)
        code = "CFEWCABCDEF" if idx < 10 else "CFEWCXYZPQR"
        cv2.putText(frame, code, (300, 215), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (10, 10, 10), 4)
        out.write(frame)
    out.release()

    tess_bin = TesseractManager().find_tesseract_binary() or "tesseract"
    ff_bin = FFmpegManager().find_ffmpeg_binary() or "ffmpeg"

    ocr_client = OCRWorkerClient(tesseract_cmd=tess_bin)
    ocr_started = ocr_client.start()
    scanner = AutoROIScanner(
        config=ScannerConfig(),
        app_state=app_state,
        code_matcher=code_matcher,
        code_dispatcher=code_dispatcher,
    )
    scanner.start_session()

    # ---------------------------------------------------------
    # Trạng thái B: FULL_SCAN (1280x720 @ 1.0 FPS)
    # ---------------------------------------------------------
    test_frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    crop_b, mode_b = scanner.prepare_ocr_input(test_frame)
    res_b = ocr_client.scan_image(crop_b, mode=mode_b, timeout=2.0)
    scanner.process_ocr_result(res_b, frame=test_frame, frame_seq=1)

    time.sleep(0.5)
    cpu_b = proc.cpu_percent(interval=None)
    ram_b = get_process_tree_memory(current_pid)

    print(f"\n[Trạng thái B] Video Scanner FULL_SCAN (1280x720):")
    print(f"  - RAM RSS (Main + Worker): {ram_b:.2f} MB")
    print(f"  - CPU:                     {cpu_b:.1f}%")

    # ---------------------------------------------------------
    # Trạng thái C: TRACK_ROI (ROI Crop @ 2.5 FPS)
    # ---------------------------------------------------------
    # Ép trạng thái sang TRACK_ROI với bbox 200x60
    from goplay_tool.services.video.roi_state import BoundingBox, LockedROI
    scanner.state = ROIState.TRACK_ROI
    scanner.locked_roi = LockedROI.from_bbox(
        raw_bbox=BoundingBox(300, 200, 200, 60),
        padding=16,
        frame_w=1280,
        frame_h=720,
        code="CFEWCABCDEF",
    )
    crop_c, mode_c = scanner.prepare_ocr_input(test_frame)
    res_c = ocr_client.scan_image(crop_c, mode=mode_c, timeout=2.0)
    scanner.process_ocr_result(res_c, frame=test_frame, frame_seq=2)

    time.sleep(0.5)
    cpu_c = proc.cpu_percent(interval=None)
    ram_c = get_process_tree_memory(current_pid)

    print(f"\n[Trạng thái C] Video Scanner TRACK_ROI (Crop ROI 200x60):")
    print(f"  - RAM RSS (Main + Worker): {ram_c:.2f} MB")
    print(f"  - CPU:                     {cpu_c:.1f}%")

    # ---------------------------------------------------------
    # Trạng thái D: Sau khi dừng (Stop)
    # ---------------------------------------------------------
    ocr_client.stop()
    scanner.reset()
    time.sleep(1.0)
    cpu_d = proc.cpu_percent(interval=None)
    ram_d = get_process_tree_memory(current_pid)

    print(f"\n[Trạng thái D] Sau khi Stop (OCR Worker giải phóng hoàn toàn):")
    print(f"  - RAM RSS: {ram_d:.2f} MB")
    print(f"  - CPU:     {cpu_d:.1f}%")

    # Xóa file video test
    video_path.unlink(missing_ok=True)

    # ---------------------------------------------------------
    # Đo dung lượng runtime Tesseract và FFmpeg
    # ---------------------------------------------------------
    tess_dir = get_runtime_dir("tesseract")
    ff_dir = get_runtime_dir("ffmpeg")

    print("\n" + "=" * 60)
    print(" DUNG LƯỢNG RUNTIME LOCALAPPDATA:")
    print(f"  - Tesseract Runtime: {get_dir_size_mb(tess_dir):.2f} MB ({tess_dir})")
    print(f"  - FFmpeg Runtime:    {get_dir_size_mb(ff_dir):.2f} MB ({ff_dir})")
    print("=" * 60)


if __name__ == "__main__":
    main()
