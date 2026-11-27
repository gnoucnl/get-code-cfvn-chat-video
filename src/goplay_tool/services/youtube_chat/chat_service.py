"""Dịch vụ quét tin nhắn YouTube Live Chat theo thời gian thực bằng pytchat."""

from __future__ import annotations

import re
import threading
import time
from typing import Any, Callable

import pytchat

from goplay_tool.core.app_state import AppState
from goplay_tool.utils.logger import CategorizedLogger, app_logger


def extract_youtube_video_id(url: str) -> str | None:
    """Trích xuất YouTube Video ID (11 ký tự) từ nhiều định dạng URL khác nhau."""
    if not url:
        return None
    cleaned = url.strip()
    if re.match(r"^[a-zA-Z0-9_-]{11}$", cleaned):
        return cleaned
    patterns = [
        r"(?:v=|\/live\/|\/embed\/|\/v\/|youtu\.be\/|\/shorts\/)([a-zA-Z0-9_-]{11})",
        r"^([a-zA-Z0-9_-]{11})$",
    ]
    for pattern in patterns:
        match = re.search(pattern, cleaned)
        if match:
            return match.group(1)
    return None


class YouTubeChatService:
    """Quản lý kết nối pytchat và worker thread đọc tin nhắn Live Chat."""

    def __init__(
        self,
        app_state: AppState,
        logger: CategorizedLogger | None = None,
        on_text_received: Callable[[str], None] | None = None,
        on_disconnected: Callable[[], None] | None = None,
        chat_factory: Callable[..., Any] = pytchat.create,
    ) -> None:
        self.app_state = app_state
        self.logger = logger or app_logger
        self.on_text_received = on_text_received
        self.on_disconnected = on_disconnected
        self._chat_factory = chat_factory
        self._chat: Any = None
        self._thread: threading.Thread | None = None

    def start(self, youtube_url: str) -> str:
        """Khởi tạo phiên đọc YouTube Live Chat và trả về `video_id`."""
        video_id = extract_youtube_video_id(youtube_url)
        if not video_id:
            raise ValueError("URL YouTube không hợp lệ")

        self.stop(silent=True)
        self._chat = self._chat_factory(video_id=video_id)
        with self.app_state.lock:
            self.app_state.chat_running = True

        self._thread = threading.Thread(
            target=self._chat_worker,
            daemon=True,
            name="YouTubeChatWorker",
        )
        self._thread.start()
        return video_id

    def stop(self, silent: bool = False) -> None:
        """Dừng kết nối YouTube Live Chat và giải phóng đối tượng pytchat."""
        with self.app_state.lock:
            was_running = self.app_state.chat_running
            self.app_state.chat_running = False

        chat_obj = self._chat
        self._chat = None
        if chat_obj is not None:
            try:
                chat_obj.terminate()
            except Exception:
                pass

        if was_running and not silent:
            self.logger.info("YOUTUBE_CHAT", "⏹️ Đã dừng theo dõi Chat Live")

    def _chat_worker(self) -> None:
        """Vòng lặp đọc tin nhắn từ Live Chat và chuyển tiếp cho bộ lọc GiftCode."""
        chat_obj = self._chat
        if not chat_obj:
            self.logger.error("YOUTUBE_CHAT", "❌ Không thể kết nối với YouTube chat")
            return

        try:
            while self.app_state.chat_running and chat_obj.is_alive():
                try:
                    chat_items = chat_obj.get().sync_items()
                    for c in chat_items:
                        msg = getattr(c, "message", "") or ""
                        if not msg:
                            continue
                        if self.on_text_received is not None:
                            self.on_text_received(msg)
                        else:
                            self._legacy_extract_and_enqueue(msg)
                except Exception as e:
                    if self.app_state.chat_running:
                        self.logger.error("YOUTUBE_CHAT", f"❌ Lỗi lấy chat: {str(e)}")
                        time.sleep(0.5)
        except Exception as e:
            self.logger.error("YOUTUBE_CHAT", f"❌ Lỗi xử lý chat: {str(e)}")
        finally:
            with self.app_state.lock:
                still_marked_running = self.app_state.chat_running
                self.app_state.chat_running = False
            if still_marked_running and self.on_disconnected is not None:
                self.on_disconnected()

    def _legacy_extract_and_enqueue(self, message: str) -> None:
        """Fallback trích xuất trực tiếp bằng PatternSnapshot vào `code_queue`."""
        snapshot = self.app_state.get_pattern_snapshot()
        msg_upper = message.upper()
        prefix = snapshot.prefix.upper() if snapshot.prefix else ""
        if not prefix or prefix in msg_upper:
            codes = snapshot.compiled_regex.findall(msg_upper)
            for code in codes:
                with self.app_state.lock:
                    if (
                        code not in self.app_state.processed_codes
                        and code not in self.app_state.processing_codes
                    ):
                        self.app_state.code_queue.put((time.time(), code))
