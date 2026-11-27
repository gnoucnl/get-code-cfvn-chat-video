"""Máy trạng thái Auto ROI Scanner, chuẩn bị vùng crop và giám sát Watchdog.

Tuân thủ nghiêm ngặt các quy tắc:
1. Không bao giờ khóa ROI vì chữ thông thường (chỉ xét chuỗi khớp `CodeMatcher.is_valid_code`).
2. Bất kỳ GiftCode hợp lệ nào đạt ngưỡng confidence đều được gửi ngay lập tức sang `CodeDispatcher.submit_code`
   ở TẤT CẢ các trạng thái (`FULL_SCAN`, `CANDIDATE`, `TRACK_ROI`).
3. Cơ chế 2of3 chỉ quyết định thời điểm chuyển sang `TRACK_ROI`, tuyệt đối không làm trễ việc nhập code.
   Tuyệt đối không lấy bbox toàn khung giả lập từ full_text fallback để khóa ROI!
4. Watchdog giám sát mất khung hình, tiến trình chết, hoặc độ phân giải thay đổi lệch tỷ lệ;
   tuyệt đối KHÔNG hạ trạng thái về `FULL_SCAN` chỉ vì livestream lâu không xuất hiện GiftCode!
"""

from __future__ import annotations

import math
import time
from typing import TYPE_CHECKING, Any

import numpy as np

from goplay_tool.core.app_state import AppState
from goplay_tool.core.config import ScannerConfig
from goplay_tool.services.codes.code_dispatcher import CodeDispatcher
from goplay_tool.services.codes.code_matcher import CodeMatcher, normalize_candidate_text
from goplay_tool.services.video.roi_state import (
    BoundingBox,
    CandidateObservation,
    CandidateValidator,
    LockedROI,
    ROIState,
)
from goplay_tool.utils.logger import CategorizedLogger, app_logger

if TYPE_CHECKING:
    from goplay_tool.services.ocr.ocr_protocol import OCRResult, OCRWordBox
else:
    try:
        from goplay_tool.services.ocr.ocr_protocol import OCRResult, OCRWordBox
    except ImportError:
        OCRResult = Any  # type: ignore
        OCRWordBox = Any  # type: ignore


class AutoROIScanner:
    """Máy trạng thái Auto ROI Scanner điều phối quét toàn màn hình và bám đuổi vùng ROI."""

    def __init__(
        self,
        config: ScannerConfig,
        app_state: AppState,
        code_matcher: CodeMatcher,
        code_dispatcher: CodeDispatcher,
        logger: CategorizedLogger | None = None,
    ) -> None:
        self.config = config
        self.app_state = app_state
        self.code_matcher = code_matcher
        self.code_dispatcher = code_dispatcher
        self.logger = logger or app_logger

        self.state: ROIState = ROIState.IDLE
        self.locked_roi: LockedROI | None = None
        self.candidate_validator = CandidateValidator(
            required_hits=self.config.candidate_required_hits,
            window_frames=self.config.candidate_window_frames,
            iou_threshold=self.config.candidate_iou_threshold,
            center_dist_ratio=self.config.candidate_center_dist_ratio,
            confidence_threshold=self.config.ocr_confidence_threshold,
        )

    def start_session(self) -> None:
        """Bắt đầu phiên quét mới: chuyển sang FULL_SCAN và xóa sạch ROI của phiên cũ."""
        self.reset()
        self.state = ROIState.FULL_SCAN
        self.logger.info("ROI", "🚀 Khởi động Auto ROI Scanner: Bắt đầu chế độ FULL_SCAN...")

    def reset(self) -> None:
        """Xóa sạch ROI cũ và đưa máy trạng thái về IDLE."""
        self.locked_roi = None
        self.candidate_validator.reset()
        self.state = ROIState.IDLE

    def prepare_ocr_input(self, frame: np.ndarray) -> tuple[np.ndarray, str]:
        """Chuẩn bị ảnh đầu vào cho OCR: crop vùng ROI nếu đang `TRACK_ROI`, ngược lại giữ nguyên frame full.

        Trả về tuple: `(image_ndarray, mode)` với `mode` là `"roi"` hoặc `"full"`.
        Đảm bảo đồng bộ ngay lập tức trạng thái nếu phát hiện lệch tỷ lệ khung hình hoặc ROI vượt biên.
        """
        if frame is None or frame.size == 0:
            raise ValueError("Khung hình rỗng không hợp lệ")

        h, w = frame.shape[:2]

        if self.state == ROIState.TRACK_ROI and self.locked_roi is not None:
            orig_aspect = (
                float(self.locked_roi.frame_width) / float(self.locked_roi.frame_height)
                if self.locked_roi.frame_height > 0
                else 1.0
            )
            cur_aspect = float(w) / float(h) if h > 0 else 1.0
            aspect_diff = abs(cur_aspect - orig_aspect) / orig_aspect if orig_aspect > 0 else 0.0

            # Nếu tỷ lệ khung hình thay đổi bất thường (lệch >= 5%):
            # Hạ ngay trạng thái về FULL_SCAN để tránh lệch hệ quy chiếu tọa độ cho process_ocr_result!
            if aspect_diff >= 0.05:
                self.logger.warning(
                    "ROI",
                    f"Tỷ lệ khung hình thay đổi bất thường (từ {orig_aspect:.2f} sang {cur_aspect:.2f}). "
                    f"Tự động chuyển từ TRACK_ROI về FULL_SCAN để định vị lại...",
                )
                self.locked_roi = None
                self.candidate_validator.reset()
                self.state = ROIState.FULL_SCAN
                return frame, "full"

            proj_bbox = self.locked_roi.project_to_frame(w, h)
            if not proj_bbox.is_valid_within(w, h, min_size=4):
                self.logger.warning("ROI", "Vùng ROI chiếu ra ngoài khung hình. Chuyển ngay về FULL_SCAN.")
                self.locked_roi = None
                self.candidate_validator.reset()
                self.state = ROIState.FULL_SCAN
                return frame, "full"

            # Cắt vùng ảnh bằng numpy view slice (không copy thừa để tiết kiệm tối đa RAM)
            crop_roi = frame[
                proj_bbox.y : proj_bbox.y + proj_bbox.height,
                proj_bbox.x : proj_bbox.x + proj_bbox.width,
            ]
            if crop_roi.size > 0:
                return crop_roi, "roi"

        return frame, "full"

    def process_ocr_result(
        self,
        ocr_result: OCRResult,
        frame: np.ndarray,
        frame_seq: int,
    ) -> list[str]:
        """Phân tích kết quả OCR, trích xuất GiftCode, gửi nạp ngay và cập nhật máy trạng thái Auto ROI."""
        if frame is None or frame.size == 0:
            return []

        frame_h, frame_w = frame.shape[:2]
        snapshot = self.app_state.get_pattern_snapshot()
        detected_codes: list[str] = []

        # Tọa độ bù khi đang ở chế độ TRACK_ROI (vì kết quả word box trả về theo hệ tọa độ crop ROI)
        offset_x = 0
        offset_y = 0
        if self.state == ROIState.TRACK_ROI and self.locked_roi is not None:
            proj = self.locked_roi.project_to_frame(frame_w, frame_h)
            offset_x = proj.x
            offset_y = proj.y

        # Danh sách các ứng viên có BoundingBox thực từ OCRWordBox (chỉ dùng danh sách này để khóa ROI)
        word_candidates: list[tuple[str, BoundingBox, float]] = []

        # ----------------------------------------------------------------------
        # 1. Trích xuất ứng viên từ danh sách từ chi tiết (OCRWordBox)
        # ----------------------------------------------------------------------
        words = list(getattr(ocr_result, "words", []) or [])
        if words:
            # Trường hợp 1a: Một từ đơn lẻ chứa trọn GiftCode
            for w in words:
                clean_text = normalize_candidate_text(w.text, from_ocr=True)
                if not clean_text:
                    continue

                if self.code_matcher.is_valid_code(clean_text, snapshot):
                    global_box = BoundingBox(
                        x=w.x + offset_x,
                        y=w.y + offset_y,
                        width=w.width,
                        height=w.height,
                    )
                    word_candidates.append((clean_text, global_box, float(w.confidence)))

            # Trường hợp 1b: Các từ liền kề trên cùng dòng ghép lại thành GiftCode
            # Gom từ theo từng dòng (block_num, par_num, line_num)
            lines_map: dict[tuple[int, int, int], list[Any]] = {}
            for w in words:
                key = (int(getattr(w, "block_num", 0)), int(getattr(w, "par_num", 0)), int(getattr(w, "line_num", 0)))
                lines_map.setdefault(key, []).append(w)

            for line_words in lines_map.values():
                if len(line_words) < 2:
                    continue
                # Sắp xếp từ trái sang phải
                sorted_words = sorted(line_words, key=lambda item: item.x)
                n = len(sorted_words)
                # Thử ghép các chuỗi con liên tiếp từ 2 đến min(6, n) từ
                for i in range(n):
                    for j in range(i + 2, min(n + 1, i + 7)):
                        sub = sorted_words[i:j]
                        combo_text = "".join(normalize_candidate_text(item.text, from_ocr=True) for item in sub)
                        if self.code_matcher.is_valid_code(combo_text, snapshot):
                            min_x = min(item.x for item in sub) + offset_x
                            min_y = min(item.y for item in sub) + offset_y
                            max_x = max(item.x + item.width for item in sub) + offset_x
                            max_y = max(item.y + item.height for item in sub) + offset_y
                            avg_conf = sum(float(item.confidence) for item in sub) / len(sub)
                            box = BoundingBox(x=min_x, y=min_y, width=max_x - min_x, height=max_y - min_y)
                            word_candidates.append((combo_text, box, avg_conf))

        # ----------------------------------------------------------------------
        # 2. Fallback trích xuất từ full_text nếu words không bắt trọn vẹn
        # ----------------------------------------------------------------------
        full_text = getattr(ocr_result, "full_text", "") or ""
        fulltext_codes: list[str] = []
        if full_text:
            extracted_from_full = self.code_matcher.extract_codes(full_text, from_ocr=True, snapshot=snapshot)
            for c in extracted_from_full:
                if not any(wc[0] == c for wc in word_candidates):
                    fulltext_codes.append(c)

        # ----------------------------------------------------------------------
        # QUY TẮC SỐNG CÒN 2: GỬI CODE NGAY LẬP TỨC CHO CODE DISPATCHER!
        # ----------------------------------------------------------------------
        # Gửi mã từ các ứng viên có word box
        for code, _, conf in word_candidates:
            if conf >= self.config.ocr_confidence_threshold:
                self.code_dispatcher.submit_code(code, source="VIDEO")
                if code not in detected_codes:
                    detected_codes.append(code)

        # Gửi mã từ fallback full_text ngay lập tức
        for code in fulltext_codes:
            self.code_dispatcher.submit_code(code, source="VIDEO")
            if code not in detected_codes:
                detected_codes.append(code)

        # ----------------------------------------------------------------------
        # 3. Điều khiển máy trạng thái Auto ROI (FULL_SCAN -> CANDIDATE -> LOCKED -> TRACK_ROI)
        # LƯU Ý BẢO VỆ ROI: CHỈ dùng word_candidates có BoundingBox thực để xác thực 2of3!
        # Tuyệt đối không đưa BoundingBox toàn khung giả lập từ full_text fallback vào đây!
        # ----------------------------------------------------------------------
        valid_observations = [
            (c, b, conf)
            for c, b, conf in word_candidates
            if conf >= self.config.ocr_confidence_threshold
            and self.code_matcher.is_valid_code(c, snapshot)
        ]

        if self.state in (ROIState.FULL_SCAN, ROIState.CANDIDATE):
            if valid_observations:
                # Chọn ứng viên có độ tin cậy cao nhất trong frame này
                best_code, best_bbox, best_conf = max(valid_observations, key=lambda item: item[2])
                obs = CandidateObservation(
                    frame_seq=frame_seq,
                    code=best_code,
                    bbox=best_bbox,
                    confidence=best_conf,
                )

                # Kiểm tra cơ chế 2of3
                locked_bbox = self.candidate_validator.add_observation(obs, frame_w, frame_h)
                if locked_bbox is not None:
                    # Đạt 2of3 -> Khóa ROI!
                    self.state = ROIState.LOCKED
                    self.locked_roi = LockedROI.from_bbox(
                        raw_bbox=locked_bbox,
                        padding=self.config.roi_padding,
                        frame_w=frame_w,
                        frame_h=frame_h,
                        code=best_code,
                    )
                    self.logger.success(
                        "ROI",
                        f"🎯 ĐÃ KHÓA VÙNG ROI THÀNH CÔNG! Vị trí: {self.locked_roi.bbox.to_tuple()} "
                        f"(Kích thước gốc {frame_w}x{frame_h}, Mã kích hoạt: {best_code})",
                    )
                    # Chuyển tiếp ngay sang chế độ TRACK_ROI
                    self.state = ROIState.TRACK_ROI
                else:
                    # Chưa đủ 2of3 nhưng đã có ít nhất 1 hit
                    self.state = ROIState.CANDIDATE
                    self.logger.info(
                        "ROI",
                        f"🔍 Phát hiện ứng viên tiềm năng: {best_code} ({best_conf:.1f}%). "
                        f"Đang chờ quan sát thứ 2 để khóa ROI...",
                    )
            else:
                # Frame này không thấy mã nào, loại bỏ quan sát cũ quá hạn
                self.candidate_validator.prune_outdated(frame_seq)
                if not self.candidate_validator.observations:
                    self.state = ROIState.FULL_SCAN

        elif self.state == ROIState.TRACK_ROI:
            # Ở chế độ TRACK_ROI, giữ nguyên vị trí locked_roi; không tự ý dịch chuyển khi không có lý do.
            pass

        return detected_codes

    def check_watchdog(
        self,
        now: float,
        last_frame_ts: float,
        ffmpeg_alive: bool,
        ocr_alive: bool,
        frame_shape: tuple[int, int] | None,
    ) -> tuple[bool, str]:
        """Kiểm tra sức khỏe hệ thống: mất frame, crash tiến trình hoặc độ phân giải đổi lệch tỷ lệ.

        TUYỆT ĐỐI KHÔNG hạ trạng thái về FULL_SCAN chỉ vì livestream lâu không xuất hiện GiftCode!
        """
        # 1. Kiểm tra tiến trình FFmpeg
        if not ffmpeg_alive:
            return False, "Tiến trình FFmpeg đã dừng hoặc gặp lỗi"

        # 2. Kiểm tra tiến trình OCR Worker
        if not ocr_alive:
            return False, "Tiến trình OCR Worker đã dừng hoặc gặp lỗi"

        # 3. Kiểm tra timeout nhận frame
        if last_frame_ts > 0 and (now - last_frame_ts) > self.config.watchdog_timeout_sec:
            return False, f"Không nhận được khung hình mới trong {self.config.watchdog_timeout_sec:.1f}s (Watchdog Timeout)"

        # 4. Kiểm tra bất thường về độ phân giải khi đang TRACK_ROI
        if self.state == ROIState.TRACK_ROI and self.locked_roi is not None and frame_shape is not None:
            h, w = frame_shape
            if h <= 0 or w <= 0 or h < 100 or w < 100:
                self.logger.warning("ROI", f"Kích thước khung hình quá nhỏ ({w}x{h}). Trở về FULL_SCAN.")
                self.locked_roi = None
                self.candidate_validator.reset()
                self.state = ROIState.FULL_SCAN
                return True, "Khung hình quá nhỏ, đã chuyển về FULL_SCAN"

            orig_aspect = (
                float(self.locked_roi.frame_width) / float(self.locked_roi.frame_height)
                if self.locked_roi.frame_height > 0
                else 1.0
            )
            cur_aspect = float(w) / float(h)
            aspect_diff = abs(cur_aspect - orig_aspect) / orig_aspect

            # Nếu tỷ lệ khung hình thay đổi bất thường (lệch >= 5%)
            if aspect_diff >= 0.05:
                self.logger.warning(
                    "ROI",
                    f"Tỷ lệ khung hình thay đổi bất thường (từ {orig_aspect:.2f} sang {cur_aspect:.2f}). "
                    f"Tự động chuyển từ TRACK_ROI về FULL_SCAN để tìm lại vị trí...",
                )
                self.locked_roi = None
                self.candidate_validator.reset()
                self.state = ROIState.FULL_SCAN
                return True, "Tỷ lệ khung hình đổi bất thường, đã chuyển về FULL_SCAN"

            # Kiểm tra hộp giới hạn chiếu lại có hợp lệ không
            proj_bbox = self.locked_roi.project_to_frame(w, h)
            if not proj_bbox.is_valid_within(w, h, min_size=4):
                self.logger.warning("ROI", "Vùng ROI chiếu ra ngoài khung hình. Trở về FULL_SCAN.")
                self.locked_roi = None
                self.candidate_validator.reset()
                self.state = ROIState.FULL_SCAN
                return True, "ROI chiếu không hợp lệ, đã chuyển về FULL_SCAN"

        return True, "OK"
