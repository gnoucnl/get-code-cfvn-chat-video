"""Quản lý nạp, lưu, xóa và phân tích tự động Regex Pattern cho GiftCode.

Bảo toàn 100% thuật toán phân tích mẫu và định dạng lưu trữ `patterns/*.json` của ứng dụng gốc.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from goplay_tool.utils.app_paths import get_asset_path, get_patterns_dir

DEFAULT_FALLBACK_PATTERN: dict[str, Any] = {
    "name": "Mặc định (CFEWC + 6 ký tự in hoa)",
    "regex": r"\bCFEWC[A-Z]{6}\b",
    "description": "chuỗi cố định 'CFEWC' + 6 ký tự (chữ in hoa)",
    "prefix": "CFEWC",
    "samples": [],
}


def load_bundled_default_pattern() -> dict[str, Any]:
    """Đọc Pattern mặc định từ `config/default_pattern.json` hoặc fallback nội bộ."""
    asset_file = get_asset_path("config/default_pattern.json")
    if asset_file.exists():
        try:
            data = json.loads(asset_file.read_text(encoding="utf-8"))
            if isinstance(data, dict) and "regex" in data:
                return dict(data)
        except Exception:
            pass
    return dict(DEFAULT_FALLBACK_PATTERN)


def analyze_samples(samples: list[str]) -> dict[str, Any]:
    """Phân tích danh sách ≥3 mã mẫu có cùng độ dài để sinh cấu trúc Regex Pattern."""
    cleaned_samples = [s.strip().upper() for s in samples if s and s.strip()]
    if not cleaned_samples:
        raise ValueError("Vui lòng thêm ít nhất 3 Code mẫu!")
    if len(cleaned_samples) < 3:
        raise ValueError("Cần ít nhất 3 Code mẫu để phân tích chính xác!")

    lengths = set(len(s) for s in cleaned_samples)
    if len(lengths) != 1:
        raise ValueError("Các Code mẫu phải có cùng độ dài!")
    sample_len = lengths.pop()

    prefix = ""
    suffix = ""

    for i in range(sample_len):
        chars = set(s[i] for s in cleaned_samples)
        if len(chars) == 1:
            prefix += chars.pop()
        else:
            break

    for i in range(sample_len - 1, len(prefix) - 1, -1):
        chars = set(s[i] for s in cleaned_samples)
        if len(chars) == 1:
            suffix = chars.pop() + suffix
        else:
            break

    variable_part_start = len(prefix)
    variable_part_end = sample_len - len(suffix)

    variable_chars: set[str] = set()
    for sample in cleaned_samples:
        variable_chars.update(sample[variable_part_start:variable_part_end])

    has_digits = any(c.isdigit() for c in variable_chars)
    has_upper = any(c.isupper() for c in variable_chars)
    has_lower = any(c.islower() for c in variable_chars)
    has_special = any(not c.isalnum() for c in variable_chars)

    char_classes: list[str] = []
    if has_digits and has_upper and not has_lower and not has_special:
        variable_pattern = "[0-9A-Z]"
        char_classes.append("số và chữ in hoa")
    elif has_upper and not has_digits and not has_lower and not has_special:
        variable_pattern = "[A-Z]"
        char_classes.append("chữ in hoa")
    elif has_digits and not has_upper and not has_lower and not has_special:
        variable_pattern = r"\d"
        char_classes.append("số")
    else:
        parts = []
        if has_digits:
            parts.append("0-9")
            char_classes.append("số")
        if has_upper:
            parts.append("A-Z")
            char_classes.append("chữ in hoa")
        if has_lower:
            parts.append("a-z")
            char_classes.append("chữ thường")
        if has_special:
            special_chars = sorted(set(c for c in variable_chars if not c.isalnum()))
            parts.append(re.escape("".join(special_chars)))
            char_classes.append("ký tự đặc biệt")
        variable_pattern = f"[{''.join(parts)}]" if parts else "[0-9A-Z]"

    variable_length = variable_part_end - variable_part_start
    if variable_length > 0:
        regex_pattern = f"\\b{re.escape(prefix)}{variable_pattern}{{{variable_length}}}{re.escape(suffix)}\\b"
    else:
        regex_pattern = f"\\b{re.escape(prefix)}{re.escape(suffix)}\\b"

    pattern_description: list[str] = []
    if prefix:
        pattern_description.append(f"chuỗi cố định '{prefix}'")
    if variable_length > 0:
        pattern_description.append(f"{variable_length} ký tự ({' hoặc '.join(char_classes)})")
    if suffix:
        pattern_description.append(f"chuỗi cố định '{suffix}'")

    return {
        "name": f"{prefix or 'Pattern'} ({variable_length} ký tự)",
        "regex": regex_pattern,
        "description": " + ".join(pattern_description),
        "prefix": prefix,
        "samples": cleaned_samples,
        "structure": {
            "prefix": prefix,
            "variable_part": {
                "pattern": variable_pattern,
                "length": variable_length,
                "allowed_chars": sorted(list(variable_chars)),
            },
            "suffix": suffix,
        },
    }


class PatternRepository:
    """Kho lưu trữ đọc/ghi các file JSON Pattern trong thư mục `patterns/`."""

    def __init__(self, patterns_dir: str | Path | None = None) -> None:
        self.patterns_dir: Path = get_patterns_dir(patterns_dir)
        self.active_pattern_file: Path = self.patterns_dir / "active_pattern.json"

    def ensure_dir(self) -> None:
        """Đảm bảo thư mục `patterns` luôn tồn tại."""
        self.patterns_dir.mkdir(parents=True, exist_ok=True)

    def load_startup_pattern(self) -> dict[str, Any]:
        """Tự động nạp Pattern đang kích hoạt từ `active_pattern.json` hoặc tạo mặc định."""
        self.ensure_dir()
        if self.active_pattern_file.exists():
            try:
                data = json.loads(self.active_pattern_file.read_text(encoding="utf-8"))
                if isinstance(data, dict) and "regex" in data:
                    re.compile(data["regex"])
                    return data
            except Exception:
                pass

        default_pattern = load_bundled_default_pattern()
        self.save_active_pattern(default_pattern)
        return default_pattern

    def save_active_pattern(self, pattern_dict: dict[str, Any]) -> bool:
        """Ghi Pattern hiện hành vào `active_pattern.json`."""
        self.ensure_dir()
        with open(self.active_pattern_file, "w", encoding="utf-8") as f:
            json.dump(pattern_dict, f, ensure_ascii=False, indent=2)
        return True

    def list_patterns(self, active_regex: str = "") -> tuple[list[dict[str, Any]], int, list[str]]:
        """Trả về `(danh_sách_patterns, active_index, danh_sách_cảnh_báo_file_lỗi)`."""
        self.ensure_dir()
        default_pat = load_bundled_default_pattern()
        patterns: list[dict[str, Any]] = [default_pat]
        active_index = 0
        warnings: list[str] = []

        for pattern_file in sorted(os.listdir(self.patterns_dir)):
            if pattern_file.endswith(".json") and pattern_file != "active_pattern.json":
                file_path = self.patterns_dir / pattern_file
                try:
                    with open(file_path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    if isinstance(data, dict) and "regex" in data:
                        re.compile(data["regex"])
                        data["file_name"] = pattern_file
                        if "name" not in data:
                            data["name"] = pattern_file.replace(".json", "")
                        patterns.append(data)
                        if data.get("regex") == active_regex:
                            active_index = len(patterns) - 1
                except Exception as exc:
                    warnings.append(f"Không thể đọc file pattern {pattern_file}: {exc}")

        return patterns, active_index, warnings

    def save_custom_pattern(self, pattern_dict: dict[str, Any], prefix: str = "") -> tuple[str, dict[str, Any]]:
        """Lưu một Pattern mới thành file `pattern_<prefix>_<timestamp>.json` và đặt làm mặc định."""
        self.ensure_dir()
        safe_prefix = prefix if prefix else "custom"
        now = datetime.now()
        timestamp = now.strftime("%Y%m%d_%H%M%S")
        pattern_file_name = f"pattern_{safe_prefix}_{timestamp}.json"

        pattern_to_save = dict(pattern_dict)
        pattern_to_save["name"] = f"{safe_prefix} ({now.strftime('%d/%m %H:%M')})"

        pattern_file_path = self.patterns_dir / pattern_file_name
        with open(pattern_file_path, "w", encoding="utf-8") as f:
            json.dump(pattern_to_save, f, ensure_ascii=False, indent=2)

        self.save_active_pattern(pattern_to_save)
        pattern_to_save["file_name"] = pattern_file_name
        return pattern_file_name, pattern_to_save

    def delete_pattern_file(self, file_name: str) -> bool:
        """Xóa một file Pattern tùy biến khỏi thư mục `patterns`."""
        file_path = self.patterns_dir / file_name
        if file_path.exists():
            file_path.unlink()
            return True
        return False
