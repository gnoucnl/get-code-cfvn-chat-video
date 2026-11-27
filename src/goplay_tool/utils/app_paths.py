"""Quản lý đường dẫn tài nguyên và thư mục dữ liệu tương thích PyInstaller onefile.

Module này đảm bảo ứng dụng hoạt động ổn định trong cả 2 chế độ:
1. Chạy trực tiếp từ mã nguồn Python (`python -m goplay_tool.main`).
2. Chạy từ file đóng gói `Tool_Code_Live_CF.exe` dù thư mục làm việc (CWD) ở bất kỳ đâu.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_LOCAL_DIR_NAME = "ToolAutoCodeLiveCF"


def is_frozen() -> bool:
    """Kiểm tra ứng dụng có đang chạy dưới dạng EXE đóng gói của PyInstaller hay không."""
    return bool(getattr(sys, "frozen", False))


def get_bundle_dir() -> Path:
    """Trả về thư mục chứa tài nguyên đóng gói sẵn (read-only).

    - Khi chạy PyInstaller onefile: trỏ tới `sys._MEIPASS`.
    - Khi chạy từ source: trỏ tới thư mục gốc dự án.
    """
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS")).resolve()
    return Path(__file__).resolve().parents[3]


def get_executable_dir() -> Path:
    """Trả về thư mục chứa file EXE (khi đóng gói) hoặc thư mục gốc dự án (khi chạy source)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[3]


def get_local_appdata_dir() -> Path:
    """Trả về thư mục LocalAppData riêng của ứng dụng để lưu runtime (Tesseract, FFmpeg), log và cấu hình.

    Ưu tiên:
    1. Biến môi trường `GOPLAY_TOOL_APPDATA` (phục vụ kiểm thử cô lập).
    2. `%LOCALAPPDATA%\\ToolAutoCodeLiveCF` trên Windows thông thường.
    3. Fallback an toàn sang thư mục dự án / temp nếu môi trường hiện tại khóa quyền ghi LocalAppData.
    """
    override = os.environ.get("GOPLAY_TOOL_APPDATA")
    if override:
        custom = Path(override).resolve()
        if _is_dir_writable(custom):
            return custom

    base = os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else (Path.home() / "AppData" / "Local")
    app_dir = (root / APP_LOCAL_DIR_NAME).resolve()
    if _is_dir_writable(app_dir):
        return app_dir

    local_fallback = (get_executable_dir() / "runtime" / "appdata").resolve()
    if _is_dir_writable(local_fallback):
        return local_fallback

    import tempfile

    tmp_fallback = (Path(tempfile.gettempdir()) / APP_LOCAL_DIR_NAME).resolve()
    tmp_fallback.mkdir(parents=True, exist_ok=True)
    return tmp_fallback


def get_runtime_dir(component: str | None = None) -> Path:
    """Trả về thư mục runtime trong LocalAppData (ví dụ: `tesseract`, `ffmpeg`)."""
    rt_dir = get_local_appdata_dir() / "runtime"
    if component:
        rt_dir = rt_dir / component
    rt_dir.mkdir(parents=True, exist_ok=True)
    return rt_dir


def get_logs_dir() -> Path:
    """Trả về thư mục lưu trữ file nhật ký ứng dụng trong LocalAppData."""
    log_dir = get_local_appdata_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir


def get_user_config_dir() -> Path:
    """Trả về thư mục lưu cấu hình người dùng có thể ghi được."""
    cfg_dir = get_local_appdata_dir() / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    return cfg_dir


def _is_dir_writable(target_dir: Path) -> bool:
    """Kiểm tra quyền tạo thư mục và ghi file tại đường dẫn đích."""
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        probe = target_dir / ".write_probe.tmp"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except Exception:
        return False


def get_patterns_dir(custom_dir: str | Path | None = None) -> Path:
    """Trả về thư mục `patterns` tương thích ngược với bản gốc và an toàn khi chạy EXE ở CWD bất kỳ.

    Ưu tiên:
    1. Thư mục `custom_dir` nếu được truyền vào (phục vụ kiểm thử).
    2. Thư mục `patterns` cạnh file EXE / thư mục gốc dự án (giữ nguyên hành vi bản gốc).
    3. Fallback sang `LocalAppData/ToolAutoCodeLiveCF/patterns` nếu thư mục cạnh EXE không có quyền ghi.
    """
    if custom_dir is not None:
        p = Path(custom_dir).resolve()
        p.mkdir(parents=True, exist_ok=True)
        return p

    exe_patterns = get_executable_dir() / "patterns"
    if _is_dir_writable(exe_patterns):
        return exe_patterns

    fallback_patterns = get_local_appdata_dir() / "patterns"
    fallback_patterns.mkdir(parents=True, exist_ok=True)
    return fallback_patterns


def get_chrome_profile_dir(patterns_dir: str | Path | None = None) -> str:
    """Trả về đường dẫn tuyệt đối tới `patterns/chrome_profile` đúng theo cơ chế gốc."""
    base_patterns = get_patterns_dir(patterns_dir)
    profile_dir = (base_patterns / "chrome_profile").resolve()
    profile_dir.mkdir(parents=True, exist_ok=True)
    return str(profile_dir)


def get_asset_path(relative_path: str) -> Path:
    """Tìm đường dẫn tài nguyên tĩnh (`assets/icon.ico`, `config/default_pattern.json`, ...)."""
    candidates = [
        get_bundle_dir() / relative_path,
        get_executable_dir() / relative_path,
        get_bundle_dir() / Path(relative_path).name,
        get_executable_dir() / Path(relative_path).name,
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]
