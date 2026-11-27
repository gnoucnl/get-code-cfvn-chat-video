"""Cấu hình chung và các fixture cho bộ kiểm thử pytest của dự án Goplay Tool.

Đảm bảo môi trường kiểm thử cô lập hoàn toàn:
- Tự động bổ sung thư mục `src` vào `sys.path`.
- Chuyển hướng `GOPLAY_TOOL_APPDATA` vào thư mục tạm `tmp_path` để không ảnh hưởng dữ liệu thật.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Generator

import pytest

# Bổ sung `src` vào sys.path để mọi module có thể import trực tiếp
_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from goplay_tool.core.app_state import AppState
from goplay_tool.core.config import ScannerConfig
from goplay_tool.core.event_bus import EventBus
from goplay_tool.repositories.pattern_repository import (
    PatternRepository,
    load_bundled_default_pattern,
)
from goplay_tool.services.codes.code_dispatcher import CodeDispatcher
from goplay_tool.services.codes.code_matcher import CodeMatcher
from goplay_tool.services.goplay.giftcode_client import GoPlayGiftCodeClient
from goplay_tool.utils.logger import CategorizedLogger


@pytest.fixture(autouse=True)
def isolate_appdata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Path, None, None]:
    """Tự động cô lập đường dẫn dữ liệu ứng dụng sang thư mục tạm thời."""
    appdata_dir = tmp_path / "appdata"
    appdata_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("GOPLAY_TOOL_APPDATA", str(appdata_dir))
    yield appdata_dir


@pytest.fixture
def app_state() -> AppState:
    """Fixture tạo phiên bản AppState mới cho mỗi ca kiểm thử."""
    return AppState(initial_pattern=load_bundled_default_pattern())


@pytest.fixture
def event_bus() -> EventBus:
    """Fixture tạo phiên bản EventBus cô lập."""
    return EventBus()


@pytest.fixture
def test_logger(tmp_path: Path) -> CategorizedLogger:
    """Fixture tạo logger ghi ra thư mục tạm."""
    log_dir = tmp_path / "test_logs"
    return CategorizedLogger(log_dir=log_dir)


@pytest.fixture
def pattern_repo(tmp_path: Path) -> PatternRepository:
    """Fixture tạo PatternRepository trỏ tới thư mục tạm."""
    pat_dir = tmp_path / "patterns"
    pat_dir.mkdir(parents=True, exist_ok=True)
    return PatternRepository(patterns_dir=pat_dir)


@pytest.fixture
def code_matcher(app_state: AppState) -> CodeMatcher:
    """Fixture tạo CodeMatcher gắn với AppState."""
    return CodeMatcher(app_state=app_state)


@pytest.fixture
def giftcode_client(app_state: AppState) -> GoPlayGiftCodeClient:
    """Fixture tạo GoPlayGiftCodeClient."""
    return GoPlayGiftCodeClient(app_state=app_state)


@pytest.fixture
def code_dispatcher(
    app_state: AppState,
    code_matcher: CodeMatcher,
    giftcode_client: GoPlayGiftCodeClient,
    event_bus: EventBus,
    test_logger: CategorizedLogger,
) -> CodeDispatcher:
    """Fixture tạo CodeDispatcher hoàn chỉnh."""
    return CodeDispatcher(
        app_state=app_state,
        code_matcher=code_matcher,
        giftcode_client=giftcode_client,
        event_bus=event_bus,
        logger=test_logger,
    )
