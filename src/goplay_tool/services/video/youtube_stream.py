"""Trích xuất URL luồng video trực tiếp từ YouTube Live bằng yt-dlp (không mở Chrome).

Hỗ trợ:
- Chọn định dạng luồng theo độ phân giải cấu hình (`source_height`, mặc định 720p).
- Phát hiện thời điểm hết hạn của URL (`expire=...`) để chủ động làm mới URL khi cần.
- Hỗ trợ cả đường dẫn file video cục bộ phục vụ kiểm thử tích hợp không cần livestream thật.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import yt_dlp

from goplay_tool.utils.logger import CategorizedLogger, app_logger


class StreamResolutionError(RuntimeError):
    """Ngoại lệ khi không thể trích xuất được luồng phát từ URL YouTube."""


class StreamEndedError(StreamResolutionError):
    """Ngoại lệ khi phiên Livestream đã kết thúc hoặc chưa bắt đầu."""


@dataclass
class StreamInfo:
    """Thông tin luồng phát trực tiếp đã phân giải từ yt-dlp hoặc file nội bộ."""

    source_url: str
    stream_url: str
    width: int | None = None
    height: int | None = None
    is_live: bool = True
    is_local_file: bool = False
    title: str = ""
    http_headers: dict[str, str] = field(default_factory=dict)
    fetched_at: float = field(default_factory=time.time)
    expires_at: float | None = None

    def is_expired(self, safety_margin_sec: float = 60.0) -> bool:
        """Kiểm tra URL luồng trực tiếp đã hết hạn (hoặc sắp hết hạn) hay chưa."""
        if self.is_local_file or self.expires_at is None:
            return False
        return (time.time() + safety_margin_sec) >= self.expires_at


def parse_stream_expiry(stream_url: str) -> float | None:
    """Đọc tham số `expire` trên URL manifest/googlevideo của YouTube nếu có."""
    if not stream_url:
        return None
    try:
        parsed = urlparse(stream_url)
        qs = parse_qs(parsed.query)
        if "expire" in qs and qs["expire"]:
            return float(qs["expire"][0])
        # Một số manifest HLS của YouTube nhúng `/expire/1730000000/` trong đường dẫn
        parts = parsed.path.strip("/").split("/")
        for idx, token in enumerate(parts[:-1]):
            if token == "expire" and parts[idx + 1].isdigit():
                return float(parts[idx + 1])
    except Exception:
        pass
    return None


class YouTubeStreamResolver:
    """Phân giải trực tiếp Direct Stream URL từ YouTube Live thông qua thư viện yt-dlp."""

    def __init__(self, logger: CategorizedLogger | None = None) -> None:
        self.logger = logger or app_logger

    def resolve(self, url_or_path: str, max_height: int = 720) -> StreamInfo:
        """Lấy URL luồng trực tiếp tối ưu theo chiều cao khung hình `max_height`."""
        target = (url_or_path or "").strip()
        if not target:
            raise StreamResolutionError("URL YouTube Live trống")

        # Hỗ trợ file video giả lập nội bộ cho kiểm thử tự động
        if os.path.exists(target):
            local_path = str(Path(target).resolve())
            return StreamInfo(
                source_url=target,
                stream_url=local_path,
                is_live=False,
                is_local_file=True,
                title=Path(local_path).name,
            )

        # Ưu tiên chỉ lấy luồng hình ảnh (video-only HLS/DASH) đúng độ phân giải để tiết kiệm băng thông & RAM
        fmt = (
            f"bestvideo[height<={max_height}][protocol*=m3u8]/"
            f"best[height<={max_height}][protocol*=m3u8]/"
            f"bestvideo[height<={max_height}]/"
            f"best[height<={max_height}]/"
            "best"
        )

        ydl_opts: dict[str, Any] = {
            "format": fmt,
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "skip_download": True,
            "socket_timeout": 12,
            "extract_flat": False,
        }

        self.logger.info("VIDEO", f"Đang phân giải luồng YouTube bằng yt-dlp (tối đa {max_height}p)...")
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(target, download=False)
        except Exception as exc:
            msg = str(exc)
            lowered = msg.lower()
            if "live event will begin" in lowered or "offline" in lowered or "ended" in lowered:
                raise StreamEndedError(f"Livestream không hoạt động hoặc đã kết thúc: {msg}") from exc
            raise StreamResolutionError(f"Không thể lấy luồng từ yt-dlp: {msg}") from exc

        if not isinstance(info, dict):
            raise StreamResolutionError("Dữ liệu trả về từ yt-dlp không hợp lệ")

        live_status = str(info.get("live_status") or "")
        if live_status in ("post_live", "was_live") and not info.get("url") and not info.get("formats"):
            raise StreamEndedError("Phiên Livestream đã kết thúc")

        stream_url = info.get("url")
        width = info.get("width")
        height = info.get("height")
        headers = dict(info.get("http_headers") or {})

        # Nếu format tổng hợp trả về requested_formats thì lấy nhánh video
        if not stream_url and info.get("requested_formats"):
            for req_fmt in info["requested_formats"]:
                if req_fmt.get("vcodec") != "none" and req_fmt.get("url"):
                    stream_url = req_fmt["url"]
                    width = req_fmt.get("width", width)
                    height = req_fmt.get("height", height)
                    headers = dict(req_fmt.get("http_headers") or headers)
                    break

        if not stream_url and info.get("formats"):
            video_formats = [
                f for f in info["formats"] if f.get("vcodec") not in (None, "none") and f.get("url")
            ]
            if video_formats:
                chosen = video_formats[-1]
                stream_url = chosen["url"]
                width = chosen.get("width", width)
                height = chosen.get("height", height)
                headers = dict(chosen.get("http_headers") or headers)

        if not stream_url:
            raise StreamResolutionError("yt-dlp không tìm thấy URL luồng video trực tiếp")

        expires_at = parse_stream_expiry(stream_url)
        is_live = bool(info.get("is_live", live_status == "is_live"))

        self.logger.success(
            "VIDEO",
            f"Đã lấy Direct Stream URL ({width or '?'}x{height or '?'}, live={is_live})",
        )
        return StreamInfo(
            source_url=target,
            stream_url=stream_url,
            width=int(width) if width else None,
            height=int(height) if height else None,
            is_live=is_live,
            is_local_file=False,
            title=str(info.get("title") or ""),
            http_headers=headers,
            fetched_at=time.time(),
            expires_at=expires_at,
        )
