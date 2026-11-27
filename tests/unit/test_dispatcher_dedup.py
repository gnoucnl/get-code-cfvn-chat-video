"""Kiểm thử đơn vị cho CodeDispatcher, code_queue và cơ chế chống trùng đa luồng."""

from __future__ import annotations

import concurrent.futures
from goplay_tool.core.app_state import AppState
from goplay_tool.services.codes.code_dispatcher import CodeDispatcher


def test_submit_valid_code(code_dispatcher: CodeDispatcher, app_state: AppState) -> None:
    """Tiếp nhận mã hợp lệ, thêm vào danh sách đã xử lý và hàng đợi."""
    code = "CFEWCABCDEF"
    accepted = code_dispatcher.submit_code(code, source="CHAT")
    assert accepted is True
    assert code in app_state.processed_codes
    assert app_state.code_queue.qsize() == 1
    assert app_state.chat_detected_count == 1


def test_submit_invalid_code(code_dispatcher: CodeDispatcher, app_state: AppState) -> None:
    """Từ chối mã không hợp lệ theo Pattern hiện hành."""
    accepted = code_dispatcher.submit_code("INVALID_CODE", source="CHAT")
    assert accepted is False
    assert app_state.code_queue.qsize() == 0
    assert len(app_state.processed_codes) == 0


def test_submit_duplicate_code_sequential(code_dispatcher: CodeDispatcher) -> None:
    """Từ chối nhận mã đã được xử lý trước đó trong cùng một phiên."""
    code = "CFEWCABCDEF"
    first = code_dispatcher.submit_code(code, source="CHAT")
    second = code_dispatcher.submit_code(code, source="VIDEO")
    assert first is True
    assert second is False


def test_submit_text_batch(code_dispatcher: CodeDispatcher, app_state: AppState) -> None:
    """Trích xuất và nạp nhiều mã cùng lúc từ chuỗi văn bản."""
    # Đăng ký pattern nhận cả 2 mã
    text = "Admin phát 2 mã: CFEWCAAAAAA và CFEWCAAAAAB nhanh tay lên"
    accepted = code_dispatcher.submit_text(text, source="CHAT")
    assert len(accepted) == 2
    assert "CFEWCAAAAAA" in accepted
    assert "CFEWCAAAAAB" in accepted
    assert app_state.code_queue.qsize() == 2


def test_concurrent_dedup_between_chat_and_video(
    code_dispatcher: CodeDispatcher,
    app_state: AppState,
) -> None:
    """Kiểm thử chống trùng đa luồng đồng thời cực hạn giữa Chat và Video OCR.

    Khởi chạy đồng thời 20 luồng (10 luồng Chat, 10 luồng Video OCR) cùng bắn một mã duy nhất.
    Đảm bảo:
    - Đúng 1 luồng duy nhất nhận kết quả True.
    - 19 luồng còn lại nhận False.
    - Mã chỉ được đưa vào code_queue đúng 1 lần duy nhất!
    """
    target_code = "CFEWCZZZZZZ"
    num_threads = 20
    results: list[bool] = []

    def _worker(thread_idx: int) -> bool:
        source = "CHAT" if thread_idx % 2 == 0 else "VIDEO"
        return code_dispatcher.submit_code(target_code, source=source)

    with concurrent.futures.ThreadPoolExecutor(max_workers=num_threads) as executor:
        futures = [executor.submit(_worker, i) for i in range(num_threads)]
        for f in concurrent.futures.as_completed(futures):
            results.append(f.result())

    # Đếm số luồng thành công
    success_count = sum(1 for r in results if r is True)
    assert success_count == 1, f"Kỳ vọng đúng 1 luồng nhận mã thành công, thực tế: {success_count}"

    # Kiểm tra trạng thái toàn cục
    assert target_code in app_state.processed_codes
    assert app_state.code_queue.qsize() == 1
    # Tổng số phát hiện ghi nhận đúng 1 lần
    assert (app_state.chat_detected_count + app_state.video_detected_count) == 1
