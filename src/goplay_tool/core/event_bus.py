"""Hàng đợi sự kiện trung tâm đảm bảo an toàn luồng (Thread-safe) cho giao diện Tkinter.

Mọi worker thread (YouTube Chat, Video Stream, OCR, GoPLAY API) chỉ đẩy sự kiện vào `EventBus`.
Luồng chính (Main Thread) của Tkinter rút sự kiện qua `root.after` để cập nhật widget an toàn.
"""

from __future__ import annotations

import queue
import threading
from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class AppEvent:
    """Một sự kiện truyền từ worker về luồng giao diện hoặc các thành phần lắng nghe."""

    topic: str
    payload: Any = None


EventHandler = Callable[[Any], None]


class EventBus:
    """Event Bus bất đồng bộ dựa trên `queue.Queue` phục vụ giao tiếp an toàn với GUI."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._subscribers: dict[str, list[EventHandler]] = {}
        self._queue: queue.Queue[AppEvent] = queue.Queue()

    def subscribe(self, topic: str, handler: EventHandler) -> None:
        """Đăng ký hàm xử lý cho một chủ đề sự kiện (sẽ được gọi trên luồng gọi `drain()`)."""
        with self._lock:
            handlers = self._subscribers.setdefault(topic, [])
            if handler not in handlers:
                handlers.append(handler)

    def unsubscribe(self, topic: str, handler: EventHandler) -> None:
        """Hủy đăng ký hàm xử lý sự kiện."""
        with self._lock:
            handlers = self._subscribers.get(topic, [])
            if handler in handlers:
                handlers.remove(handler)

    def publish(self, topic: str, payload: Any = None) -> None:
        """Phát sự kiện từ bất kỳ thread nào vào hàng đợi trung tâm (không chặn)."""
        self._queue.put_nowait(AppEvent(topic=topic, payload=payload))

    def drain(self, max_events: int = 100) -> int:
        """Rút và thực thi các sự kiện đang chờ (luôn gọi từ Main Thread của Tkinter)."""
        processed = 0
        while processed < max_events:
            try:
                event = self._queue.get_nowait()
            except queue.Empty:
                break

            with self._lock:
                handlers = list(self._subscribers.get(event.topic, []))

            for handler in handlers:
                try:
                    handler(event.payload)
                except Exception:
                    pass
            processed += 1
        return processed

    def pending_count(self) -> int:
        """Số lượng sự kiện đang chờ xử lý trong queue."""
        return self._queue.qsize()
