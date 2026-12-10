"""Tiến trình con OCR Worker và Client điều khiển IPC qua Stdio.

Kiến trúc và tính năng:
- Tiền xử lý ảnh thông minh: chuyển ảnh xám, tự động phóng to `scale = 2.0` bằng nội suy Cubic cho vùng ROI nhỏ (< 64px).
- Ánh xạ chính xác tọa độ các bounding box ngược về hệ tọa độ của ảnh gốc.
- Ghép chuỗi văn bản hoàn chỉnh theo đúng cấu trúc thứ tự từ trên từng dòng (`block_num, par_num, line_num`).
- Vòng lặp `run_ocr_worker_stdio` chạy cô lập trong tiến trình con độc lập, đọc từ `sys.stdin.buffer` và trả kết quả qua `sys.stdout.buffer`.
- `OCRWorkerClient` quản lý tiến trình con, đảm bảo Thread-safe, có cơ chế timeout tránh treo ứng dụng, và tự giải phóng 100% RAM về OS khi dừng.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import BinaryIO

import cv2
import numpy as np
import pytesseract

from goplay_tool.services.ocr.ocr_protocol import (
    OCRResult,
    OCRWordBox,
    read_request,
    read_response,
    send_request,
    send_response,
)
from goplay_tool.services.ocr.tesseract_manager import TesseractManager
from goplay_tool.utils.app_paths import is_frozen
from goplay_tool.utils.logger import CategorizedLogger, app_logger
from goplay_tool.utils.process_manager import get_windows_creationflags, process_manager

_SRC_DIR = Path(__file__).resolve().parents[3]


def preprocess_for_ocr(
    image: np.ndarray,
    mode: str = "full",
    upscale: float | None = None,
) -> tuple[np.ndarray, float]:
    """Tiền xử lý ảnh đầu vào cho Tesseract, tối ưu tỷ lệ phóng đại cho vùng ROI nhỏ (1 dòng hoặc cụm nhiều dòng).

    Args:
        image: Mảng numpy ảnh xám 2D hoặc ảnh BGR/BGRA 3D (`uint8`).
        mode: Chế độ nhận diện (`"full"` cho toàn khung hình hoặc `"roi"` cho vùng chọn cắt).
        upscale: Hệ số phóng đại gợi ý tùy chọn (ví dụ `2.0` cho cụm ROI 2-3 dòng chữ nhỏ).

    Returns:
        Tuple gồm (ảnh đã tiền xử lý 2D, hệ số phóng đại `scale` để quy đổi tọa độ ngược).
    """
    if image.ndim == 3:
        channels = image.shape[2]
        if channels == 3:
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        elif channels == 4:
            gray = cv2.cvtColor(image, cv2.COLOR_BGRA2GRAY)
        elif channels == 1:
            gray = image[:, :, 0]
        else:
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    else:
        gray = image

    h = gray.shape[0]
    scale = 1.0

    # Ưu tiên hệ số phóng đại gợi ý cho vùng ROI chữ nhỏ (kể cả khi gộp 2-3 dòng khiến h >= 64px)
    if mode == "roi" and upscale is not None and float(upscale) > 1.0:
        scale = min(float(upscale), 3.0)
        gray = cv2.resize(gray, (0, 0), fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    # Nếu quét vùng ROI nhỏ có chiều cao dưới 64 pixel, phóng to 2x để Tesseract nhận dạng rõ ký tự
    elif mode == "roi" and h < 64:
        scale = 2.0
        gray = cv2.resize(gray, (0, 0), fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)

    return gray, scale


def run_tesseract_on_image(
    image: np.ndarray,
    tesseract_cmd: str,
    mode: str = "full",
    upscale: float | None = None,
) -> OCRResult:
    """Thực thi nhận diện chữ trên mảng numpy ảnh sử dụng Tesseract OCR.

    Args:
        image: Mảng numpy ảnh.
        tesseract_cmd: Đường dẫn tuyệt đối tới file thực thi `tesseract.exe`.
        mode: Chế độ nhận diện (`"full"` hoặc `"roi"`).
        upscale: Hệ số phóng đại gợi ý tùy chọn cho vùng ROI.

    Returns:
        Đối tượng `OCRResult` chứa danh sách từ, văn bản ghép đầy đủ và thời gian xử lý.
    """
    start_t = time.perf_counter()

    try:
        if tesseract_cmd:
            pytesseract.pytesseract.tesseract_cmd = tesseract_cmd
            if "TESSDATA_PREFIX" not in os.environ:
                tessdata_dir = TesseractManager().get_tessdata_dir(tesseract_cmd)
                if tessdata_dir:
                    os.environ["TESSDATA_PREFIX"] = tessdata_dir

        processed_img, scale = preprocess_for_ocr(image, mode=mode, upscale=upscale)

        # Cấu hình Page Segmentation Mode (PSM)
        # PSM 6: Giả định một khối văn bản đồng nhất duy nhất (rất chuẩn cho ROI giftcode 1-2 dòng)
        # PSM 11: Tìm kiếm văn bản rải rác trên toàn khung hình (tối ưu cho toàn màn hình live stream)
        psm_val = 6 if mode == "roi" else 11
        config = f"--oem 1 --psm {psm_val}"

        raw_data = pytesseract.image_to_data(
            processed_img,
            output_type=pytesseract.Output.DICT,
            lang="eng",
            config=config,
        )

        n_boxes = len(raw_data.get("text", []))
        words: list[OCRWordBox] = []
        lines_dict: dict[tuple[int, int, int], list[str]] = {}

        for i in range(n_boxes):
            text = str(raw_data["text"][i]).strip()
            conf_val = raw_data["conf"][i]
            try:
                conf = float(conf_val)
            except (ValueError, TypeError):
                conf = -1.0

            # Bỏ qua từ rỗng hoặc các khối không nhận diện được chữ (conf < 0)
            if not text or conf < 0:
                continue

            raw_x = raw_data["left"][i]
            raw_y = raw_data["top"][i]
            raw_w = raw_data["width"][i]
            raw_h = raw_data["height"][i]
            line_num = int(raw_data.get("line_num", [0])[i])
            block_num = int(raw_data.get("block_num", [0])[i])
            par_num = int(raw_data.get("par_num", [0])[i])

            # Quy đổi ngược tọa độ bounding box về hệ tọa độ ảnh gốc trước khi phóng to
            orig_x = int(round(raw_x / scale))
            orig_y = int(round(raw_y / scale))
            orig_w = int(round(raw_w / scale))
            orig_h = int(round(raw_h / scale))

            word_box = OCRWordBox(
                text=text,
                confidence=conf,
                x=orig_x,
                y=orig_y,
                width=orig_w,
                height=orig_h,
                line_num=line_num,
                block_num=block_num,
                par_num=par_num,
            )
            words.append(word_box)

            line_key = (block_num, par_num, line_num)
            if line_key not in lines_dict:
                lines_dict[line_key] = []
            lines_dict[line_key].append(text)

        # Ghép các từ trên cùng một dòng thành câu và nối các dòng bằng ký tự xuống dòng
        full_text = "\n".join(" ".join(line_words) for line_words in lines_dict.values())
        elapsed_ms = (time.perf_counter() - start_t) * 1000.0

        return OCRResult(
            words=words,
            full_text=full_text,
            elapsed_ms=elapsed_ms,
            error="",
        )

    except Exception as exc:
        elapsed_ms = (time.perf_counter() - start_t) * 1000.0
        return OCRResult(
            words=[],
            full_text="",
            elapsed_ms=elapsed_ms,
            error=str(exc),
        )


def run_ocr_worker_stdio(tesseract_cmd: str) -> int:
    """Vòng lặp IPC của tiến trình con nhận yêu cầu OCR qua stdin và trả kết quả qua stdout."""
    # Trên Windows, bắt buộc đặt stdin/stdout sang chế độ nhị phân thuần túy (không tự động đổi CRLF)
    if sys.platform == "win32":
        try:
            import msvcrt

            msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
            msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
        except Exception:
            pass

    if tesseract_cmd:
        pytesseract.pytesseract.tesseract_cmd = tesseract_cmd
        if "TESSDATA_PREFIX" not in os.environ:
            tessdata_dir = TesseractManager().get_tessdata_dir(tesseract_cmd)
            if tessdata_dir:
                os.environ["TESSDATA_PREFIX"] = tessdata_dir

    stdin_stream: BinaryIO = sys.stdin.buffer
    stdout_stream: BinaryIO = sys.stdout.buffer

    while True:
        try:
            header, image = read_request(stdin_stream)
        except (EOFError, ConnectionResetError, BrokenPipeError):
            break
        except Exception:
            break

        if not header:
            # Main process đã đóng stdin pipe
            break

        cmd = header.get("cmd", "")

        if cmd == "shutdown":
            # Phản hồi xác nhận đóng tiến trình
            ack_result = OCRResult(words=[], full_text="SHUTDOWN_ACK", elapsed_ms=0.0)
            try:
                send_response(stdout_stream, ack_result)
            except Exception:
                pass
            break

        if cmd == "ping":
            pong_result = OCRResult(words=[], full_text="PONG", elapsed_ms=0.0)
            send_response(stdout_stream, pong_result)
            continue

        if cmd == "ocr":
            if image is None:
                err_result = OCRResult(
                    words=[],
                    full_text="",
                    elapsed_ms=0.0,
                    error="Không nhận được dữ liệu ảnh nhị phân hợp lệ.",
                )
                send_response(stdout_stream, err_result)
                continue

            mode = header.get("mode", "full")
            raw_upscale = header.get("upscale")
            upscale = float(raw_upscale) if raw_upscale is not None else None
            result = run_tesseract_on_image(image, tesseract_cmd=tesseract_cmd, mode=mode, upscale=upscale)
            send_response(stdout_stream, result)
            continue

    return 0


class OCRWorkerClient:
    """Client điều phối tiến trình con OCR Worker độc lập trong Main Process."""

    def __init__(
        self,
        tesseract_cmd: str | None = None,
        logger: CategorizedLogger | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self.tesseract_cmd = tesseract_cmd
        self.logger = logger or app_logger
        self._process: subprocess.Popen[bytes] | None = None

    def is_alive(self) -> bool:
        """Kiểm tra tiến trình con OCR Worker có đang hoạt động hay không."""
        with self._lock:
            return self._process is not None and self._process.poll() is None

    def start(self) -> bool:
        """Khởi động tiến trình con OCR Worker và kiểm tra bắt tay ban đầu."""
        with self._lock:
            if self.is_alive():
                return True

            # Xác định binary Tesseract nếu chưa có
            if not self.tesseract_cmd:
                mgr = TesseractManager(logger=self.logger)
                found = mgr.find_tesseract_binary()
                if not found:
                    self.logger.error("OCR", "Không tìm thấy binary Tesseract để khởi chạy OCR Worker.")
                    return False
                self.tesseract_cmd = found

            try:
                if is_frozen():
                    # Chạy từ file EXE đóng gói PyInstaller
                    cmd = [
                        sys.executable,
                        "--ocr-worker",
                        "--tesseract-cmd",
                        self.tesseract_cmd,
                    ]
                    env = None
                else:
                    # Chạy từ mã nguồn Python
                    cmd = [
                        sys.executable,
                        "-m",
                        "goplay_tool.main",
                        "--ocr-worker",
                        "--tesseract-cmd",
                        self.tesseract_cmd,
                    ]
                    env = os.environ.copy()
                    env["PYTHONPATH"] = str(_SRC_DIR) + os.pathsep + env.get("PYTHONPATH", "")

                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    creationflags=get_windows_creationflags(),
                    env=env,
                )
                self._process = process_manager.register(proc)

                # Kiểm tra bắt tay ping/pong ban đầu để chắc chắn worker đã nạp xong
                assert self._process.stdin is not None
                assert self._process.stdout is not None
                send_request(self._process.stdin, cmd="ping")

                # Đọc phản hồi ping với timeout 5 giây
                handshake_ok = False
                res_holder: list[OCRResult] = []

                def _read_pong() -> None:
                    try:
                        assert self._process is not None and self._process.stdout is not None
                        res = read_response(self._process.stdout)
                        res_holder.append(res)
                    except Exception:
                        pass

                t = threading.Thread(target=_read_pong, daemon=True)
                t.start()
                t.join(timeout=5.0)

                if res_holder and res_holder[0].full_text == "PONG":
                    handshake_ok = True

                if not handshake_ok:
                    self.logger.error("OCR", "Bắt tay với tiến trình con OCR Worker thất bại (không phản hồi PONG).")
                    self.stop()
                    return False

                self.logger.info("OCR", f"Khởi chạy thành công tiến trình con OCR Worker (PID={self._process.pid}).")
                return True

            except Exception as exc:
                self.logger.error("OCR", f"Lỗi khởi chạy tiến trình con OCR Worker: {exc}")
                self.stop()
                return False

    def scan_image(
        self,
        image: np.ndarray,
        mode: str = "full",
        timeout: float = 5.0,
        upscale: float | None = None,
    ) -> OCRResult:
        """Gửi khung hình tới OCR Worker và nhận kết quả quét an toàn với cơ chế timeout.

        Args:
            image: Mảng numpy ảnh.
            mode: `"full"` cho toàn màn hình, `"roi"` cho vùng chọn.
            timeout: Thời gian tối đa chờ phản hồi (giây) trước khi tự ngắt để tránh treo ứng dụng.
            upscale: Hệ số phóng đại gợi ý tùy chọn cho cụm ROI chữ nhỏ.

        Returns:
            Đối tượng `OCRResult`.
        """
        with self._lock:
            if not self.is_alive():
                if not self.start():
                    return OCRResult(
                        words=[],
                        full_text="",
                        elapsed_ms=0.0,
                        error="Không thể khởi động tiến trình con OCR Worker.",
                    )

            assert self._process is not None
            assert self._process.stdin is not None
            assert self._process.stdout is not None

            try:
                send_request(self._process.stdin, cmd="ocr", image=image, mode=mode, upscale=upscale)
            except Exception as exc:
                self.logger.error("OCR", f"Lỗi gửi dữ liệu ảnh qua pipe stdin: {exc}")
                self.stop()
                return OCRResult(words=[], full_text="", elapsed_ms=0.0, error=f"Lỗi pipe stdin: {exc}")

            result_holder: list[OCRResult] = []
            error_holder: list[Exception] = []

            def _reader() -> None:
                try:
                    assert self._process is not None and self._process.stdout is not None
                    res = read_response(self._process.stdout)
                    result_holder.append(res)
                except Exception as err:
                    error_holder.append(err)

            reader_thread = threading.Thread(target=_reader, daemon=True)
            reader_thread.start()
            reader_thread.join(timeout=timeout)

            if reader_thread.is_alive():
                self.logger.warning(
                    "OCR",
                    f"Quá thời gian chờ OCR ({timeout}s), tự động đóng và khởi động lại Worker để bảo vệ ứng dụng.",
                )
                self.stop()
                return OCRResult(
                    words=[],
                    full_text="",
                    elapsed_ms=timeout * 1000.0,
                    error=f"Hết thời gian chờ phản hồi OCR ({timeout}s).",
                )

            if error_holder:
                err = error_holder[0]
                self.logger.error("OCR", f"Lỗi đọc kết quả OCR từ pipe stdout: {err}")
                self.stop()
                return OCRResult(
                    words=[],
                    full_text="",
                    elapsed_ms=0.0,
                    error=f"Lỗi IPC stdout: {err}",
                )

            if result_holder:
                return result_holder[0]

            return OCRResult(
                words=[],
                full_text="",
                elapsed_ms=0.0,
                error="Không nhận được kết quả từ OCR Worker.",
            )

    def stop(self) -> None:
        """Dừng hoàn toàn tiến trình con OCR Worker và giải phóng 100% tài nguyên RAM/CPU."""
        with self._lock:
            if self._process is not None:
                proc = self._process
                self._process = None

                try:
                    if proc.poll() is None and proc.stdin is not None:
                        try:
                            send_request(proc.stdin, cmd="shutdown")
                        except Exception:
                            pass
                finally:
                    process_manager.terminate_process(proc, timeout=1.5)
                    self.logger.info("OCR", "Đã dừng và giải phóng hoàn toàn tiến trình con OCR Worker.")
