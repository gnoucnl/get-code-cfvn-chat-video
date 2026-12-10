"""Bộ điều phối trọn vòng đời Video Scanner trên Background Thread.

Kết nối và quản lý:
- TesseractManager (tự động tải vào LocalAppData khi cần có kiểm tra SHA256)
- FFmpegManager & FFmpegReader (đọc luồng video tối ưu 67% RAM qua PGM grayscale)
- YouTubeStreamResolver (phân giải URL, làm mới URL khi hết hạn)
- FrameBuffer (Latest-Frame-Only Ring Buffer)
- OCRWorkerClient (tiến trình con giải phóng 100% RAM khi dừng)
- AutoROIScanner (State Machine FULL_SCAN -> CANDIDATE -> LOCKED -> TRACK_ROI)
- EventBus (phát telemetry an toàn luồng lên GUI Tkinter)
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from goplay_tool.core.app_state import AppState
from goplay_tool.core.config import ScannerConfig
from goplay_tool.core.event_bus import EventBus
from goplay_tool.services.codes.code_dispatcher import CodeDispatcher
from goplay_tool.services.codes.code_matcher import CodeMatcher
from goplay_tool.services.video.ffmpeg_manager import FFmpegManager
from goplay_tool.services.video.ffmpeg_reader import FFmpegReader
from goplay_tool.services.video.frame_buffer import FrameBuffer
from goplay_tool.services.video.roi_scanner import AutoROIScanner
from goplay_tool.services.video.roi_state import ROIState
from goplay_tool.services.video.youtube_stream import (
    StreamEndedError,
    StreamInfo,
    StreamResolutionError,
    YouTubeStreamResolver,
)
from goplay_tool.utils.logger import CategorizedLogger, app_logger

# Nạp linh hoạt module OCR để hỗ trợ cả khi chạy độc lập hoặc kiểm thử Dependency Injection
try:
    from goplay_tool.services.ocr.ocr_worker import OCRWorkerClient
    from goplay_tool.services.ocr.tesseract_manager import TesseractManager, TesseractRuntimeError
except ImportError:
    OCRWorkerClient = Any  # type: ignore
    TesseractManager = Any  # type: ignore

    class TesseractRuntimeError(RuntimeError):  # type: ignore
        """Lỗi dự phòng khi chưa tải được module Tesseract."""


class VideoScannerController:
    """Bộ điều khiển trung tâm quản lý toàn bộ vòng đời Video OCR Scanner."""

    def __init__(
        self,
        app_state: AppState,
        event_bus: EventBus,
        code_dispatcher: CodeDispatcher,
        config: ScannerConfig | None = None,
        logger: CategorizedLogger | None = None,
        tesseract_manager: Any | None = None,
        ffmpeg_manager: FFmpegManager | None = None,
        stream_resolver: YouTubeStreamResolver | None = None,
        ocr_worker_factory: Callable[[str], Any] | None = None,
        ffmpeg_reader_factory: Callable[[str, FrameBuffer], FFmpegReader] | None = None,
    ) -> None:
        self.app_state = app_state
        self.event_bus = event_bus
        self.code_dispatcher = code_dispatcher
        self.config = config or ScannerConfig().validate()
        self.logger = logger or app_logger

        # Dependency Injection phục vụ kiểm thử đơn vị độc lập mà không cần mạng
        self.tesseract_manager = tesseract_manager or TesseractManager()
        self.ffmpeg_manager = ffmpeg_manager or FFmpegManager()
        self.stream_resolver = stream_resolver or YouTubeStreamResolver(logger=self.logger)
        self._ocr_worker_factory = ocr_worker_factory
        self._ffmpeg_reader_factory = ffmpeg_reader_factory

        # Các thành phần cốt lõi bên trong
        self.frame_buffer = FrameBuffer(max_size=self.config.frame_buffer_size)
        self.code_matcher = CodeMatcher(self.app_state)
        self.roi_scanner = AutoROIScanner(
            config=self.config,
            app_state=self.app_state,
            code_matcher=self.code_matcher,
            code_dispatcher=self.code_dispatcher,
            logger=self.logger,
        )

        self.ocr_client: Any | None = None
        self.ffmpeg_reader: FFmpegReader | None = None

        self._lock = threading.RLock()
        self._worker_thread: threading.Thread | None = None
        self._stop_event = threading.Event()

        # Trạng thái hiển thị Telemetry
        self._scanner_status: str = "IDLE"
        self._tesseract_status: str = "CHƯA KIỂM TRA"
        self._stream_status: str = "CHƯA KẾT NỐI"
        self._ocr_fps_timestamps: list[float] = []

    # ----------------------------------------------------------------------
    # GIAO TIẾP VÀ TELEMETRY
    # ----------------------------------------------------------------------
    def publish_telemetry(self) -> None:
        """Phát thông tin trạng thái hoạt động của Video Scanner về Main Thread qua EventBus."""
        with self._lock:
            roi_state_str = self.roi_scanner.state.value if self.roi_scanner else ROIState.IDLE.value
            roi_coords_str = ""
            roi_count = 0
            roi_region_count = 0
            if self.roi_scanner and self.roi_scanner.locked_rois:
                roi_coords_str = self.roi_scanner.get_roi_summary()
                roi_count = len(self.roi_scanner.locked_rois)
                roi_region_count = self.roi_scanner.total_region_count()

            now = time.monotonic()
            self._ocr_fps_timestamps = [t for t in self._ocr_fps_timestamps if now - t <= 5.0]
            ocr_fps = (
                len(self._ocr_fps_timestamps) / 5.0
                if len(self._ocr_fps_timestamps) >= 2
                else 0.0
            )

            payload = {
                "scanner_status": self._scanner_status,
                "is_running": self.app_state.video_running,
                "tesseract_status": self._tesseract_status,
                "stream_status": self._stream_status,
                "roi_state": roi_state_str,
                "roi_coords": roi_coords_str,
                "roi_count": roi_count,
                "roi_region_count": roi_region_count,
                "capture_fps": round(self.frame_buffer.get_capture_fps(), 1),
                "ocr_fps": round(ocr_fps, 1),
                "video_codes": self.app_state.video_detected_count,
            }
        self.event_bus.publish("video_telemetry", payload)

    def _record_ocr_tick(self) -> None:
        """Ghi nhận thời điểm hoàn thành 1 lần quét OCR để tính toán OCR FPS."""
        with self._lock:
            self._ocr_fps_timestamps.append(time.monotonic())

    # ----------------------------------------------------------------------
    # ĐIỀU KHIỂN BẮT ĐẦU VÀ DỪNG
    # ----------------------------------------------------------------------
    def start(self, youtube_url: str) -> bool:
        """Bắt đầu quét video trên background worker thread."""
        target_url = (youtube_url or "").strip()
        if not target_url:
            self.logger.error("VIDEO", "Vui lòng nhập đường link YouTube Live hoặc file video hợp lệ!")
            return False

        with self._lock:
            old_thread = self._worker_thread
            if self.app_state.video_running:
                self.logger.warning("VIDEO", "Video Scanner đang chạy. Đang dừng phiên cũ để khởi động lại...")
                self.stop()

            # Chống race condition: chờ thread cũ dừng hẳn trước khi bật phiên mới
            if old_thread and old_thread.is_alive() and old_thread is not threading.current_thread():
                old_thread.join(timeout=3.0)

            self._stop_event.clear()
            self.app_state.video_running = True
            self._scanner_status = "ĐANG KHỞI ĐỘNG..."
            self._stream_status = "ĐANG KẾT NỐI..."
            self.publish_telemetry()

            self._worker_thread = threading.Thread(
                target=self._run_scanner_loop,
                args=(target_url,),
                daemon=True,
                name="VideoScannerThread",
            )
            self._worker_thread.start()
            return True

    def stop(self) -> None:
        """Dừng hoàn toàn Video Scanner và giải phóng sạch 100% tài nguyên CPU/RAM."""
        self._stop_event.set()

        # Dừng tiến trình giải mã FFmpeg
        if self.ffmpeg_reader is not None:
            try:
                self.ffmpeg_reader.stop()
            except Exception:
                pass
            self.ffmpeg_reader = None

        # Dừng tiến trình con OCR Worker (trả toàn bộ RAM Tesseract về OS)
        if self.ocr_client is not None:
            try:
                self.ocr_client.stop()
            except Exception:
                pass
            self.ocr_client = None

        # Dọn sạch bộ đệm khung hình và reset máy trạng thái ROI
        self.frame_buffer.clear()
        self.roi_scanner.reset()

        with self._lock:
            self.app_state.video_running = False
            self._scanner_status = "IDLE"
            self._stream_status = "ĐÃ DỪNG"
            self._ocr_fps_timestamps.clear()

        self.publish_telemetry()
        self.logger.info("VIDEO", "🛑 Đã dừng Video Scanner và giải phóng sạch tài nguyên.")

    def retry_ocr_setup(self) -> None:
        """Thử chuẩn bị và tải lại Tesseract độc lập trên daemon thread khi người dùng bấm nút trên giao diện."""
        def _worker() -> None:
            try:
                self.logger.info("OCR", "Đang thử lại thiết lập môi trường Tesseract...")
                self._prepare_tesseract()
            except Exception as exc:
                self.logger.error("OCR", f"Thử lại cài đặt Tesseract thất bại: {exc}")

        threading.Thread(target=_worker, daemon=True, name="RetryOCRSetupThread").start()

    # ----------------------------------------------------------------------
    # VÒNG LẶP CHÍNH CỦA WORKER THREAD
    # ----------------------------------------------------------------------
    def _run_scanner_loop(self, youtube_url: str) -> None:
        """Toàn bộ luồng thực thi nền của Video Scanner."""
        try:
            # 1. Đảm bảo Runtime Tesseract sẵn sàng
            tesseract_cmd = self._prepare_tesseract()
            if self._stop_event.is_set():
                return

            # 2. Đảm bảo Runtime FFmpeg sẵn sàng
            ffmpeg_bin = self._prepare_ffmpeg()
            if self._stop_event.is_set():
                return

            # 3. Khởi chạy tiến trình con OCR Worker Client
            self._start_ocr_worker(tesseract_cmd)
            if self._stop_event.is_set():
                return

            # 4. Phân giải URL và khởi động đọc luồng video với cơ chế tự động kết nối lại
            reconnect_count = 0
            while not self._stop_event.is_set():
                try:
                    stream_info = self._resolve_stream(youtube_url)
                    if self._stop_event.is_set():
                        return

                    # Bắt đầu đọc luồng FFmpeg
                    self._start_ffmpeg_reader(ffmpeg_bin, stream_info)
                    self.roi_scanner.start_session()
                    self._scanner_status = "ĐANG QUÉT"
                    self._stream_status = "ĐANG PHÁT"
                    self.publish_telemetry()

                    # Bước vào vòng lặp quét khung hình chính
                    should_reconnect = self._process_frames_loop(stream_info, youtube_url)
                    if not should_reconnect or self._stop_event.is_set():
                        break

                except StreamEndedError as see:
                    self.logger.warning("VIDEO", f"Phiên phát trực tiếp đã kết thúc: {see}")
                    break
                except Exception as exc:
                    self.logger.error("VIDEO", f"Lỗi luồng phát video: {exc}")

                # Xử lý kết nối lại (Reconnect)
                reconnect_count += 1
                if reconnect_count > self.config.stream_reconnect_attempts or self._stop_event.is_set():
                    self.logger.error(
                        "VIDEO",
                        f"Đã thử kết nối lại {self.config.stream_reconnect_attempts} lần không thành công. Dừng quét.",
                    )
                    break

                self._scanner_status = f"KẾT NỐI LẠI ({reconnect_count}/{self.config.stream_reconnect_attempts})..."
                self._stream_status = "MẤT LUỒNG"
                self.publish_telemetry()
                self.logger.warning(
                    "VIDEO",
                    f"⚠️ Thử kết nối lại lần {reconnect_count}/{self.config.stream_reconnect_attempts} "
                    f"sau {self.config.stream_reconnect_delay_sec}s...",
                )

                if self.ffmpeg_reader is not None:
                    self.ffmpeg_reader.stop()
                    self.ffmpeg_reader = None

                self._stop_event.wait(self.config.stream_reconnect_delay_sec)

        except Exception as exc:
            self.logger.error("VIDEO", f"Lỗi không mong muốn trong Video Scanner: {exc}")
        finally:
            # Chỉ dừng nếu luồng hiện tại vẫn là worker_thread đang hoạt động (tránh tắt nhầm phiên restart)
            with self._lock:
                is_current = threading.current_thread() is self._worker_thread
            if is_current:
                self.stop()

    # ----------------------------------------------------------------------
    # CÁC BƯỚC KHỞI CHẠY THÀNH PHẦN
    # ----------------------------------------------------------------------
    def _prepare_tesseract(self) -> str:
        """Đảm bảo Tesseract có sẵn hoặc tự động tải vào LocalAppData."""
        self._tesseract_status = "ĐANG KIỂM TRA..."
        self.publish_telemetry()

        def on_progress(msg: str) -> None:
            self._tesseract_status = msg
            self.publish_telemetry()

        try:
            tess_cmd = self.tesseract_manager.ensure_tesseract(
                progress_cb=on_progress,
                auto_download=True,
            )
            self._tesseract_status = "SẴN SÀNG"
            self.publish_telemetry()
            return tess_cmd
        except Exception as exc:
            self._tesseract_status = "LỖI TESSERACT"
            self.publish_telemetry()
            self.logger.error("OCR", f"Không thể chuẩn bị Tesseract: {exc}")
            raise

    def _prepare_ffmpeg(self) -> str:
        """Đảm bảo FFmpeg có sẵn hoặc tự động tải vào LocalAppData."""
        def on_progress(msg: str) -> None:
            self._stream_status = msg
            self.publish_telemetry()

        try:
            ffmpeg_bin = self.ffmpeg_manager.ensure_ffmpeg(
                progress_cb=on_progress,
                auto_download=True,
            )
            return ffmpeg_bin
        except Exception as exc:
            self._stream_status = "LỖI FFMPEG"
            self.publish_telemetry()
            self.logger.error("FFMPEG", f"Không thể chuẩn bị FFmpeg: {exc}")
            raise

    def _start_ocr_worker(self, tesseract_cmd: str) -> None:
        """Khởi động tiến trình con OCRWorkerClient."""
        self.logger.info("OCR", "Khởi động tiến trình con OCR Worker độc lập...")
        if self._ocr_worker_factory is not None:
            self.ocr_client = self._ocr_worker_factory(tesseract_cmd)
        else:
            self.ocr_client = OCRWorkerClient(tesseract_cmd=tesseract_cmd, logger=self.logger)

        if not self.ocr_client.start():
            raise RuntimeError("Không thể khởi động tiến trình con OCR Worker Client")

    def _resolve_stream(self, youtube_url: str) -> StreamInfo:
        """Phân giải URL YouTube lấy Direct Stream URL."""
        self._stream_status = "ĐANG PHÂN GIẢI URL..."
        self.publish_telemetry()
        stream_info = self.stream_resolver.resolve(youtube_url, max_height=self.config.source_height)
        self._stream_status = "ĐÃ CÓ DIRECT URL"
        self.publish_telemetry()
        return stream_info

    def _start_ffmpeg_reader(self, ffmpeg_bin: str, stream_info: StreamInfo) -> None:
        """Khởi động luồng đọc FFmpegReader và chờ frame đầu tiên."""
        self._stream_status = "ĐANG KẾT NỐI FFMPEG..."
        self.publish_telemetry()

        if self._ffmpeg_reader_factory is not None:
            self.ffmpeg_reader = self._ffmpeg_reader_factory(ffmpeg_bin, self.frame_buffer)
        else:
            self.ffmpeg_reader = FFmpegReader(
                ffmpeg_binary=ffmpeg_bin,
                frame_buffer=self.frame_buffer,
                logger=self.logger,
            )

        ok = self.ffmpeg_reader.start(
            stream_info=stream_info,
            target_fps=self.config.ffmpeg_read_fps,
            max_height=self.config.source_height,
            startup_timeout=self.config.ffmpeg_startup_timeout_sec,
        )
        if not ok:
            err = self.ffmpeg_reader.last_error or "Không nhận được frame đầu tiên từ FFmpeg"
            raise RuntimeError(f"FFmpegReader thất bại: {err}")

    # ----------------------------------------------------------------------
    # VÒNG LẶP XỬ LÝ KHUNG HÌNH CHÍNH (FRAME SCANNING LOOP)
    # ----------------------------------------------------------------------
    def _process_frames_loop(self, stream_info: StreamInfo, youtube_url: str) -> bool:
        """Vòng lặp lấy frame mới nhất và điều tiết tốc độ quét OCR.

        Trả về True nếu cần thử kết nối lại luồng, False nếu dừng bình thường.
        """
        last_frame_id = 0
        ocr_scan_seq = 0
        last_telemetry_time = 0.0
        last_watchdog_time = time.monotonic()

        while not self._stop_event.is_set():
            loop_start = time.monotonic()

            # 1. Kiểm tra hết hạn URL luồng phát (hoặc sắp hết hạn trong 60s)
            if stream_info.is_expired(safety_margin_sec=60.0):
                self.logger.warning("VIDEO", "Direct Stream URL đã hết hạn. Đang làm mới URL...")
                return True

            # 2. ƯU TIÊN KIỂM TRA FILE VIDEO CỤC BỘ KẾT THÚC TRƯỚC KHI VÀO WATCHDOG
            # (Tránh việc watchdog báo ffmpeg_alive=False và kích hoạt reconnect 4 lần cho file offline!)
            if stream_info.is_local_file:
                if self.ffmpeg_reader is not None and not self.ffmpeg_reader.is_alive():
                    # Kiểm tra xem bộ đệm còn frame chưa xử lý không
                    pending_packet = self.frame_buffer.get_latest(after_frame_id=last_frame_id, timeout=0.0)
                    if pending_packet is None:
                        self.logger.info("VIDEO", "Đã quét hết toàn bộ khung hình của file video cục bộ.")
                        return False

            # 3. Định kỳ kiểm tra Watchdog mỗi 1 giây
            if loop_start - last_watchdog_time >= 1.0:
                last_watchdog_time = loop_start
                last_put_ts = self.frame_buffer.peek_latest_timestamp()
                ffmpeg_alive = self.ffmpeg_reader is not None and self.ffmpeg_reader.is_alive()
                ocr_alive = self.ocr_client is not None and self.ocr_client.is_alive()

                # Nếu là local file và ffmpeg đã dừng nhưng còn frame trong buffer để quét nốt,
                # tạm thời coi ffmpeg_alive là True để không ném cảnh báo watchdog giữa chừng
                if stream_info.is_local_file and not ffmpeg_alive:
                    if self.frame_buffer.get_latest(after_frame_id=last_frame_id, timeout=0.0) is not None:
                        ffmpeg_alive = True

                # Kiểm tra frame shape nếu có
                latest_packet = self.frame_buffer.get_latest(after_frame_id=0, timeout=0.0)
                frame_shape = (latest_packet.height, latest_packet.width) if latest_packet else None

                watchdog_ok, reason = self.roi_scanner.check_watchdog(
                    now=loop_start,
                    last_frame_ts=last_put_ts,
                    ffmpeg_alive=ffmpeg_alive,
                    ocr_alive=ocr_alive,
                    frame_shape=frame_shape,
                )

                if not watchdog_ok:
                    self.logger.warning("VIDEO", f"Cảnh báo Watchdog: {reason}")
                    return True  # Kích hoạt thử kết nối lại luồng

            # 4. Lấy khung hình mới nhất từ FrameBuffer (Latest-Frame-Only Ring Buffer)
            packet = self.frame_buffer.get_latest(after_frame_id=last_frame_id, timeout=0.1)
            if packet is not None:
                last_frame_id = packet.frame_id
                ocr_scan_seq += 1

                # Chuẩn bị danh sách tác vụ ảnh đầu vào (Full scan, Discovery probe hoặc Multi-ROI crops)
                try:
                    tasks = self.roi_scanner.prepare_ocr_tasks(packet.frame, now=loop_start)
                    task_results = []
                    for task in tasks:
                        if self._stop_event.is_set():
                            break
                        # Hỗ trợ cả OCRWorkerClient thực tế (có upscale) lẫn mock client trong unit test
                        try:
                            ocr_res = self.ocr_client.scan_image(
                                task.image,
                                mode=task.mode,
                                timeout=self.config.ocr_timeout_sec,
                                upscale=task.upscale,
                            )
                        except TypeError:
                            ocr_res = self.ocr_client.scan_image(
                                task.image,
                                mode=task.mode,
                                timeout=self.config.ocr_timeout_sec,
                            )
                        task_results.append((task, ocr_res))

                    if task_results:
                        self._record_ocr_tick()
                        # Phân tích toàn bộ kết quả và cập nhật máy trạng thái Multi-ROI
                        self.roi_scanner.process_ocr_results(
                            task_results=task_results,
                            frame=packet.frame,
                            frame_seq=ocr_scan_seq,
                            now=time.monotonic(),
                        )
                except Exception as exc:
                    self.logger.error("OCR", f"Lỗi quét OCR frame {packet.frame_id}: {exc}")

            # 5. Định kỳ phát Telemetry về GUI mỗi 500ms
            if loop_start - last_telemetry_time >= 0.5:
                last_telemetry_time = loop_start
                self.publish_telemetry()

            # 6. Điều tiết tốc độ quét theo FPS quy định
            target_fps = (
                self.config.roi_scan_fps
                if self.roi_scanner.state == ROIState.TRACK_ROI
                else self.config.full_scan_fps
            )
            target_interval = 1.0 / max(0.2, target_fps)
            elapsed = time.monotonic() - loop_start
            sleep_duration = max(0.005, target_interval - elapsed)

            if self._stop_event.wait(sleep_duration):
                break

        return False
