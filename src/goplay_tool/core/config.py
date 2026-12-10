"""Cấu hình trung tâm có thể chỉnh sửa cho hệ thống quét Chat và Video OCR Auto ROI."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from goplay_tool.utils.app_paths import get_user_config_dir


@dataclass
class ScannerConfig:
    """Toàn bộ thông số cấu hình cho Video Scanner, OCR và Auto ROI.

    Các giá trị mặc định được tối ưu cho mức tiêu thụ RAM và CPU thấp nhất trên Windows.
    """

    # Tốc độ quét OCR (FPS)
    full_scan_fps: float = 1.0
    roi_scan_fps: float = 2.5

    # Ngưỡng độ tin cậy của Tesseract (0 - 100)
    ocr_confidence_threshold: float = 55.0

    # Khoảng đệm pixel cộng thêm quanh vùng chữ khi khóa ROI
    roi_padding: int = 16

    # Cấu hình khóa đa vùng ROI (hỗ trợ 2-3+ giftcode hiển thị đồng thời hoặc thêm sau)
    multi_roi_enabled: bool = True
    max_locked_rois: int = 6
    roi_discovery_interval_sec: float = 5.0
    roi_cluster_max_area_ratio: float = 0.25

    # Cấu hình xác thực ứng viên 2of3 để khóa vùng ROI
    candidate_required_hits: int = 2
    candidate_window_frames: int = 3
    candidate_iou_threshold: float = 0.20
    candidate_center_dist_ratio: float = 0.08

    # Cấu hình giám sát Watchdog & kết nối lại luồng stream
    watchdog_timeout_sec: float = 15.0
    stream_reconnect_attempts: int = 4
    stream_reconnect_delay_sec: float = 2.0

    # Cấu hình bộ đệm và độ phân giải nguồn video
    frame_buffer_size: int = 1  # Mặc định chỉ giữ 1 frame mới nhất để tiết kiệm RAM tối đa
    source_height: int = 720
    ffmpeg_read_fps: float = 4.0
    ffmpeg_startup_timeout_sec: float = 15.0

    # Thời gian tối đa chờ OCR xử lý 1 frame
    ocr_timeout_sec: float = 5.0

    def validate(self) -> "ScannerConfig":
        """Chuẩn hóa và giới hạn các thông số trong ngưỡng an toàn."""
        self.full_scan_fps = max(0.2, min(float(self.full_scan_fps), 10.0))
        self.roi_scan_fps = max(0.5, min(float(self.roi_scan_fps), 15.0))
        self.ocr_confidence_threshold = max(0.0, min(float(self.ocr_confidence_threshold), 100.0))
        self.roi_padding = max(0, min(int(self.roi_padding), 120))
        self.multi_roi_enabled = bool(self.multi_roi_enabled)
        self.max_locked_rois = max(1, min(int(self.max_locked_rois), 12))
        self.roi_discovery_interval_sec = max(0.0, min(float(self.roi_discovery_interval_sec), 60.0))
        self.roi_cluster_max_area_ratio = max(0.05, min(float(self.roi_cluster_max_area_ratio), 0.60))
        self.candidate_window_frames = max(2, min(int(self.candidate_window_frames), 10))
        self.candidate_required_hits = max(2, min(int(self.candidate_required_hits), self.candidate_window_frames))
        self.candidate_iou_threshold = max(0.05, min(float(self.candidate_iou_threshold), 0.95))
        self.candidate_center_dist_ratio = max(0.01, min(float(self.candidate_center_dist_ratio), 0.5))
        self.watchdog_timeout_sec = max(3.0, min(float(self.watchdog_timeout_sec), 120.0))
        self.stream_reconnect_attempts = max(0, min(int(self.stream_reconnect_attempts), 20))
        self.stream_reconnect_delay_sec = max(0.5, min(float(self.stream_reconnect_delay_sec), 30.0))
        # Theo yêu cầu tối ưu RAM: không bao giờ cho phép frame buffer lớn hơn 2 frame
        self.frame_buffer_size = max(1, min(int(self.frame_buffer_size), 2))
        self.source_height = int(self.source_height) if int(self.source_height) in (360, 480, 720, 1080) else 720
        self.ffmpeg_read_fps = max(self.roi_scan_fps, min(float(self.ffmpeg_read_fps), 15.0))
        self.ffmpeg_startup_timeout_sec = max(3.0, min(float(self.ffmpeg_startup_timeout_sec), 60.0))
        self.ocr_timeout_sec = max(1.0, min(float(self.ocr_timeout_sec), 30.0))
        return self

    def to_dict(self) -> dict[str, Any]:
        """Chuyển đổi cấu hình sang dictionary."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ScannerConfig":
        """Khởi tạo đối tượng ScannerConfig từ dictionary (bỏ qua khóa lạ)."""
        valid_keys = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid_keys}
        return cls(**filtered).validate()


class ConfigManager:
    """Đọc và ghi file cấu hình `scanner_config.json` của người dùng."""

    def __init__(self, config_path: Path | None = None) -> None:
        self.config_path = config_path or (get_user_config_dir() / "scanner_config.json")

    def load(self) -> ScannerConfig:
        """Tải cấu hình từ ổ đĩa hoặc trả về cấu hình mặc định nếu chưa tồn tại."""
        if self.config_path.exists():
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return ScannerConfig.from_dict(raw)
            except Exception:
                pass
        cfg = ScannerConfig().validate()
        self.save(cfg)
        return cfg

    def save(self, config: ScannerConfig) -> bool:
        """Lưu cấu hình hiện tại xuống file JSON."""
        try:
            config.validate()
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            self.config_path.write_text(
                json.dumps(config.to_dict(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            return True
        except Exception:
            return False
