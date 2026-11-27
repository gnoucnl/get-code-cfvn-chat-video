"""Điểm khởi chạy chính của ứng dụng Tool Auto Code Live CF - GoPLAY.

Hỗ trợ:
1. Chế độ giao diện chính Tkinter (mặc định).
2. Chế độ tiến trình con OCR Worker độc lập (`--ocr-worker`) tương thích hoàn toàn
   với PyInstaller `--onefile` trên Windows để giải phóng 100% RAM về cho OS khi dừng quét.
"""

from __future__ import annotations

import multiprocessing
import os
import sys
from pathlib import Path

# Bổ sung `src` vào sys.path khi chạy trực tiếp `python src/goplay_tool/main.py`
_SRC_DIR = Path(__file__).resolve().parents[1]
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))


def run_gui() -> int:
    """Khởi chạy giao diện chính Tkinter."""
    import tkinter as tk

    from goplay_tool.ui.main_window import MainWindow

    root = tk.Tk()
    app = MainWindow(root)
    root.protocol("WM_DELETE_WINDOW", app.on_closing)
    root.mainloop()
    return 0


def main(argv: list[str] | None = None) -> int:
    """Hàm điều phối chế độ chạy của ứng dụng."""
    multiprocessing.freeze_support()
    args = list(sys.argv[1:] if argv is None else argv)

    # Nếu được gọi với cờ `--ocr-worker`, chỉ chạy tiến trình OCR con gọn nhẹ (không nạp Tkinter/Selenium)
    if "--ocr-worker" in args:
        from goplay_tool.services.ocr.ocr_worker import run_ocr_worker_stdio

        tesseract_idx = args.index("--tesseract-cmd") + 1 if "--tesseract-cmd" in args else -1
        tess_cmd = args[tesseract_idx] if 0 < tesseract_idx < len(args) else os.environ.get("TESSERACT_CMD", "")
        return run_ocr_worker_stdio(tesseract_cmd=tess_cmd)

    return run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
