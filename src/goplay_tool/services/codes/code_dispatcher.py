"""Bộ điều phối trung tâm tiếp nhận GiftCode từ mọi nguồn (Chat, Video OCR, Thủ công).

Đảm bảo tuyệt đối:
- Dùng chung `processed_codes`, `processing_codes`, `code_queue` và `GoPlayGiftCodeClient`.
- Nếu YouTube Chat và Video OCR phát hiện cùng 1 mã ở cùng thời điểm, mã đó chỉ được
  đưa vào hàng đợi và gửi API đúng 1 lần duy nhất.
- Mọi cập nhật giao diện đều đi qua `EventBus` về Main Thread.
"""

from __future__ import annotations

import threading
import time
from typing import Callable

from goplay_tool.core.app_state import AppState
from goplay_tool.core.event_bus import EventBus
from goplay_tool.services.codes.code_matcher import CodeMatcher
from goplay_tool.services.goplay.giftcode_client import GoPlayGiftCodeClient
from goplay_tool.utils.logger import CategorizedLogger, app_logger


class CodeDispatcher:
    """Điều phối nhận diện, chống trùng nguyên tử (atomic) và gửi API nhập GiftCode."""

    def __init__(
        self,
        app_state: AppState,
        code_matcher: CodeMatcher,
        giftcode_client: GoPlayGiftCodeClient,
        event_bus: EventBus,
        logger: CategorizedLogger | None = None,
        redeem_executor: Callable[[str], None] | None = None,
    ) -> None:
        self.app_state = app_state
        self.code_matcher = code_matcher
        self.giftcode_client = giftcode_client
        self.event_bus = event_bus
        self.logger = logger or app_logger
        self._custom_redeem_executor = redeem_executor

    def submit_text(self, text: str, source: str = "CHAT") -> list[str]:
        """Trích xuất mọi GiftCode hợp lệ từ chuỗi văn bản và đẩy vào pipeline xử lý chung."""
        from_ocr = source.upper() == "VIDEO"
        codes = self.code_matcher.extract_codes(text, from_ocr=from_ocr)
        accepted_codes: list[str] = []
        for code in codes:
            if self.submit_code(code, source=source):
                accepted_codes.append(code)
        return accepted_codes

    def submit_code(self, code: str, source: str = "CHAT") -> bool:
        """Tiếp nhận một mã đơn lẻ đã qua chuẩn hóa; trả về True nếu là mã mới chưa từng xử lý."""
        normalized = code.strip().upper()
        if not self.code_matcher.is_valid_code(normalized):
            return False

        norm_source = source.upper().strip() or "CHAT"
        should_redeem_now = False

        # Khóa nguyên tử chống race-condition giữa luồng Chat và luồng Video OCR
        with self.app_state.lock:
            if (
                normalized in self.app_state.processed_codes
                or normalized in self.app_state.processing_codes
            ):
                return False

            self.app_state.processed_codes.add(normalized)
            if norm_source == "VIDEO":
                self.app_state.video_detected_count += 1
            elif norm_source == "CHAT":
                self.app_state.chat_detected_count += 1

            # Lưu vết vào code_queue chuẩn theo kiến trúc gốc
            self.app_state.code_queue.put((time.time(), normalized))

            if not self.app_state.input_running and self.app_state.is_authenticated():
                self.app_state.processing_codes.add(normalized)
                should_redeem_now = True

        # Phát sự kiện cập nhật giao diện an toàn trên Main Thread
        self.event_bus.publish(
            "code_detected",
            {"code": normalized, "source": norm_source},
        )

        # Gửi API nhập code ngay nếu đã đăng nhập và chưa bật vòng lặp Auto Input riêng
        if should_redeem_now:
            if self._custom_redeem_executor is not None:
                self._custom_redeem_executor(normalized)
            else:
                threading.Thread(
                    target=self.redeem_code_worker,
                    args=(normalized,),
                    daemon=True,
                    name=f"Redeem-{normalized}",
                ).start()

        return True

    def redeem_code_worker(self, code: str) -> None:
        """Gửi request nhập GiftCode lên CF GoPLAY và phát kết quả về EventBus."""
        try:
            self.logger.info("GIFTCODE", f"⚡ Đang gửi API nhập Code: {code}")
            result_message, result_code = self.giftcode_client.check_giftcode(code)
            self.event_bus.publish(
                "code_result",
                {
                    "code": code,
                    "message": result_message,
                    "result_code": result_code,
                },
            )
        except Exception as exc:
            self.logger.error("ERROR", f"Lỗi xử lý code {code}: {exc}")
        finally:
            with self.app_state.lock:
                self.app_state.processing_codes.discard(code)
