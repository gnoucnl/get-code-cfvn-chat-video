"""Giao thức nhị phân và cấu trúc dữ liệu cho luồng truyền thông OCR Worker qua stdin/stdout.

Đặc điểm kỹ thuật:
- Sử dụng cấu trúc nhị phân qua pipe tiêu chuẩn (stdin/stdout) giữa Main Process và Worker Process.
- KHÔNG lưu file ảnh tạm ra ổ đĩa (tránh hao mòn SSD và độ trễ I/O).
- KHÔNG mã hóa Base64 (tiết kiệm bộ nhớ RAM và CPU decoding).
- Định dạng Request:
  - 4 byte big-endian (độ dài header JSON).
  - JSON header UTF-8 (chứa cmd, mode, width, height, channels, psm).
  - Raw bytes `image.tobytes()` (uint8 liên tục trong bộ nhớ).
- Định dạng Response:
  - 4 byte big-endian (độ dài JSON kết quả).
  - JSON UTF-8 của `OCRResult.to_dict()`.
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field
from typing import Any, BinaryIO

import numpy as np


def read_exact(stream: BinaryIO, size: int) -> bytes:
    """Đọc chính xác `size` byte từ luồng nhị phân, xử lý trường hợp luồng bị phân mảnh."""
    buf = bytearray()
    while len(buf) < size:
        chunk = stream.read(size - len(buf))
        if not chunk:
            if not buf:
                return b""
            raise EOFError(f"Luồng kết thúc bất ngờ, mong đợi {size} byte nhưng chỉ nhận {len(buf)} byte.")
        buf.extend(chunk)
    return bytes(buf)


@dataclass
class OCRWordBox:
    """Thông tin chi tiết của một từ được nhận diện trong ảnh."""

    text: str
    confidence: float
    x: int
    y: int
    width: int
    height: int
    line_num: int = 0
    block_num: int = 0
    par_num: int = 0

    def to_dict(self) -> dict[str, Any]:
        """Chuyển đổi hộp từ sang dictionary có thể tuần tự hóa JSON."""
        return {
            "text": self.text,
            "confidence": self.confidence,
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
            "line_num": self.line_num,
            "block_num": self.block_num,
            "par_num": self.par_num,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OCRWordBox:
        """Tạo đối tượng OCRWordBox từ dictionary."""
        return cls(
            text=str(data.get("text", "")),
            confidence=float(data.get("confidence", 0.0)),
            x=int(data.get("x", 0)),
            y=int(data.get("y", 0)),
            width=int(data.get("width", 0)),
            height=int(data.get("height", 0)),
            line_num=int(data.get("line_num", 0)),
            block_num=int(data.get("block_num", 0)),
            par_num=int(data.get("par_num", 0)),
        )


@dataclass
class OCRResult:
    """Kết quả toàn diện của một lượt quét OCR trên khung hình hoặc vùng chọn (ROI)."""

    words: list[OCRWordBox] = field(default_factory=list)
    full_text: str = ""
    elapsed_ms: float = 0.0
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Chuyển đổi kết quả OCR sang dictionary có thể tuần tự hóa JSON."""
        return {
            "words": [w.to_dict() for w in self.words],
            "full_text": self.full_text,
            "elapsed_ms": self.elapsed_ms,
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OCRResult:
        """Tái tạo đối tượng OCRResult từ dictionary."""
        raw_words = data.get("words", [])
        words = [OCRWordBox.from_dict(w) for w in raw_words]
        return cls(
            words=words,
            full_text=str(data.get("full_text", "")),
            elapsed_ms=float(data.get("elapsed_ms", 0.0)),
            error=str(data.get("error", "")),
        )


def send_request(
    stream: BinaryIO,
    cmd: str,
    image: np.ndarray | None = None,
    mode: str = "full",
    psm: int | None = None,
    upscale: float | None = None,
) -> None:
    """Gửi yêu cầu lệnh và dữ liệu ảnh nhị phân qua luồng pipe (stdin)."""
    width = 0
    height = 0
    channels = 1
    raw_bytes = b""

    if image is not None:
        height, width = image.shape[:2]
        channels = 1 if image.ndim == 2 else image.shape[2]
        # Đảm bảo mảng numpy liên tục trong bộ nhớ trước khi lấy raw bytes
        if not image.flags.c_contiguous:
            image = np.ascontiguousarray(image)
        raw_bytes = image.tobytes()

    header: dict[str, Any] = {
        "cmd": cmd,
        "mode": mode,
        "width": width,
        "height": height,
        "channels": channels,
        "psm": psm if psm is not None else (6 if mode == "roi" else 11),
    }
    if upscale is not None and float(upscale) > 1.0:
        header["upscale"] = float(upscale)

    header_bytes = json.dumps(header, ensure_ascii=False).encode("utf-8")
    header_len = len(header_bytes)

    # Ghi tiền tố độ dài 4 byte big-endian
    stream.write(struct.pack(">I", header_len))
    stream.write(header_bytes)
    if raw_bytes:
        stream.write(raw_bytes)
    stream.flush()


def read_request(stream: BinaryIO) -> tuple[dict[str, Any], np.ndarray | None]:
    """Đọc yêu cầu từ luồng pipe nhị phân (stdin của Worker Process)."""
    prefix = read_exact(stream, 4)
    if not prefix:
        return {}, None

    (header_len,) = struct.unpack(">I", prefix)
    header_bytes = read_exact(stream, header_len)
    header: dict[str, Any] = json.loads(header_bytes.decode("utf-8"))

    cmd = header.get("cmd", "")
    width = int(header.get("width", 0))
    height = int(header.get("height", 0))
    channels = int(header.get("channels", 1))

    image: np.ndarray | None = None
    if cmd == "ocr" and width > 0 and height > 0:
        expected_len = width * height * channels
        raw_image_bytes = read_exact(stream, expected_len)
        if channels == 1:
            image = np.frombuffer(raw_image_bytes, dtype=np.uint8).reshape((height, width))
        else:
            image = np.frombuffer(raw_image_bytes, dtype=np.uint8).reshape((height, width, channels))

    return header, image


def send_response(stream: BinaryIO, result: OCRResult) -> None:
    """Gửi phản hồi kết quả OCR dưới dạng JSON qua luồng pipe (stdout)."""
    data_bytes = json.dumps(result.to_dict(), ensure_ascii=False).encode("utf-8")
    stream.write(struct.pack(">I", len(data_bytes)))
    stream.write(data_bytes)
    stream.flush()


def read_response(stream: BinaryIO) -> OCRResult:
    """Đọc phản hồi kết quả OCR từ luồng pipe stdout của Worker Process."""
    prefix = read_exact(stream, 4)
    if not prefix:
        raise EOFError("Đóng pipe stdout bất ngờ khi chờ kết quả OCR.")

    (data_len,) = struct.unpack(">I", prefix)
    data_bytes = read_exact(stream, data_len)
    data_dict = json.loads(data_bytes.decode("utf-8"))
    return OCRResult.from_dict(data_dict)
