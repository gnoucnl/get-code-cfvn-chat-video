"""Quản lý runtime FFmpeg nằm trong LocalAppData cho ứng dụng đóng gói EXE Windows.

Đảm bảo:
- Tự động tìm FFmpeg nếu máy đã có hoặc đã tải trước đó trong `LocalAppData/ToolAutoCodeLiveCF/runtime/ffmpeg`.
- Nếu chưa có, tải bản FFmpeg Windows chính thức từ GitHub Releases (`BtbN/FFmpeg-Builds`),
  đối chiếu mã băm SHA256 chính thức từ `checksums.sha256` trước khi giải nén.
- Chỉ giữ lại `ffmpeg.exe` để tiết kiệm dung lượng ổ đĩa.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

from goplay_tool.utils.app_paths import get_runtime_dir
from goplay_tool.utils.logger import CategorizedLogger, app_logger
from goplay_tool.utils.process_manager import get_windows_creationflags

FFMPEG_RELEASE_BASE = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest"
FFMPEG_ZIP_NAME = "ffmpeg-master-latest-win64-gpl.zip"
FFMPEG_ZIP_URL = f"{FFMPEG_RELEASE_BASE}/{FFMPEG_ZIP_NAME}"
FFMPEG_CHECKSUMS_URL = f"{FFMPEG_RELEASE_BASE}/checksums.sha256"


class FFmpegRuntimeError(RuntimeError):
    """Lỗi khi kiểm tra hoặc tải runtime FFmpeg."""


def compute_sha256(file_path: Path) -> str:
    """Tính mã băm SHA256 của file trên ổ đĩa theo từng khối 1MB (tiết kiệm RAM)."""
    digest = hashlib.sha256()
    with open(file_path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest().lower()


class FFmpegManager:
    """Phát hiện, xác minh và tải tự động `ffmpeg.exe` vào thư mục LocalAppData."""

    def __init__(
        self,
        runtime_dir: Path | None = None,
        logger: CategorizedLogger | None = None,
    ) -> None:
        self.runtime_dir = runtime_dir or get_runtime_dir("ffmpeg")
        self.logger = logger or app_logger

    def find_ffmpeg_binary(self) -> str | None:
        """Tìm đường dẫn `ffmpeg.exe` hợp lệ theo thứ tự ưu tiên."""
        candidates: list[Path] = []

        env_path = os.environ.get("FFMPEG_BINARY")
        if env_path:
            candidates.append(Path(env_path))

        # Ưu tiên runtime quản lý trong LocalAppData
        candidates.append(self.runtime_dir / "ffmpeg.exe")
        candidates.append(self.runtime_dir / "bin" / "ffmpeg.exe")

        which_path = shutil.which("ffmpeg")
        if which_path:
            candidates.append(Path(which_path))

        # Kiểm tra các vị trí phổ biến trên Windows (Winget, Program Files, Scoop, Chocolatey)
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            winget_dir = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
            if winget_dir.exists():
                for match in winget_dir.glob("*FFmpeg*/**/ffmpeg.exe"):
                    candidates.append(match)

        for common in (
            Path("C:/ffmpeg/bin/ffmpeg.exe"),
            Path("C:/Program Files/ffmpeg/bin/ffmpeg.exe"),
            Path("C:/ProgramData/chocolatey/bin/ffmpeg.exe"),
        ):
            candidates.append(common)

        for candidate in candidates:
            if candidate.exists() and self.verify_executable(candidate):
                return str(candidate.resolve())
        return None

    def verify_executable(self, binary_path: Path) -> bool:
        """Chạy thử `ffmpeg -version` để chắc chắn file thực thi không bị hỏng."""
        try:
            res = subprocess.run(
                [str(binary_path), "-version"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=5,
                creationflags=get_windows_creationflags(),
                check=False,
            )
            return res.returncode == 0 and b"ffmpeg version" in res.stdout.lower()
        except Exception:
            return False

    def ensure_ffmpeg(
        self,
        progress_cb: Callable[[str], None] | None = None,
        auto_download: bool = True,
    ) -> str:
        """Đảm bảo có `ffmpeg.exe` sẵn sàng; tự động tải vào LocalAppData nếu thiếu."""
        existing = self.find_ffmpeg_binary()
        if existing:
            return existing

        if not auto_download:
            raise FFmpegRuntimeError(
                "Chưa tìm thấy FFmpeg trong LocalAppData hoặc PATH hệ thống."
            )

        return self.download_runtime(progress_cb=progress_cb)

    def _fetch_expected_sha256(self) -> str | None:
        """Tải bảng mã băm `checksums.sha256` từ cùng bản phát hành chính thức."""
        req = urllib.request.Request(
            FFMPEG_CHECKSUMS_URL,
            headers={"User-Agent": "ToolAutoCodeLiveCF/2.0"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            text = resp.read().decode("utf-8", errors="replace")
        for line in text.splitlines():
            parts = line.strip().split()
            if len(parts) >= 2 and parts[-1].lstrip("*") == FFMPEG_ZIP_NAME:
                return parts[0].lower()
        return None

    def download_runtime(self, progress_cb: Callable[[str], None] | None = None) -> str:
        """Tải, kiểm tra SHA256 và giải nén `ffmpeg.exe` vào LocalAppData."""
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        tmp_zip = self.runtime_dir / f"{FFMPEG_ZIP_NAME}.part"
        target_exe = self.runtime_dir / "ffmpeg.exe"

        def report(msg: str) -> None:
            self.logger.info("FFMPEG", msg)
            if progress_cb is not None:
                progress_cb(msg)

        try:
            report("Đang kiểm tra mã xác thực SHA256 của bản FFmpeg chính thức...")
            expected_sha = self._fetch_expected_sha256()
            if not expected_sha:
                raise FFmpegRuntimeError("Không lấy được mã SHA256 xác thực từ nguồn phát hành FFmpeg.")

            report("Đang tải FFmpeg runtime cho Windows vào LocalAppData...")
            req = urllib.request.Request(
                FFMPEG_ZIP_URL,
                headers={"User-Agent": "ToolAutoCodeLiveCF/2.0"},
            )
            with urllib.request.urlopen(req, timeout=30) as resp, open(tmp_zip, "wb") as out_f:
                total = int(resp.headers.get("Content-Length") or 0)
                downloaded = 0
                last_pct = -10
                while True:
                    chunk = resp.read(512 * 1024)
                    if not chunk:
                        break
                    out_f.write(chunk)
                    downloaded += len(chunk)
                    if total > 0:
                        pct = int(downloaded * 100 / total)
                        if pct >= last_pct + 10:
                            last_pct = pct
                            report(f"Đang tải FFmpeg runtime... {pct}%")

            report("Đang kiểm tra tính toàn vẹn SHA256 của gói FFmpeg...")
            actual_sha = compute_sha256(tmp_zip)
            if actual_sha != expected_sha:
                raise FFmpegRuntimeError(
                    f"Sai lệch mã SHA256 FFmpeg (mong đợi {expected_sha[:12]}..., nhận {actual_sha[:12]}...)"
                )

            report("Đang giải nén ffmpeg.exe vào LocalAppData...")
            extracted = False
            with zipfile.ZipFile(tmp_zip, "r") as zf:
                for member in zf.infolist():
                    if member.filename.lower().endswith("/bin/ffmpeg.exe") or member.filename.lower() == "ffmpeg.exe":
                        with zf.open(member) as src, open(target_exe, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                        extracted = True
                        break

            if not extracted or not target_exe.exists():
                raise FFmpegRuntimeError("Không tìm thấy ffmpeg.exe bên trong gói nén tải về.")

            if not self.verify_executable(target_exe):
                target_exe.unlink(missing_ok=True)
                raise FFmpegRuntimeError("File ffmpeg.exe sau giải nén không thể thực thi.")

            self.logger.success("FFMPEG", f"Đã cài đặt sẵn sàng FFmpeg tại: {target_exe}")
            return str(target_exe.resolve())

        except FFmpegRuntimeError:
            raise
        except Exception as exc:
            raise FFmpegRuntimeError(f"Tải FFmpeg thất bại: {exc}") from exc
        finally:
            tmp_zip.unlink(missing_ok=True)
