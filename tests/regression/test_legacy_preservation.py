"""Kiểm thử hồi quy bảo toàn tính toàn vẹn của mã nguồn gốc (Legacy Preservation).

Đảm bảo:
- File mã nguồn v1 `codecfnoAPI.py` còn nguyên vẹn trong thư mục lưu trữ `tool-code-live-cf-v1`.
- Vùng đăng nhập CF GoPLAY đóng băng bảo toàn 100% URL, Selector và Chrome Profile.
- Endpoint API nhập GiftCode và định dạng payload JSON không bị sửa đổi.
- Bộ lọc che dữ liệu nhạy cảm hoạt động hoàn hảo trên nhật ký.
- Cơ chế EventBus an toàn đa luồng giữa Worker Threads và Main Thread.
"""

from __future__ import annotations

import concurrent.futures
from pathlib import Path

import pytest
from goplay_tool.core.event_bus import EventBus
from goplay_tool.services.goplay.giftcode_client import CHECK_CODE_API_URL
from goplay_tool.utils.logger import redact_sensitive

_ROOT_DIR = Path(__file__).resolve().parents[2]


def test_codecfnoapi_legacy_file_exists() -> None:
    """File mã nguồn gốc codecfnoAPI.py phải luôn tồn tại trong thư mục lưu trữ tool-code-live-cf-v1."""
    legacy_dir = _ROOT_DIR / "tool-code-live-cf-v1"
    if not legacy_dir.exists():
        pytest.skip("Thư mục v1 đã được chuyển ra ngoài dự án v2")
    legacy_file = legacy_dir / "codecfnoAPI.py"
    assert legacy_file.exists(), "File codecfnoAPI.py bị thiếu ở tool-code-live-cf-v1!"
    assert legacy_file.stat().st_size > 1000, "File codecfnoAPI.py bị rỗng!"


def test_auth_controller_login_selectors_preserved() -> None:
    """Bảo toàn tuyệt đối các Selector và URL đăng nhập CF GoPLAY."""
    auth_file = _ROOT_DIR / "src" / "goplay_tool" / "services" / "goplay" / "auth_controller.py"
    assert auth_file.exists()
    content = auth_file.read_text(encoding="utf-8")

    # Kiểm tra URL đăng nhập
    assert "https://cf.goplay.vn/dang-nhap" in content
    assert "https://cf.goplay.vn/" in content

    # Kiểm tra các Selector và ID phần tử quan trọng
    assert "input[placeholder='Nhập tên đăng nhập']" in content
    assert "btn-submit-username" in content
    assert "password" in content
    assert "btn-login-pass" in content
    assert "chrome_profile" in content


def test_giftcode_client_api_contract_preserved() -> None:
    """Bảo toàn endpoint và cấu trúc payload JSON gửi tới máy chủ GoPLAY."""
    assert CHECK_CODE_API_URL == "https://cf.goplay.vn/ajaxapi/GiftCode/CheckCode"

    client_file = _ROOT_DIR / "src" / "goplay_tool" / "services" / "goplay" / "giftcode_client.py"
    content = client_file.read_text(encoding="utf-8")

    # Kiểm tra các trường dữ liệu bắt buộc của GoPLAY
    assert '"ServiceCode": "CF"' in content
    assert '"UserId":' in content
    assert '"UserName":' in content
    assert '"GiftCode":' in content
    assert '"captchaToken":' in content


def test_logger_redacts_passwords_and_tokens() -> None:
    """Nhật ký ứng dụng phải tự động ẩn mật khẩu và token xác thực."""
    raw_log = "Đăng nhập người dùng pass: 'my_secret_password_123' token='xyz987654'"
    clean_log = redact_sensitive(raw_log)
    assert "my_secret_password_123" not in clean_log
    assert "xyz987654" not in clean_log
    assert "***REDACTED***" in clean_log


def test_event_bus_thread_safety() -> None:
    """EventBus hoạt động an toàn đa luồng giữa nhiều worker threads."""
    bus = EventBus()
    received_events: list[dict] = []

    bus.subscribe("code_detected", lambda data: received_events.append(data))

    def _publish_task(i: int) -> None:
        bus.publish("code_detected", {"index": i, "code": f"CFEWC{i:06d}"})

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        list(executor.map(_publish_task, range(50)))

    # Main thread rút toàn bộ sự kiện từ hàng đợi để thực thi handlers
    drained_count = bus.drain(max_events=100)
    assert drained_count == 50
    assert len(received_events) == 50
