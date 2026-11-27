"""Client gửi GiftCode trực tiếp lên API CF GoPLAY (GIỮ NGUYÊN HÀNH VI GỐC).

Không thay đổi endpoint, cookie, User-Agent hay cấu trúc JSON request của `check_giftcode`.
"""

from __future__ import annotations

import requests

from goplay_tool.core.app_state import AppState

CHECK_CODE_API_URL = "https://cf.goplay.vn/ajaxapi/GiftCode/CheckCode"
DEFAULT_FALLBACK_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


class GoPlayGiftCodeClient:
    """Thực thi gọi API kiểm tra / nhập GiftCode trực tiếp thông qua session Chrome đã đăng nhập."""

    def __init__(self, app_state: AppState) -> None:
        self.app_state = app_state

    def check_giftcode(self, code: str) -> tuple[str, int]:
        """Gửi request API trực tiếp để nhập giftcode (Giữ nguyên logic bản gốc)."""
        try:
            with self.app_state.lock:
                driver = self.app_state.driver
                user_id = self.app_state.user_id
                username = self.app_state.username
                user_agent = self.app_state.user_agent

            if not driver:
                return "Chưa đăng nhập Chrome", -1

            url = CHECK_CODE_API_URL
            cookies = {cookie["name"]: cookie["value"] for cookie in driver.get_cookies()}

            if not user_agent:
                try:
                    user_agent = driver.execute_script("return navigator.userAgent")
                except Exception:
                    user_agent = DEFAULT_FALLBACK_UA

            headers = {
                "Content-Type": "application/json; charset=UTF-8",
                "Accept": "application/json, text/javascript, */*; q=0.01",
                "X-Requested-With": "XMLHttpRequest",
                "Origin": "https://cf.goplay.vn",
                "Referer": "https://cf.goplay.vn/",
                "User-Agent": user_agent,
            }

            data = {
                "ServiceCode": "CF",
                "UserId": user_id,
                "UserName": username,
                "GiftCode": code,
                "captchaToken": "",
                "usertoken": "",
            }

            response = requests.post(url, headers=headers, cookies=cookies, json=data, timeout=10)
            if response.status_code == 200:
                result = response.json()
                return result.get("message", "Đã xử lý"), result.get("code", -1)
            return f"Lỗi kết nối: {response.status_code}", -1

        except Exception as e:
            return f"Lỗi: {str(e)}", -1
