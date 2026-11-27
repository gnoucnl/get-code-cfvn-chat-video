"""Bảng màu và cấu hình ttk.Style chuẩn Catppuccin Macchiato Dark Mode."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

COLORS = {
    "bg_main": "#1e1e2e",
    "bg_card": "#24273a",
    "bg_card_border": "#363a4f",
    "bg_input": "#181926",
    "bg_console": "#11111b",
    "fg_white": "#cad3f5",
    "fg_console": "#cdd6f4",
    "accent_purple": "#c6a0f6",
    "accent_blue": "#8aadf4",
    "accent_green": "#a6da95",
    "accent_red": "#ed8796",
    "accent_yellow": "#eed49f",
    "log_info": "#89b4fa",
    "log_success": "#a6e3a1",
    "log_warning": "#f9e2af",
    "log_error": "#f38ba8",
}


def apply_dark_theme(root: tk.Misc) -> ttk.Style:
    """Áp dụng nguyên vẹn bảng màu Catppuccin Macchiato Dark Theme của ứng dụng gốc."""
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass

    c = COLORS
    if isinstance(root, (tk.Tk, tk.Toplevel)):
        root.configure(bg=c["bg_main"])

    style.configure(".", background=c["bg_main"], foreground=c["fg_white"], font=("Segoe UI", 9))
    style.configure("TFrame", background=c["bg_main"])
    style.configure("Card.TFrame", background=c["bg_card"])

    style.configure(
        "TLabelframe",
        background=c["bg_card"],
        foreground=c["accent_purple"],
        bordercolor=c["bg_card_border"],
        lightcolor=c["bg_card_border"],
        darkcolor=c["bg_card_border"],
        relief="solid",
        borderwidth=1,
    )
    style.configure(
        "TLabelframe.Label",
        background=c["bg_card"],
        foreground=c["accent_purple"],
        font=("Segoe UI", 9, "bold"),
    )

    style.configure("TLabel", background=c["bg_card"], foreground=c["fg_white"], font=("Segoe UI", 9))
    style.configure("MainBg.TLabel", background=c["bg_main"], foreground=c["fg_white"], font=("Segoe UI", 8))
    style.configure(
        "Header.TLabel",
        background=c["bg_main"],
        foreground=c["accent_purple"],
        font=("Segoe UI", 13, "bold"),
    )
    style.configure(
        "SubHeader.TLabel",
        background=c["bg_main"],
        foreground=c["accent_green"],
        font=("Segoe UI", 8, "bold"),
    )

    style.configure(
        "TEntry",
        fieldbackground=c["bg_input"],
        foreground=c["fg_white"],
        bordercolor="#494d64",
        insertcolor=c["fg_white"],
    )
    style.configure(
        "TCombobox",
        fieldbackground=c["bg_input"],
        background=c["bg_card_border"],
        foreground=c["fg_white"],
        arrowcolor=c["fg_white"],
    )

    style.configure(
        "Primary.TButton",
        background=c["accent_blue"],
        foreground=c["bg_input"],
        font=("Segoe UI", 8, "bold"),
        padding=(4, 2),
    )
    style.map(
        "Primary.TButton",
        background=[("active", "#b7bdf8"), ("disabled", "#363a4f")],
        foreground=[("disabled", "#5b6078")],
    )

    style.configure(
        "Success.TButton",
        background=c["accent_green"],
        foreground=c["bg_input"],
        font=("Segoe UI", 8, "bold"),
        padding=(4, 2),
    )
    style.map(
        "Success.TButton",
        background=[("active", "#8bd5ca"), ("disabled", "#363a4f")],
        foreground=[("disabled", "#5b6078")],
    )

    style.configure(
        "Danger.TButton",
        background=c["accent_red"],
        foreground=c["bg_input"],
        font=("Segoe UI", 8, "bold"),
        padding=(4, 2),
    )
    style.map(
        "Danger.TButton",
        background=[("active", "#f5bde6"), ("disabled", "#363a4f")],
        foreground=[("disabled", "#5b6078")],
    )

    style.configure(
        "TButton",
        background=c["bg_card_border"],
        foreground=c["fg_white"],
        font=("Segoe UI", 8),
        padding=(4, 2),
    )
    style.map(
        "TButton",
        background=[("active", "#494d64"), ("disabled", c["bg_card"])],
        foreground=[("disabled", "#5b6078")],
    )

    return style
