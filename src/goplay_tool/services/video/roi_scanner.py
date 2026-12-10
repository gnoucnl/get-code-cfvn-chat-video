"""Máy trạng thái Auto ROI Scanner hỗ trợ đa vùng (Multi-ROI), gom cụm thông minh và Watchdog.

Tuân thủ nghiêm ngặt các quy tắc:
1. Không bao giờ khóa ROI vì chữ thông thường (chỉ xét chuỗi khớp `CodeMatcher.is_valid_code`).
2. Bất kỳ GiftCode hợp lệ nào đạt ngưỡng confidence đều được gửi ngay lập tức sang `CodeDispatcher.submit_code`
   ở TẤT CẢ các trạng thái (`FULL_SCAN`, `CANDIDATE`, `TRACK_ROI`).
3. Cơ chế 2of3 chỉ quyết định thời điểm khóa/mở rộng ROI, tuyệt đối không làm trễ việc nhập code.
   Tuyệt đối không lấy bbox toàn khung giả lập từ full_text fallback để khóa ROI!
4. Hỗ trợ khóa đồng thời 2, 3 hoặc nhiều vùng GiftCode:
   - Các dòng GiftCode nằm gần nhau trong cùng 1 khung được gom thành 1 cụm ROI thống nhất (quét 1 lần bao trọn cả 2-3 dòng).
   - Các vùng GiftCode tách biệt trên màn hình được khóa thành nhiều ROI độc lập và quét tuần tự từng vùng.
   - Cơ chế thăm dò toàn khung định kỳ (Discovery Probe) trong `TRACK_ROI` giúp phát hiện và tự mở rộng/thêm vùng mới
     nếu livestream ban đầu chỉ hiện 1 code rồi sau đó mới hiện 2-3 code, mà KHÔNG hạ trạng thái về `FULL_SCAN`.
5. Watchdog giám sát mất khung hình, tiến trình chết, hoặc độ phân giải thay đổi lệch tỷ lệ;
   tuyệt đối KHÔNG hạ trạng thái về `FULL_SCAN` chỉ vì livestream lâu không xuất hiện GiftCode!
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Sequence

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
    cluster_and_merge_rois,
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


@dataclass(slots=True)
class OCRScanTask:
    """Một đơn vị ảnh cần gửi sang OCR Worker (toàn khung hoặc 1 vùng ROI đã cắt)."""

    image: np.ndarray
    mode: str  # "full" hoặc "roi"
    offset_x: int = 0
    offset_y: int = 0
    roi_index: int | None = None
    is_discovery: bool = False
    upscale: float | None = None


class AutoROIScanner:
    """Máy trạng thái Auto ROI Scanner điều phối quét toàn màn hình và bám đuổi đa vùng ROI."""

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
        self.locked_rois: list[LockedROI] = []
        self.candidate_validator = CandidateValidator(
            required_hits=self.config.candidate_required_hits,
            window_frames=self.config.candidate_window_frames,
            iou_threshold=self.config.candidate_iou_threshold,
            center_dist_ratio=self.config.candidate_center_dist_ratio,
            confidence_threshold=self.config.ocr_confidence_threshold,
        )

        # Bộ điều phối quét thăm dò toàn khung (Discovery Probe) trong trạng thái TRACK_ROI
        self._last_discovery_ts: float = 0.0
        self._pending_discovery_frames: int = 0
        self._discovery_scan_seq: int = 0

    @property
    def locked_roi(self) -> LockedROI | None:
        """Thuộc tính tương thích ngược trả về vùng ROI chính đầu tiên (nếu có)."""
        return self.locked_rois[0] if self.locked_rois else None

    @locked_roi.setter
    def locked_roi(self, value: LockedROI | None) -> None:
        """Hỗ trợ gán trực tiếp vùng ROI đơn lẻ (tương thích ngược với các bài test/caller cũ)."""
        if value is None:
            self.locked_rois.clear()
        else:
            self.locked_rois = [value]

    def total_region_count(self) -> int:
        """Tổng số dòng/vùng GiftCode thành phần đang được bao phủ bởi tất cả các cụm ROI."""
        return sum(max(1, roi.region_count) for roi in self.locked_rois)

    def get_roi_summary(self) -> str:
        """Chuỗi tóm tắt tọa độ các vùng ROI đang khóa phục vụ hiển thị Telemetry trên GUI."""
        if not self.locked_rois:
            return ""
        total_regions = self.total_region_count()
        if len(self.locked_rois) == 1:
            roi = self.locked_rois[0]
            coords = str(roi.bbox.to_tuple())
            if total_regions > 1:
                return f"1 cụm ({total_regions} mã): {coords}"
            return coords
        coords_list = " | ".join(str(roi.bbox.to_tuple()) for roi in self.locked_rois[:3])
        if len(self.locked_rois) > 3:
            coords_list += f" | +{len(self.locked_rois) - 3}"
        return f"{len(self.locked_rois)} vùng ({total_regions} mã): {coords_list}"

    def start_session(self) -> None:
        """Bắt đầu phiên quét mới: chuyển sang FULL_SCAN và xóa sạch ROI của phiên cũ."""
        self.reset()
        self.state = ROIState.FULL_SCAN
        self.logger.info("ROI", "🚀 Khởi động Auto ROI Scanner: Bắt đầu chế độ FULL_SCAN...")

    def reset(self) -> None:
        """Xóa sạch toàn bộ ROI cũ và đưa máy trạng thái về IDLE."""
        self.locked_rois.clear()
        self.candidate_validator.reset()
        self._last_discovery_ts = 0.0
        self._pending_discovery_frames = 0
        self._discovery_scan_seq = 0
        self.state = ROIState.IDLE

    def _clear_rois_to_full_scan(self) -> None:
        """Hạ trạng thái về FULL_SCAN khi khung hình thay đổi tỷ lệ hoặc ROI không còn hợp lệ."""
        self.locked_rois.clear()
        self.candidate_validator.reset()
        self._last_discovery_ts = 0.0
        self._pending_discovery_frames = 0
        self._discovery_scan_seq = 0
        self.state = ROIState.FULL_SCAN

    def _validate_rois_for_frame(self, frame_w: int, frame_h: int) -> list[tuple[int, LockedROI, BoundingBox]]:
        """Kiểm tra tỷ lệ khung hình và chiếu tất cả LockedROI sang kích thước khung hình hiện tại.

        Nếu phát hiện lệch tỷ lệ >= 5% hoặc toàn bộ ROI vượt biên, tự động đưa về `FULL_SCAN` và trả về list rỗng.
        """
        if not self.locked_rois:
            return []

        cur_aspect = float(frame_w) / float(frame_h) if frame_h > 0 else 1.0
        projected_items: list[tuple[int, LockedROI, BoundingBox]] = []

        for idx, roi in enumerate(self.locked_rois):
            orig_aspect = (
                float(roi.frame_width) / float(roi.frame_height)
                if roi.frame_height > 0
                else 1.0
            )
            aspect_diff = abs(cur_aspect - orig_aspect) / orig_aspect if orig_aspect > 0 else 0.0
            if aspect_diff >= 0.05:
                self.logger.warning(
                    "ROI",
                    f"Tỷ lệ khung hình thay đổi bất thường (từ {orig_aspect:.2f} sang {cur_aspect:.2f}). "
                    f"Tự động chuyển từ TRACK_ROI về FULL_SCAN để định vị lại...",
                )
                self._clear_rois_to_full_scan()
                return []

            proj_bbox = roi.project_to_frame(frame_w, frame_h)
            if not proj_bbox.is_valid_within(frame_w, frame_h, min_size=4):
                self.logger.warning("ROI", f"Vùng ROI #{idx + 1} chiếu ra ngoài khung hình. Chuyển ngay về FULL_SCAN.")
                self._clear_rois_to_full_scan()
                return []

            projected_items.append((idx, roi, proj_bbox))

        return projected_items

    def _should_run_discovery_probe(self, now: float) -> bool:
        """Quyết định xem nhịp hiện tại trong `TRACK_ROI` có nên chạy 1 lượt thăm dò toàn khung hay không."""
        if not self.config.multi_roi_enabled:
            return False
        if self._pending_discovery_frames > 0:
            return True
        interval = self.config.roi_discovery_interval_sec
        if interval <= 0.0:
            return False
        if self._last_discovery_ts <= 0.0:
            self._last_discovery_ts = now
            return False
        return (now - self._last_discovery_ts) >= interval

    def prepare_ocr_tasks(
        self,
        frame: np.ndarray,
        now: float | None = None,
    ) -> list[OCRScanTask]:
        """Chuẩn bị danh sách tác vụ ảnh đầu vào cho OCR (1 full frame hoặc danh sách các vùng ROI).

        - Khi ở `FULL_SCAN` / `CANDIDATE`: trả về 1 tác vụ quét toàn khung.
        - Khi ở `TRACK_ROI`:
          + Nếu đến chu kỳ thăm dò (hoặc đang xác thực 2of3 cho vùng mới): trả về 1 tác vụ full-frame
            (`is_discovery=True`) nhưng VẪN giữ nguyên trạng thái `TRACK_ROI`.
          + Ngược lại: cắt và trả về từng vùng ROI đã khóa (numpy view slice không copy thừa RAM).
        """
        if frame is None or frame.size == 0:
            raise ValueError("Khung hình rỗng không hợp lệ")

        h, w = frame.shape[:2]
        current_time = time.monotonic() if now is None else float(now)

        if self.state == ROIState.TRACK_ROI and self.locked_rois:
            projected = self._validate_rois_for_frame(w, h)
            if not projected:
                return [OCRScanTask(image=frame, mode="full", offset_x=0, offset_y=0)]

            # Nhịp thăm dò toàn khung định kỳ để bắt thêm dòng/vùng GiftCode xuất hiện muộn
            if self._should_run_discovery_probe(current_time):
                return [
                    OCRScanTask(
                        image=frame,
                        mode="full",
                        offset_x=0,
                        offset_y=0,
                        roi_index=None,
                        is_discovery=True,
                        upscale=None,
                    )
                ]

            tasks: list[OCRScanTask] = []
            for idx, roi, proj_bbox in projected:
                crop_roi = frame[
                    proj_bbox.y : proj_bbox.y + proj_bbox.height,
                    proj_bbox.x : proj_bbox.x + proj_bbox.width,
                ]
                if crop_roi.size <= 0:
                    continue

                # Nếu chiều cao từng dòng chữ nhỏ (< 36px), yêu cầu phóng đại 2x ngay cả khi cụm gồm 2-3 dòng (> 64px)
                avg_line_h = roi.avg_line_height(frame_h=h)
                upscale_hint: float | None = 2.0 if avg_line_h < 36.0 else None

                tasks.append(
                    OCRScanTask(
                        image=crop_roi,
                        mode="roi",
                        offset_x=proj_bbox.x,
                        offset_y=proj_bbox.y,
                        roi_index=idx,
                        is_discovery=False,
                        upscale=upscale_hint,
                    )
                )

            if tasks:
                return tasks

        return [OCRScanTask(image=frame, mode="full", offset_x=0, offset_y=0)]

    def prepare_ocr_input(self, frame: np.ndarray) -> tuple[np.ndarray, str]:
        """API tương thích ngược trả về `(image_ndarray, mode)` cho caller đơn tác vụ."""
        if frame is None or frame.size == 0:
            raise ValueError("Khung hình rỗng không hợp lệ")

        h, w = frame.shape[:2]
        if self.state == ROIState.TRACK_ROI and self.locked_rois:
            projected = self._validate_rois_for_frame(w, h)
            if not projected:
                return frame, "full"
            _, _, proj_bbox = projected[0]
            crop_roi = frame[
                proj_bbox.y : proj_bbox.y + proj_bbox.height,
                proj_bbox.x : proj_bbox.x + proj_bbox.width,
            ]
            if crop_roi.size > 0:
                return crop_roi, "roi"

        return frame, "full"

    def _extract_candidates_from_result(
        self,
        ocr_result: OCRResult,
        offset_x: int,
        offset_y: int,
        snapshot: Any,
    ) -> tuple[list[tuple[str, BoundingBox, float]], list[str]]:
        """Trích xuất toàn bộ ứng viên có BoundingBox và các mã fallback từ một OCRResult."""
        word_candidates: list[tuple[str, BoundingBox, float]] = []

        words = list(getattr(ocr_result, "words", []) or [])
        if words:
            # Trường hợp 1a: Một từ đơn lẻ chứa trọn GiftCode (hoặc kèm tiền tố dính như '1:CFEWCABCDEF')
            for w in words:
                clean_text = normalize_candidate_text(w.text, from_ocr=True)
                if not clean_text:
                    continue

                global_box = BoundingBox(
                    x=w.x + offset_x,
                    y=w.y + offset_y,
                    width=w.width,
                    height=w.height,
                )
                if self.code_matcher.is_valid_code(clean_text, snapshot):
                    word_candidates.append((clean_text, global_box, float(w.confidence)))
                else:
                    embedded_codes = self.code_matcher.extract_codes(w.text, from_ocr=True, snapshot=snapshot)
                    for emb_code in embedded_codes:
                        word_candidates.append((emb_code, global_box, float(w.confidence)))

            # Trường hợp 1b: Các từ liền kề trên cùng dòng ghép lại thành GiftCode
            lines_map: dict[tuple[int, int, int], list[Any]] = {}
            for w in words:
                key = (
                    int(getattr(w, "block_num", 0)),
                    int(getattr(w, "par_num", 0)),
                    int(getattr(w, "line_num", 0)),
                )
                lines_map.setdefault(key, []).append(w)

            for line_words in lines_map.values():
                if len(line_words) < 2:
                    continue
                sorted_words = sorted(line_words, key=lambda item: item.x)
                n = len(sorted_words)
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

        # Fallback trích xuất từ full_text nếu words không bắt trọn vẹn
        full_text = getattr(ocr_result, "full_text", "") or ""
        fulltext_codes: list[str] = []
        if full_text:
            extracted_from_full = self.code_matcher.extract_codes(full_text, from_ocr=True, snapshot=snapshot)
            for c in extracted_from_full:
                if not any(wc[0] == c for wc in word_candidates):
                    fulltext_codes.append(c)

        return word_candidates, fulltext_codes

    def _deduplicate_word_candidates(
        self,
        candidates: list[tuple[str, BoundingBox, float]],
        frame_w: int,
        frame_h: int,
    ) -> list[tuple[str, BoundingBox, float]]:
        """Khử trùng các ứng viên cùng mã và cùng vị trí trong cùng một frame (giữ độ tin cậy cao nhất)."""
        sorted_cands = sorted(candidates, key=lambda item: item[2], reverse=True)
        unique: list[tuple[str, BoundingBox, float]] = []

        for code, box, conf in sorted_cands:
            norm_code = code.strip().upper()
            is_dup = False
            for u_code, u_box, _ in unique:
                if u_code != norm_code:
                    continue
                if (
                    box.iou(u_box) >= self.config.candidate_iou_threshold
                    or box.center_distance_ratio(u_box, frame_w, frame_h) <= self.config.candidate_center_dist_ratio
                ):
                    is_dup = True
                    break
            if not is_dup:
                unique.append((norm_code, box, conf))

        return unique

    def _collect_same_frame_siblings(
        self,
        confirmed_items: Sequence[tuple[str, BoundingBox]],
        valid_observations: Sequence[tuple[str, BoundingBox, float]],
        frame_w: int,
        frame_h: int,
    ) -> list[tuple[str, BoundingBox]]:
        """Thu thập thêm các dòng GiftCode hợp lệ nằm ngay cạnh vùng vừa đạt 2of3 trong cùng frame.

        Giúp xử lý trường hợp khung chứa 3 dòng code nhưng ở frame 1 OCR chỉ đọc rõ 2 dòng,
        đến frame 2 đọc đủ cả 3 dòng -> khóa trọn cả 3 dòng ngay lập tức thay vì bỏ sót dòng thứ 3.
        """
        items: list[tuple[str, BoundingBox]] = list(confirmed_items)
        if not self.config.multi_roi_enabled or not items:
            return items

        added_any = True
        while added_any:
            added_any = False
            for code, box, _ in valid_observations:
                already_included = any(
                    c == code
                    and (
                        box.iou(b) >= self.config.candidate_iou_threshold
                        or box.center_distance_ratio(b, frame_w, frame_h) <= self.config.candidate_center_dist_ratio
                    )
                    for c, b in items
                )
                if already_included:
                    continue

                near_confirmed = any(
                    box.should_cluster_with(
                        b,
                        frame_w=frame_w,
                        frame_h=frame_h,
                        max_area_ratio=self.config.roi_cluster_max_area_ratio,
                    )
                    for _, b in items
                )
                if near_confirmed:
                    items.append((code, box))
                    added_any = True

        return items

    def process_ocr_results(
        self,
        task_results: Sequence[tuple[OCRScanTask, OCRResult]],
        frame: np.ndarray,
        frame_seq: int,
        now: float | None = None,
    ) -> list[str]:
        """Phân tích tập kết quả OCR từ một hoặc nhiều vùng quét, gửi nạp mã ngay và cập nhật Multi-ROI."""
        if frame is None or frame.size == 0 or not task_results:
            return []

        frame_h, frame_w = frame.shape[:2]
        current_time = time.monotonic() if now is None else float(now)
        snapshot = self.app_state.get_pattern_snapshot()
        detected_codes: list[str] = []

        all_word_candidates: list[tuple[str, BoundingBox, float]] = []
        all_fulltext_codes: list[str] = []
        had_discovery_task = False

        for task, ocr_result in task_results:
            if task.is_discovery:
                had_discovery_task = True
            w_cands, ft_codes = self._extract_candidates_from_result(
                ocr_result=ocr_result,
                offset_x=task.offset_x,
                offset_y=task.offset_y,
                snapshot=snapshot,
            )
            all_word_candidates.extend(w_cands)
            for c in ft_codes:
                if c not in all_fulltext_codes:
                    all_fulltext_codes.append(c)

        # Khử trùng ứng viên từ các vùng trùng biên (nếu có)
        word_candidates = self._deduplicate_word_candidates(all_word_candidates, frame_w, frame_h)

        # ----------------------------------------------------------------------
        # QUY TẮC SỐNG CÒN 2: GỬI CODE NGAY LẬP TỨC CHO CODE DISPATCHER!
        # ----------------------------------------------------------------------
        for code, _, conf in word_candidates:
            if conf >= self.config.ocr_confidence_threshold:
                self.code_dispatcher.submit_code(code, source="VIDEO")
                if code not in detected_codes:
                    detected_codes.append(code)

        for code in all_fulltext_codes:
            self.code_dispatcher.submit_code(code, source="VIDEO")
            if code not in detected_codes:
                detected_codes.append(code)

        # ----------------------------------------------------------------------
        # 3. Điều khiển máy trạng thái Auto ROI (FULL_SCAN -> CANDIDATE -> LOCKED -> TRACK_ROI)
        # CHỈ dùng word_candidates có BoundingBox thực để xác thực 2of3 và khóa ROI!
        # ----------------------------------------------------------------------
        valid_observations = [
            (c, b, conf)
            for c, b, conf in word_candidates
            if conf >= self.config.ocr_confidence_threshold
            and self.code_matcher.is_valid_code(c, snapshot)
        ]

        if self.state in (ROIState.FULL_SCAN, ROIState.CANDIDATE):
            if valid_observations:
                if self.config.multi_roi_enabled:
                    obs_list = [
                        CandidateObservation(
                            frame_seq=frame_seq,
                            code=c,
                            bbox=b,
                            confidence=conf,
                        )
                        for c, b, conf in valid_observations
                    ]
                    confirmed = self.candidate_validator.add_frame_observations(obs_list, frame_w, frame_h)
                else:
                    best_code, best_bbox, best_conf = max(valid_observations, key=lambda item: item[2])
                    obs = CandidateObservation(
                        frame_seq=frame_seq,
                        code=best_code,
                        bbox=best_bbox,
                        confidence=best_conf,
                    )
                    locked_bbox = self.candidate_validator.add_observation(obs, frame_w, frame_h)
                    confirmed = [(best_code, locked_bbox)] if locked_bbox is not None else []

                if confirmed:
                    items_to_lock = self._collect_same_frame_siblings(
                        confirmed_items=confirmed,
                        valid_observations=valid_observations,
                        frame_w=frame_w,
                        frame_h=frame_h,
                    )
                    self.state = ROIState.LOCKED
                    self.locked_rois, _ = cluster_and_merge_rois(
                        existing_rois=self.locked_rois,
                        confirmed_items=items_to_lock,
                        padding=self.config.roi_padding,
                        frame_w=frame_w,
                        frame_h=frame_h,
                        max_rois=self.config.max_locked_rois if self.config.multi_roi_enabled else 1,
                        max_area_ratio=self.config.roi_cluster_max_area_ratio,
                    )
                    self._last_discovery_ts = current_time

                    # Nếu vẫn còn ứng viên khác ở vị trí tách biệt mới có 1 hit trong cùng frame,
                    # bật thăm dò ngay ở các frame kế tiếp để xác thực 2of3 nốt cho vùng đó!
                    if self.config.multi_roi_enabled:
                        self._prune_covered_pending_observations(frame_w, frame_h)
                        if self.candidate_validator.has_pending_observations():
                            self._pending_discovery_frames = self.config.candidate_window_frames
                            self._discovery_scan_seq = frame_seq
                        else:
                            self._pending_discovery_frames = 0

                    trigger_codes = ", ".join(c for c, _ in items_to_lock)
                    self.logger.success(
                        "ROI",
                        f"🎯 ĐÃ KHÓA ROI THÀNH CÔNG! [{self.get_roi_summary()}] "
                        f"(Khung hình {frame_w}x{frame_h}, Mã kích hoạt: {trigger_codes})",
                    )
                    self.state = ROIState.TRACK_ROI
                else:
                    self.state = ROIState.CANDIDATE
                    cand_summary = ", ".join(f"{c} ({conf:.0f}%)" for c, _, conf in valid_observations[:4])
                    self.logger.info(
                        "ROI",
                        f"🔍 Phát hiện {len(valid_observations)} ứng viên tiềm năng: {cand_summary}. "
                        f"Đang chờ quan sát thứ 2 để khóa ROI...",
                    )
            else:
                self.candidate_validator.prune_outdated(frame_seq)
                if not self.candidate_validator.observations:
                    self.state = ROIState.FULL_SCAN

        elif self.state == ROIState.TRACK_ROI:
            if had_discovery_task and self.config.multi_roi_enabled:
                self._handle_discovery_probe_results(
                    valid_observations=valid_observations,
                    frame_w=frame_w,
                    frame_h=frame_h,
                    now=current_time,
                )

        return detected_codes

    def _prune_covered_pending_observations(self, frame_w: int, frame_h: int) -> None:
        """Loại bỏ các ứng viên chờ trong CandidateValidator đã nằm gọn trong các ROI đã khóa."""
        if not self.locked_rois:
            return
        self.candidate_validator.observations = [
            obs
            for obs in self.candidate_validator.observations
            if not any(roi.covers_bbox(obs.bbox, frame_w, frame_h) for roi in self.locked_rois)
        ]

    def _handle_discovery_probe_results(
        self,
        valid_observations: Sequence[tuple[str, BoundingBox, float]],
        frame_w: int,
        frame_h: int,
        now: float,
    ) -> None:
        """Xử lý kết quả từ nhịp quét thăm dò toàn khung trong khi vẫn duy trì `TRACK_ROI`."""
        self._last_discovery_ts = now

        outside_observations = [
            (c, b, conf)
            for c, b, conf in valid_observations
            if not any(roi.covers_bbox(b, frame_w, frame_h) for roi in self.locked_rois)
        ]

        if outside_observations:
            self._discovery_scan_seq += 1
            disc_obs = [
                CandidateObservation(
                    frame_seq=self._discovery_scan_seq,
                    code=c,
                    bbox=b,
                    confidence=conf,
                )
                for c, b, conf in outside_observations
            ]
            confirmed_new = self.candidate_validator.add_frame_observations(disc_obs, frame_w, frame_h)

            if confirmed_new:
                items_to_add = self._collect_same_frame_siblings(
                    confirmed_items=confirmed_new,
                    valid_observations=outside_observations,
                    frame_w=frame_w,
                    frame_h=frame_h,
                )
                self.locked_rois, changed = cluster_and_merge_rois(
                    existing_rois=self.locked_rois,
                    confirmed_items=items_to_add,
                    padding=self.config.roi_padding,
                    frame_w=frame_w,
                    frame_h=frame_h,
                    max_rois=self.config.max_locked_rois,
                    max_area_ratio=self.config.roi_cluster_max_area_ratio,
                )
                self._prune_covered_pending_observations(frame_w, frame_h)

                if changed:
                    added_codes = ", ".join(c for c, _ in items_to_add)
                    self.logger.success(
                        "ROI",
                        f"🎯 ĐÃ MỞ RỘNG / KHÓA THÊM VÙNG ROI MỚI! [{self.get_roi_summary()}] "
                        f"(Mã mới: {added_codes})",
                    )

                if self.candidate_validator.has_pending_observations():
                    self._pending_discovery_frames = max(
                        self._pending_discovery_frames,
                        self.config.candidate_window_frames,
                    )
                else:
                    self._pending_discovery_frames = 0
            else:
                # Mới phát hiện 1 hit ở vùng mới ngoài ROI -> quét thăm dò liền các frame sau để chốt 2of3 nhanh
                self._pending_discovery_frames = max(
                    self._pending_discovery_frames,
                    self.config.candidate_window_frames,
                )
                cand_summary = ", ".join(c for c, _, _ in outside_observations[:3])
                self.logger.info(
                    "ROI",
                    f"🔎 Thăm dò phát hiện thêm vùng GiftCode mới ({cand_summary}). "
                    f"Đang xác thực 2of3 để khóa thêm vùng...",
                )
        else:
            if self._pending_discovery_frames > 0:
                self._discovery_scan_seq += 1
                self.candidate_validator.prune_outdated(self._discovery_scan_seq)
                self._pending_discovery_frames = max(0, self._pending_discovery_frames - 1)
                if not self.candidate_validator.has_pending_observations():
                    self._pending_discovery_frames = 0

    def process_ocr_result(
        self,
        ocr_result: OCRResult,
        frame: np.ndarray,
        frame_seq: int,
    ) -> list[str]:
        """API tương thích ngược cho caller đơn tác vụ (nhận 1 OCRResult duy nhất)."""
        if frame is None or frame.size == 0:
            return []

        frame_h, frame_w = frame.shape[:2]
        offset_x = 0
        offset_y = 0
        mode = "full"
        roi_index: int | None = None

        if self.state == ROIState.TRACK_ROI and self.locked_rois:
            proj = self.locked_rois[0].project_to_frame(frame_w, frame_h)
            offset_x = proj.x
            offset_y = proj.y
            mode = "roi"
            roi_index = 0

        synthetic_task = OCRScanTask(
            image=frame,
            mode=mode,
            offset_x=offset_x,
            offset_y=offset_y,
            roi_index=roi_index,
            is_discovery=False,
        )
        return self.process_ocr_results([(synthetic_task, ocr_result)], frame=frame, frame_seq=frame_seq)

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
            return (
                False,
                f"Không nhận được khung hình mới trong {self.config.watchdog_timeout_sec:.1f}s (Watchdog Timeout)",
            )

        # 4. Kiểm tra bất thường về độ phân giải khi đang TRACK_ROI
        if self.state == ROIState.TRACK_ROI and self.locked_rois and frame_shape is not None:
            h, w = frame_shape
            if h <= 0 or w <= 0 or h < 100 or w < 100:
                self.logger.warning("ROI", f"Kích thước khung hình quá nhỏ ({w}x{h}). Trở về FULL_SCAN.")
                self._clear_rois_to_full_scan()
                return True, "Khung hình quá nhỏ, đã chuyển về FULL_SCAN"

            cur_aspect = float(w) / float(h)
            for idx, roi in enumerate(self.locked_rois):
                orig_aspect = (
                    float(roi.frame_width) / float(roi.frame_height)
                    if roi.frame_height > 0
                    else 1.0
                )
                aspect_diff = abs(cur_aspect - orig_aspect) / orig_aspect if orig_aspect > 0 else 0.0

                # Nếu tỷ lệ khung hình thay đổi bất thường (lệch >= 5%)
                if aspect_diff >= 0.05:
                    self.logger.warning(
                        "ROI",
                        f"Tỷ lệ khung hình thay đổi bất thường (từ {orig_aspect:.2f} sang {cur_aspect:.2f}). "
                        f"Tự động chuyển từ TRACK_ROI về FULL_SCAN để tìm lại vị trí...",
                    )
                    self._clear_rois_to_full_scan()
                    return True, "Tỷ lệ khung hình đổi bất thường, đã chuyển về FULL_SCAN"

                proj_bbox = roi.project_to_frame(w, h)
                if not proj_bbox.is_valid_within(w, h, min_size=4):
                    self.logger.warning("ROI", f"Vùng ROI #{idx + 1} chiếu ra ngoài khung hình. Trở về FULL_SCAN.")
                    self._clear_rois_to_full_scan()
                    return True, "ROI chiếu không hợp lệ, đã chuyển về FULL_SCAN"

        return True, "OK"
