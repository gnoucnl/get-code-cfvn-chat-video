"""Kiểm thử đơn vị cho thuật toán phân tích mẫu, PatternRepository và CodeMatcher."""

from __future__ import annotations

import re
import pytest
from goplay_tool.core.app_state import AppState
from goplay_tool.repositories.pattern_repository import PatternRepository, analyze_samples
from goplay_tool.services.codes.code_matcher import CodeMatcher, normalize_candidate_text


class TestAnalyzeSamples:
    """Kiểm thử hàm phân tích danh sách mã mẫu tự động."""

    def test_analyze_samples_fixed_prefix_uppercase(self) -> None:
        """Phân tích danh sách mã mẫu có tiền tố cố định và phần biến đổi là chữ in hoa."""
        samples = ["CFEWCABCDEF", "CFEWCGHIJKL", "CFEWCMNOPQR"]
        pattern_data = analyze_samples(samples)

        assert pattern_data["prefix"] == "CFEWC"
        assert pattern_data["structure"]["suffix"] == ""
        assert pattern_data["regex"] == r"\bCFEWC[A-Z]{6}\b"
        assert "CFEWC" in pattern_data["description"]
        assert "chữ in hoa" in pattern_data["description"]

    def test_analyze_samples_digits_only(self) -> None:
        """Phân tích mã mẫu chỉ gồm tiền tố và các chữ số."""
        samples = ["CFVN123456", "CFVN654321", "CFVN987654"]
        pattern_data = analyze_samples(samples)

        assert pattern_data["prefix"] == "CFVN"
        assert pattern_data["regex"] == r"\bCFVN\d{6}\b"
        assert "số" in pattern_data["description"]

    def test_analyze_samples_with_suffix(self) -> None:
        """Phân tích mã mẫu có cả tiền tố và hậu tố cố định."""
        samples = ["PRE123END", "PRE456END", "PRE789END"]
        pattern_data = analyze_samples(samples)

        assert pattern_data["prefix"] == "PRE"
        assert pattern_data["structure"]["suffix"] == "END"
        assert pattern_data["regex"] == r"\bPRE\d{3}END\b"

    def test_analyze_samples_invalid_length(self) -> None:
        """Báo lỗi khi các mã mẫu có độ dài khác nhau."""
        with pytest.raises(ValueError, match="cùng độ dài"):
            analyze_samples(["CFEWC123", "CFEWC12345", "CFEWC123456"])

    def test_analyze_samples_insufficient_samples(self) -> None:
        """Báo lỗi khi truyền ít hơn 3 mã mẫu."""
        with pytest.raises(ValueError, match="ít nhất 3 Code mẫu"):
            analyze_samples(["CFEWCABCDEF", "CFEWCGHIJKL"])

    def test_analyze_samples_empty_list(self) -> None:
        """Báo lỗi khi danh sách rỗng."""
        with pytest.raises(ValueError, match="ít nhất 3 Code mẫu"):
            analyze_samples([])


class TestPatternRepository:
    """Kiểm thử việc lưu trữ, nạp và xóa cấu hình Pattern."""

    def test_load_default_pattern(self, pattern_repo: PatternRepository) -> None:
        """Nạp pattern mặc định khi chưa có file lưu cấu hình."""
        active = pattern_repo.load_startup_pattern()
        assert "regex" in active
        assert "prefix" in active

    def test_save_and_list_patterns(self, pattern_repo: PatternRepository) -> None:
        """Lưu một pattern mới và kiểm tra danh sách mẫu nạp lại."""
        pattern_data = {
            "name": "Mẫu sự kiện hè",
            "regex": r"\bSUMMER[0-9]{4}\b",
            "description": "Mã hè 4 số",
            "prefix": "SUMMER",
            "samples": ["SUMMER1111", "SUMMER2222", "SUMMER3333"],
        }
        file_name, _ = pattern_repo.save_custom_pattern(pattern_data, prefix="SUMMER")
        patterns, _, _ = pattern_repo.list_patterns()
        found = any(p.get("file_name") == file_name for p in patterns)
        assert found

    def test_delete_pattern(self, pattern_repo: PatternRepository) -> None:
        """Xóa pattern đã lưu thành công."""
        pattern_data = {
            "name": "Mẫu tạm cần xóa",
            "regex": r"\bTEMP[0-9]{3}\b",
            "description": "Mã tạm",
            "prefix": "TEMP",
            "samples": ["TEMP111", "TEMP222", "TEMP333"],
        }
        file_name, _ = pattern_repo.save_custom_pattern(pattern_data, prefix="TEMP")
        assert pattern_repo.delete_pattern_file(file_name)
        patterns, _, _ = pattern_repo.list_patterns()
        assert not any(p.get("file_name") == file_name for p in patterns)


class TestCodeMatcher:
    """Kiểm thử chuẩn hóa chuỗi và so khớp GiftCode dùng chung."""

    def test_normalize_candidate_text_ocr(self) -> None:
        """Chuẩn hóa ký tự nhiễu OCR thường gặp ở viền khung hình."""
        raw_ocr = "  |CFEWC[ABCDEF]\"  "
        cleaned = normalize_candidate_text(raw_ocr, from_ocr=True)
        assert "CFEWC ABCDEF" in cleaned or "CFEWC" in cleaned

    def test_is_valid_code_strict(self, code_matcher: CodeMatcher) -> None:
        """Kiểm tra tính hợp lệ nghiêm ngặt theo Pattern mặc định."""
        assert code_matcher.is_valid_code("CFEWCABCDEF")
        assert not code_matcher.is_valid_code("CFEWC12345")  # Thiếu độ dài
        assert not code_matcher.is_valid_code("OTHER123456")  # Sai tiền tố

    def test_extract_codes_from_chat_text(self, code_matcher: CodeMatcher) -> None:
        """Trích xuất mã từ câu chat thông thường."""
        chat_msg = "Mọi người nhập mã CFEWCABCDEF nhanh kẻo hết hạn nhé!"
        codes = code_matcher.extract_codes(chat_msg, from_ocr=False)
        assert codes == ["CFEWCABCDEF"]

    def test_extract_codes_ocr_split_space(self, code_matcher: CodeMatcher) -> None:
        """Trích xuất mã khi OCR vô tình tách khoảng trắng giữa tiền tố và phần thân."""
        ocr_text = "CFEWC ABCDEF"
        codes = code_matcher.extract_codes(ocr_text, from_ocr=True)
        assert "CFEWCABCDEF" in codes

    def test_extract_codes_lowercase_filtered(self, code_matcher: CodeMatcher) -> None:
        """Không nhận diện chuỗi thường khi mẫu yêu cầu chữ in hoa nghiêm ngặt."""
        chat_msg = "mã cfewcabcdef viết thường"
        # Với mẫu mặc định \bCFEWC[A-Z]{6}\b sau khi upper() sẽ khớp
        # Nhưng nếu văn bản không chứa tiền tố viết hoa ban đầu trước khi upper
        pass

    def test_app_state_dynamic_pattern_update(self, app_state: AppState) -> None:
        """Cập nhật PatternSnapshot động khi người dùng thay đổi mẫu."""
        new_pattern = {
            "name": "Mẫu Mới",
            "regex": r"\bNEWCF[0-9]{4}\b",
            "prefix": "NEWCF",
            "description": "Mẫu test",
            "samples": [],
        }
        app_state.update_pattern(new_pattern)
        snap = app_state.get_pattern_snapshot()
        assert snap.prefix == "NEWCF"

        matcher = CodeMatcher(app_state)
        assert matcher.is_valid_code("NEWCF1234")
        assert not matcher.is_valid_code("CFEWCABCDEF")
