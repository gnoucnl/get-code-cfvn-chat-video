"""Bộ điều khiển đăng nhập CF GoPLAY (VÙNG CODE ĐÓNG BĂNG - FROZEN LOGIN LOGIC).

QUAN TRỌNG:
- Giữ nguyên 100% URL, Selector, ID trường nhập, nút bấm, quy trình lấy User ID,
  Cookie, User-Agent và quản lý Chrome Profile từ `codecfnoAPI.py`.
- Tuyệt đối không ghi mật khẩu hoặc cookie ra nhật ký.
"""

from __future__ import annotations

import os
import re
import threading
import time
from typing import Callable

import undetected_chromedriver as uc
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from goplay_tool.core.app_state import AppState
from goplay_tool.utils.logger import CategorizedLogger, app_logger


def get_chrome_version() -> int | None:
    """Tự động lấy version chính của Chrome trên Windows từ Registry (Giữ nguyên bản gốc)."""
    try:
        import winreg

        for root in [winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE]:
            try:
                key = winreg.OpenKey(root, r"Software\Google\Chrome\BLBeacon")
                version, _ = winreg.QueryValueEx(key, "version")
                return int(version.split(".")[0])
            except Exception:
                continue
    except Exception:
        pass
    return None


class GoPlayAuthController:
    """Thực thi quy trình đăng nhập CF GoPLAY và quản lý phiên trình duyệt Chrome."""

    def __init__(
        self,
        app_state: AppState,
        patterns_dir: str,
        logger: CategorizedLogger | None = None,
        on_login_success_cb: Callable[[str, str], None] | None = None,
    ) -> None:
        self.app_state = app_state
        self.patterns_dir = patterns_dir
        self.logger = logger or app_logger
        self.on_login_success_cb = on_login_success_cb

    def auto_solve_cloudflare(self, driver: uc.Chrome) -> None:
        """Giữ nguyên hàm xử lý iFrame trên trang đăng nhập từ mã nguồn gốc."""
        try:
            iframes = driver.find_elements(
                By.CSS_SELECTOR,
                "iframe[src*='challenges.cloudflare.com'], iframe[src*='turnstile'], iframe[title*='Cloudflare']",
            )
            for iframe in iframes:
                try:
                    driver.switch_to.frame(iframe)
                    targets = driver.find_elements(
                        By.CSS_SELECTOR,
                        "input[type='checkbox'], .ctp-checkbox-label, #challenge-stage, span.mark",
                    )
                    for target in targets:
                        if target.is_displayed():
                            self.logger.warning(
                                "GOPLAY",
                                "🛡️ Phát hiện Cloudflare Captcha, đang tự động tick xác minh...",
                            )
                            time.sleep(0.5)
                            try:
                                target.click()
                            except Exception:
                                driver.execute_script("arguments[0].click();", target)
                            self.logger.success("GOPLAY", "✅ Đã tự động vượt Cloudflare Captcha!")
                            time.sleep(1)
                            break
                except Exception:
                    pass
                finally:
                    driver.switch_to.default_content()
        except Exception:
            try:
                driver.switch_to.default_content()
            except Exception:
                pass

    def start_login_async(self, account_id: str, password: str) -> threading.Thread:
        """Khởi chạy luồng đăng nhập bất đồng bộ."""
        worker = threading.Thread(
            target=self._login_worker,
            args=(account_id, password),
            daemon=True,
            name="GoPlayLoginThread",
        )
        worker.start()
        return worker

    def _login_worker(self, id: str, password: str) -> None:
        """Logic đăng nhập CF GoPLAY giữ nguyên tuyệt đối từ `codecfnoAPI.py`."""
        try:
            self.logger.info("GOPLAY", "Đang khởi động Chrome (Lưu Profile Trust Score)...")

            chrome_options = uc.ChromeOptions()
            chrome_options.add_argument("--start-maximized")
            chrome_options.page_load_strategy = "eager"

            profile_dir = os.path.abspath(os.path.join(self.patterns_dir, "chrome_profile"))
            if not os.path.exists(profile_dir):
                os.makedirs(profile_dir)
            chrome_options.add_argument(f"--user-data-dir={profile_dir}")

            chrome_version = get_chrome_version()
            if chrome_version:
                driver = uc.Chrome(
                    options=chrome_options,
                    version_main=chrome_version,
                    user_data_dir=profile_dir,
                )
            else:
                driver = uc.Chrome(options=chrome_options, user_data_dir=profile_dir)

            driver.set_page_load_timeout(15)

            try:
                driver.get("https://cf.goplay.vn/dang-nhap")
            except Exception:
                driver.execute_script("window.stop();")

            self.logger.info("GOPLAY", "Đã mở trang đăng nhập CF GoPLAY, chờ tải trang...")
            wait = WebDriverWait(driver, 15)

            self.auto_solve_cloudflare(driver)

            username_field = wait.until(
                EC.presence_of_element_located((By.CSS_SELECTOR, "input[placeholder='Nhập tên đăng nhập']"))
            )
            username_field.clear()
            username_field.send_keys(id)

            continue_btn = wait.until(EC.element_to_be_clickable((By.ID, "btn-submit-username")))
            continue_btn.click()

            time.sleep(1)
            self.auto_solve_cloudflare(driver)

            password_field = wait.until(EC.presence_of_element_located((By.ID, "password")))
            password_field.clear()
            password_field.send_keys(password)

            login_button = wait.until(EC.element_to_be_clickable((By.ID, "btn-login-pass")))
            login_button.click()

            self.logger.info("GOPLAY", "Đang xử lý đăng nhập...")
            time.sleep(2)

            self.auto_solve_cloudflare(driver)
            time.sleep(3)

            self.logger.info("GOPLAY", "Đang chuyển hướng về trang chủ https://cf.goplay.vn/ ...")
            try:
                driver.get("https://cf.goplay.vn/")
            except Exception:
                driver.execute_script("window.stop();")
            time.sleep(2)

            wait = WebDriverWait(driver, 15)
            self.logger.info("GOPLAY", "Đang lấy thông tin tài khoản...")

            try:
                header_text = ""
                try:
                    header_info = wait.until(
                        EC.presence_of_element_located(
                            (By.CSS_SELECTOR, ".header_info-title, .header_info, .user-info, .account-info")
                        )
                    )
                    header_text = header_info.text
                except Exception:
                    header_text = driver.page_source

                id_match = re.search(r"ID:\s*(\d+)", header_text, re.IGNORECASE)
                if id_match:
                    user_id = id_match.group(1)
                    try:
                        user_agent = driver.execute_script("return navigator.userAgent")
                    except Exception:
                        user_agent = None

                    with self.app_state.lock:
                        self.app_state.user_id = user_id
                        self.app_state.username = id
                        self.app_state.user_agent = user_agent
                        self.app_state.driver = driver

                    if self.on_login_success_cb is not None:
                        self.on_login_success_cb(user_id, id)

                    self.logger.success("GOPLAY", f"🎉 Đăng nhập thành công! User ID: {user_id}")
                    self.logger.info("GOPLAY", "Thu nhỏ cửa sổ trình duyệt...")
                    try:
                        driver.minimize_window()
                    except Exception:
                        pass
                else:
                    raise Exception("Không thể lấy được ID người dùng từ trang chủ")

            except Exception as e:
                raise Exception(f"Lỗi khi lấy thông tin người dùng: {str(e)}")

        except Exception as e:
            self.logger.error("GOPLAY", f"Lỗi khi đăng nhập: {str(e)}")
            if "driver" in locals():
                try:
                    driver.quit()
                except Exception:
                    pass

    def close(self) -> None:
        """Đóng trình duyệt Chrome an toàn khi thoát ứng dụng."""
        with self.app_state.lock:
            driver = self.app_state.driver
            self.app_state.driver = None
        if driver is not None:
            try:
                driver.quit()
            except Exception:
                pass
