"""Bộ giải mã luồng video trực tiếp bằng tiến trình FFmpeg sang FrameBuffer tối ưu RAM.

Thiết kế kỹ thuật nổi bật:
- Xuất luồng ảnh xám đơn kênh (`pgm` trên `image2pipe`) với tiêu đề tự mô tả `(width, height)`
  trên từng khung hình:
  1. Giảm 67% băng thông pipe và 67% bộ nhớ mỗi frame so với BGR 3 kênh.
  2. Không tốn CPU nén ảnh (như PNG/JPEG).
  3. Tự động nhận diện chính xác ngay lập tức nếu livestream đổi độ phân giải giữa chừng
     (ví dụ từ 1280x720 xuống 854x480) mà không bao giờ bị lệch byte giống rawvideo cố định!
- Quản lý chặt chẽ qua `ProcessManager`, có timeout khởi động và đảm bảo đóng sạch tiến trình
  `ffmpeg.exe` ngay khi nhấn Dừng.
"""

from __future__ import annotations

import subprocess
import threading
import time
from typing import IO

import numpy as np

from goplay_tool.services.video.frame_buffer import FrameBuffer
from goplay_tool.services.video.youtube_stream import StreamInfo
from goplay_tool.utils.logger import CategorizedLogger, app_logger
from goplay_tool.utils.process_manager import (
    ProcessManager,
    get_windows_creationflags,
    process_manager,
)


def _read_exact(stream: IO[bytes], num_bytes: int) -> bytes:
    """Đọc chính xác `num_bytes` từ luồng nhị phân hoặc trả về chuỗi rỗng nếu EOF."""
    chunks: list[bytes] = []
    remaining = num_bytes
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            return b""
        chunks.append(chunk)
        remaining -= len(chunk)
    return chunks[0] if len(chunks) == 1 else b"".join(chunks)


def read_pgm_frame(stream: IO[bytes]) -> np.ndarray | None:
    """Đọc 1 khung hình PGM nhị phân (`P5`) từ stdout của FFmpeg thành mảng `uint8 (H, W)`."""
    magic = stream.readline()
    if not magic:
        return None
    magic = magic.strip()
    if magic != b"P5":
        raise ValueError(f"Định dạng luồng FFmpeg không phải PGM P5: {magic!r}")

    # Đọc dòng kích thước `width height` (bỏ qua dòng chú thích bắt đầu bằng `#` nếu có)
    while True:
        dim_line = stream.readline()
        if not dim_line:
            return None
        dim_line = dim_line.strip()
        if dim_line and not dim_line.startswith(b"#"):
            break

    parts = dim_line.split()
    if len(parts) != 2:
        raise ValueError(f"Tiêu đề kích thước PGM không hợp lệ: {dim_line!r}")
    width = int(parts[0])
    height = int(parts[1])

    maxval_line = stream.readline()
    if not maxval_line:
        return None
    maxval = int(maxval_line.strip())
    if maxval <= 0 or maxval > 255:
        raise ValueError(f"Giá trị mức xám PGM không hỗ trợ: {maxval}")

    expected_bytes = width * height
    raw = _read_exact(stream, expected_bytes)
    if len(raw) != expected_bytes:
        return None

    # Sao chép thành mảng numpy độc lập kích thước nhỏ gọn (~0.9MB cho 720p grayscale)
    return np.frombuffer(raw, dtype=np.uint8).copy().reshape((height, width))


class FFmpegReader:
    """Điều khiển tiến trình `ffmpeg` đọc luồng video/livestream và đẩy frame mới nhất vào `FrameBuffer`."""

    def __init__(
        self,
        ffmpeg_binary: str,
        frame_buffer: FrameBuffer,
        logger: CategorizedLogger | None = None,
        proc_manager: ProcessManager | None = None,
    ) -> None:
        self.ffmpeg_binary = ffmpeg_binary
        self.frame_buffer = frame_buffer
        self.logger = logger or app_logger
        self.proc_manager = proc_manager or process_manager

        self._lock = threading.RLock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._reader_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._running = False
        self._first_frame_event = threading.Event()
        self._last_error: str = ""

    @property
    def last_error(self) -> str:
        with self._lock:
            return self._last_error

    def build_command(
        self,
        stream_info: StreamInfo,
        target_fps: float = 4.0,
        max_height: int = 720,
    ) -> list[str]:
        """Tạo danh sách tham số dòng lệnh FFmpeg an toàn, không dùng chuỗi shell."""
        cmd: list[str] = [
            self.ffmpeg_binary,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
        ]

        if not stream_info.is_local_file:
            # Thiết lập timeout mạng & tự động nối lại ở tầng HTTP/HLS
            cmd.extend(
                [
                    "-rw_timeout",
                    "10000000",  # 10 giây (đơn vị microsecond)
                    "-reconnect",
                    "1",
                    "-reconnect_streamed",
                    "1",
                    "-reconnect_delay_max",
                    "5",
                ]
            )
            if stream_info.http_headers:
                header_lines = "".join(f"{k}: {v}\r\n" for k, v in stream_info.http_headers.items())
                if header_lines:
                    cmd.extend(["-headers", header_lines])

        cmd.extend(["-i", stream_info.stream_url])

        # Chỉ giải mã luồng video, bỏ qua hoàn toàn âm thanh/phụ đề để tiết kiệm CPU & RAM
        vf_filters = [f"fps={max(0.5, float(target_fps)):.2f}"]
        if max_height > 0 and (stream_info.height is None or stream_info.height > max_height):
            # Chỉ thu nhỏ nếu khung hình nguồn lớn hơn max_height, giữ nguyên tỷ lệ chẵn
            vf_filters.append(f"scale=-2:'min({int(max_height)},ih)'")

        cmd.extend(
            [
                "-an",
                "-sn",
                "-dn",
                "-vf",
                ",".join(vf_filters),
                "-pix_fmt",
                "gray",
                "-f",
                "image2pipe",
                "-vcodec",
                "pgm",
                "pipe:1",
            ]
        )
        return cmd

    def start(
        self,
        stream_info: StreamInfo,
        target_fps: float = 4.0,
        max_height: int = 720,
        startup_timeout: float = 15.0,
    ) -> bool:
        """Khởi chạy tiến trình FFmpeg và chờ frame đầu tiên trong thời gian `startup_timeout`."""
        self.stop()

        cmd = self.build_command(stream_info, target_fps=target_fps, max_height=max_height)
        self._first_frame_event.clear()
        with self._lock:
            self._last_error = ""
            self._running = True

        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=1024 * 1024,
                creationflags=get_windows_creationflags(),
            )
        except Exception as exc:
            with self._lock:
                self._running = False
                self._last_error = str(exc)
            self.logger.error("FFMPEG", f"Không thể khởi chạy FFmpeg: {exc}")
            return False

        self.proc_manager.register(proc)
        with self._lock:
            self._proc = proc

        self._stderr_thread = threading.Thread(
            target=self._drain_stderr,
            args=(proc,),
            daemon=True,
            name="FFmpegStderrDrain",
        )
        self._reader_thread = threading.Thread(
            target=self._read_loop,
            args=(proc,),
            daemon=True,
            name="FFmpegFrameReader",
        )
        self._stderr_thread.start()
        self._reader_thread.start()

        # Chờ frame đầu tiên hoặc phát hiện tiến trình chết sớm
        deadline = time.monotonic() + max(1.0, startup_timeout)
        while time.monotonic() < deadline:
            if self._first_frame_event.wait(timeout=0.2):
                return True
            if proc.poll() is not None:
                break

        err_detail = self.last_error or "Hết thời gian chờ khung hình đầu tiên từ FFmpeg"
        self.logger.warning("FFMPEG", f"Khởi tạo luồng FFmpeg không thành công: {err_detail}")
        self.stop()
        return False

    def is_alive(self) -> bool:
        """Kiểm tra tiến trình FFmpeg và luồng đọc frame còn đang hoạt động hay không."""
        with self._lock:
            proc = self._proc
            running = self._running
        return bool(running and proc is not None and proc.poll() is None)

    def stop(self) -> None:
        """Dừng ngay tiến trình FFmpeg, đóng toàn bộ pipe và xác nhận không còn tiến trình mồ côi."""
        with self._lock:
            self._running = False
            proc = self._proc
            self._proc = None
            reader = self._reader_thread
            stderr_t = self._stderr_thread
            self._reader_thread = None
            self._stderr_thread = None

        if proc is not None:
            self.proc_manager.terminate_process(proc, timeout=2.5)

        if reader is not None and reader is not threading.current_thread():
            reader.join(timeout=1.5)
        if stderr_t is not None and stderr_t is not threading.current_thread():
            stderr_t.join(timeout=1.0)

    def _drain_stderr(self, proc: subprocess.Popen[bytes]) -> None:
        """Đọc stderr của FFmpeg để tránh nghẽn pipe và ghi nhận lỗi cuối cùng."""
        stderr = proc.stderr
        if stderr is None:
            return
        try:
            for raw_line in stderr:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if line:
                    with self._lock:
                        self._last_error = line
        except Exception:
            pass

    def _read_loop(self, proc: subprocess.Popen[bytes]) -> None:
        """Vòng lặp đọc từng khung hình PGM và cập nhật vào `FrameBuffer`."""
        stdout = proc.stdout
        if stdout is None:
            return
        try:
            while self.is_alive():
                frame = read_pgm_frame(stdout)
                if frame is None:
                    break
                self.frame_buffer.put(frame)
                if not self._first_frame_event.is_set():
                    self._first_frame_event.set()
        except Exception as exc:
            if self._running:
                with self._lock:
                    self._last_error = str(exc)
                self.logger.warning("FFMPEG", f"Ngắt luồng đọc FFmpeg: {exc}")
        finally:
            with self._lock:
                if self._proc is proc:
                    self._running = False
            self.proc_manager.unregister(proc)
