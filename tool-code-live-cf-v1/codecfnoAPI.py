import re
import os
import time
import threading
import queue
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox
import pyperclip
import pytchat
import requests
import json
from datetime import datetime
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
import undetected_chromedriver as uc

PATTERNS_DIR = 'patterns'
ACTIVE_PATTERN_FILE = os.path.join(PATTERNS_DIR, 'active_pattern.json')

DEFAULT_FALLBACK_PATTERN = {
    'name': 'Mặc định (CFEWC + 6 ký tự in hoa)',
    'regex': r'\bCFEWC[A-Z]{6}\b',
    'description': "chuỗi cố định 'CFEWC' + 6 ký tự (chữ in hoa)",
    'prefix': 'CFEWC',
    'samples': []
}

def get_chrome_version():
    """Tự động lấy version chính của Chrome trên Windows từ Registry"""
    try:
        import winreg
        for root in [winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE]:
            try:
                key = winreg.OpenKey(root, r"Software\Google\Chrome\BLBeacon")
                version, _ = winreg.QueryValueEx(key, "version")
                return int(version.split('.')[0])
            except Exception:
                continue
    except Exception:
        pass
    return None

class YouTubeGiftCodeTracker:
    def __init__(self, root):
        self.root = root
        self.root.title("⚡ Tool Auto Code Live CF - GoPLAY (No API)")
        self.root.geometry("860x640")  # Kích thước nhỏ gọn lý tưởng để treo cạnh tab web
        self.root.minsize(680, 500)   # Hỗ trợ thu nhỏ tối đa không bị vỡ layout
        
        # Chat và Code handling
        self.chat = None
        self.chat_thread = None
        self.running = False
        
        # Tự động nạp Pattern đã lưu gần nhất (hoặc mặc định)
        self.patterns = []
        self.current_pattern = self.load_startup_pattern()
        self.pattern_regex = re.compile(self.current_pattern['regex'])
        self.current_prefix = self.current_pattern.get('prefix', '')
        
        # Tracking sets & queues
        self.processed_codes = set()      # Codes đã xử lý
        self.processing_codes = set()     # Codes đang xử lý
        self.chat_queue = queue.Queue()
        self.code_queue = queue.Queue()
        
        # Nhập code
        self.input_running = False
        self.user_id = None
        self.username = None
        self.driver = None
        self.input_thread = None
        
        # Thiết lập giao diện hiện đại
        self.setup_gui()
        
        # Nạp danh sách patterns
        self.load_patterns()
        self.set_active_pattern(self.current_pattern, save_as_default=False, log=False)
        
        self.root.after(200, lambda: self.log_message(
            f"🚀 Tự động nạp Pattern khởi động: {self.current_pattern.get('name', 'Pattern')} (Regex: {self.current_pattern['regex']})", 
            "success"
        ))

    def load_startup_pattern(self):
        """Tự động nạp pattern đang được lưu làm active từ file active_pattern.json"""
        if not os.path.exists(PATTERNS_DIR):
            try:
                os.makedirs(PATTERNS_DIR)
            except Exception:
                pass
                
        if os.path.exists(ACTIVE_PATTERN_FILE):
            try:
                with open(ACTIVE_PATTERN_FILE, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    if 'regex' in data:
                        return data
            except Exception:
                pass
                
        default_pattern = dict(DEFAULT_FALLBACK_PATTERN)
        self.save_active_pattern_file(default_pattern)
        return default_pattern

    def save_active_pattern_file(self, pattern_dict):
        """Lưu pattern vào file active_pattern.json"""
        try:
            if not os.path.exists(PATTERNS_DIR):
                os.makedirs(PATTERNS_DIR)
            with open(ACTIVE_PATTERN_FILE, 'w', encoding='utf-8') as f:
                json.dump(pattern_dict, f, ensure_ascii=False, indent=2)
            return True
        except Exception as e:
            if hasattr(self, 'log_text'):
                self.log_message(f"⚠️ Không thể lưu active_pattern.json: {str(e)}", "warning")
            return False

    def setup_gui(self):
        style = ttk.Style()
        try:
            style.theme_use('clam')
        except Exception:
            pass

        # Bảng màu Dark Mode hiện đại (Catppuccin Macchiato)
        bg_main = '#1e1e2e'
        bg_card = '#24273a'
        bg_card_border = '#363a4f'
        fg_white = '#cad3f5'
        accent_purple = '#c6a0f6'
        accent_blue = '#8aadf4'
        accent_green = '#a6da95'
        accent_red = '#ed8796'
        accent_yellow = '#eed49f'

        self.root.configure(bg=bg_main)

        style.configure('.', background=bg_main, foreground=fg_white, font=("Segoe UI", 9))
        style.configure('TFrame', background=bg_main)
        
        style.configure('TLabelframe', background=bg_card, foreground=accent_purple, 
                        bordercolor=bg_card_border, lightcolor=bg_card_border, 
                        darkcolor=bg_card_border, relief='solid', borderwidth=1)
        style.configure('TLabelframe.Label', background=bg_card, foreground=accent_purple, 
                        font=("Segoe UI", 9, "bold"))
        
        style.configure('TLabel', background=bg_card, foreground=fg_white, font=("Segoe UI", 9))
        style.configure('Header.TLabel', background=bg_main, foreground=accent_purple, font=("Segoe UI", 13, "bold"))
        style.configure('SubHeader.TLabel', background=bg_main, foreground=accent_green, font=("Segoe UI", 8, "bold"))
        
        style.configure('TEntry', fieldbackground='#181926', foreground=fg_white, bordercolor='#494d64', insertcolor=fg_white)
        style.configure('TCombobox', fieldbackground='#181926', background='#363a4f', foreground=fg_white, arrowcolor=fg_white)
        
        # Nút bấm gọn gàng linh hoạt
        style.configure('Primary.TButton', background='#8aadf4', foreground='#181926', font=("Segoe UI", 8, "bold"), padding=(4, 2))
        style.map('Primary.TButton', background=[('active', '#b7bdf8'), ('disabled', '#363a4f')], foreground=[('disabled', '#5b6078')])
        
        style.configure('Success.TButton', background='#a6da95', foreground='#181926', font=("Segoe UI", 8, "bold"), padding=(4, 2))
        style.map('Success.TButton', background=[('active', '#8bd5ca'), ('disabled', '#363a4f')], foreground=[('disabled', '#5b6078')])
        
        style.configure('Danger.TButton', background='#ed8796', foreground='#181926', font=("Segoe UI", 8, "bold"), padding=(4, 2))
        style.map('Danger.TButton', background=[('active', '#f5bde6'), ('disabled', '#363a4f')], foreground=[('disabled', '#5b6078')])
        
        style.configure('TButton', background='#363a4f', foreground=fg_white, font=("Segoe UI", 8), padding=(4, 2))
        style.map('TButton', background=[('active', '#494d64'), ('disabled', '#24273a')], foreground=[('disabled', '#5b6078')])

        # Container chính
        main_container = ttk.Frame(self.root, padding="8")
        main_container.grid(row=0, column=0, sticky="nsew")

        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)

        main_container.columnconfigure(0, weight=1)
        main_container.rowconfigure(0, weight=0) # Header
        main_container.rowconfigure(1, weight=7) # Main grid (ƯU TIÊN DIỆN TÍCH CHO CHỨC NĂNG)
        main_container.rowconfigure(2, weight=2) # Nhật ký nhỏ gọn bên dưới

        # --- Header Frame ---
        header_frame = ttk.Frame(main_container)
        header_frame.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        header_frame.columnconfigure(0, weight=1)

        title_lbl = ttk.Label(header_frame, text="⚡ TOOL AUTO CODE LIVE CF", style="Header.TLabel")
        title_lbl.grid(row=0, column=0, sticky="w")

        self.account_status_var = tk.StringVar(value="🔴 Chưa đăng nhập")
        status_bar = ttk.Label(header_frame, textvariable=self.account_status_var, style="SubHeader.TLabel")
        status_bar.grid(row=0, column=1, sticky="e")

        # --- Middle Grid (Chia 2 Cột Đều Nhau Co Giãn) ---
        middle_grid = ttk.Frame(main_container)
        middle_grid.grid(row=1, column=0, sticky="nsew", pady=(0, 4))
        middle_grid.columnconfigure(0, weight=1) # Cột trái (Đăng nhập & Pattern)
        middle_grid.columnconfigure(1, weight=1) # Cột phải (Code & Live API)
        middle_grid.rowconfigure(0, weight=1)

        # ---------------- CỘT TRÁI ----------------
        left_col = ttk.Frame(middle_grid)
        left_col.grid(row=0, column=0, sticky="nsew", padx=(0, 3))
        left_col.columnconfigure(0, weight=1)
        left_col.rowconfigure(1, weight=1)

        # 1. Khung Đăng Nhập & Live YouTube
        login_frame = ttk.LabelFrame(left_col, text="🔐 Đăng Nhập & YouTube Live", padding="6")
        login_frame.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        login_frame.columnconfigure(1, weight=1)

        ttk.Label(login_frame, text="ID:").grid(row=0, column=0, sticky="w", pady=1)
        self.id_var = tk.StringVar()
        ttk.Entry(login_frame, textvariable=self.id_var).grid(row=0, column=1, sticky="ew", padx=(4, 0), pady=1)

        ttk.Label(login_frame, text="Pass:").grid(row=1, column=0, sticky="w", pady=1)
        self.password_var = tk.StringVar()
        ttk.Entry(login_frame, textvariable=self.password_var, show="*").grid(row=1, column=1, sticky="ew", padx=(4, 0), pady=1)

        ttk.Label(login_frame, text="URL Live:").grid(row=2, column=0, sticky="w", pady=1)
        self.url_var = tk.StringVar()
        ttk.Entry(login_frame, textvariable=self.url_var).grid(row=2, column=1, sticky="ew", padx=(4, 0), pady=1)

        # Nút điều khiển hàng 1
        btn_frame = ttk.Frame(login_frame)
        btn_frame.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        btn_frame.columnconfigure(0, weight=1)
        btn_frame.columnconfigure(1, weight=1)
        btn_frame.columnconfigure(2, weight=1)

        ttk.Button(btn_frame, text="🔑 Login", style="Primary.TButton", command=self.login).grid(row=0, column=0, sticky="ew", padx=1)
        self.start_btn = ttk.Button(btn_frame, text="▶️ Live", style="Success.TButton", command=self.start_tracker)
        self.start_btn.grid(row=0, column=1, sticky="ew", padx=1)
        self.stop_btn = ttk.Button(btn_frame, text="⏹️ Dừng", style="Danger.TButton", command=self.stop_tracker, state=tk.DISABLED)
        self.stop_btn.grid(row=0, column=2, sticky="ew", padx=1)

        # 2. Khung Quản Lý Pattern (Được thiết kế lại nút bấm chống tràn)
        pattern_frame = ttk.LabelFrame(left_col, text="📝 Pattern Code Quét", padding="6")
        pattern_frame.grid(row=1, column=0, sticky="nsew", pady=(0, 0))
        pattern_frame.columnconfigure(0, weight=1)

        ttk.Label(pattern_frame, text="📂 Chọn Pattern lưu sẵn:").pack(anchor="w", pady=(0, 1))
        self.pattern_combo = ttk.Combobox(pattern_frame, state="readonly", font=("Segoe UI", 8))
        self.pattern_combo.pack(fill="x", pady=(0, 3))
        self.pattern_combo.bind("<<ComboboxSelected>>", self.on_pattern_selected)

        # Hàng nút pattern 1: Nạp | Tải lại | Xóa
        pat_btn_row = ttk.Frame(pattern_frame)
        pat_btn_row.pack(fill="x", pady=(0, 3))
        ttk.Button(pat_btn_row, text="⚡ Nạp", command=self.apply_and_set_default_pattern).pack(side="left", fill="x", expand=True, padx=1)
        ttk.Button(pat_btn_row, text="🔄 Tải lại", command=self.load_patterns).pack(side="left", fill="x", expand=True, padx=1)
        ttk.Button(pat_btn_row, text="🗑️ Xóa", command=self.delete_saved_pattern).pack(side="left", fill="x", expand=True, padx=1)

        ttk.Label(pattern_frame, text="Mã mẫu (≥3 mã):", font=("Segoe UI", 8, "italic")).pack(anchor="w", pady=(2, 1))
        sample_input_frame = ttk.Frame(pattern_frame)
        sample_input_frame.pack(fill="x", pady=(0, 3))
        self.pattern_var = tk.StringVar()
        ttk.Entry(sample_input_frame, textvariable=self.pattern_var).pack(side="left", fill="x", expand=True, padx=(0, 2))
        ttk.Button(sample_input_frame, text="➕ Thêm", command=self.add_sample).pack(side="right")

        sample_list_frame = ttk.Frame(pattern_frame)
        sample_list_frame.pack(fill="both", expand=True, pady=(0, 3))
        self.samples_listbox = tk.Listbox(sample_list_frame, height=2, bg='#181926', fg=fg_white, 
                                          selectbackground='#494d64', selectforeground=fg_white, 
                                          bd=0, highlightthickness=1, highlightbackground='#363a4f',
                                          font=("Consolas", 8))
        self.samples_listbox.pack(side="left", fill="both", expand=True)
        samp_scroll = ttk.Scrollbar(sample_list_frame, orient="vertical", command=self.samples_listbox.yview)
        samp_scroll.pack(side="right", fill="y")
        self.samples_listbox.config(yscrollcommand=samp_scroll.set)

        # Hàng nút pattern 2: Xóa mẫu | Phân tích | Lưu
        pat_action_row = ttk.Frame(pattern_frame)
        pat_action_row.pack(fill="x", pady=(1, 0))
        ttk.Button(pat_action_row, text="❌ Xóa mẫu", command=self.remove_sample).pack(side="left", fill="x", expand=True, padx=1)
        ttk.Button(pat_action_row, text="🔍 Phân tích", style="Primary.TButton", command=self.analyze_pattern).pack(side="left", fill="x", expand=True, padx=1)
        ttk.Button(pat_action_row, text="💾 Lưu", style="Success.TButton", command=self.save_pattern).pack(side="left", fill="x", expand=True, padx=1)

        self.pattern_result_var = tk.StringVar(value="Đang tải Pattern...")
        ttk.Label(pattern_frame, textvariable=self.pattern_result_var, font=("Segoe UI", 8, "bold"), foreground=accent_yellow, wraplength=320).pack(anchor="w", pady=(2, 0))


        # ---------------- CỘT PHẢI ----------------
        right_col = ttk.Frame(middle_grid)
        right_col.grid(row=0, column=1, sticky="nsew", padx=(3, 0))
        right_col.columnconfigure(0, weight=1)
        right_col.rowconfigure(1, weight=1)

        # 1. Khung Nhập Code & Điều Khiển
        code_mgmt_frame = ttk.LabelFrame(right_col, text="🎯 Nhập Code & Auto API", padding="6")
        code_mgmt_frame.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        code_mgmt_frame.columnconfigure(1, weight=1)

        ttk.Label(code_mgmt_frame, text="Mã thủ công:").grid(row=0, column=0, sticky="w", padx=(0, 2))
        self.manual_code_var = tk.StringVar()
        ttk.Entry(code_mgmt_frame, textvariable=self.manual_code_var).grid(row=0, column=1, sticky="ew", padx=2)
        ttk.Button(code_mgmt_frame, text="⚡ Nhập", style="Primary.TButton", command=self.add_manual_code).grid(row=0, column=2, padx=1)

        input_ctrl_frame = ttk.Frame(code_mgmt_frame)
        input_ctrl_frame.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(4, 0))
        self.start_input_btn = ttk.Button(input_ctrl_frame, text="▶️ Auto Nhập", style="Success.TButton", command=self.start_input_codes)
        self.start_input_btn.pack(side="left", fill="x", expand=True, padx=1)
        self.stop_input_btn = ttk.Button(input_ctrl_frame, text="⏹️ Dừng", style="Danger.TButton", command=self.stop_input_codes, state=tk.DISABLED)
        self.stop_input_btn.pack(side="left", fill="x", expand=True, padx=1)
        ttk.Button(input_ctrl_frame, text="🧹 Xóa danh sách", command=self.clear_all_codes).pack(side="left", fill="x", expand=True, padx=1)

        # 2. Hai Danh Sách Code Song Song
        lists_frame = ttk.Frame(right_col)
        lists_frame.grid(row=1, column=0, sticky="nsew")
        lists_frame.columnconfigure(0, weight=1)
        lists_frame.columnconfigure(1, weight=1)
        lists_frame.rowconfigure(0, weight=1)

        # Danh sách 1: Code Phát Hiện
        codes_box_frame = ttk.LabelFrame(lists_frame, text="🔍 Code Phát Hiện", padding="4")
        codes_box_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 2))
        codes_box_frame.columnconfigure(0, weight=1)
        codes_box_frame.rowconfigure(0, weight=1)

        self.codes_listbox = tk.Listbox(codes_box_frame, bg='#181926', fg=fg_white,
                                       selectbackground='#494d64', selectforeground=fg_white,
                                       bd=0, highlightthickness=1, highlightbackground='#363a4f',
                                       font=("Consolas", 9, "bold"))
        self.codes_listbox.grid(row=0, column=0, sticky="nsew")
        codes_scroll = ttk.Scrollbar(codes_box_frame, orient="vertical", command=self.codes_listbox.yview)
        codes_scroll.grid(row=0, column=1, sticky="ns")
        self.codes_listbox.config(yscrollcommand=codes_scroll.set)

        # Danh sách 2: Kết Quả Nhập API
        results_box_frame = ttk.LabelFrame(lists_frame, text="🎲 Kết Quả API", padding="4")
        results_box_frame.grid(row=0, column=1, sticky="nsew", padx=(2, 0))
        results_box_frame.columnconfigure(0, weight=1)
        results_box_frame.rowconfigure(0, weight=1)

        self.results_listbox = tk.Listbox(results_box_frame, bg='#181926', fg=accent_green,
                                         selectbackground='#494d64', selectforeground=fg_white,
                                         bd=0, highlightthickness=1, highlightbackground='#363a4f',
                                         font=("Consolas", 8))
        self.results_listbox.grid(row=0, column=0, sticky="nsew")
        res_scroll = ttk.Scrollbar(results_box_frame, orient="vertical", command=self.results_listbox.yview)
        res_scroll.grid(row=0, column=1, sticky="ns")
        self.results_listbox.config(yscrollcommand=res_scroll.set)

        # Thanh Thống Kê Dưới Cột Phải
        stats_frame = ttk.Frame(right_col)
        stats_frame.grid(row=2, column=0, sticky="ew", pady=(2, 0))
        stats_frame.columnconfigure(0, weight=1)

        self.status_var = tk.StringVar(value="🔴 Chưa chạy")
        self.total_var = tk.StringVar(value="0")
        self.success_var = tk.StringVar(value="0")
        self.copied_var = self.success_var

        ttk.Label(stats_frame, textvariable=self.status_var, font=("Segoe UI", 8, "bold"), foreground=accent_yellow).grid(row=0, column=0, sticky="w")
        
        stat_text_frame = ttk.Frame(stats_frame)
        stat_text_frame.grid(row=0, column=1, sticky="e")
        ttk.Label(stat_text_frame, text="Phát hiện: ", font=("Segoe UI", 8)).pack(side="left")
        ttk.Label(stat_text_frame, textvariable=self.total_var, font=("Segoe UI", 8, "bold"), foreground=accent_blue).pack(side="left", padx=(0, 6))
        ttk.Label(stat_text_frame, text="Thành công: ", font=("Segoe UI", 8)).pack(side="left")
        ttk.Label(stat_text_frame, textvariable=self.success_var, font=("Segoe UI", 8, "bold"), foreground=accent_green).pack(side="left")

        # Double-click binding cho listbox
        self.codes_listbox.bind('<Double-1>', self.on_code_double_click)

        # ---------------- 3. KHUNG NHẬT KÝ HỆ THỐNG NHỎ GỌN (COMPACT CONSOLE) ----------------
        log_section = ttk.LabelFrame(main_container, text="📜 Nhật Ký Hệ Thống", padding="4")
        log_section.grid(row=2, column=0, sticky="nsew", pady=(0, 0))
        log_section.columnconfigure(0, weight=1)
        log_section.rowconfigure(0, weight=1)

        self.log_text = scrolledtext.ScrolledText(
            log_section,
            height=5,
            font=("Consolas", 8),
            wrap=tk.WORD,
            bg='#11111b',
            fg='#cdd6f4',
            insertbackground='#cdd6f4',
            bd=0,
            highlightthickness=1,
            highlightbackground='#363a4f'
        )
        self.log_text.grid(row=0, column=0, sticky="nsew")

        # Cấu hình màu tag cho Nhật ký
        self.log_text.tag_config("info", foreground="#89b4fa")     # Soft Blue
        self.log_text.tag_config("success", foreground="#a6e3a1")  # Bright Green
        self.log_text.tag_config("warning", foreground="#f9e2af")  # Amber Yellow
        self.log_text.tag_config("error", foreground="#f38ba8")    # Soft Red

    def log_message(self, message, level="info"):
        """Ghi nhận nhật ký với màu sắc trực quan và tự động cuộn xuống cuối (Thread-safe)"""
        if threading.current_thread() is not threading.main_thread():
            self.root.after(0, lambda: self.log_message(message, level))
            return

        timestamp = datetime.now().strftime("%H:%M:%S")
        if level == "error":
            formatted_message = f"[{timestamp}] ❌ {message}\n"
            self.log_text.insert(tk.END, formatted_message, "error")
        elif level == "success":
            formatted_message = f"[{timestamp}] ✅ {message}\n"
            self.log_text.insert(tk.END, formatted_message, "success")
        elif level == "warning":
            formatted_message = f"[{timestamp}] ⚠️ {message}\n"
            self.log_text.insert(tk.END, formatted_message, "warning")
        else:
            formatted_message = f"[{timestamp}] ℹ️ {message}\n"
            self.log_text.insert(tk.END, formatted_message, "info")

        self.log_text.see(tk.END)
    def process_single_code(self, code):
        """Nhập code trực tiếp bằng API ngầm (Đảm bảo chỉ gửi 1 lần duy nhất)"""
        try:
            self.root.after(0, lambda: self.log_message(f"⚡ Đang gửi API nhập Code: {code}", "info"))
            result_message, result_code = self.check_giftcode(code)
            self.root.after(0, lambda: self.update_result(code, result_message, result_code))
        except Exception as e:
            self.root.after(0, lambda: self.log_message(f"❌ Lỗi xử lý code {code}: {str(e)}", "error"))
        finally:
            if code in self.processing_codes:
                self.processing_codes.remove(code)

    def update_result(self, code, message, result_code):
        """Cập nhật kết quả nhập code trực tiếp lên giao diện (Ghi duy nhất 1 dòng nhật ký)"""
        # Thêm vào danh sách kết quả
        self.results_listbox.insert(0, f"{code}: {message}")
        
        # Xóa khỏi danh sách code chờ (nếu có)
        for i in range(self.codes_listbox.size()):
            if self.codes_listbox.get(i) == code:
                self.codes_listbox.delete(i)
                break

        if result_code == 0:
            level = "success"
        elif result_code == -1:
            level = "warning"
        else:
            level = "error"
            
        self.log_message(f"Kết quả nhập Code {code}: {message}", level)
        self.update_stats()

    def on_code_double_click(self, event):
        selection = self.codes_listbox.curselection()
        if selection:
            code = self.codes_listbox.get(selection[0])
            pyperclip.copy(code)
            self.log_message(f"📋 Đã copy code: {code}", "info")

    def copy_all_codes(self):
        if not self.processed_codes:
            messagebox.showinfo("Thông báo", "Chưa có Code nào để copy!")
            return
        all_codes = "\n".join(sorted(self.processed_codes))
        try:
            pyperclip.copy(all_codes)
            self.log_message("✅ Đã copy tất cả Code vào clipboard", "success")
            messagebox.showinfo("Thành công", f"Đã copy {len(self.processed_codes)} Code vào clipboard!")
        except Exception as e:
            self.log_message(f"❌ Lỗi khi copy tất cả code: {str(e)}", "error")

    def clear_all_codes(self):
        if messagebox.askyesno("Xác nhận", "Bạn có chắc muốn xóa tất cả danh sách code hiện tại?"):
            self.processed_codes.clear()
            self.processing_codes.clear()
            self.codes_listbox.delete(0, tk.END)
            self.results_listbox.delete(0, tk.END)
            self.log_message("🧹 Đã xóa tất cả danh sách code", "info")
            self.update_stats()

    def add_manual_code(self):
        """Nhập code thủ công và tự động kích hoạt nhập trực tiếp"""
        code = self.manual_code_var.get().strip().upper()
        if not code:
            messagebox.showwarning("Cảnh báo", "Vui lòng nhập Code!")
            return
            
        raw_pattern = self.pattern_regex.pattern
        cleaned_pattern = raw_pattern
        if cleaned_pattern.startswith(r'\b'):
            cleaned_pattern = cleaned_pattern[2:]
        if cleaned_pattern.endswith(r'\b'):
            cleaned_pattern = cleaned_pattern[:-2]
            
        if not re.match(f"^{cleaned_pattern}$", code):
            desc = self.current_pattern.get('description', self.current_pattern.get('name', 'Pattern'))
            messagebox.showwarning("Cảnh báo", f"Code không đúng định dạng!\nĐịnh dạng hiện hành: {desc}")
            return
            
        if code not in self.processed_codes:
            self.processed_codes.add(code)
            self.codes_listbox.insert(0, code)
            self.log_message(f"➕ Thêm Code thủ công: {code}", "info")
            self.update_stats()
            self.manual_code_var.set("")

            # Tự động dùng code để nhập trực tiếp vào trang (nếu worker chưa bật)
            if self.driver and self.user_id and not self.input_running:
                if code not in self.processing_codes:
                    self.processing_codes.add(code)
                    threading.Thread(target=self.process_single_code, args=(code,), daemon=True).start()
            elif not (self.driver and self.user_id):
                self.log_message("⚠️ Chưa đăng nhập! Bấm 'Login' để tự động nhập code", "warning")
        else:
            messagebox.showwarning("Cảnh báo", "Code này đã có trong danh sách!")

    def chat_worker(self):
        """Worker thread lấy tin nhắn từ YouTube Live Chat"""
        if not self.chat:
            self.log_message("❌ Không thể kết nối với YouTube chat", "error")
            return
            
        try:
            while self.running and self.chat.is_alive():
                try:
                    chat_items = self.chat.get().sync_items()
                    prefix = self.current_prefix.upper() if self.current_prefix else ""
                    for c in chat_items:
                        msg = c.message.upper()
                        if not prefix or prefix in msg:
                            codes = self.pattern_regex.findall(msg)
                            for code in codes:
                                if (code not in self.processed_codes and 
                                    code not in self.processing_codes):
                                    self.code_queue.put((time.time(), code))
                    
                except Exception as e:
                    self.log_message(f"❌ Lỗi lấy chat: {str(e)}", "error")
                    time.sleep(0.5)
                    
        except Exception as e:
            self.log_message(f"❌ Lỗi xử lý chat: {str(e)}", "error")
        finally:
            if self.running:
                def reset_status():
                    self.running = False
                    self.status_var.set("🔴 Đã ngắt")
                    self.start_btn.config(state=tk.NORMAL)
                    self.stop_btn.config(state=tk.DISABLED)
                self.root.after(0, reset_status)

    def poll_chat_queue(self):
        """Kiểm tra queue chat và tự động dùng code để nhập trực tiếp"""
        try:
            while not self.code_queue.empty():
                _, code = self.code_queue.get_nowait()
                
                if code not in self.processed_codes:
                    self.root.after(0, lambda c=code: self.update_gui_for_new_code(c))
                    
                    # TỰ ĐỘNG DÙNG CODE ĐỂ NHẬP TRỰC TIẾP NGAY KHI PHÁT HIỆN
                    if not self.input_running and (hasattr(self, 'driver') and self.driver and self.user_id):
                        if code not in self.processing_codes:
                            self.processing_codes.add(code)
                            threading.Thread(
                                target=self.process_single_code,
                                args=(code,),
                                daemon=True
                            ).start()
                
        except queue.Empty:
            pass
        
        if self.running:
            self.root.after(10, self.poll_chat_queue)

    def update_gui_for_new_code(self, code):
        """Cập nhật GUI khi phát hiện code mới (Không copy clipboard)"""
        self.processed_codes.add(code)
        self.codes_listbox.insert(0, code)
        self.update_stats()
        self.log_message(f"🔍 Phát hiện code mới: {code}", "success")

    def extract_youtube_video_id(self, url):
        """Trích xuất YouTube Video ID từ nhiều định dạng URL khác nhau"""
        if not url:
            return None
        url = url.strip()
        if re.match(r'^[a-zA-Z0-9_-]{11}$', url):
            return url
        patterns = [
            r'(?:v=|\/live\/|\/embed\/|\/v\/|youtu\.be\/|\/shorts\/)([a-zA-Z0-9_-]{11})',
            r'^([a-zA-Z0-9_-]{11})$'
        ]
        for pattern in patterns:
            match = re.search(pattern, url)
            if match:
                return match.group(1)
        return None

    def update_stats(self):
        """Cập nhật số liệu thống kê trên giao diện"""
        try:
            total_detected = len(self.processed_codes)
            success_count = 0
            for i in range(self.results_listbox.size()):
                item_text = self.results_listbox.get(i)
                if "thành công" in item_text.lower() or "chúc mừng" in item_text.lower():
                    success_count += 1
            self.total_var.set(str(total_detected))
            self.success_var.set(str(success_count))
        except Exception:
            pass


    def start_tracker(self):
        youtube_url = self.url_var.get().strip()
        if not youtube_url:
            messagebox.showerror("Lỗi", "Vui lòng nhập URL YouTube Live")
            return
        video_id = self.extract_youtube_video_id(youtube_url)
        if not video_id:
            messagebox.showerror("Lỗi", "URL YouTube không hợp lệ")
            return

        try:
            self.processed_codes.clear()
            self.processing_codes.clear()
            
            self.chat = pytchat.create(video_id=video_id)
            self.running = True
            self.status_var.set("🟢 Đang theo dõi...")
            self.start_btn.config(state=tk.DISABLED)
            self.stop_btn.config(state=tk.NORMAL)
            
            threading.Thread(target=self.chat_worker, daemon=True).start()
            self.root.after(10, self.poll_chat_queue)
            
            pattern_desc = self.current_pattern.get('name', self.current_pattern.get('description', 'Tùy chỉnh'))
            self.log_message(f"✅ Bắt đầu theo dõi Live | Pattern: {pattern_desc}", "success")
            self.log_message(f"⚡ Code mới sẽ tự động được nhập trực tiếp!", "info")
            
        except Exception as e:
            self.running = False
            self.status_var.set("🔴 Lỗi kết nối")
            self.start_btn.config(state=tk.NORMAL)
            self.stop_btn.config(state=tk.DISABLED)
            self.log_message(f"❌ Lỗi khởi tạo Live Chat: {str(e)}", "error")

    def stop_tracker(self):
        self.running = False
        self.status_var.set("🔴 Đã dừng")
        self.start_btn.config(state=tk.NORMAL)
        self.stop_btn.config(state=tk.DISABLED)
        if hasattr(self, 'chat') and self.chat:
            try:
                self.chat.terminate()
            except Exception:
                pass
        self.log_message("⏹️ Đã dừng theo dõi Chat Live", "info")

    def auto_solve_cloudflare(self, driver):
        """Tự động phát hiện iFrame Cloudflare Turnstile Captcha và tick ô xác minh chính xác (Tránh tích nhầm)"""
        try:
            # Quét các iframe có chứa Cloudflare / Turnstile
            iframes = driver.find_elements(By.CSS_SELECTOR, "iframe[src*='challenges.cloudflare.com'], iframe[src*='turnstile'], iframe[title*='Cloudflare']")
            for iframe in iframes:
                try:
                    driver.switch_to.frame(iframe)
                    # Tìm ô tick chính xác nằm NỘI BỘ bên trong iframe Cloudflare
                    targets = driver.find_elements(By.CSS_SELECTOR, "input[type='checkbox'], .ctp-checkbox-label, #challenge-stage, span.mark")
                    for target in targets:
                        if target.is_displayed():
                            self.log_message("🛡️ Phát hiện Cloudflare Captcha, đang tự động tick xác minh...", "warning")
                            time.sleep(0.5)
                            try:
                                target.click()
                            except Exception:
                                driver.execute_script("arguments[0].click();", target)
                            self.log_message("✅ Đã tự động vượt Cloudflare Captcha!", "success")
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

    def login(self):
        id = self.id_var.get().strip()
        password = self.password_var.get().strip()
        if not id or not password:
            messagebox.showerror("Lỗi", "Vui lòng nhập ID và Password")
            return
            
        threading.Thread(target=self._login_worker, args=(id, password), daemon=True).start()

    def _login_worker(self, id, password):
        try:
            self.log_message("Đang khởi động Chrome (Lưu Profile Trust Score)...", "info")
            
            chrome_options = uc.ChromeOptions()
            chrome_options.add_argument("--start-maximized")
            chrome_options.page_load_strategy = 'eager'
            
            profile_dir = os.path.abspath(os.path.join(PATTERNS_DIR, "chrome_profile"))
            if not os.path.exists(profile_dir):
                os.makedirs(profile_dir)
            chrome_options.add_argument(f"--user-data-dir={profile_dir}")
            
            chrome_version = get_chrome_version()
            if chrome_version:
                driver = uc.Chrome(options=chrome_options, version_main=chrome_version, user_data_dir=profile_dir)
            else:
                driver = uc.Chrome(options=chrome_options, user_data_dir=profile_dir)
            
            driver.set_page_load_timeout(15)
            
            try:
                driver.get("https://cf.goplay.vn/dang-nhap")
            except Exception:
                driver.execute_script("window.stop();")
                
            self.log_message("Đã mở trang đăng nhập CF GoPLAY, chờ tải trang...", "info")
            wait = WebDriverWait(driver, 15)
            
            self.auto_solve_cloudflare(driver)
            
            username_field = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "input[placeholder='Nhập tên đăng nhập']")))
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
            
            self.log_message("Đang xử lý đăng nhập...", "info")
            time.sleep(2)
            
            self.auto_solve_cloudflare(driver)
            time.sleep(3)
            
            self.log_message("Đang chuyển hướng về trang chủ https://cf.goplay.vn/ ...", "info")
            try:
                driver.get("https://cf.goplay.vn/")
            except Exception:
                driver.execute_script("window.stop();")
            time.sleep(2)
            
            wait = WebDriverWait(driver, 15)
            self.log_message("Đang lấy thông tin tài khoản...", "info")
            
            try:
                header_text = ""
                try:
                    header_info = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, ".header_info-title, .header_info, .user-info, .account-info")))
                    header_text = header_info.text
                except Exception:
                    header_text = driver.page_source
                
                id_match = re.search(r'ID:\s*(\d+)', header_text, re.IGNORECASE)
                if id_match:
                    self.user_id = id_match.group(1)
                    self.username = id
                    
                    try:
                        self.user_agent = driver.execute_script("return navigator.userAgent")
                    except Exception:
                        self.user_agent = None

                    def on_login_success():
                        self.account_status_var.set(f"🟢 ID {self.user_id} ({self.username})")
                        self.start_input_btn.config(state=tk.NORMAL)
                    
                    self.root.after(0, on_login_success)
                    self.log_message(f"🎉 Đăng nhập thành công! User ID: {self.user_id}", "success")
                    self.driver = driver
                    
                    self.log_message("Thu nhỏ cửa sổ trình duyệt...", "info")
                    try:
                        driver.minimize_window()
                    except Exception:
                        pass
                else:
                    raise Exception("Không thể lấy được ID người dùng từ trang chủ")
                    
            except Exception as e:
                raise Exception(f"Lỗi khi lấy thông tin người dùng: {str(e)}")
            
        except Exception as e:
            self.log_message(f"Lỗi khi đăng nhập: {str(e)}", "error")
            if 'driver' in locals():
                try:
                    driver.quit()
                except Exception:
                    pass

    def check_giftcode(self, code):
        """Gửi request API trực tiếp để nhập giftcode"""
        try:
            if not hasattr(self, 'driver') or not self.driver:
                return "Chưa đăng nhập Chrome", -1
                
            url = "https://cf.goplay.vn/ajaxapi/GiftCode/CheckCode"
            
            cookies = {cookie['name']: cookie['value'] for cookie in self.driver.get_cookies()}
            
            user_agent = getattr(self, 'user_agent', None)
            if not user_agent:
                try:
                    user_agent = self.driver.execute_script("return navigator.userAgent")
                except Exception:
                    user_agent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"

            headers = {
                'Content-Type': 'application/json; charset=UTF-8',
                'Accept': 'application/json, text/javascript, */*; q=0.01',
                'X-Requested-With': 'XMLHttpRequest',
                'Origin': 'https://cf.goplay.vn',
                'Referer': 'https://cf.goplay.vn/',
                'User-Agent': user_agent,
            }
            
            data = {
                "ServiceCode": "CF",
                "UserId": self.user_id,
                "UserName": self.username,
                "GiftCode": code,
                "captchaToken": "",
                "usertoken": ""
            }
            
            response = requests.post(url, headers=headers, cookies=cookies, json=data, timeout=10)
            
            if response.status_code == 200:
                result = response.json()
                return result.get('message', 'Đã xử lý'), result.get('code', -1)
            else:
                return f"Lỗi kết nối: {response.status_code}", -1
                
        except Exception as e:
            return f"Lỗi: {str(e)}", -1

    def start_input_codes(self):
        """Bắt đầu quá trình tự động nhập code qua worker thread"""
        if not hasattr(self, 'driver') or not self.driver or not self.user_id:
            messagebox.showerror("Lỗi", "Vui lòng đăng nhập trước khi bật tự động nhập code!")
            return
            
        self.input_running = True
        self.start_input_btn.config(state=tk.DISABLED)
        self.stop_input_btn.config(state=tk.NORMAL)
        self.input_thread = threading.Thread(target=self.input_code_worker, daemon=True)
        self.input_thread.start()
        self.log_message("🚀 Bắt đầu tự động nhập code trực tiếp", "success")

    def stop_input_codes(self):
        self.input_running = False
        self.start_input_btn.config(state=tk.NORMAL)
        self.stop_input_btn.config(state=tk.DISABLED)
        self.log_message("⏹️ Đã dừng tự động nhập code", "info")

    def input_code_worker(self):
        """Worker thread tự động lấy từng code trong danh sách chờ để nhập (Chuẩn hóa 1 luồng, Thread-safe)"""
        while self.input_running:
            try:
                code_to_process = None
                def fetch_code():
                    nonlocal code_to_process
                    if self.codes_listbox.size() > 0:
                        code_to_process = self.codes_listbox.get(0)

                self.root.after(0, fetch_code)
                time.sleep(0.1)

                if code_to_process:
                    if code_to_process not in self.processing_codes:
                        self.processing_codes.add(code_to_process)
                        self.process_single_code(code_to_process)
                    time.sleep(0.4)
                else:
                    time.sleep(0.5)
            except Exception as e:
                self.log_message(f"Lỗi khi tự động nhập: {str(e)}", "error")
                time.sleep(1)

    def set_active_pattern(self, pattern_dict, save_as_default=False, log=True):
        try:
            self.current_pattern = dict(pattern_dict)
            self.pattern_regex = re.compile(pattern_dict['regex'])
            
            if 'structure' in pattern_dict and isinstance(pattern_dict['structure'], dict) and 'prefix' in pattern_dict['structure']:
                self.current_prefix = pattern_dict['structure']['prefix']
            elif 'prefix' in pattern_dict:
                self.current_prefix = pattern_dict['prefix']
            else:
                self.current_prefix = ""
                
            desc = pattern_dict.get('description', pattern_dict.get('name', pattern_dict['regex']))
            self.pattern_result_var.set(f"🎯 Đang dùng: {desc}")
            
            if save_as_default:
                self.save_active_pattern_file(pattern_dict)
                if log and hasattr(self, 'log_text'):
                    name = pattern_dict.get('name', 'Pattern')
                    self.log_message(f"⭐ Kích hoạt & lưu MẶC ĐỊNH: {name} (Regex: {pattern_dict['regex']})", "success")
            else:
                if log and hasattr(self, 'log_text'):
                    name = pattern_dict.get('name', 'Pattern')
                    self.log_message(f"🎯 Kích hoạt Pattern: {name} (Regex: {pattern_dict['regex']})", "success")
        except Exception as e:
            if hasattr(self, 'log_text'):
                self.log_message(f"❌ Lỗi khi áp dụng pattern: {str(e)}", "error")

    def on_pattern_selected(self, event=None):
        self.apply_and_set_default_pattern()

    def apply_and_set_default_pattern(self):
        if not hasattr(self, 'pattern_combo') or not self.patterns:
            return
        idx = self.pattern_combo.current()
        if 0 <= idx < len(self.patterns):
            selected = self.patterns[idx]
            self.set_active_pattern(selected, save_as_default=True, log=True)
            if 'samples' in selected and selected['samples']:
                self.samples_listbox.delete(0, tk.END)
                for s in selected['samples']:
                    self.samples_listbox.insert(tk.END, s)

    def delete_saved_pattern(self):
        if not hasattr(self, 'pattern_combo') or not self.patterns:
            return
        idx = self.pattern_combo.current()
        if idx == 0:
            messagebox.showinfo("Thông báo", "Không thể xóa Pattern mặc định hệ thống!")
            return
        if 0 < idx < len(self.patterns):
            target = self.patterns[idx]
            file_name = target.get('file_name')
            if file_name and messagebox.askyesno("Xác nhận", f"Bạn có chắc muốn xóa file pattern '{file_name}'?"):
                file_path = os.path.join(PATTERNS_DIR, file_name)
                try:
                    if os.path.exists(file_path):
                        os.remove(file_path)
                    self.log_message(f"🗑️ Đã xóa pattern {file_name}", "info")
                    self.load_patterns()
                    self.set_active_pattern(self.patterns[0], save_as_default=True, log=True)
                except Exception as e:
                    self.log_message(f"❌ Không thể xóa file pattern: {str(e)}", "error")

    def add_sample(self):
        sample = self.pattern_var.get().strip().upper()
        if not sample:
            messagebox.showwarning("Cảnh báo", "Vui lòng nhập Code mẫu!")
            return
            
        if sample not in [self.samples_listbox.get(i) for i in range(self.samples_listbox.size())]:
            self.samples_listbox.insert(tk.END, sample)
            self.pattern_var.set("")
            self.log_message(f"✅ Thêm Code mẫu: {sample}", "info")
        else:
            messagebox.showwarning("Cảnh báo", "Code mẫu này đã tồn tại!")

    def remove_sample(self):
        selection = self.samples_listbox.curselection()
        if not selection:
            messagebox.showwarning("Cảnh báo", "Vui lòng chọn Code mẫu cần xóa!")
            return
            
        sample = self.samples_listbox.get(selection[0])
        self.samples_listbox.delete(selection[0])
        self.log_message(f"❌ Đã xóa Code mẫu: {sample}", "info")

    def clear_samples(self):
        if messagebox.askyesno("Xác nhận", "Bạn có chắc muốn xóa tất cả Code mẫu?"):
            self.samples_listbox.delete(0, tk.END)
            self.log_message("🧹 Đã xóa tất cả Code mẫu", "info")

    def analyze_pattern(self):
        samples = [self.samples_listbox.get(i).strip().upper() for i in range(self.samples_listbox.size()) if self.samples_listbox.get(i).strip()]
        if not samples:
            messagebox.showwarning("Cảnh báo", "Vui lòng thêm ít nhất 3 Code mẫu!")
            return
        if len(samples) < 3:
            messagebox.showwarning("Cảnh báo", "Cần ít nhất 3 Code mẫu để phân tích chính xác!")
            return
            
        try:
            lengths = set(len(s) for s in samples)
            if len(lengths) != 1:
                raise ValueError("Các Code mẫu phải có cùng độ dài!")
            length = lengths.pop()
            
            prefix = ""
            suffix = ""
            sample_len = len(samples[0])
            
            for i in range(sample_len):
                chars = set(s[i] for s in samples)
                if len(chars) == 1:
                    prefix += chars.pop()
                else:
                    break
                    
            for i in range(sample_len - 1, len(prefix) - 1, -1):
                chars = set(s[i] for s in samples)
                if len(chars) == 1:
                    suffix = chars.pop() + suffix
                else:
                    break
                    
            variable_part_start = len(prefix)
            variable_part_end = sample_len - len(suffix)
            
            variable_chars = set()
            for sample in samples:
                variable_chars.update(sample[variable_part_start:variable_part_end])
            
            has_digits = any(c.isdigit() for c in variable_chars)
            has_upper = any(c.isupper() for c in variable_chars)
            has_lower = any(c.islower() for c in variable_chars)
            has_special = any(not c.isalnum() for c in variable_chars)
            
            variable_pattern = ""
            char_classes = []
            
            if has_digits and has_upper and not has_lower and not has_special:
                variable_pattern = "[0-9A-Z]"
                char_classes.append("số và chữ in hoa")
            elif has_upper and not has_digits and not has_lower and not has_special:
                variable_pattern = "[A-Z]"
                char_classes.append("chữ in hoa")
            elif has_digits and not has_upper and not has_lower and not has_special:
                variable_pattern = "\\d"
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
                    special_chars = set(c for c in variable_chars if not c.isalnum())
                    parts.append(re.escape("".join(special_chars)))
                    char_classes.append("ký tự đặc biệt")
                variable_pattern = f"[{''.join(parts)}]"
            
            variable_length = variable_part_end - variable_part_start
            regex_pattern = f"\\b{re.escape(prefix)}{variable_pattern}{{{variable_length}}}{re.escape(suffix)}\\b"
            
            pattern_description = []
            if prefix:
                pattern_description.append(f"chuỗi cố định '{prefix}'")
            if variable_length > 0:
                pattern_description.append(f"{variable_length} ký tự ({' hoặc '.join(char_classes)})")
            if suffix:
                pattern_description.append(f"chuỗi cố định '{suffix}'")
            
            analyzed_pattern = {
                'name': f"{prefix or 'Pattern'} ({variable_length} ký tự)",
                'regex': regex_pattern,
                'description': " + ".join(pattern_description),
                'prefix': prefix,
                'samples': samples,
                'structure': {
                    'prefix': prefix,
                    'variable_part': {
                        'pattern': variable_pattern,
                        'length': variable_length,
                        'allowed_chars': sorted(list(variable_chars))
                    },
                    'suffix': suffix
                }
            }
            
            self.set_active_pattern(analyzed_pattern, save_as_default=False, log=False)
            self.log_message(f"✅ Phân tích tạm thời cho {len(samples)} Code mẫu", "success")
            self.log_message(f"⚡ Regex: {regex_pattern} | Mô tả: {analyzed_pattern['description']}", "info")
            messagebox.showinfo("Thành công", f"Đã phân tích xong!\nRegex: {regex_pattern}\nMô tả: {analyzed_pattern['description']}\n\n👉 Bấm 'Lưu' để ghi nhớ!")
            
        except Exception as e:
            self.log_message(f"❌ Lỗi phân tích Code mẫu: {str(e)}", "error")
            messagebox.showerror("Lỗi", f"Không thể phân tích Code mẫu:\n{str(e)}")

    def save_pattern(self):
        if not hasattr(self, 'current_pattern') or not self.current_pattern:
            messagebox.showwarning("Cảnh báo", "Vui lòng phân tích mã mẫu trước khi lưu!")
            return
            
        try:
            if not os.path.exists(PATTERNS_DIR):
                os.makedirs(PATTERNS_DIR)
                
            prefix = self.current_prefix if self.current_prefix else "custom"
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            pattern_file_name = f"pattern_{prefix}_{timestamp}.json"
            
            pattern_to_save = dict(self.current_pattern)
            pattern_to_save['name'] = f"{prefix} ({datetime.now().strftime('%d/%m %H:%M')})"
            
            pattern_file_path = os.path.join(PATTERNS_DIR, pattern_file_name)
            with open(pattern_file_path, 'w', encoding='utf-8') as f:
                json.dump(pattern_to_save, f, ensure_ascii=False, indent=2)
                
            self.save_active_pattern_file(pattern_to_save)
            self.log_message(f"✅ Đã lưu Pattern '{pattern_to_save['name']}'!", "success")
            
            self.load_patterns()
            
            for idx, p in enumerate(self.patterns):
                if p.get('file_name') == pattern_file_name:
                    self.pattern_combo.current(idx)
                    self.set_active_pattern(p, save_as_default=False, log=False)
                    break
                    
            messagebox.showinfo("Thành công", f"Đã lưu thành công Pattern:\n{pattern_file_name}")
            
        except Exception as e:
            self.log_message(f"❌ Lỗi khi lưu pattern: {str(e)}", "error")
            messagebox.showerror("Lỗi", f"Không thể lưu pattern:\n{str(e)}")

    def load_patterns(self):
        self.patterns = [dict(DEFAULT_FALLBACK_PATTERN)]
        try:
            if not os.path.exists(PATTERNS_DIR):
                os.makedirs(PATTERNS_DIR)
                
            active_regex = self.current_pattern.get('regex', '') if hasattr(self, 'current_pattern') else ''
            active_index = 0
            
            for pattern_file in sorted(os.listdir(PATTERNS_DIR)):
                if pattern_file.endswith('.json') and pattern_file != 'active_pattern.json':
                    file_path = os.path.join(PATTERNS_DIR, pattern_file)
                    try:
                        with open(file_path, 'r', encoding='utf-8') as f:
                            data = json.load(f)
                            if 'regex' in data:
                                data['file_name'] = pattern_file
                                if 'name' not in data:
                                    data['name'] = pattern_file.replace('.json', '')
                                self.patterns.append(data)
                                if data.get('regex') == active_regex:
                                    active_index = len(self.patterns) - 1
                    except Exception as fe:
                        if hasattr(self, 'log_text'):
                            self.log_message(f"⚠️ Không thể đọc file pattern {pattern_file}: {str(fe)}", "warning")
                        
            if hasattr(self, 'pattern_combo'):
                pattern_names = [f"⭐ {DEFAULT_FALLBACK_PATTERN['name']}"]
                for p in self.patterns[1:]:
                    pattern_names.append(f"📁 {p.get('name', p.get('file_name', 'Pattern'))}")
                self.pattern_combo['values'] = pattern_names
                self.pattern_combo.current(active_index)
                
            if len(self.patterns) > 1 and hasattr(self, 'log_text'):
                self.log_message(f"✅ Đã nạp {len(self.patterns) - 1} pattern lưu trữ", "info")
        except Exception as e:
            if hasattr(self, 'log_text'):
                self.log_message(f"❌ Lỗi khi tải patterns: {str(e)}", "error")

    def on_closing(self):
        try:
            self.stop_tracker()
        except Exception:
            pass
        self.input_running = False
        if hasattr(self, 'driver') and self.driver:
            try:
                self.driver.quit()
            except Exception:
                pass
        try:
            self.root.destroy()
        except Exception:
            pass

if __name__ == "__main__":
    root = tk.Tk()
    app = YouTubeGiftCodeTracker(root)
    root.protocol("WM_DELETE_WINDOW", app.on_closing)
    root.mainloop()
