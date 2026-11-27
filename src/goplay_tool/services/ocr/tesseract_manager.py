"""Quản lý runtime Tesseract OCR cho Windows trong LocalAppData.

Đặc điểm và nguyên tắc hoạt động:
- TUYỆT ĐỐI KHÔNG tải Tesseract khi import hoặc khi khởi tạo `TesseractManager()`.
- Chỉ tải và cài đặt khi người dùng chủ động kích hoạt hoặc gọi `ensure_tesseract()`.
- Tự động phát hiện Tesseract có sẵn trong PATH, LocalAppData, Program Files.
- Nếu chưa có, tải bộ cài chính thức Windows 64-bit từ UB-Mannheim Releases:
  `https://github.com/UB-Mannheim/tesseract/releases/download/v5.4.0.20240606/tesseract-ocr-w64-setup-5.4.0.20240606.exe`
- Kiểm tra nghiêm ngặt mã băm SHA256 theo manifest Microsoft WinGet:
  `c885fff6998e0608ba4bb8ab51436e1c6775c2bafc2559a19b423e18678b60c9`
- Cài đặt âm thầm (silent) vào thư mục người dùng (`/CurrentUser /S /D=...`) không yêu cầu quyền Admin.
- Tự động bổ sung `eng.traineddata` nếu gói cài đặt chưa kèm dữ liệu ngôn ngữ tiếng Anh.
- Tự động xóa file cài đặt tạm để tiết kiệm dung lượng ổ cứng.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import urllib.request
from pathlib import Path
from typing import Callable

from goplay_tool.utils.app_paths import get_runtime_dir
from goplay_tool.utils.logger import CategorizedLogger, app_logger
from goplay_tool.utils.process_manager import get_windows_creationflags

# URL bộ cài đặt Tesseract Windows 64-bit chính thức
TESSERACT_INSTALLER_URL = (
    "https://github.com/UB-Mannheim/tesseract/releases/download/"
    "v5.4.0.20240606/tesseract-ocr-w64-setup-5.4.0.20240606.exe"
)
TESSERACT_INSTALLER_SHA256 = "c885fff6998e0608ba4bb8ab51436e1c6775c2bafc2559a19b423e18678b60c9"

# URL dữ liệu ngôn ngữ tiếng Anh chính thức từ repo tesseract-ocr/tessdata_fast
ENG_TRAINEDDATA_URL = "https://github.com/tesseract-ocr/tessdata_fast/raw/main/eng.traineddata"
ENG_TRAINEDDATA_SHA256 = "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2"
MIN_TRAINEDDATA_SIZE = 100_000  # Ít nhất 100 KB để đảm bảo không phải file lỗi HTML 404


class TesseractRuntimeError(RuntimeError):
    """Lỗi xảy ra trong quá trình phát hiện, tải hoặc cài đặt runtime Tesseract."""


def compute_sha256(file_path: Path) -> str:
    """Tính toán mã băm SHA256 của file theo từng khối 1MB để tiết kiệm bộ nhớ RAM."""
    digest = hashlib.sha256()
    with open(file_path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest().lower()


class TesseractManager:
    """Quản lý vòng đời phát hiện, kiểm tra và tải runtime Tesseract OCR cho ứng dụng."""

    def __init__(
        self,
        runtime_dir: Path | None = None,
        logger: CategorizedLogger | None = None,
    ) -> None:
        # Mặc định lưu trong LocalAppData/ToolAutoCodeLiveCF/runtime/tesseract
        self.runtime_dir = runtime_dir or get_runtime_dir("tesseract")
        self.logger = logger or app_logger

    def find_tesseract_binary(self) -> str | None:
        """Tìm đường dẫn file thực thi `tesseract.exe` hợp lệ theo thứ tự ưu tiên."""
        candidates: list[Path] = []

        # 1. Biến môi trường TESSERACT_CMD
        env_cmd = os.environ.get("TESSERACT_CMD")
        if env_cmd:
            candidates.append(Path(env_cmd))

        # 2. Thư mục runtime trong LocalAppData
        candidates.append(self.runtime_dir / "tesseract.exe")
        candidates.append(self.runtime_dir / "bin" / "tesseract.exe")

        # 3. PATH của hệ điều hành
        which_path = shutil.which("tesseract")
        if which_path:
            candidates.append(Path(which_path))

        # 4. Thư mục cài đặt cá nhân LocalAppData
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            candidates.append(Path(local_app) / "Programs" / "Tesseract-OCR" / "tesseract.exe")

        # 5. Program Files mặc định trên Windows 64-bit và 32-bit
        for common in (
            Path("C:/Program Files/Tesseract-OCR/tesseract.exe"),
            Path("C:/Program Files (x86)/Tesseract-OCR/tesseract.exe"),
        ):
            candidates.append(common)

        for candidate in candidates:
            if candidate.exists() and self.verify_installation(candidate):
                return str(candidate.resolve())

        return None

    def get_tessdata_dir(self, binary_path: str | Path) -> str | None:
        """Tìm thư mục `tessdata` hợp lệ chứa file ngôn ngữ `eng.traineddata`."""
        p = Path(binary_path).resolve()
        candidates: list[Path] = [
            p.parent / "tessdata",
            self.runtime_dir / "tessdata",
            p.parent.parent / "share" / "tessdata",
            p.parent / "share" / "tessdata",
        ]

        env_prefix = os.environ.get("TESSDATA_PREFIX")
        if env_prefix:
            prefix_p = Path(env_prefix).resolve()
            candidates.insert(0, prefix_p / "tessdata")
            candidates.insert(0, prefix_p)

        # Kiểm tra thêm Program Files nếu binary nằm ở đó
        candidates.extend([
            Path("C:/Program Files/Tesseract-OCR/tessdata"),
            Path("C:/Program Files (x86)/Tesseract-OCR/tessdata"),
        ])

        for c in candidates:
            if c.exists() and c.is_dir():
                eng_file = c / "eng.traineddata"
                if eng_file.exists() and eng_file.stat().st_size > MIN_TRAINEDDATA_SIZE:
                    return str(c.resolve())

        return None

    def verify_installation(self, binary_path: Path | str) -> bool:
        """Kiểm tra tính hợp lệ của file thực thi Tesseract và dữ liệu ngôn ngữ."""
        p = Path(binary_path).resolve()
        if not p.is_file():
            return False

        try:
            res = subprocess.run(
                [str(p), "--version"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=5,
                creationflags=get_windows_creationflags(),
                check=False,
            )
            if res.returncode != 0 or b"tesseract" not in res.stdout.lower():
                return False
        except Exception:
            return False

        # Kiểm tra dữ liệu ngôn ngữ eng.traineddata
        tessdata_dir = self.get_tessdata_dir(p)
        return tessdata_dir is not None

    def is_installed(self) -> bool:
        """Kiểm tra Tesseract đã sẵn sàng để quét ảnh hay chưa."""
        return self.find_tesseract_binary() is not None

    def ensure_tesseract(
        self,
        progress_cb: Callable[[str], None] | None = None,
        auto_download: bool = True,
    ) -> str:
        """Đảm bảo Tesseract khả dụng; tự động tải về nếu chưa có và cho phép `auto_download`."""
        existing = self.find_tesseract_binary()
        if existing:
            return existing

        if not auto_download:
            raise TesseractRuntimeError("Chưa cài đặt Tesseract OCR trên hệ thống hoặc thư mục runtime.")

        return self.download_and_install(progress_cb=progress_cb)

    def download_and_install(
        self,
        progress_cb: Callable[[str], None] | None = None,
    ) -> str:
        """Tải bản cài đặt Windows chính thức, xác minh SHA256 và cài đặt âm thầm vào LocalAppData."""
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        installer_path = self.runtime_dir / "tesseract_installer.exe"

        def report(msg: str) -> None:
            self.logger.info("OCR", msg)
            if progress_cb is not None:
                progress_cb(msg)

        try:
            report("Đang tải bộ cài đặt Tesseract Windows 64-bit chính thức vào thư mục LocalAppData...")
            req = urllib.request.Request(
                TESSERACT_INSTALLER_URL,
                headers={"User-Agent": "ToolAutoCodeLiveCF/2.0"},
            )

            with urllib.request.urlopen(req, timeout=30) as resp, open(installer_path, "wb") as out_f:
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
                            report(f"Đang tải Tesseract... {pct}%")

            report("Đang xác minh mã băm SHA256 của bộ cài đặt Tesseract...")
            actual_sha = compute_sha256(installer_path)
            if actual_sha != TESSERACT_INSTALLER_SHA256:
                installer_path.unlink(missing_ok=True)
                raise TesseractRuntimeError(
                    f"Sai lệch mã SHA256 bộ cài Tesseract (mong đợi {TESSERACT_INSTALLER_SHA256[:12]}..., "
                    f"thực tế {actual_sha[:12]}...)"
                )

            report("Đang tiến hành cài đặt im lặng Tesseract vào LocalAppData...")
            # Cú pháp NSIS MultiUser chuẩn: /D= phải nằm ở cuối cùng và không dùng dấu ngoặc kép
            install_cmd = [
                str(installer_path),
                "/CurrentUser",
                "/S",
                f"/D={self.runtime_dir}",
            ]

            install_env = os.environ.copy()
            install_env["__COMPAT_LAYER"] = "RunAsInvoker"

            res = subprocess.run(
                install_cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=get_windows_creationflags(),
                timeout=180,
                env=install_env,
                check=False,
            )
            if res.returncode != 0:
                raise TesseractRuntimeError(
                    f"Lệnh cài đặt NSIS Tesseract kết thúc với mã lỗi {res.returncode}: {res.stderr.decode(errors='replace')}"
                )

            # Kiểm tra và tải bổ sung eng.traineddata nếu gói cài đặt chưa có
            tessdata_dir = self.runtime_dir / "tessdata"
            tessdata_dir.mkdir(parents=True, exist_ok=True)
            eng_path = tessdata_dir / "eng.traineddata"

            if not eng_path.exists() or eng_path.stat().st_size <= MIN_TRAINEDDATA_SIZE:
                report("Đang tải dữ liệu ngôn ngữ tiếng Anh (eng.traineddata)...")
                tmp_eng = tessdata_dir / "eng.traineddata.part"
                req_eng = urllib.request.Request(
                    ENG_TRAINEDDATA_URL,
                    headers={"User-Agent": "ToolAutoCodeLiveCF/2.0"},
                )
                with urllib.request.urlopen(req_eng, timeout=30) as resp, open(tmp_eng, "wb") as out_eng:
                    shutil.copyfileobj(resp, out_eng)

                # Xác minh kích thước hoặc SHA256
                if tmp_eng.stat().st_size <= MIN_TRAINEDDATA_SIZE:
                    tmp_eng.unlink(missing_ok=True)
                    raise TesseractRuntimeError("File eng.traineddata tải về không hợp lệ (kích thước quá nhỏ).")

                actual_eng_sha = compute_sha256(tmp_eng)
                if actual_eng_sha == ENG_TRAINEDDATA_SHA256 or tmp_eng.stat().st_size > 1_000_000:
                    tmp_eng.replace(eng_path)
                else:
                    tmp_eng.unlink(missing_ok=True)
                    raise TesseractRuntimeError("Sai lệch mã SHA256 file eng.traineddata.")

            # Tìm binary tesseract.exe sau khi cài
            target_binary = self.runtime_dir / "tesseract.exe"
            if not target_binary.exists():
                found = self.find_tesseract_binary()
                if found:
                    target_binary = Path(found)
                else:
                    found_binaries = list(self.runtime_dir.glob("**/tesseract.exe"))
                    if found_binaries:
                        target_binary = found_binaries[0]
                    else:
                        raise TesseractRuntimeError("Không tìm thấy tesseract.exe trong thư mục cài đặt sau khi giải nén.")

            if not self.verify_installation(target_binary):
                raise TesseractRuntimeError("Tesseract sau khi cài đặt không vượt qua kiểm tra xác minh thực thi.")

            self.logger.success("OCR", f"Đã cài đặt sẵn sàng Tesseract OCR tại: {target_binary}")
            return str(target_binary.resolve())

        except TesseractRuntimeError:
            raise
        except Exception as exc:
            raise TesseractRuntimeError(f"Cài đặt Tesseract thất bại: {exc}") from exc
        finally:
            installer_path.unlink(missing_ok=True)
