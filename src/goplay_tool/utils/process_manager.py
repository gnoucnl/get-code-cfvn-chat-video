"""Quản lý vòng đời tiến trình con (FFmpeg, OCR Worker, ...) trên Windows.

Đảm bảo:
- Chạy tiến trình ngầm không bật cửa sổ CMD đen (`CREATE_NO_WINDOW`).
- Đóng sạch toàn bộ tiến trình con và cây tiến trình khi dừng Video Scanner hoặc thoát ứng dụng.
- Không để lại tiến trình FFmpeg hay Tesseract mồ côi chiếm dụng RAM/CPU.
"""

from __future__ import annotations

import atexit
import os
import subprocess
import threading
from typing import Any

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None  # type: ignore[assignment]


def get_windows_creationflags() -> int:
    """Trả về cờ khởi tạo subprocess trên Windows để ẩn cửa sổ console."""
    if os.name == "nt":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return 0


class ProcessManager:
    """Theo dõi và giải phóng an toàn mọi tiến trình con của ứng dụng."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._processes: dict[int, subprocess.Popen[Any]] = {}

    def register(self, proc: subprocess.Popen[Any]) -> subprocess.Popen[Any]:
        """Đăng ký một tiến trình con vào danh sách quản lý."""
        if proc and proc.pid:
            with self._lock:
                self._processes[proc.pid] = proc
        return proc

    def unregister(self, proc: subprocess.Popen[Any] | None) -> None:
        """Gỡ tiến trình đã kết thúc khỏi danh sách theo dõi."""
        if proc and proc.pid:
            with self._lock:
                self._processes.pop(proc.pid, None)

    def terminate_process(self, proc: subprocess.Popen[Any] | None, timeout: float = 3.0) -> None:
        """Dừng một tiến trình con cùng toàn bộ tiến trình cháu (child tree) và đóng các pipe."""
        if proc is None:
            return

        pid = getattr(proc, "pid", None)
        self.unregister(proc)

        # Đóng stdin trước để báo hiệu EOF cho worker / ffmpeg
        for stream_name in ("stdin",):
            stream = getattr(proc, stream_name, None)
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass

        # Thu thập cây tiến trình con thông qua psutil nếu có
        children = []
        if psutil is not None and pid:
            try:
                parent = psutil.Process(pid)
                children = parent.children(recursive=True)
            except Exception:
                children = []

        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    try:
                        proc.wait(timeout=1.5)
                    except Exception:
                        pass
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

        # Đảm bảo các tiến trình con/cháu cũng bị dọn sạch
        for child in children:
            try:
                if child.is_running():
                    child.terminate()
            except Exception:
                pass
        if children and psutil is not None:
            try:
                _, alive = psutil.wait_procs(children, timeout=1.0)
                for p in alive:
                    try:
                        p.kill()
                    except Exception:
                        pass
            except Exception:
                pass

        # Đóng stdout / stderr để tránh rò rỉ file descriptor
        for stream_name in ("stdout", "stderr"):
            stream = getattr(proc, stream_name, None)
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass

    def cleanup_all(self) -> None:
        """Đóng toàn bộ tiến trình con đang đăng ký."""
        with self._lock:
            procs = list(self._processes.values())
            self._processes.clear()

        for proc in procs:
            self.terminate_process(proc, timeout=2.0)

    def active_count(self) -> int:
        """Đếm số tiến trình con đang còn chạy."""
        with self._lock:
            dead_pids = [pid for pid, p in self._processes.items() if p.poll() is not None]
            for pid in dead_pids:
                self._processes.pop(pid, None)
            return len(self._processes)


# Singleton toàn cục tự động dọn dẹp khi Python thoát
process_manager = ProcessManager()
atexit.register(process_manager.cleanup_all)
