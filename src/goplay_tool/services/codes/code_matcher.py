"""Bộ nhận diện và chuẩn hóa chuỗi GiftCode dùng chung cho YouTube Chat và Video OCR."""

from __future__ import annotations

import re

from goplay_tool.core.app_state import AppState, PatternSnapshot

# Loại bỏ các ký tự nhiễu viền phổ biến khi OCR khung hình livestream mà không sửa sai ký tự mã thật
_OCR_NOISE_CHARS_RE = re.compile(r"[|`~^\"'“”‘’•·«»\[\]{}()<>]+")
_MULTI_SPACE_RE = re.compile(r"\s+")


def normalize_candidate_text(text: str, from_ocr: bool = False) -> str:
    """Chuẩn hóa chuỗi đầu vào trước khi khớp Regex Pattern."""
    if not text:
        return ""
    cleaned = text.upper().strip()
    if from_ocr:
        cleaned = _OCR_NOISE_CHARS_RE.sub(" ", cleaned)
        cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()
    return cleaned


class CodeMatcher:
    """So khớp văn bản với PatternSnapshot hiện hành của ứng dụng."""

    def __init__(self, app_state: AppState) -> None:
        self.app_state = app_state

    def is_valid_code(self, code: str, snapshot: PatternSnapshot | None = None) -> bool:
        """Kiểm tra một chuỗi đơn lẻ có khớp tuyệt đối với định dạng GiftCode hiện tại hay không."""
        if not code:
            return False
        snap = snapshot or self.app_state.get_pattern_snapshot()
        normalized = code.strip().upper()
        return bool(snap.strict_regex.match(normalized))

    def extract_codes(
        self,
        text: str,
        from_ocr: bool = False,
        snapshot: PatternSnapshot | None = None,
    ) -> list[str]:
        """Trích xuất danh sách các GiftCode hợp lệ, duy nhất theo thứ tự xuất hiện."""
        cleaned = normalize_candidate_text(text, from_ocr=from_ocr)
        if not cleaned:
            return []

        snap = snapshot or self.app_state.get_pattern_snapshot()
        prefix = snap.prefix.upper() if snap.prefix else ""

        results: list[str] = []
        seen: set[str] = set()

        # 1. Tìm kiếm trực tiếp trên văn bản đã chuẩn hóa
        if not prefix or prefix in cleaned:
            for match in snap.compiled_regex.findall(cleaned):
                code = match.strip().upper() if isinstance(match, str) else ""
                if code and code not in seen and snap.strict_regex.match(code):
                    seen.add(code)
                    results.append(code)

        # 2. Với kết quả OCR bị tách khoảng trắng giữa chừng (ví dụ 'CFEWC ABCDEF'),
        # thử nối liền các từ cùng dòng nếu chứa prefix nhưng chưa bắt được ở bước 1
        if from_ocr and not results:
            compact = cleaned.replace(" ", "")
            if (not prefix or prefix in compact) and snap.strict_regex.match(compact):
                results.append(compact)
            elif prefix and prefix in compact:
                for match in snap.compiled_regex.findall(compact):
                    code = match.strip().upper() if isinstance(match, str) else ""
                    if code and code not in seen and snap.strict_regex.match(code):
                        seen.add(code)
                        results.append(code)

        return results
